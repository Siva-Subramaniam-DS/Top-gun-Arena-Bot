"""/admin: Organizer / Server Owner tools."""
import asyncio
import io
import os
import re

import discord
from discord import app_commands
from discord.ext import commands

from .. import brand, config, db, ladder, utils
from ..emojis import E, coins, rank_label
from ..services import bets, economy, leaderboard, store
from ..services import reader
from ..services.players import remove_arena_roles, sync_rank_role
from . import rooms
from .challenge import close_dm, close_requests, drop_player_requests, refresh_match_card
from .results import update_review_card

ITEM_CHOICES = [app_commands.Choice(name=v["name"], value=k) for k, v in config.STORE_ITEMS.items()]
SETTING_CHOICES = [app_commands.Choice(name=k, value=k) for k in config.DEFAULT_SETTINGS]


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class Admin(commands.GroupCog, group_name="admin", group_description="Arena staff tools"):
    """Visible to Manage Server by default. To let Organizer / Server Owner roles use it:
    Server Settings -> Integrations -> Arena Bot -> /admin -> add those roles."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id is not None and utils.is_org(interaction.user, interaction.guild_id):
            return True
        asyncio.create_task(
            utils.say(interaction, "Only **Organizers** or the **Server Owner** can use admin commands.", "error")
        )
        return False

    async def _player(self, interaction: discord.Interaction, member: discord.Member):
        assert interaction.guild_id is not None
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
        assert interaction.guild_id is not None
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
        assert interaction.guild is not None
        await leaderboard.refresh(interaction.guild)

    # ------------------------------------------------------------ rank
    @app_commands.command(name="setrank", description="Set a player's rank (resets their streak)")
    @app_commands.describe(rank="Pick a rank from the list")
    async def setrank(self, interaction: discord.Interaction, player: discord.Member, rank: int):
        gid = interaction.guild_id
        assert gid is not None
        if not 0 <= rank <= ladder.top(gid):
            await utils.say(interaction, "Pick a rank from the list.", "error")
            return
        p = await self._player(interaction, player)
        if p is None:
            return
        db.run("UPDATE players SET rank=?, streak=0 WHERE guild_id=? AND user_id=?", (rank, gid, player.id))
        await utils.say(interaction, f"{player.mention}: {rank_label(gid, p['rank'])} → **{rank_label(gid, rank)}**", "ok", title="Rank updated")
        if p["status"] == "active":
            assert interaction.guild is not None
            await sync_rank_role(interaction.guild, player.id, rank)
        await utils.log_event(interaction.guild, f"{E('rank_up')} {interaction.user.mention} set {player.mention} to {rank_label(gid, rank)}")
        assert interaction.guild is not None
        await leaderboard.refresh(interaction.guild)

    @setrank.autocomplete("rank")
    async def setrank_rank(self, interaction: discord.Interaction, current: str):
        current = (current or "").lower()
        gid = interaction.guild_id
        assert gid is not None
        return [app_commands.Choice(name=r.name, value=r.tier) for r in reversed(ladder.ranks(gid))
                if current in r.name.lower()][:25]

    # ------------------------------------------------------------ ban
    @app_commands.command(name="ban", description="Ban a player from the arena")
    async def ban(self, interaction: discord.Interaction, player: discord.Member, reason: str):
        if await self._player(interaction, player) is None:
            return
        db.run("UPDATE players SET banned=1 WHERE guild_id=? AND user_id=?", (interaction.guild_id, player.id))
        await utils.say(interaction, f"🚫 {player.mention} is banned from the arena.", "warn")
        await utils.log_event(interaction.guild, f"🚫 {interaction.user.mention} banned {player.mention}: {reason}")
        assert interaction.guild is not None
        await leaderboard.refresh(interaction.guild)

    @app_commands.command(name="unban", description="Unban a player")
    async def unban(self, interaction: discord.Interaction, player: discord.Member):
        if await self._player(interaction, player) is None:
            return
        db.run("UPDATE players SET banned=0 WHERE guild_id=? AND user_id=?", (interaction.guild_id, player.id))
        await utils.say(interaction, f"{E('accept')} {player.mention} is unbanned.", "ok")
        await utils.log_event(interaction.guild, f"{E('accept')} {interaction.user.mention} unbanned {player.mention}")
        assert interaction.guild is not None
        await leaderboard.refresh(interaction.guild)

    # ------------------------------------------------------------ matches
    @app_commands.command(name="void", description="Cancel an open match (not yet approved). No coins are paid.")
    async def void(self, interaction: discord.Interaction, match: int, reason: str):
        guild = interaction.guild
        if guild is None:  # guild_only: never happens, but tells the type checker
            return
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
        if m is None:
            return
        await refresh_match_card(self.bot, match, view=None)
        await close_dm(self.bot, m, f"Voided by staff: {reason}")
        await close_requests(self.bot, match, f"staff voided the challenge ({reason}).")
        if m["cancel_req_by"]:
            await rooms.close_cancel_note(self.bot, m, f"{E('decline')} Staff voided the match instead: {reason}")
        if m["review_message_id"]:
            await update_review_card(self.bot, m)
        for uid in filter(None, (m["challenger_id"], m["opponent_id"])):
            await utils.safe_dm(self.bot, uid, embed=utils.notice(f"{E('decline')} Match #{match} in **{guild.name}** was voided by staff: {reason}", "warn"))
        await utils.log_event(guild, f"{E('decline')} {interaction.user.mention} voided Match #{match}: {reason}")
        await rooms.ask_to_close(self.bot, m, f"{E('decline')} This match was **voided** by staff: {reason}"
                                 + (f"\n{E('war_coin')} {refunded:,} WC bet refunded to both players." if refunded else ""))
        if refunded:
            await leaderboard.refresh(guild)

    @app_commands.command(name="unregister", description="Remove a player from the arena (keeps match history)")
    async def unregister(self, interaction: discord.Interaction, player: discord.Member):
        guild = interaction.guild
        if guild is None:
            return
        if await self._player(interaction, player) is None:
            return
        open_ids = [r["id"] for r in db.all_(
            "SELECT id FROM matches WHERE guild_id=? AND status IN ('pending','accepted','submitted','judged') "
            "AND (challenger_id=? OR opponent_id=?)", (guild.id, player.id, player.id))]
        for mid in open_ids:
            db.run("UPDATE matches SET status='void', reject_reason='Player unregistered' WHERE id=?", (mid,))
            db.add_event(mid, interaction.user.id, "voided", "Player unregistered")
            bets.refund(mid, interaction.user.id)  # the other player gets their stake back
            await rooms.ask_to_close(self.bot, db.get_match(mid), f"{E('decline')} Match voided: {player.mention} was unregistered.")
            await refresh_match_card(self.bot, mid)
            await close_requests(self.bot, mid, f"{player.mention} left the arena.")
        await drop_player_requests(self.bot, guild.id, player.id, f"{player.mention} left the arena.")
        db.run("DELETE FROM players WHERE guild_id=? AND user_id=?", (guild.id, player.id))
        await utils.say(interaction, f"{player.mention} removed. They can `/register` again.", "ok")
        await remove_arena_roles(guild, player.id)
        await utils.log_event(guild, f"🗑️ {interaction.user.mention} unregistered {player.mention}")
        await leaderboard.refresh(guild)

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
        guild_id = interaction.guild_id
        if guild_id is None:
            return
        store.restock(guild_id)
        lines = [f"{E(v['emoji'])} {v['name']}: {store.remaining(guild_id, k)}" for k, v in config.STORE_ITEMS.items()]
        await utils.say(interaction, "Store restocked:\n" + "\n".join(lines), "ok")
        await utils.log_event(interaction.guild, f"{E('store')} {interaction.user.mention} restocked the store")

    @app_commands.command(name="stock", description="Set how many of an item are left this month")
    @app_commands.choices(item=ITEM_CHOICES)
    async def stock(self, interaction: discord.Interaction, item: app_commands.Choice[str], amount: app_commands.Range[int, 0, 100]):
        guild_id = interaction.guild_id
        if guild_id is None:
            return
        store.set_remaining(guild_id, item.value, amount)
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
        guild_id = interaction.guild_id
        if guild_id is None:
            return
        old = db.get_int(guild_id, setting.value)
        db.set_setting(guild_id, setting.value, value)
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

    # ------------------------------------------------------------ bot owner: announcements
    @app_commands.command(name="announce",
                          description="Bot owner only: post an announcement in the Bot Log channel of every server")
    @app_commands.describe(target="Where to post it (default: all servers)", image="Optional picture under the message")
    @app_commands.choices(target=[app_commands.Choice(name="All servers", value="all"),
                                  app_commands.Choice(name="This server only", value="here")])
    async def announce(self, interaction: discord.Interaction, target: app_commands.Choice[str] | None = None,
                       image: discord.Attachment | None = None):
        if interaction.user.id not in config.OWNER_IDS:
            await utils.say(interaction, "Only the bot owner (OWNER_IDS in .env) can send announcements.", "error")
            return
        if image is not None and not (image.content_type or "").startswith("image/"):
            await utils.say(interaction, "The picture must be an image (PNG, JPG, GIF or WEBP).", "error")
            return
        if image is not None and image.size > ANNOUNCE_MAX_IMAGE:
            await utils.say(interaction, "The picture is too big (8 MB at most).", "error")
            return
        everywhere = target is None or target.value == "all"
        await interaction.response.send_modal(AnnounceModal(self.bot, everywhere, image))


# ---------------------------------------------------------------- announcements (bot owner)
ANNOUNCE_MAX_IMAGE = 8 * 1024 * 1024


def announcement_embed(title: str | None, text: str, image_name: str | None = None) -> discord.Embed:
    embed = discord.Embed(title=f"📢 {title}" if title else "📢 Announcement", description=text[:4096],
                          color=config.COLOR_MAIN)
    if image_name:
        embed.set_image(url=f"attachment://{image_name}")
    embed.set_footer(text=f"{config.BOT_NAME} · from the bot owner")
    embed.timestamp = discord.utils.utcnow()
    return embed


def _image_file(image: tuple[bytes, str] | None) -> discord.File | None:
    return discord.File(io.BytesIO(image[0]), filename=image[1]) if image else None


async def send_announcement(guilds: list[discord.Guild], title: str | None, text: str,
                            image: tuple[bytes, str] | None = None) -> dict[str, list[str]]:
    """Post in each server's Bot Log channel. Returns server names: sent / no_channel / failed."""
    out: dict[str, list[str]] = {"sent": [], "no_channel": [], "failed": []}
    for guild in guilds:
        channel = utils.guild_channel(guild, "ch_logs", fallback=False)
        if channel is None:
            out["no_channel"].append(guild.name)
            continue
        kwargs = {}
        file = _image_file(image)
        if file is not None:
            kwargs["file"] = file
        try:
            await channel.send(embed=announcement_embed(title, text, image[1] if image else None),
                               allowed_mentions=discord.AllowedMentions.none(), **kwargs)
            out["sent"].append(guild.name)
        except discord.HTTPException as exc:
            out["failed"].append(f"{guild.name} ({exc.text or exc})")
    return out


