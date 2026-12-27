"""/result and the 2-step review: Judge confirms -> Organizer approves.

Flow:
  winner runs /result with 1-10 screenshots          (match: accepted -> submitted)
  Judge:  Confirm / Other Player Won / Reject        (submitted -> judged, or back to accepted)
  Organizer:  Approve / Reject                       (judged -> approved, or back to accepted)
  Loser can Dispute from DM at any time before approval (-> back to Judge)
"""
import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, ladder, ui, utils
from ..buttons import ReasonModal, btn, handler, make_view
from ..emojis import E, coins, rank_label
from ..services import bets, economy, leaderboard
from ..services.players import next_rank_state, sync_rank_role
from . import rooms
from .challenge import refresh_match_card

log = logging.getLogger("arena.results")

MAX_TOTAL_UPLOAD = 25 * 1024 * 1024
MAX_SHOTS = 10  # Discord's limit: 10 files per message


# ---------------------------------------------------------------- views
def review_view(m) -> discord.ui.View | None:
    mid = m["id"]
    if m["status"] == "submitted":
        return make_view(
            btn("judge_ok", mid, "Confirm Winner", discord.ButtonStyle.success, E("accept")),
            btn("judge_swap", mid, "Other Player Won", discord.ButtonStyle.primary, "🔄"),
            btn("judge_no", mid, "Reject", discord.ButtonStyle.danger, E("decline")),
        )
    if m["status"] == "judged":
        return make_view(
            btn("appr_ok", mid, "Final Approve", discord.ButtonStyle.success, E("accept")),
            btn("appr_no", mid, "Reject", discord.ButtonStyle.danger, E("decline")),
        )
    return None


def dispute_view(match_id: int) -> discord.ui.View:
    return make_view(btn("dispute", match_id, "Dispute this result", discord.ButtonStyle.danger, E("dispute")))


def role_ping(guild: discord.Guild | None, *keys: str) -> tuple[str, discord.AllowedMentions]:
    if guild is None:
        return "", discord.AllowedMentions.none()
    ids = [utils.guild_role_id(guild, k) for k in keys]
    ids = [i for i in ids if i]
    text = " ".join(f"<@&{i}>" for i in ids)
    return text, discord.AllowedMentions(roles=[discord.Object(i) for i in ids], users=False, everyone=False)


async def update_review_card(client: discord.Client, m, message: discord.Message | None = None) -> discord.Message | None:
    message = message or await utils.fetch_message(client, m["review_channel_id"], m["review_message_id"])
    if message is None:
        return None
    try:
        await message.edit(embed=ui.review_card(m, len(message.attachments)), view=review_view(m))
    except discord.HTTPException as exc:
        log.warning("Review card edit failed: %s", exc)
    return message


def _not_participant(user_id: int, m) -> bool:
    return user_id not in (m["challenger_id"], m["opponent_id"])


