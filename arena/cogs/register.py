"""/register: players send ONE profile screenshot. Gemini reads it, the player confirms or
edits, then staff approve the placement.

Flow:
  /register screenshot  ->  Gemini reads ID / name / clan / title / likes
                        ->  private preview: [Confirm] [Edit] [Cancel]
                            (or [Enter details] if it couldn't be read)
                        ->  Confirm posts the card in Staff Chat with the screenshot
"""
import io
import json
import logging
import re
import time
from dataclasses import dataclass, field

import discord
from discord import app_commands
from discord.ext import commands

from .. import config, db, utils
from ..buttons import ReasonModal, btn, handler, make_view
from ..emojis import E, rank_label
from ..services import leaderboard, reader
from ..services.players import suggested_rank, sync_rank_role

log = logging.getLogger("arena.register")

DRAFT_MINUTES = 15
AI_READS_PER_HOUR = 3
FIELDS = ("player_id", "player_name", "title", "likes")
FIELD_LABEL = {"player_id": "Player ID", "player_name": "In-game name", "title": "Title", "likes": "Likes"}
SOURCE_ICON = {"ai": "🤖", "edited": "✏️", "typed": "⌨️"}


# ---------------------------------------------------------------- drafts (in memory until confirmed)
@dataclass
class Draft:
    guild_id: int
    user_id: int
    image: bytes
    filename: str
    values: dict = field(default_factory=lambda: {"player_id": "", "player_name": "", "clan_tag": "",
                                                  "title": "No title", "likes": None})
    source: dict = field(default_factory=dict)   # field -> ai / edited / typed
    ai: dict | None = None                       # exactly what Gemini read
    note: str | None = None                      # why we're in manual mode, if we are
    created: float = field(default_factory=time.time)

    @property
    def complete(self) -> bool:
        v = self.values
        return bool(v["player_id"] and v["player_name"] and v["likes"] is not None)

    def warnings(self) -> list[str]:
        out = []
        pid = self.values["player_id"]
        if pid and not reader.PLAYER_ID_RE.match(pid):
            out.append("Player ID isn't the usual 16 characters (0-9, A-F). Please double-check it.")
        if self.ai and self.ai.get("title_raw") and self.values["title"] == "No title" \
                and self.source.get("title") == "ai":
            out.append(f"Title \"{self.ai['title_raw']}\" isn't Hero or Legend, so it counts as No title.")
        return out


DRAFTS: dict[tuple[int, int], Draft] = {}
AI_USAGE: dict[int, list[float]] = {}


def _ai_allowed(user_id: int) -> bool:
    now = time.time()
    recent = [t for t in AI_USAGE.get(user_id, []) if now - t < 3600]
    AI_USAGE[user_id] = recent
    return len(recent) < AI_READS_PER_HOUR


def _get_draft(interaction: discord.Interaction, draft: Draft) -> Draft | None:
    """The draft is only valid if it's still the user's latest one and not too old."""
    current = DRAFTS.get((draft.guild_id, draft.user_id))
    if current is not draft or time.time() - draft.created > DRAFT_MINUTES * 60:
        return None
    return draft


# ---------------------------------------------------------------- embeds
def preview_embed(d: Draft) -> discord.Embed:
    v = d.values
    if d.complete:
        embed = discord.Embed(title=f"{E('stats')} Check your details", color=config.COLOR_INFO,
                              description="Is everything correct? Press **Confirm** to send it to staff, "
                                          "or **Edit** to fix anything.")
    else:
        embed = discord.Embed(title=f"{E('stats')} Enter your details", color=config.COLOR_WARN,
                              description=(d.note or "Some details are missing.")
                              + "\nPress **Enter details** and type them from your profile screen.")

    def val(key, shown):
        icon = SOURCE_ICON.get(d.source.get(key), "")
        return f"{icon} {shown}".strip() if shown not in ("", None) else "❔ *missing*"

    name = v["player_name"]
    if name and v["clan_tag"]:
        name = f"[{v['clan_tag']}] {name}"
    embed.add_field(name="Player ID", value=val("player_id", f"`{v['player_id']}`" if v["player_id"] else ""), inline=True)
    embed.add_field(name="In-game name", value=val("player_name", name), inline=True)
    embed.add_field(name="Title", value=val("title", v["title"]), inline=True)
    embed.add_field(name="Likes", value=val("likes", f"{v['likes']:,}" if v["likes"] is not None else ""), inline=True)
    if d.complete:
        rank = suggested_rank(d.guild_id, v["title"], v["likes"])
        embed.add_field(name="Placement", value=rank_label(rank), inline=True)
    warns = d.warnings()
    if warns:
        embed.add_field(name=f"{E('dispute')} Please check", value="\n".join(f"• {w}" for w in warns), inline=False)
    embed.set_footer(text=f"{config.BOT_NAME} · 🤖 read from screenshot · ✏️ edited by you · ⌨️ typed by you · "
                          f"expires in {DRAFT_MINUTES} min")
    return embed


