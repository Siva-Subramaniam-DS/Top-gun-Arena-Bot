"""Background jobs (every minute):
challenge expiry, reminders for "Cancel match" requests no Judge answered, result-deadline reminders, closing stale matches, auto-closing approved tickets, overdue-review alerts
for staff, monthly restock + announcement, daily backups, daily database cleanup."""
import glob
import logging
import os
from datetime import datetime

import discord
from discord.ext import commands, tasks

from .. import brand, config, db, utils
from ..emojis import E
from ..services import bets, leaderboard, store
from . import rooms
from .challenge import close_dm, close_requests, refresh_match_card

log = logging.getLogger("arena.tasks")
BACKUP_DIR = "backups"
KEEP_BACKUPS = 7


class Jobs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._cleaned_on: str | None = None
        self._close_failed: set[int] = set()
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()

    @tasks.loop(minutes=1)
    async def tick(self):
        for job in (self.expire_challenges, self.cancel_reminders, self.deadline_reminders, self.close_stale_matches,
                    self.auto_close_tickets, self.overdue_reviews, self.restock_all):
            try:
                await job()
            except Exception:
                log.exception("Background job %s failed", job.__name__)
        try:
            self.daily_backup()
        except Exception:
            log.exception("Daily backup failed")
        try:
            self.daily_cleanup()
        except Exception:
            log.exception("Daily cleanup failed")

    @tick.before_loop
    async def before(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------ challenges nobody answered
    async def expire_challenges(self):
        """challenge_expiry_minutes after it was sent, a challenge nobody accepted is closed (0 = never).
        The card, the opponent's DM and any requests are closed, and the challenger is told (in DMs, or
        under the card if their DMs are closed). No coins move: bets are only taken when a match starts."""
        rows = db.all_("SELECT id FROM matches WHERE status='pending' AND expires_at IS NOT NULL AND expires_at < ?",
                       (db.now(),))
        for r in rows:
            m = db.get_match(r["id"])
            waited = utils.minutes_text(max(1, round((m["expires_at"] - m["created_at"]) / 60)))
            why = f"Nobody accepted it within {waited}" if not m["opponent_id"] else f"Not accepted within {waited}"
            cur = db.run("UPDATE matches SET status='expired', reject_reason=? WHERE id=? AND status='pending'",
                         (why, r["id"]))
            if cur.rowcount == 0:
                continue
            db.add_event(r["id"], None, "expired", why)
            m = db.get_match(r["id"])
            brand.use(m["guild_id"])
            await refresh_match_card(self.bot, m["id"], view=None)
            await close_dm(self.bot, m, f"{E('pending')} This challenge from <@{m['challenger_id']}> closed: "
                                        f"it wasn't accepted within {waited}.")
            await close_requests(self.bot, m["id"], f"nobody was picked within {waited}, so the challenge closed.")
            if m["opponent_id"]:
                to_challenger = (f"<@{m['opponent_id']}> didn't accept your challenge (Match **#{m['id']}**) "
                                 f"within **{waited}**, so it was closed.")
                public = f"<@{m['opponent_id']}> didn't accept <@{m['challenger_id']}>'s challenge within {waited}."
            else:
                to_challenger = (f"Nobody accepted your open challenge (Match **#{m['id']}**) within **{waited}**, "
                                 "so it was closed.")
                public = f"Nobody accepted <@{m['challenger_id']}>'s open challenge within {waited}."
            to_challenger += "\nNo coins were taken. Post a new `/challenge` any time."
            title = f"{E('pending')} Challenge closed · Match #{m['id']}"
            sent = await utils.safe_dm(self.bot, m["challenger_id"], embed=utils.notice(to_challenger, "wait", title=title))
            guild = self.bot.get_guild(m["guild_id"])
            if guild is None:
                continue
            if sent is None:  # DMs closed: tell them under their card instead
                await self._reply_to_card(m, content=f"<@{m['challenger_id']}>",
                                          embed=utils.notice(to_challenger, "wait", title=title))
            await utils.post(guild, "ch_deadline", embed=utils.notice(public, "wait", title=title))

    async def _reply_to_card(self, m, **kwargs) -> None:
        card = await utils.fetch_message(self.bot, m["origin_channel_id"], m["origin_message_id"])
        if card is None:
            return
        try:
            await card.reply(mention_author=False, allowed_mentions=discord.AllowedMentions(
                users=[discord.Object(m["challenger_id"])]), **kwargs)
        except discord.HTTPException as exc:
            log.info("Couldn't reply under the card for Match #%s: %s", m["id"], exc)

    # ------------------------------------------------------------ "Cancel match" no Judge answered
    async def cancel_reminders(self):
        """Ping the Judges once in Staff Chat if a cancel request waits longer than review_reminder_hours."""
        rows = db.all_("SELECT * FROM matches WHERE status='accepted' AND cancel_req_by IS NOT NULL "
                       "AND cancel_reminded IS NULL")
        for m in rows:
            brand.use(m["guild_id"])
            hours = db.get_int(m["guild_id"], "review_reminder_hours")
            if hours <= 0 or db.now() - (m["cancel_req_at"] or 0) < hours * 3600:
                continue
            if not db.run("UPDATE matches SET cancel_reminded=1 WHERE id=? AND cancel_reminded IS NULL", (m["id"],)).rowcount:
                continue
            guild = self.bot.get_guild(m["guild_id"])
            if guild is None:
                continue
            ping, allowed = rooms.judge_ping(guild)
            link = (f"https://discord.com/channels/{m['guild_id']}/{m['cancel_note_channel_id']}/{m['cancel_note_message_id']}"
                    if m["cancel_note_message_id"] else "")
            await utils.post(guild, "ch_staff", content=ping, allowed_mentions=allowed, embed=utils.notice(
                f"<@{m['cancel_req_by']}> asked to cancel Match **#{m['id']}** over {hours}h ago and no Judge "
                f"has answered.\n**Confirm cancel** or **Keep match** here: {link}",
                "warn", title=f"{E('pending')} Cancel request waiting"))

    # ------------------------------------------------------------ "X hours left" reminder
    async def deadline_reminders(self):
        rows = db.all_("SELECT * FROM matches WHERE status='accepted' AND reminded_at IS NULL")
        for m in rows:
            brand.use(m["guild_id"])
            hours = db.get_int(m["guild_id"], "result_timeout_hours")
            before = db.get_int(m["guild_id"], "deadline_reminder_hours")
            if hours <= 0 or before <= 0 or before >= hours:
                continue
            due = m["accepted_at"] + hours * 3600
            if db.now() < due - before * 3600:
                continue
            cur = db.run("UPDATE matches SET reminded_at=? WHERE id=? AND reminded_at IS NULL", (db.now(), m["id"]))
            if cur.rowcount == 0:
                continue
            db.add_event(m["id"], None, "reminder")
            text = (f"<@{m['challenger_id']}> vs <@{m['opponent_id']}>\n"
                    f"The winner must submit `/result match:{m['id']}` {utils.ts(due)} or the match is closed.")
            title = f"{E('pending')} Deadline reminder · Match #{m['id']}"
            guild = self.bot.get_guild(m["guild_id"])
            if guild is not None:
                await utils.post(guild, "ch_deadline", content=f"<@{m['challenger_id']}> <@{m['opponent_id']}>",
                                 embed=utils.notice(text, "wait", title=title),
                                 allowed_mentions=discord.AllowedMentions(users=True))
            for uid in (m["challenger_id"], m["opponent_id"]):
                await utils.safe_dm(self.bot, uid, embed=utils.notice(text, "wait", title=title))

    # ------------------------------------------------------------ played but never reported
    async def close_stale_matches(self):
        rows = db.all_("SELECT id, guild_id FROM matches WHERE status='accepted'")
        for r in rows:
            brand.use(r["guild_id"])
            hours = db.get_int(r["guild_id"], "result_timeout_hours")
            if hours <= 0:
                continue
            cur = db.run("UPDATE matches SET status='void', reject_reason=? WHERE id=? AND status='accepted' AND accepted_at < ?",
                         ("No result submitted in time", r["id"], db.now() - hours * 3600))
            if not cur.rowcount:
                continue
            db.add_event(r["id"], None, "closed", f"No result submitted within {hours}h")
            refunded = bets.refund(r["id"])
            if refunded:
                db.add_event(r["id"], None, "bet_refunded", f"{refunded:,} WC back to each player")
            m = db.get_match(r["id"])
            await rooms.ask_to_close(self.bot, m, f"{E('decline')} No result was submitted within {hours}h, "
                                                  "so the match was closed. No coins paid."
                                     + (f"\n{E('war_coin')} {refunded:,} WC bet refunded to both players." if refunded else ""))
            await refresh_match_card(self.bot, m["id"], view=None)
            for uid in (m["challenger_id"], m["opponent_id"]):
                await utils.safe_dm(self.bot, uid,
                                    embed=utils.notice(f"{E('pending')} Match #{m['id']} was closed: no result was submitted within {hours}h.", "warn"))
            guild = self.bot.get_guild(m["guild_id"])
            if guild is not None:
                await utils.post(guild, "ch_deadline", embed=utils.notice(
                    f"<@{m['challenger_id']}> vs <@{m['opponent_id']}>\n"
                    f"No result was submitted within {hours}h. No coins paid.",
                    "warn", title=f"{E('decline')} Match closed · Match #{m['id']}"))
                if refunded:
                    await leaderboard.refresh(guild)

    # ------------------------------------------------------------ approved matches: close the ticket
    async def auto_close_tickets(self):
        """auto_close_minutes after approval: save the transcript and delete the ticket (like /close by the bot)."""
        rows = db.all_("SELECT * FROM matches WHERE status='approved' AND closed_at IS NULL AND room_channel_id IS NOT NULL")
        for m in rows:
            brand.use(m["guild_id"])
            at = rooms.auto_close_at(m)
            if at is None or db.now() < at:
                continue
            guild = self.bot.get_guild(m["guild_id"])
            if guild is None or guild.me is None:
                continue
            err = await rooms.close_room(self.bot, guild, m, guild.me)
            if err and m["id"] not in self._close_failed:
                self._close_failed.add(m["id"])  # keep retrying every minute, but report it once
                await utils.log_event(guild, f"⚠️ Couldn't auto-close the ticket for Match #{m['id']}: {err}", "warn")

    # ------------------------------------------------------------ results waiting too long for staff
    async def overdue_reviews(self):
        rows = db.all_("SELECT * FROM matches WHERE status IN ('submitted','judged') "
                       "AND (staff_reminded IS NULL OR staff_reminded != status)")
        for m in rows:
            brand.use(m["guild_id"])
            hours = db.get_int(m["guild_id"], "review_reminder_hours")
            if hours <= 0:
                continue
            since = m["submitted_at"] if m["status"] == "submitted" else m["judged_at"]
            if not since or db.now() - since < hours * 3600:
                continue
            db.run("UPDATE matches SET staff_reminded=? WHERE id=?", (m["status"], m["id"]))
            guild = self.bot.get_guild(m["guild_id"])
            if guild is None:
                continue
            key, who = ("role_judge", "Judge") if m["status"] == "submitted" else ("role_org", "Organizer")
            role_id = utils.guild_role_id(guild, key)
            ping = f"<@&{role_id}> " if role_id else ""
            link = (f"https://discord.com/channels/{m['guild_id']}/{m['review_channel_id']}/{m['review_message_id']}"
                    if m["review_message_id"] else "")
            await utils.post(guild, "ch_staff",
                             allowed_mentions=discord.AllowedMentions(roles=[discord.Object(role_id)] if role_id else []),
                             content=ping.strip() or None, embed=utils.notice(
                                 f"Match **#{m['id']}** (<@{m['winner_id']}> vs <@{m['loser_id']}>) has waited "
                                 f"for a **{who}** for over {hours}h.\n**Review card:** {link}",
                                 "warn", title=f"{E('pending')} Review overdue"))

    # ------------------------------------------------------------ monthly store restock
    async def restock_all(self):
        for guild in self.bot.guilds:
            brand.use(guild.id)
            had_stock_before = db.get_setting(guild.id, "last_restock") is not None
            if not store.restock_if_new_month(guild.id):
                continue
            log.info("Restocked store for guild %s", guild.id)
            if had_stock_before:  # don't announce the very first setup
                lines = [f"{E(v['emoji'])} **{v['name']}**: {store.remaining(guild.id, k)} available · "
                         f"{store.price(guild.id, k):,} WC" for k, v in config.STORE_ITEMS.items()]
                await utils.post(guild, "ch_announce", embed=brand.footer(discord.Embed(
                    title=f"{E('store')} The store has been restocked!", color=config.COLOR_MAIN,
                    description="\n".join(lines) + "\n\nFirst come, first served. Use `/redeem`."), guild_id=guild.id))

    # ------------------------------------------------------------ backups
    def daily_backup(self):
        today = datetime.now(utils.owner_tz()).strftime("%Y-%m-%d")
        path = os.path.join(BACKUP_DIR, f"arena_{today}.db")
        if os.path.exists(path):
            return
        db.backup(path)
        log.info("Backup written: %s", path)
        for old in sorted(glob.glob(os.path.join(BACKUP_DIR, "arena_*.db")))[:-KEEP_BACKUPS]:
            try:
                os.remove(old)
            except OSError:
                pass

    # ------------------------------------------------------------ keep the database small
    def daily_cleanup(self):
        """Once a day (after the backup): delete finished matches, coin history and old orders
        older than `keep_days`. Players' coins, rank and record are never deleted."""
        today = datetime.now(utils.owner_tz()).strftime("%Y-%m-%d")
        if self._cleaned_on == today:
            return
        self._cleaned_on = today
        total = 0
        for gid in db.purge_left_guilds(config.LEFT_GUILD_KEEP_DAYS):
            log.info("Deleted the data of guild %s (bot removed over %d days ago)", gid, config.LEFT_GUILD_KEEP_DAYS)
            total += 1
        guild_ids = {r["guild_id"] for r in db.all_("SELECT DISTINCT guild_id FROM matches "
                                                    "UNION SELECT DISTINCT guild_id FROM transactions")}
        for gid in guild_ids:
            removed = db.cleanup(gid, db.get_int(gid, "keep_days"), utils.current_month(gid))
            if any(removed.values()):
                log.info("Cleanup for guild %s: %s", gid, removed)
                total += sum(removed.values())
        if total:
            db.vacuum()


async def setup(bot: commands.Bot):
    await bot.add_cog(Jobs(bot))