# ---------------------------------------------------------------- /result
class Results(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="result", description=f"Winner: submit your match result with 1-{MAX_SHOTS} screenshots")
    @app_commands.guild_only()
    @app_commands.describe(
        screenshot1="Screenshot proof (required)",
        match="Match number (leave empty inside your match room)",
        **{f"screenshot{i}": "Extra screenshot (optional)" for i in range(2, MAX_SHOTS + 1)},
    )
    async def result(self, interaction: discord.Interaction, screenshot1: discord.Attachment, match: int | None = None,
                     screenshot2: discord.Attachment | None = None, screenshot3: discord.Attachment | None = None,
                     screenshot4: discord.Attachment | None = None, screenshot5: discord.Attachment | None = None,
                     screenshot6: discord.Attachment | None = None, screenshot7: discord.Attachment | None = None,
                     screenshot8: discord.Attachment | None = None, screenshot9: discord.Attachment | None = None,
                     screenshot10: discord.Attachment | None = None):
        guild = interaction.guild
        room_match = rooms.match_for_room(interaction.channel_id)
        if match is None:
            if room_match is None:
                await utils.say(interaction, "Use `/result` inside your match room, or give the match number.", "error")
                return
            match = room_match["id"]
        in_own_room = room_match is not None and room_match["id"] == match
        if not in_own_room and (err := utils.wrong_channel(interaction, "ch_arena")):
            await utils.say(interaction, err, "error")
            return
        m = db.get_match(match)
        if m is None or m["guild_id"] != guild.id:
            await utils.say(interaction, f"Match #{match} not found in this server.", "error")
            return
        if interaction.user.id not in (m["challenger_id"], m["opponent_id"]):
            await utils.say(interaction, "You're not in this match.", "error")
            return
        if m["status"] != "accepted":
            msg = {
                "pending": "This challenge hasn't been accepted yet.",
                "submitted": "A result is already waiting for Judge review.",
                "judged": "A result is already waiting for final approval.",
                "approved": "This match is already completed.",
            }.get(m["status"], "This match is closed.")
            await utils.say(interaction, msg, "error")
            return
        review = utils.guild_channel(guild, "ch_review")
        if review is None:
            await utils.say(interaction, "No review channel is set. Ask an admin to run `/setup channels`.", "error")
            return

        shots = [a for a in (screenshot1, screenshot2, screenshot3, screenshot4, screenshot5, screenshot6,
                             screenshot7, screenshot8, screenshot9, screenshot10) if a is not None]
        if any(not (a.content_type or "").startswith("image/") for a in shots):
            await utils.say(interaction, "All screenshots must be images (PNG/JPG).", "error")
            return
        if any(a.size > guild.filesize_limit for a in shots) or sum(a.size for a in shots) > MAX_TOTAL_UPLOAD:
            await utils.say(interaction, "Screenshots are too large. Send smaller or fewer images.", "error")
            return

        await interaction.response.defer(thinking=True)

        winner_id = interaction.user.id
        loser_id = m["opponent_id"] if winner_id == m["challenger_id"] else m["challenger_id"]
        cur = db.run(
            "UPDATE matches SET status='submitted', winner_id=?, loser_id=?, submitted_by=?, submitted_at=?, "
            "disputed=0, dispute_reason=NULL, judge_id=NULL, judged_at=NULL, reject_reason=NULL, staff_reminded=NULL, "
            "cancel_req_by=NULL, cancel_req_at=NULL, cancel_reason=NULL, cancel_note_channel_id=NULL, "
            "cancel_note_message_id=NULL, cancel_reminded=NULL "
            "WHERE id=? AND status='accepted'",
            (winner_id, loser_id, winner_id, db.now(), match),
        )
        if cur.rowcount == 0:
            await utils.say(interaction, "This match changed while you were submitting. Try again.", "error")
            return
        if m["cancel_req_by"]:
            db.add_event(match, winner_id, "cancel_dropped", "A result was submitted")
            await rooms.close_cancel_note(interaction.client, m, f"{E('judge')} <@{winner_id}> submitted a result, "
                                                                 "so the cancel request was dropped.")
        m = db.get_match(match)

        try:
            files = [await a.to_file(filename=f"match{match}_proof{i + 1}.{_ext(a.filename)}") for i, a in enumerate(shots)]
            ping, allowed = role_ping(guild, "role_judge")
            msg = await review.send(content=ping or None, embed=ui.review_card(m, len(files)), files=files,
                                    view=review_view(m), allowed_mentions=allowed)
        except discord.HTTPException as exc:
            log.warning("Posting review card failed: %s", exc)
            db.run("UPDATE matches SET status='accepted', winner_id=NULL, loser_id=NULL, submitted_by=NULL WHERE id=?", (match,))
            await utils.say(interaction, "I couldn't post your result (images may be too large). Please try again.", "error")
            return

        db.run("UPDATE matches SET review_channel_id=?, review_message_id=? WHERE id=?", (review.id, msg.id, match))
        db.add_event(match, winner_id, "submitted", f"Claims win over {loser_id} with {len(files)} screenshot(s)")
        await refresh_match_card(self.bot, match)

        await utils.safe_dm(self.bot, winner_id, embed=discord.Embed(
            title=f"{E('pending')} Result submitted · Match #{match}", color=config.COLOR_WARN,
            description=f"Your win over <@{loser_id}> is waiting for **Judge** review, then **Organizer** approval.\n"
                        f"You'll get a DM when it's approved."))
        await utils.safe_dm(self.bot, loser_id, embed=discord.Embed(
            title=f"{E('dispute')} Result submitted · Match #{match}", color=config.COLOR_WARN,
            description=f"<@{winner_id}> submitted a result saying **they won** Match #{match} in **{guild.name}**.\n\n"
                        f"If this is wrong, press **Dispute** and tell the Judges why."),
            view=dispute_view(match))

        await utils.say(interaction, f"{E('accept')} <@{winner_id}> submitted the result for Match #{match} with "
            f"{len(files)} screenshot(s), claiming the win over <@{loser_id}>.\n"
            f"{E('pending')} A **Judge** will review it, then an **Organizer** gives final approval.\n"
            f"<@{loser_id}>: if this is wrong, use the **Dispute** button in your DMs.", "ok",
            title=f"{E('judge')} Result submitted", allowed_mentions=discord.AllowedMentions.none())

    @result.autocomplete("match")
    async def match_autocomplete(self, interaction: discord.Interaction, current: str):
        rows = db.all_(
            "SELECT id, challenger_id, opponent_id FROM matches WHERE guild_id=? AND status='accepted' "
            "AND (challenger_id=? OR opponent_id=?) ORDER BY id DESC LIMIT 25",
            (interaction.guild_id, interaction.user.id, interaction.user.id),
        )
        choices = []
        for r in rows:
            other = r["opponent_id"] if r["challenger_id"] == interaction.user.id else r["challenger_id"]
            member = interaction.guild.get_member(other) if interaction.guild else None
            name = member.display_name if member else f"player {other}"
            label = f"#{r['id']} vs {name}"
            if current in str(r["id"]) or current.lower() in label.lower():
                choices.append(app_commands.Choice(name=label[:100], value=r["id"]))
        return choices


