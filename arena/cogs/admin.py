"""/admin: Organizer / Server Owner tools."""
import os
import re

import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, utils
from ..emojis import E, coins, rank_label
from ..services import bets, economy, leaderboard, store
from ..services import reader
from ..services.players import remove_arena_roles, sync_rank_role
from . import rooms
from .challenge import close_dm, close_requests, drop_player_requests, refresh_match_card
from .results import update_review_card

RANK_CHOICES = [app_commands.Choice(name=config.RANKS[t]["name"], value=t) for t in sorted(config.RANKS, reverse=True)]
ITEM_CHOICES = [app_commands.Choice(name=v["name"], value=k) for k, v in config.STORE_ITEMS.items()]
SETTING_CHOICES = [app_commands.Choice(name=k, value=k) for k in config.DEFAULT_SETTINGS]


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Admin(commands.GroupCog, group_name="admin", group_description="Topgun Arena staff tools"):
    """Visible to Manage Server by default. To let Organizer / Server Owner roles use it:
    Server Settings -> Integrations -> Topgun Arena -> /admin -> add those roles."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if utils.is_org(interaction.user, interaction.guild_id):
            return True
        await utils.say(interaction, "Only **Organizers** or the **Server Owner** can use admin commands.", "error")
        return False

    async def _player(self, interaction: discord.Interaction, member: discord.Member):
        p = db.get_player(interaction.guild_id, member.id)
        if p is None:
            await utils.say(interaction, f"{member.mention} isn't registered.", "error")
        return p

    # ------------------------------------------------------------ coins
    @app_commands.command(name="coins", description="Add or remove War Coins (use a negative amount to remove)")
    async def coins_cmd(self, interaction: discord.Interaction, player: discord.Member,
                        amount: app_commands.Range[int, -1_000_000, 1_000_000], reason: str):
        if await self._player(interaction, player) is None:
            return
        try:
            with db.transaction() as c:
                balance = economy.change_coins(c, interaction.guild_id, player.id, amount, "admin_adjust",
                                               ref=reason[:200], actor_id=interaction.user.id)
        except economy.NotEnoughCoins as exc:
            await utils.say(interaction, f"That would make the balance negative (they have {exc.args[0]:,} WC).", "error")
            return
        await utils.say(interaction, f"{player.mention}: {'+' if amount >= 0 else ''}{amount:,} WC → balance {coins(balance)}", "ok", title="War Coins updated")
        await utils.log_event(interaction.guild, f"{E('war_coin')} {interaction.user.mention} changed {player.mention} by "
                                                 f"{amount:+,} WC (now {balance:,}): {reason}")
        await leaderboard.refresh(interaction.guild)

    # ------------------------------------------------------------ rank
    @app_commands.command(name="setrank", description="Set a player's rank (resets their streak)")
    @app_commands.choices(rank=RANK_CHOICES)
    async def setrank(self, interaction: discord.Interaction, player: discord.Member, rank: app_commands.Choice[int]):
        p = await self._player(interaction, player)
        if p is None:
            return
        db.run("UPDATE players SET rank=?, streak=0 WHERE guild_id=? AND user_id=?", (rank.value, interaction.guild_id, player.id))
        await utils.say(interaction, f"{player.mention}: {rank_label(p['rank'])} → **{rank_label(rank.value)}**", "ok", title="Rank updated")
        if p["status"] == "active":
            await sync_rank_role(interaction.guild, player.id, rank.value)
        await utils.log_event(interaction.guild, f"{E('rank_up')} {interaction.user.mention} set {player.mention} to {rank_label(rank.value)}")
        await leaderboard.refresh(interaction.guild)

    # ------------------------------------------------------------ ban
    @app_commands.command(name="ban", description="Ban a player from the arena")
    async def ban(self, interaction: discord.Interaction, player: discord.Member, reason: str):
        if await self._player(interaction, player) is None:
            return
        db.run("UPDATE players SET banned=1 WHERE guild_id=? AND user_id=?", (interaction.guild_id, player.id))
        await utils.say(interaction, f"🚫 {player.mention} is banned from the arena.", "warn")
        await utils.log_event(interaction.guild, f"🚫 {interaction.user.mention} banned {player.mention}: {reason}")
        await leaderboard.refresh(interaction.guild)

    @app_commands.command(name="unban", description="Unban a player")
    async def unban(self, interaction: discord.Interaction, player: discord.Member):
        if await self._player(interaction, player) is None:
            return
        db.run("UPDATE players SET banned=0 WHERE guild_id=? AND user_id=?", (interaction.guild_id, player.id))
        await utils.say(interaction, f"{E('accept')} {player.mention} is unbanned.", "ok")
        await utils.log_event(interaction.guild, f"{E('accept')} {interaction.user.mention} unbanned {player.mention}")
        await leaderboard.refresh(interaction.guild)

    # ------------------------------------------------------------ matches
    @app_commands.command(name="void", description="Cancel an open match (not yet approved). No coins are paid.")
    async def void(self, interaction: discord.Interaction, match: int, reason: str):
        m = db.get_match(match)
        if m is None or m["guild_id"] != interaction.guild_id:
            await utils.say(interaction, "Match not found.", "error")
            return
        cur = db.run("UPDATE matches SET status='void', reject_reason=? WHERE id=? AND status IN "
                     "('pending','accepted','submitted','judged')", (reason, match))
        if cur.rowcount == 0:
            await utils.say(interaction, f"Match #{match} is **{m['status']}** and can't be voided. For approved matches, fix coins with `/admin coins`.", "error")
            return
        db.add_event(match, interaction.user.id, "voided", reason)
        refunded = bets.refund(match, interaction.user.id)
        if refunded:
            db.add_event(match, None, "bet_refunded", f"{refunded:,} WC back to each player")
        await utils.say(interaction, f"Match #{match} voided." + (f" {refunded:,} WC bet refunded to both players." if refunded else ""), "ok")
        m = db.get_match(match)
        await refresh_match_card(self.bot, match, view=None)
        await close_dm(self.bot, m, f"Voided by staff: {reason}")
        await close_requests(self.bot, match, f"staff voided the challenge ({reason}).")
        if m["review_message_id"]:
            await update_review_card(self.bot, m)
        for uid in filter(None, (m["challenger_id"], m["opponent_id"])):
            await utils.safe_dm(self.bot, uid, embed=utils.notice(f"{E('decline')} Match #{match} in **{interaction.guild.name}** was voided by staff: {reason}", "warn"))
        await utils.log_event(interaction.guild, f"{E('decline')} {interaction.user.mention} voided Match #{match}: {reason}")
        await rooms.ask_to_close(self.bot, m, f"{E('decline')} This match was **voided** by staff: {reason}"
                                 + (f"\n{E('war_coin')} {refunded:,} WC bet refunded to both players." if refunded else ""))
        if refunded:
            await leaderboard.refresh(interaction.guild)

    @app_commands.command(name="unregister", description="Remove a player from the arena (keeps match history)")
    async def unregister(self, interaction: discord.Interaction, player: discord.Member):
        if await self._player(interaction, player) is None:
            return
        open_ids = [r["id"] for r in db.all_(
            "SELECT id FROM matches WHERE guild_id=? AND status IN ('pending','accepted','submitted','judged') "
            "AND (challenger_id=? OR opponent_id=?)", (interaction.guild_id, player.id, player.id))]
        for mid in open_ids:
            db.run("UPDATE matches SET status='void', reject_reason='Player unregistered' WHERE id=?", (mid,))
            db.add_event(mid, interaction.user.id, "voided", "Player unregistered")
            bets.refund(mid, interaction.user.id)  # the other player gets their stake back
            await rooms.ask_to_close(self.bot, db.get_match(mid), f"{E('decline')} Match voided: {player.mention} was unregistered.")
            await refresh_match_card(self.bot, mid)
            await close_requests(self.bot, mid, f"{player.mention} left the arena.")
        await drop_player_requests(self.bot, interaction.guild_id, player.id, f"{player.mention} left the arena.")
        db.run("DELETE FROM players WHERE guild_id=? AND user_id=?", (interaction.guild_id, player.id))
        await utils.say(interaction, f"{player.mention} removed. They can `/register` again.", "ok")
        await remove_arena_roles(interaction.guild, player.id)
        await utils.log_event(interaction.guild, f"🗑️ {interaction.user.mention} unregistered {player.mention}")
        await leaderboard.refresh(interaction.guild)

    @app_commands.command(name="edit-player", description="Fix a player's in-game details (rank, coins and stats stay)")
    @app_commands.rename(ingame_name="name", clan_tag="clan", player_id="player-id")
    @app_commands.describe(
        ingame_name="New in-game name (without the [clan tag])",
        clan_tag="Clan tag without brackets. Type - to remove it",
        title="In-game title",
        likes="Like count",
        player_id="New 16-character Player ID (only if they really changed game account)",
    )
    @app_commands.choices(title=[app_commands.Choice(name=t, value=t) for t in config.TITLES])
    async def edit_player(self, interaction: discord.Interaction, player: discord.Member,
                          ingame_name: app_commands.Range[str, 1, 40] | None = None,
                          clan_tag: app_commands.Range[str, 1, 12] | None = None,
                          title: app_commands.Choice[str] | None = None,
                          likes: app_commands.Range[int, 0, 100_000_000] | None = None,
                          player_id: app_commands.Range[str, 4, 24] | None = None):
        p = await self._player(interaction, player)
        if p is None:
            return
        new = {}
        if ingame_name is not None:
            new["ingame_name"] = re.sub(r"^\s*\[[^\]]*\]\s*", "", ingame_name).strip() or ingame_name.strip()
        if clan_tag is not None:
            tag = clan_tag.strip().strip("[]").strip()
            new["clan_tag"] = None if tag in ("", "-") else tag
        if title is not None:
            new["title"] = title.value
        if likes is not None:
            new["likes"] = likes
        if player_id is not None:
            pid = reader.clean_player_id(player_id)
            taken = db.one("SELECT user_id FROM players WHERE guild_id=? AND UPPER(ingame_id)=? AND user_id!=? "
                           "AND status IN ('pending','active')", (interaction.guild_id, pid.upper(), player.id))
            if taken:
                await utils.say(interaction, f"Player ID `{pid}` is already registered to <@{taken['user_id']}>.", "error")
                return
            new["ingame_id"] = pid
        new = {k: v for k, v in new.items() if v != p[k]}
        if not new:
            await utils.say(interaction, "Nothing changed. Fill in at least one field that's different.", "warn")
            return
        db.run(f"UPDATE players SET {', '.join(f'{k}=?' for k in new)} WHERE guild_id=? AND user_id=?",
               (*new.values(), interaction.guild_id, player.id))
        label = {"ingame_name": "Name", "clan_tag": "Clan", "title": "Title", "likes": "Likes", "ingame_id": "Player ID"}
        lines = [f"**{label[k]}:** {p[k] if p[k] not in (None, '') else '—'} → **{v if v not in (None, '') else '—'}**"
                 for k, v in new.items()]
        await utils.say(interaction, f"{player.mention}\n" + "\n".join(lines) + "\n\nRank, coins and stats are unchanged.",
                        "ok", title="Player updated")
        await utils.log_event(interaction.guild, f"✏️ {interaction.user.mention} edited {player.mention}: "
                                                 + "; ".join(f"{label[k]} → {v if v not in (None, '') else '—'}" for k, v in new.items()))

    # ------------------------------------------------------------ store
    @app_commands.command(name="restock", description="Restock the store now (resets to the monthly amounts)")
    async def restock(self, interaction: discord.Interaction):
        store.restock(interaction.guild_id)
        lines = [f"{E(v['emoji'])} {v['name']}: {store.remaining(interaction.guild_id, k)}" for k, v in config.STORE_ITEMS.items()]
        await utils.say(interaction, "Store restocked:\n" + "\n".join(lines), "ok")
        await utils.log_event(interaction.guild, f"{E('store')} {interaction.user.mention} restocked the store")

    @app_commands.command(name="stock", description="Set how many of an item are left this month")
    @app_commands.choices(item=ITEM_CHOICES)
    async def stock(self, interaction: discord.Interaction, item: app_commands.Choice[str], amount: app_commands.Range[int, 0, 100]):
        store.set_remaining(interaction.guild_id, item.value, amount)
        await utils.say(interaction, f"{item.name}: **{amount}** left this month.", "ok")
        await utils.log_event(interaction.guild, f"{E('store')} {interaction.user.mention} set {item.name} stock to {amount}")

    # ------------------------------------------------------------ config
    @app_commands.command(name="config", description="Change an arena setting for this server")
    @app_commands.choices(setting=SETTING_CHOICES)
    async def config_cmd(self, interaction: discord.Interaction, setting: app_commands.Choice[str],
                         value: app_commands.Range[int, 0, 10_000_000]):
        if setting.value == "streak_to_move" and value < 1:
            await utils.say(interaction, "streak_to_move must be at least 1.", "error")
            return
        old = db.get_int(interaction.guild_id, setting.value)
        db.set_setting(interaction.guild_id, setting.value, value)
        await utils.say(interaction, f"`{setting.value}`: {old} → **{value}**", "ok", title="Setting updated")
        await utils.log_event(interaction.guild, f"⚙️ {interaction.user.mention} set `{setting.value}` {old} → {value}")

    # ------------------------------------------------------------ backup
    @app_commands.command(name="backup", description="Bot owner only: download a copy of the database")
    async def backup(self, interaction: discord.Interaction):
        if interaction.user.id not in config.OWNER_IDS:
            await utils.say(interaction, "Only the bot owner (OWNER_IDS in .env) can download backups.", "error")
            return
        await interaction.response.defer(ephemeral=True)
        path = db.backup(os.path.join("backups", "manual_backup.db"))
        await interaction.followup.send(
            embed=utils.notice("Here's a full copy of the database. Open it with **DB Browser for SQLite**.",
                               "ok", title=f"{E('stats')} Database backup"),
            file=discord.File(path, filename="arena_backup.db"), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