def _source_text(p) -> str | None:
    try:
        info = json.loads(p["reg_source"]) if p["reg_source"] else None
    except (TypeError, ValueError):
        return None
    if not info:
        return None
    src = info.get("source", {})
    ai = info.get("ai") or {}
    if not ai:
        return "⌨️ Typed by the player (screenshot not read automatically)"
    changed = [k for k in FIELDS if src.get(k) in ("edited", "typed")]
    if not changed:
        return "🤖 All details read from the screenshot"
    parts = []
    for k in changed:
        before = ai.get(k)
        before = "—" if before in ("", None) else before
        parts.append(f"✏️ **{FIELD_LABEL[k]}** changed by player (screenshot said: `{before}`)")
    return "\n".join(parts)


def registration_card(p, member_id: int, state: str, staff_id: int | None = None, reason: str | None = None) -> discord.Embed:
    color = {"pending": config.COLOR_WARN, "active": config.COLOR_OK, "rejected": config.COLOR_BAD}[state]
    embed = discord.Embed(title=f"{E('stats')} Arena Registration", color=color)
    name = p["ingame_name"] or "—"
    if p["clan_tag"]:
        name = f"[{p['clan_tag']}] {name}"
    embed.add_field(name="Player", value=f"<@{member_id}>", inline=True)
    embed.add_field(name="In-game name", value=name, inline=True)
    embed.add_field(name="Player ID", value=f"`{p['ingame_id']}`", inline=True)
    embed.add_field(name="Title", value=p["title"] or "No title", inline=True)
    embed.add_field(name="Likes", value=f"{p['likes']:,}", inline=True)
    embed.add_field(name="Placement", value=rank_label(p["rank"]), inline=True)
    source = _source_text(p)
    if source:
        embed.add_field(name="How the details were filled", value=source, inline=False)
    if state == "pending":
        embed.description = f"{E('pending')} Waiting for staff. Check the screenshot matches the details."
    elif state == "active":
        embed.description = f"{E('accept')} Approved by <@{staff_id}>"
    else:
        embed.description = f"{E('decline')} Rejected by <@{staff_id}>" + (f"\nReason: {reason}" if reason else "")
    embed.set_footer(text=f"{config.BOT_NAME} · use /admin setrank to change placement after approval")
    return embed


# ---------------------------------------------------------------- preview buttons + edit form
class DetailsModal(discord.ui.Modal):
    def __init__(self, draft: Draft):
        super().__init__(title="Your in-game details", timeout=DRAFT_MINUTES * 60)
        self.draft = draft
        v = draft.values
        self.player_id = discord.ui.TextInput(label="Player ID (16 characters)", min_length=4, max_length=24,
                                              default=v["player_id"] or None, placeholder="e.g. 6C9605AD8B47DD79")
        self.player_name = discord.ui.TextInput(label="In-game name (without [clan tag])", max_length=40,
                                                default=v["player_name"] or None)
        self.title_in = discord.ui.TextInput(label="Title: Legend, Hero or No title", max_length=20,
                                             default=v["title"] or "No title")
        self.likes = discord.ui.TextInput(label="Likes", max_length=12,
                                          default=str(v["likes"]) if v["likes"] is not None else None,
                                          placeholder="e.g. 393")
        for item in (self.player_id, self.player_name, self.title_in, self.likes):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        d = _get_draft(interaction, self.draft)
        if d is None:
            await utils.say(interaction, "This registration screen expired. Run `/register` again.", "error")
            return
        likes = _parse_likes(self.likes.value)
        if likes is None:
            await utils.say(interaction, "Likes must be a number, like `393` or `3.2K`.", "error")
            return
        title = reader.normalize_title(self.title_in.value)
        if title == "No title" and self.title_in.value.strip().lower() not in ("", "no title", "none", "no"):
            await utils.say(interaction, "Title must be **Legend**, **Hero** or **No title**.", "error")
            return
        new = {"player_id": reader.clean_player_id(self.player_id.value),
               "player_name": self.player_name.value.strip().strip("[]").strip(),
               "title": title, "likes": likes}
        for key, value in new.items():
            if value != d.values.get(key):
                d.source[key] = "edited" if d.ai else "typed"
            elif key not in d.source:
                d.source[key] = "typed"
        d.values.update(new)
        await interaction.response.edit_message(embed=preview_embed(d), view=PreviewView(d))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Details form failed", exc_info=error)
        await utils.say(interaction, "Something went wrong. Please try again.", "error")