def _ext(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "png"
    return ext if ext in ("png", "jpg", "jpeg", "webp", "gif") else "png"


# ---------------------------------------------------------------- stage 1: Judge
async def _judge_guard(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or interaction.guild is None:
        await utils.say(interaction, "Match not found.", "error")
        return None
    if not utils.is_judge(interaction.user, m["guild_id"]):
        await utils.say(interaction, "Only **Judges** can do stage 1.", "error")
        return None
    if not _not_participant(interaction.user.id, m):
        await utils.say(interaction, "You can't judge your own match.", "error")
        return None
    if m["status"] != "submitted":
        await utils.say(interaction, "This result isn't waiting for a Judge anymore.", "error")
        return None
    return m


async def _after_judged(interaction: discord.Interaction, match_id: int) -> None:
    m = db.get_match(match_id)
    await interaction.response.edit_message(embed=ui.review_card(m, len(interaction.message.attachments)), view=review_view(m))
    ping, allowed = role_ping(interaction.guild, "role_org")
    try:
        await interaction.message.reply(
            content=ping or None, allowed_mentions=allowed,
            embed=utils.notice(f"Judge {interaction.user.mention} confirmed the winner of Match **#{match_id}**.\n"
                               f"An **Organizer** can now give final approval on the card above.",
                               "info", title=f"{E('judge')} Ready for final approval"))
    except discord.HTTPException:
        pass
    await refresh_match_card(interaction.client, match_id)
    await utils.log_event(interaction.guild, f"{E('judge')} Match #{match_id}: Judge {interaction.user.mention} confirmed <@{m['winner_id']}> as winner")


@handler("judge_ok")
async def judge_confirm(interaction: discord.Interaction, match_id: int):
    if await _judge_guard(interaction, match_id) is None:
        return
    cur = db.run("UPDATE matches SET status='judged', judge_id=?, judged_at=? WHERE id=? AND status='submitted'",
                 (interaction.user.id, db.now(), match_id))
    if cur.rowcount == 0:
        await utils.say(interaction, "Already handled.", "error")
        return
    db.add_event(match_id, interaction.user.id, "judge_confirmed")
    await _after_judged(interaction, match_id)


@handler("judge_swap")
async def judge_swap(interaction: discord.Interaction, match_id: int):
    m = await _judge_guard(interaction, match_id)
    if m is None:
        return
    cur = db.run(
        # disputed=0 so the new loser can dispute the swap if they disagree
        "UPDATE matches SET status='judged', judge_id=?, judged_at=?, winner_id=?, loser_id=?, disputed=0 "
        "WHERE id=? AND status='submitted'",
        (interaction.user.id, db.now(), m["loser_id"], m["winner_id"], match_id))
    if cur.rowcount == 0:
        await utils.say(interaction, "Already handled.", "error")
        return
    db.add_event(match_id, interaction.user.id, "judge_swapped", f"New winner: {m['loser_id']}")
    await _after_judged(interaction, match_id)
    # the new loser gets a chance to dispute too
    await utils.safe_dm(interaction.client, m["winner_id"], embed=discord.Embed(
        title=f"{E('dispute')} Judge decision · Match #{match_id}", color=config.COLOR_WARN,
        description=f"A Judge reviewed the screenshots and decided <@{m['loser_id']}> **won** this match.\n"
                    f"If you think this is wrong, press **Dispute**."),
        view=dispute_view(match_id))


@handler("judge_no")
async def judge_reject(interaction: discord.Interaction, match_id: int):
    if await _judge_guard(interaction, match_id) is None:
        return
    await interaction.response.send_modal(ReasonModal(
        f"Reject result #{match_id}", "Reason (sent to both players)",
        lambda inter, reason: reject_result(inter, match_id, reason, "submitted")))


# ---------------------------------------------------------------- stage 2: Organizer
async def _approver_guard(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None or interaction.guild is None:
        await utils.say(interaction, "Match not found.", "error")
        return None
    if not utils.is_approver(interaction.user, m["guild_id"]):
        await utils.say(interaction, "Only **Organizers** can give final approval.", "error")
        return None
    if not _not_participant(interaction.user.id, m):
        await utils.say(interaction, "You can't approve your own match.", "error")
        return None
    if m["judge_id"] == interaction.user.id and not utils.is_admin(interaction.user):
        await utils.say(interaction, "A different staff member must give final approval (you were the Judge).", "error")
        return None
    if m["status"] != "judged":
        await utils.say(interaction, "This result isn't waiting for approval anymore.", "error")
        return None
    return m


@handler("appr_no")
async def approver_reject(interaction: discord.Interaction, match_id: int):
    if await _approver_guard(interaction, match_id) is None:
        return
    await interaction.response.send_modal(ReasonModal(
        f"Reject result #{match_id}", "Reason (sent to both players)",
        lambda inter, reason: reject_result(inter, match_id, reason, "judged")))


@handler("appr_ok")
async def approve(interaction: discord.Interaction, match_id: int):
    if await _approver_guard(interaction, match_id) is None:
        return
    summary = apply_approval(match_id, interaction.user.id)
    if summary is None:
        await utils.say(interaction, "Already handled.", "error")
        return
    m = db.get_match(match_id)
    await interaction.response.edit_message(embed=ui.review_card(m, len(interaction.message.attachments)), view=None)
    w, lo = summary["winner"], summary["loser"]
    db.add_event(match_id, interaction.user.id, "approved",
                 f"+{ui.winner_gain(summary)} WC to {w['id']} (balance {w['balance']}), -{summary['bet']} WC from "
                 f"{lo['id']} (balance {lo['balance']}); ranks "
                 f"{ladder.name(m['guild_id'], w['old_rank'])}->{ladder.name(m['guild_id'], w['new_rank'])} / "
                 f"{ladder.name(m['guild_id'], lo['old_rank'])}->{ladder.name(m['guild_id'], lo['new_rank'])}")
    await finalize(interaction.client, interaction.guild, m, summary, interaction.message)
    await rooms.ask_to_close(interaction.client, m, f"{E('trophy')} <@{m['winner_id']}> won! The result is approved.")


def apply_approval(match_id: int, approver_id: int) -> dict | None:
    """Pay coins, update W/L, streaks and ranks: all in one transaction."""
    with db.transaction() as c:
        m = c.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
        if m is None or m["status"] != "judged":
            return None
        gid = m["guild_id"]
        need = db.get_int(gid, "streak_to_move")
        reward = 0 if m["no_coins"] else db.get_int(gid, "wc_per_win")
        w = c.execute("SELECT * FROM players WHERE guild_id=? AND user_id=?", (gid, m["winner_id"])).fetchone()
        lo = c.execute("SELECT * FROM players WHERE guild_id=? AND user_id=?", (gid, m["loser_id"])).fetchone()
        if w is None or lo is None:
            raise RuntimeError(f"Player missing for match {match_id}")

        top = ladder.top(gid)
        w_rank, w_streak = next_rank_state(w["rank"], w["streak"], True, need, top)
        l_rank, l_streak = next_rank_state(lo["rank"], lo["streak"], False, need, top)
        raw_win_streak = w["streak"] + 1 if w["streak"] > 0 else 1

        c.execute("UPDATE players SET wins=wins+1, rank=?, streak=?, best_streak=MAX(best_streak, ?) "
                  "WHERE guild_id=? AND user_id=?", (w_rank, w_streak, raw_win_streak, gid, w["user_id"]))
        c.execute("UPDATE players SET losses=losses+1, rank=?, streak=? WHERE guild_id=? AND user_id=?",
                  (l_rank, l_streak, gid, lo["user_id"]))
        if reward:
            economy.change_coins(c, gid, w["user_id"], reward, "match_win",
                                 ref=f"match:{match_id}", actor_id=approver_id, earned=True)
        bet_won = bets.pay_winner(c, m, approver_id)
        balance = c.execute("SELECT coins FROM players WHERE guild_id=? AND user_id=?",
                            (gid, w["user_id"])).fetchone()["coins"]
        l_balance = c.execute("SELECT coins FROM players WHERE guild_id=? AND user_id=?",
                              (gid, lo["user_id"])).fetchone()["coins"]
        c.execute("UPDATE matches SET status='approved', approver_id=?, approved_at=?, coins_awarded=? WHERE id=?",
                  (approver_id, db.now(), reward, match_id))

    return {
        "coins": reward,
        "bet": bet_won,
        "no_coins": bool(m["no_coins"]),
        "winner": {"id": w["user_id"], "old_rank": w["rank"], "new_rank": w_rank, "streak": w_streak, "balance": balance},
        "loser": {"id": lo["user_id"], "old_rank": lo["rank"], "new_rank": l_rank, "streak": l_streak, "balance": l_balance},
    }


async def finalize(client: discord.Client, guild: discord.Guild, m, summary: dict, review_msg: discord.Message | None) -> None:
    """Post results, sync roles, DM players, refresh leaderboards."""
    mid = m["id"]

    # 1) full result + screenshots in the results channel
    results = utils.guild_channel(guild, "ch_results")
    if results is not None:
        files = []
        if review_msg is not None:
            for a in review_msg.attachments:
                try:
                    files.append(await a.to_file())
                except discord.HTTPException:
                    pass
        try:
            msg = await results.send(content=f"<@{m['winner_id']}> vs <@{m['loser_id']}>",
                                     embed=ui.result_card(m, summary, full=True), files=files,
                                     allowed_mentions=discord.AllowedMentions.none())
            db.run("UPDATE matches SET result_channel_id=?, result_message_id=? WHERE id=?", (results.id, msg.id, mid))
        except discord.HTTPException as exc:
            log.warning("Posting to results channel failed: %s", exc)

    # 2) short result in the channel where the challenge started
    await refresh_match_card(client, mid, view=None)
    origin = guild.get_channel(m["origin_channel_id"]) if m["origin_channel_id"] else None
    if origin is not None and (results is None or origin.id != results.id):
        try:
            ref = discord.MessageReference(message_id=m["origin_message_id"], channel_id=origin.id,
                                           fail_if_not_exists=False) if m["origin_message_id"] else None
            await origin.send(content=f"<@{m['winner_id']}> <@{m['loser_id']}>",
                              embed=ui.result_card(m, summary, full=False), reference=ref,
                              allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException as exc:
            log.warning("Posting to origin channel failed: %s", exc)

    # 2b) and in the private match room
    await rooms.post(client, m, embed=ui.result_card(m, summary, full=True))

    # 3) rank changes: roles + announcements
    announce = utils.guild_channel(guild, "ch_announce")
    for side in ("winner", "loser"):
        p = summary[side]
        if p["new_rank"] != p["old_rank"]:
            await sync_rank_role(guild, p["id"], p["new_rank"])
            if announce is not None:
                try:
                    await announce.send(embed=ui.rank_change_announcement(guild.id, p["id"], p["old_rank"], p["new_rank"]))
                except discord.HTTPException:
                    pass

    # 4) DMs
    w, lo = summary["winner"], summary["loser"]
    won = ui.winner_gain(summary)
    w_text = f"You beat <@{lo['id']}> in Match **#{mid}**!\n"
    if summary.get("no_coins"):
        w_text += f"{E('war_coin')} No coins (ranks more than one apart) · balance {coins(w['balance'])}"
    else:
        w_text += f"{E('war_coin')} +{won:,} WC · balance {coins(w['balance'])}"
    if w["new_rank"] > w["old_rank"]:
        w_text += f"\n{E('rank_up')} **Rank up!** You're now {rank_label(guild.id, w['new_rank'])}"
    await utils.safe_dm(client, w["id"], embed=discord.Embed(
        title=f"{E('trophy')} Victory approved!", color=config.COLOR_OK, description=w_text))
    l_text = f"Your loss to <@{w['id']}> in Match **#{mid}** was approved."
    if summary.get("bet"):
        l_text += f"\n{E('war_coin')} Your {summary['bet']:,} WC bet went to the winner · balance {coins(lo['balance'])}"
    if hint := economy.daily_hint(guild.id, lo["id"]):
        l_text += f"\n{E('war_coin')} Low on coins? {hint}"
    if lo["new_rank"] < lo["old_rank"]:
        l_text += f"\n{E('rank_down')} You dropped to {rank_label(guild.id, lo['new_rank'])}. Win {db.get_int(guild.id, 'streak_to_move')} in a row to climb back!"
    await utils.safe_dm(client, lo["id"], embed=discord.Embed(
        title=f"{E('loss')} Match result", color=config.COLOR_BAD, description=l_text))

    # 5) leaderboard + audit
    await leaderboard.refresh(guild)
    await utils.log_event(guild, f"{E('accept')} Match #{mid} approved by <@{m['approver_id']}> (Judge <@{m['judge_id']}>). "
                                 f"<@{w['id']}> +{won:,} WC" + (" (no-coins match)" if summary.get("no_coins") else ""))


# ---------------------------------------------------------------- rejection (either stage)
async def reject_result(interaction: discord.Interaction, match_id: int, reason: str, expected_status: str) -> None:
    before = db.get_match(match_id)
    cur = db.run(
        "UPDATE matches SET status='accepted', accepted_at=?, reminded_at=NULL, reject_reason=?, winner_id=NULL, loser_id=NULL, "
        "submitted_by=NULL, judge_id=NULL, judged_at=NULL, disputed=0, dispute_reason=NULL WHERE id=? AND status=?",
        (db.now(), reason, match_id, expected_status))
    if cur.rowcount == 0:
        await utils.say(interaction, "Already handled.", "error")
        return

    shown = dict(before)  # keep the old claim visible on the closed review card
    shown.update(status="accepted", reject_reason=f"{reason} (by {interaction.user.display_name})")
    await interaction.response.edit_message(embed=ui.review_card(shown, len(interaction.message.attachments)), view=None)
    await refresh_match_card(interaction.client, match_id)

    for uid in (before["challenger_id"], before["opponent_id"]):
        await utils.safe_dm(interaction.client, uid, embed=discord.Embed(
            title=f"{E('decline')} Result rejected · Match #{match_id}", color=config.COLOR_BAD,
            description=f"Reason: {reason}\n\nThe match is still open. The winner can resubmit with "
                        f"`/result match:{match_id}` and clearer screenshots."))
    await rooms.post(interaction.client, before, embed=utils.notice(
        f"Reason: {reason}\n\nThe match is still open. The winner can resubmit with `/result` and clearer screenshots.",
        "error", title=f"{E('decline')} Result rejected · Match #{match_id}"))
    stage = "Stage 1 (Judge)" if expected_status == "submitted" else "Stage 2 (Organizer)"
    db.add_event(match_id, interaction.user.id, "rejected", f"{stage}: {reason}")
    await utils.log_event(interaction.guild, f"{E('decline')} Match #{match_id} result rejected by {interaction.user.mention}: {reason}")


# ---------------------------------------------------------------- dispute (loser, from DM)
@handler("dispute")
async def dispute(interaction: discord.Interaction, match_id: int):
    m = db.get_match(match_id)
    if m is None:
        await utils.say(interaction, "Match not found.", "error")
        return
    if interaction.user.id != m["loser_id"]:
        await utils.say(interaction, "Only the player marked as the loser can dispute.", "error")
        return
    if m["status"] not in ("submitted", "judged"):
        await utils.say(interaction, "This result is no longer under review.", "error")
        return
    if m["disputed"]:
        await utils.say(interaction, "You've already disputed this result. The Judges are on it.", "error")
        return

    async def done(inter: discord.Interaction, reason: str):
        cur = db.run(
            "UPDATE matches SET disputed=1, dispute_reason=?, status='submitted', judge_id=NULL, judged_at=NULL, "
            "staff_reminded=NULL "
            "WHERE id=? AND status IN ('submitted','judged') AND disputed=0 AND loser_id=?",
            (reason, match_id, inter.user.id))
        if cur.rowcount == 0:
            await utils.say(inter, "This result can't be disputed anymore.", "error")
            return
        await inter.response.edit_message(embed=discord.Embed(
            title=f"{E('dispute')} Dispute sent · Match #{match_id}", color=config.COLOR_WARN,
            description=f"The Judges will look at it again.\nYour reason: {reason}\n\n"
                        "If you have screenshots, send them to a Judge."), view=None)
        m2 = db.get_match(match_id)
        msg = await update_review_card(inter.client, m2)
        if msg is not None:
            ping, allowed = role_ping(inter.client.get_guild(m2["guild_id"]), "role_judge")
            try:
                await msg.reply(content=ping or None, allowed_mentions=allowed, embed=utils.notice(
                    f"<@{inter.user.id}> **disputed** Match #{match_id}.\n**Reason:** {reason}\n\n"
                    "It's back at stage 1 for a Judge to re-check.", "warn", title=f"{E('dispute')} Result disputed"))
            except discord.HTTPException:
                pass
        db.add_event(match_id, inter.user.id, "disputed", reason)
        guild = inter.client.get_guild(m2["guild_id"])
        if guild is not None:
            link = msg.jump_url if msg is not None else "review card not found"
            ping, allowed = role_ping(guild, "role_judge", "role_org")
            await utils.post(guild, "ch_staff", allowed_mentions=allowed, content=ping or None, embed=utils.notice(
                f"<@{inter.user.id}> disputed Match **#{match_id}**.\n**Reason:** {reason}\n**Review card:** {link}",
                "warn", title=f"{E('dispute')} Dispute needs a Judge"))
            await utils.log_event(guild, f"{E('dispute')} Match #{match_id} disputed by <@{inter.user.id}>: {reason}")

    await interaction.response.send_modal(ReasonModal(
        f"Dispute Match #{match_id}", "Why is this result wrong?", done,
        placeholder="e.g. I won 3-1, the screenshot is from another match"))


async def setup(bot: commands.Bot):
    await bot.add_cog(Results(bot))