def announcement_report(result: dict[str, list[str]]) -> str:
    def names(items: list[str]) -> str:
        return ", ".join(items[:15]) + (f" and {len(items) - 15} more" if len(items) > 15 else "")
    lines = [f"{E('accept')} Sent to **{len(result['sent'])}** server(s)."]
    if result["no_channel"]:
        lines.append(f"➖ Skipped **{len(result['no_channel'])}** with no Bot Log channel: {names(result['no_channel'])}")
    if result["failed"]:
        lines.append(f"{E('dispute')} Failed in **{len(result['failed'])}** (no permission there?): {names(result['failed'])}")
    return "\n".join(lines)


class AnnounceModal(discord.ui.Modal):
    def __init__(self, bot: commands.Bot, everywhere: bool, image: discord.Attachment | None):
        super().__init__(title="Announcement", timeout=900)
        self.bot, self.everywhere, self.image = bot, everywhere, image
        self.title_in = discord.ui.TextInput(label="Title (optional)", required=False, max_length=200,
                                             placeholder="e.g. Arena update: new commands")
        self.text = discord.ui.TextInput(label="Message", style=discord.TextStyle.paragraph, max_length=4000,
                                         placeholder="What changed, what players and staff should do…")
        self.add_item(self.title_in)
        self.add_item(self.text)

    def targets(self, interaction: discord.Interaction) -> list[discord.Guild]:
        if self.everywhere:
            return list(self.bot.guilds)
        return [interaction.guild] if interaction.guild is not None else []

    async def on_submit(self, interaction: discord.Interaction) -> None:
        brand.use(interaction.guild_id)
        image = None
        if self.image is not None:
            try:
                ext = (self.image.content_type or "image/png").split("/")[-1].split(";")[0] or "png"
                image = (await self.image.read(), f"announcement.{ext}")
            except discord.HTTPException:
                await utils.say(interaction, "I couldn't download the picture. Try again.", "error", ephemeral=True)
                return
        title = str(self.title_in.value).strip() or None
        text = str(self.text.value).strip()
        guilds = self.targets(interaction)
        ready = sum(1 for g in guilds if utils.guild_channel(g, "ch_logs", fallback=False) is not None)
        where = f"**{len(guilds)}** server(s)" if self.everywhere else "**this server**"
        view = AnnounceConfirm(interaction.user.id, guilds, title, text, image)
        kwargs = {}
        file = _image_file(image)
        if file is not None:
            kwargs["file"] = file
        await interaction.response.send_message(
            content=(f"**Preview.** Goes to the **Bot Log** channel in {where}: {ready} of them have one set.\n"
                     "Press **Send** to post it, or **Cancel**."),
            embed=announcement_embed(title, text, image[1] if image else None), view=view, ephemeral=True, **kwargs)

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await utils.say(interaction, "Something went wrong. Please try again.", "error", ephemeral=True)


class AnnounceConfirm(discord.ui.View):
    def __init__(self, owner_id: int, guilds: list[discord.Guild], title: str | None, text: str,
                 image: tuple[bytes, str] | None):
        super().__init__(timeout=900)
        self.owner_id, self.guilds, self.title, self.text, self.image = owner_id, guilds, title, text, image

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    @discord.ui.button(label="Send", style=discord.ButtonStyle.success, emoji="📢")
    async def send(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content=f"{E('pending')} Sending…", view=None)
        result = await send_announcement(self.guilds, self.title, self.text, self.image)
        await interaction.edit_original_response(content=announcement_report(result))

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Announcement cancelled. Nothing was posted.", view=None)


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