def _parse_likes(text: str) -> int | None:
    t = (text or "").strip().lower().replace(",", "").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(k|m)?", t)
    if not m:
        return None
    n = float(m.group(1)) * {"k": 1_000, "m": 1_000_000}.get(m.group(2), 1)
    return int(round(n))


class PreviewView(discord.ui.View):
    def __init__(self, draft: Draft):
        super().__init__(timeout=DRAFT_MINUTES * 60)
        self.draft = draft
        if draft.complete:
            self.add_item(self._button("Confirm", discord.ButtonStyle.success, E("accept"), self.confirm))
            self.add_item(self._button("Edit", discord.ButtonStyle.secondary, "✏️", self.edit))
        else:
            self.add_item(self._button("Enter details", discord.ButtonStyle.primary, "✏️", self.edit))
        self.add_item(self._button("Cancel", discord.ButtonStyle.danger, E("decline"), self.cancel))

    @staticmethod
    def _button(label, style, emoji, callback) -> discord.ui.Button:
        b = discord.ui.Button(label=label, style=style, emoji=emoji or None)
        b.callback = callback
        return b

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.draft.user_id:
            await utils.say(interaction, "This isn't your registration.", "error")
            return False
        if _get_draft(interaction, self.draft) is None:
            await interaction.response.edit_message(
                embed=utils.notice("This registration screen expired. Run `/register` again.", "error"), view=None)
            return False
        return True

    async def edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(DetailsModal(self.draft))

    async def cancel(self, interaction: discord.Interaction):
        DRAFTS.pop((self.draft.guild_id, self.draft.user_id), None)
        await interaction.response.edit_message(embed=utils.notice("Registration cancelled.", "warn"), view=None)

    async def confirm(self, interaction: discord.Interaction):
        await submit(interaction, self.draft)


# ---------------------------------------------------------------- the command
class Register(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="register", description="Join Topgun Arena with a screenshot of your in-game profile")
    @app_commands.guild_only()
    @app_commands.describe(screenshot="Screenshot of your profile screen (shows Player ID, title and likes)")
    async def register(self, interaction: discord.Interaction, screenshot: discord.Attachment):
        guild = interaction.guild
        if err := utils.wrong_channel(interaction, "ch_registration") or utils.verification_error(interaction.user, guild.id):
            await utils.say(interaction, err, "error")
            return
        if err := _already_registered(guild.id, interaction.user.id):
            await utils.say(interaction, err[0], err[1])
            return
        if utils.guild_channel(guild, "ch_staff") is None:
            await utils.say(interaction, "The arena isn't set up yet. Ask an admin to run `/setup channels`.", "error")
            return
        if not (screenshot.content_type or "").startswith("image/"):
            await utils.say(interaction, "The screenshot must be an image (PNG/JPG).", "error")
            return
        if screenshot.size > guild.filesize_limit:
            await utils.say(interaction, "That image is too large. Send a smaller screenshot.", "error")
            return

        await interaction.response.defer(thinking=True)
        image = await screenshot.read()
        mime = (screenshot.content_type or "image/png").split(";")[0].strip()
        d = Draft(guild_id=guild.id, user_id=interaction.user.id, image=image,
                  filename=f"profile_{interaction.user.id}.{_ext(screenshot.filename)}")

        if not reader.enabled():
            d.note = "Automatic reading isn't turned on."
        elif not _ai_allowed(interaction.user.id):
            d.note = f"You've used automatic reading {AI_READS_PER_HOUR} times this hour."
        else:
            AI_USAGE.setdefault(interaction.user.id, []).append(time.time())
            read = await reader.read_profile(image, mime)
            if read is None:
                d.note = (f"{E('dispute')} I couldn't read that screenshot. Make sure it's your **profile screen** "
                          "with the Player ID and likes visible, or type the details.")
            else:
                d.ai = read.as_dict()
                d.values.update(player_id=read.player_id, player_name=read.player_name, clan_tag=read.clan_tag,
                                title=read.title, likes=read.likes)
                for key in FIELDS:
                    if d.values[key] not in ("", None):
                        d.source[key] = "ai"
                if not d.complete:
                    d.note = "I could only read part of your screenshot."

        DRAFTS[(guild.id, interaction.user.id)] = d
        await interaction.followup.send(embed=preview_embed(d), view=PreviewView(d))


def _already_registered(guild_id: int, user_id: int) -> tuple[str, str] | None:
    existing = db.get_player(guild_id, user_id)
    if existing and existing["status"] == "active":
        return "You're already registered. Use `/profile` to see your stats.", "error"
    if existing and existing["status"] == "pending":
        return f"{E('pending')} Your registration is already waiting for staff review.", "wait"
    return None


def _ext(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "png"
    return ext if ext in ("png", "jpg", "jpeg", "webp", "gif") else "png"


async def submit(interaction: discord.Interaction, d: Draft) -> None:
    """Confirm pressed: save as pending and post the card for staff."""
    guild = interaction.guild or interaction.client.get_guild(d.guild_id)
    v = d.values
    if err := _already_registered(d.guild_id, d.user_id):
        await interaction.response.edit_message(embed=utils.notice(err[0], err[1]), view=None)
        return
    taken = db.one("SELECT user_id FROM players WHERE guild_id=? AND UPPER(ingame_id)=? AND user_id!=? "
                   "AND status IN ('pending','active')", (d.guild_id, v["player_id"].upper(), d.user_id))
    if taken:
        await interaction.response.edit_message(view=None, embed=utils.notice(
            f"Player ID `{v['player_id']}` is already registered to <@{taken['user_id']}>.\n"
            "One game account can only be registered once. If this is a mistake, contact staff.",
            "error", title="Player ID already registered"))
        DRAFTS.pop((d.guild_id, d.user_id), None)
        return
    staff = utils.guild_channel(guild, "ch_staff") if guild else None
    if staff is None:
        await interaction.response.edit_message(embed=utils.notice(
            "The staff channel isn't set. Please tell an admin.", "error"), view=None)
        return

    await interaction.response.edit_message(embed=utils.notice(f"{E('pending')} Sending to staff…", "wait"), view=None)
    rank = suggested_rank(d.guild_id, v["title"], v["likes"])
    reg_source = json.dumps({"source": d.source, "ai": d.ai})
    db.run(
        "INSERT INTO players (guild_id, user_id, ingame_id, ingame_name, clan_tag, title, likes, rank, status, "
        "reg_source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?) "
        "ON CONFLICT(guild_id, user_id) DO UPDATE SET ingame_id=excluded.ingame_id, ingame_name=excluded.ingame_name, "
        "clan_tag=excluded.clan_tag, title=excluded.title, likes=excluded.likes, rank=excluded.rank, "
        "status='pending', reg_source=excluded.reg_source",
        (d.guild_id, d.user_id, v["player_id"], v["player_name"], v["clan_tag"] or None, v["title"], v["likes"],
         rank, reg_source, db.now()),
    )
    p = db.get_player(d.guild_id, d.user_id)
    view = make_view(
        btn("reg_ok", d.user_id, f"Approve as {config.RANKS[rank]['name']}", discord.ButtonStyle.success, E("accept")),
        btn("reg_no", d.user_id, "Reject", discord.ButtonStyle.danger, E("decline")),
    )
    try:
        msg = await staff.send(embed=registration_card(p, d.user_id, "pending"),
                               file=discord.File(io.BytesIO(d.image), filename=d.filename), view=view)
    except discord.HTTPException:
        db.run("DELETE FROM players WHERE guild_id=? AND user_id=? AND status='pending'", (d.guild_id, d.user_id))
        await interaction.edit_original_response(embed=utils.notice(
            "I couldn't post to the staff channel. Please tell an admin.", "error"))
        return
    db.run("UPDATE players SET reg_channel_id=?, reg_message_id=? WHERE guild_id=? AND user_id=?",
           (staff.id, msg.id, d.guild_id, d.user_id))
    DRAFTS.pop((d.guild_id, d.user_id), None)
    await interaction.edit_original_response(embed=utils.notice(
        f"Suggested placement: **{rank_label(rank)}**.\nStaff will check your screenshot. "
        "You'll get a DM when you're approved.", "ok", title=f"{E('accept')} Registration sent!"))
    await utils.log_event(guild, f"📝 Registration submitted: <@{d.user_id}> · ID `{v['player_id']}` · "
                                 f"{v['title']} · {v['likes']:,} likes")


# ---------------------------------------------------------------- staff buttons
@handler("reg_ok")
async def approve_registration(interaction: discord.Interaction, user_id: int):
    guild = interaction.guild
    if guild is None or not utils.is_staff(interaction.user, guild.id):
        await utils.say(interaction, "Only Judges or Organizers can review registrations.", "error")
        return
    if interaction.user.id == user_id and not utils.is_admin(interaction.user):
        await utils.say(interaction, "You can't approve your own registration.", "error")
        return
    cur = db.run("UPDATE players SET status='active', reviewed_by=? WHERE guild_id=? AND user_id=? AND status='pending'",
                 (interaction.user.id, guild.id, user_id))
    if cur.rowcount == 0:
        await utils.say(interaction, "This registration was already handled.", "error")
        return
    p = db.get_player(guild.id, user_id)
    await interaction.response.edit_message(embed=registration_card(p, user_id, "active", interaction.user.id), view=None)
    await sync_rank_role(guild, user_id, p["rank"])
    await utils.safe_dm(interaction.client, user_id, embed=discord.Embed(
        title=f"{E('arena_logo')} Welcome to {config.BOT_NAME}!",
        color=config.COLOR_OK,
        description=(f"You've been placed in **{rank_label(p['rank'])}** in **{guild.name}**.\n\n"
                     f"• `/challenge @player` to start a 1v1 (same rank or higher)\n"
                     f"• `/profile` for your stats · `/store` to spend War Coins\n"
                     f"• `/rules` for the full rules"),
    ))
    await utils.log_event(guild, f"📝 Registration approved: <@{user_id}> as {rank_label(p['rank'])} by {interaction.user.mention}")
    await utils.post(guild, "ch_registration", allowed_mentions=discord.AllowedMentions(users=[discord.Object(user_id)]),
                     content=f"<@{user_id}>", embed=discord.Embed(
                         title=f"{E('arena_logo')} New challenger!", color=config.RANKS[p["rank"]]["color"],
                         description=f"<@{user_id}> joined **{config.BOT_NAME}** as **{rank_label(p['rank'])}**.\n"
                                     f"Use `/challenge` to start fighting!"))
    await leaderboard.refresh(guild)


@handler("reg_no")
async def reject_registration(interaction: discord.Interaction, user_id: int):
    guild = interaction.guild
    if guild is None or not utils.is_staff(interaction.user, guild.id):
        await utils.say(interaction, "Only Judges or Organizers can review registrations.", "error")
        return

    async def done(modal_inter: discord.Interaction, reason: str):
        cur = db.run("UPDATE players SET status='rejected', reviewed_by=? WHERE guild_id=? AND user_id=? AND status='pending'",
                     (modal_inter.user.id, guild.id, user_id))
        if cur.rowcount == 0:
            await utils.say(modal_inter, "This registration was already handled.", "error")
            return
        p = db.get_player(guild.id, user_id)
        await modal_inter.response.edit_message(
            embed=registration_card(p, user_id, "rejected", modal_inter.user.id, reason), view=None)
        await utils.safe_dm(interaction.client, user_id, embed=discord.Embed(
            title=f"{E('decline')} Registration not approved",
            color=config.COLOR_BAD,
            description=f"Your {config.BOT_NAME} registration in **{guild.name}** was rejected.\n"
                        f"Reason: {reason}\n\nFix it and run `/register` again.",
        ))
        await utils.log_event(guild, f"📝 Registration rejected: <@{user_id}> by {modal_inter.user.mention}: {reason}")

    await interaction.response.send_modal(ReasonModal("Reject registration", "Reason (sent to the player)", done))


async def setup(bot: commands.Bot):
    await bot.add_cog(Register(bot))
