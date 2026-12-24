"""/register: players send ONE profile screenshot. Gemini reads it, the player confirms or
edits, then staff approve the placement.

Flow:
  /register screenshot  ->  Gemini reads ID / name / clan / title / likes
                        ->  private preview: [Confirm] [Edit] [Cancel]
                            (or [Enter details] if it couldn't be read)
                        ->  Confirm posts the card in Staff Chat with the screenshot

/update-profile works the same way for registered players (new name, clan, title or likes):
staff see old -> new and approve. Rank, coins and stats never change; the Player ID can't be
changed by the player (staff use /admin edit-player).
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

from .. import brand, config, db, ladder, utils
from ..buttons import ArenaSelect, ReasonModal, btn, handler, make_view, select_handler
from ..emojis import E, rank_label
from ..services import economy, leaderboard, reader
from ..services.players import suggested_rank, sync_rank_role

log = logging.getLogger("arena.register")

DRAFT_MINUTES = 15
AI_READS_PER_HOUR = 3
FIELDS = ("player_id", "player_name", "title", "likes")
FIELD_LABEL = {"player_id": "Player ID", "player_name": "In-game name", "title": "Title", "likes": "Likes"}
SOURCE_ICON = {"ai": "🤖", "edited": "✏️", "typed": "⌨️"}
UPDATE_FIELDS = ("player_name", "clan_tag", "title", "likes")
UPDATE_LABEL = {"player_name": "In-game name", "clan_tag": "Clan tag", "title": "Title", "likes": "Likes"}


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
    update: bool = False                         # /update-profile instead of /register
    old: dict | None = None                      # the current profile (update only)

    @property
    def complete(self) -> bool:
        v = self.values
        return bool(v["player_id"] and v["player_name"] and v["likes"] is not None)

    @property
    def command(self) -> str:
        return "/update-profile" if self.update else "/register"

    def changes(self) -> dict:
        """update: field -> (old, new) for every value that's different."""
        if not self.old:
            return {}
        return {k: (self.old[k], self.values[k]) for k in UPDATE_FIELDS
                if (self.old[k] or None) != (self.values[k] or None)}

    def warnings(self) -> list[str]:
        out = []
        pid = self.values["player_id"]
        if pid and not self.update and not reader.PLAYER_ID_RE.match(pid):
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
def _shown(key: str, value) -> str:
    if value in ("", None):
        return "—"
    return f"{value:,}" if key == "likes" else str(value)


def update_preview_embed(d: Draft) -> discord.Embed:
    changes = d.changes()
    if changes:
        embed = discord.Embed(title=f"{E('stats')} Check your new details", color=config.COLOR_INFO,
                              description="Press **Confirm** to send the change to staff, or **Edit** to fix anything.")
    else:
        embed = discord.Embed(title=f"{E('stats')} Nothing has changed yet", color=config.COLOR_WARN,
                              description="These are the details you're registered with. "
                                          "Press **Edit** and type what changed.")
    if d.note:
        embed.description = f"{d.note}\n{embed.description}"
    embed.add_field(name="Player ID", value=f"`{d.values['player_id']}` (can't be changed here)", inline=False)
    for key in UPDATE_FIELDS:
        new = d.values[key]
        icon = SOURCE_ICON.get(d.source.get(key), "")
        if key in changes:
            value = f"{_shown(key, changes[key][0])} → **{_shown(key, new)}** {icon}".strip()
        else:
            value = f"{_shown(key, new)} (no change)"
        embed.add_field(name=UPDATE_LABEL[key], value=value, inline=True)
    embed.add_field(name="Stays the same", value="Your rank, War Coins, record and history.", inline=False)
    brand.footer(embed, f"🤖 read from screenshot · ✏️ edited by you · expires in {DRAFT_MINUTES} min")
    return embed


def preview_embed(d: Draft) -> discord.Embed:
    if d.update:
        return update_preview_embed(d)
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
        embed.add_field(name="Placement", value=rank_label(d.guild_id, rank), inline=True)
    warns = d.warnings()
    if warns:
        embed.add_field(name=f"{E('dispute')} Please check", value="\n".join(f"• {w}" for w in warns), inline=False)
    brand.footer(embed, "🤖 read from screenshot · ✏️ edited by you · ⌨️ typed by you · "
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
    embed.add_field(name="Placement", value=rank_label(p["guild_id"], p["rank"]), inline=True)
    source = _source_text(p)
    if source:
        embed.add_field(name="How the details were filled", value=source, inline=False)
    if state == "pending":
        embed.description = f"{E('pending')} Waiting for staff. Check the screenshot matches the details."
    elif state == "active":
        embed.description = f"{E('accept')} Approved by <@{staff_id}>"
    else:
        embed.description = f"{E('decline')} Rejected by <@{staff_id}>" + (f"\nReason: {reason}" if reason else "")
    brand.footer(embed, "pick another placement in the menu before approving, "
                          "or use /admin setrank later")
    return embed


# ---------------------------------------------------------------- preview buttons + edit form
class DetailsModal(discord.ui.Modal):
    def __init__(self, draft: Draft):
        super().__init__(title="Your in-game details", timeout=DRAFT_MINUTES * 60)
        self.draft = draft
        v = draft.values
        self.player_id = None if draft.update else discord.ui.TextInput(
            label="Player ID (16 characters)", min_length=4, max_length=24,
            default=v["player_id"] or None, placeholder="e.g. 6C9605AD8B47DD79")
        self.player_name = discord.ui.TextInput(label="In-game name (without [clan tag])", max_length=40,
                                                default=v["player_name"] or None)
        self.title_in = discord.ui.TextInput(label="Title: Legend, Hero or No title", max_length=20,
                                             default=v["title"] or "No title")
        self.likes = discord.ui.TextInput(label="Likes", max_length=12,
                                          default=str(v["likes"]) if v["likes"] is not None else None,
                                          placeholder="e.g. 393")
        for item in (self.player_id, self.player_name, self.title_in, self.likes):
            if item is not None:
                self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        brand.use(self.draft.guild_id)
        d = _get_draft(interaction, self.draft)
        if d is None:
            await utils.say(interaction, f"This screen expired. Run `{self.draft.command}` again.", "error")
            return
        likes = _parse_likes(self.likes.value)
        if likes is None:
            await utils.say(interaction, "Likes must be a number, like `393` or `3.2K`.", "error")
            return
        title = reader.normalize_title(self.title_in.value)
        if title == "No title" and self.title_in.value.strip().lower() not in ("", "no title", "none", "no"):
            await utils.say(interaction, "Title must be **Legend**, **Hero** or **No title**.", "error")
            return
        new = {"player_id": reader.clean_player_id(self.player_id.value) if self.player_id else d.values["player_id"],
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
        if draft.update and not draft.changes():
            self.add_item(self._button("Edit", discord.ButtonStyle.primary, "✏️", self.edit))
        elif draft.complete:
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
        brand.use(self.draft.guild_id)
        if interaction.user.id != self.draft.user_id:
            await utils.say(interaction, "This isn't yours.", "error")
            return False
        if _get_draft(interaction, self.draft) is None:
            await interaction.response.edit_message(
                embed=utils.notice(f"This screen expired. Run `{self.draft.command}` again.", "error"), view=None)
            return False
        return True

    async def edit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(DetailsModal(self.draft))

    async def cancel(self, interaction: discord.Interaction):
        DRAFTS.pop((self.draft.guild_id, self.draft.user_id), None)
        await interaction.response.edit_message(
            embed=utils.notice("Profile update cancelled." if self.draft.update else "Registration cancelled.", "warn"),
            view=None)

    async def confirm(self, interaction: discord.Interaction):
        if self.draft.update:
            await submit_update(interaction, self.draft)
        else:
            await submit(interaction, self.draft)


# ---------------------------------------------------------------- the command
class Register(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="register", description="Join the arena with a screenshot of your in-game profile")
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
        if err := utils.not_ready_text(guild):
            await utils.say(interaction, err, "error")
            return
        if err := _image_error(guild, screenshot):
            await utils.say(interaction, err, "error")
            return

        await interaction.response.defer(thinking=True)
        d = Draft(guild_id=guild.id, user_id=interaction.user.id, image=b"",
                  filename=f"profile_{interaction.user.id}.{_ext(screenshot.filename)}")
        await _read_screenshot(d, screenshot)
        DRAFTS[(guild.id, interaction.user.id)] = d
        await interaction.followup.send(embed=preview_embed(d), view=PreviewView(d))

    @app_commands.command(name="update-profile",
                          description="Changed your in-game name, clan, title or likes? Send a new profile screenshot")
    @app_commands.guild_only()
    @app_commands.describe(screenshot="Screenshot of your profile screen as it is now")
    async def update_profile(self, interaction: discord.Interaction, screenshot: discord.Attachment):
        guild = interaction.guild
        if err := utils.wrong_channel(interaction, "ch_registration") or utils.verification_error(interaction.user, guild.id):
            await utils.say(interaction, err, "error")
            return
        if err := _update_blocked(guild.id, interaction.user.id):
            await utils.say(interaction, err[0], err[1])
            return
        if err := utils.not_ready_text(guild):
            await utils.say(interaction, err, "error")
            return
        if err := _image_error(guild, screenshot):
            await utils.say(interaction, err, "error")
            return

        await interaction.response.defer(thinking=True)
        p = db.get_player(guild.id, interaction.user.id)
        old = {"player_id": p["ingame_id"] or "", "player_name": p["ingame_name"] or "", "clan_tag": p["clan_tag"] or "",
               "title": p["title"] or "No title", "likes": p["likes"] or 0}
        d = Draft(guild_id=guild.id, user_id=interaction.user.id, image=b"", update=True, old=old,
                  values=dict(old), filename=f"profile_{interaction.user.id}.{_ext(screenshot.filename)}")
        await _read_screenshot(d, screenshot)
        read_id = (d.ai or {}).get("player_id") or ""
        if read_id and old["player_id"] and read_id.upper() != old["player_id"].upper():
            await interaction.followup.send(embed=utils.notice(
                f"This screenshot shows Player ID `{read_id}`, but you're registered with `{old['player_id']}`.\n"
                "Send a screenshot of **your own** profile. If you really moved to a new game account, ask staff: "
                "they can change it with `/admin edit-player`.", "error", title="Different Player ID"))
            return
        d.values["player_id"] = old["player_id"]  # the player can never change it here
        d.source.pop("player_id", None)
        for key in UPDATE_FIELDS:  # a blank read keeps what's already on the profile
            if d.values.get(key) in ("", None):
                d.values[key] = old[key]
                d.source.pop(key, None)
        DRAFTS[(guild.id, interaction.user.id)] = d
        await interaction.followup.send(embed=preview_embed(d), view=PreviewView(d))


async def _read_screenshot(d: Draft, screenshot: discord.Attachment) -> None:
    """Fill the draft from the screenshot with Gemini (or explain why it's manual)."""
    d.image = await screenshot.read()
    mime = (screenshot.content_type or "image/png").split(";")[0].strip()
    if not reader.enabled():
        d.note = "Automatic reading isn't turned on."
    elif not _ai_allowed(d.user_id):
        d.note = f"You've used automatic reading {AI_READS_PER_HOUR} times this hour."
    elif not reader.take_daily_read(d.guild_id):
        d.note = "This server has used all of today's automatic screenshot reads. Please type your details."
    else:
        AI_USAGE.setdefault(d.user_id, []).append(time.time())
        read = await reader.read_profile(d.image, mime)
        if read is None:
            d.note = (f"{E('dispute')} I couldn't read that screenshot. Make sure it's your **profile screen** "
                      "with the Player ID and likes visible, or type the details.")
        else:
            d.ai = read.as_dict()
            found = dict(player_id=read.player_id, player_name=read.player_name, clan_tag=read.clan_tag,
                         title=read.title, likes=read.likes)
            if d.update:  # keep current values for anything the screenshot didn't show
                found = {k: v for k, v in found.items() if v not in ("", None)}
            d.values.update(found)
            for key in FIELDS + ("clan_tag",):
                if key in found and found[key] not in ("", None):
                    d.source[key] = "ai"
            if not d.complete:
                d.note = "I could only read part of your screenshot."


def _image_error(guild: discord.Guild, screenshot: discord.Attachment) -> str | None:
    if not (screenshot.content_type or "").startswith("image/"):
        return "The screenshot must be an image (PNG/JPG)."
    if screenshot.size > guild.filesize_limit:
        return "That image is too large. Send a smaller screenshot."
    return None


def _update_blocked(guild_id: int, user_id: int) -> tuple[str, str] | None:
    p = db.get_player(guild_id, user_id)
    if p is None or p["status"] != "active":
        return "You're not registered yet. Use `/register` first.", "error"
    if p["pending_update"]:
        return f"{E('pending')} Your last profile update is still waiting for staff.", "wait"
    return None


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
    view = review_view(d.guild_id, d.user_id, rank)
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
        f"Suggested placement: **{rank_label(d.guild_id, rank)}**.\nStaff will check your screenshot. "
        "You'll get a DM when you're approved.", "ok", title=f"{E('accept')} Registration sent!"))
    await utils.log_event(guild, f"📝 Registration submitted: <@{d.user_id}> · ID `{v['player_id']}` · "
                                 f"{v['title']} · {v['likes']:,} likes")


# ---------------------------------------------------------------- staff buttons
def _option_emoji(value: str):
    try:
        return discord.PartialEmoji.from_str(value) if value else None
    except Exception:
        return None


def review_view(guild_id: int, user_id: int, rank: int) -> discord.ui.View:
    """Approve / Reject, plus a menu to place the player in another rank (never the top one: that's won)."""
    options = [discord.SelectOption(label=ladder.name(guild_id, t)[:100], value=str(t), default=t == rank,
                                    emoji=_option_emoji(E(ladder.get(guild_id, t).emoji)))
               for t in reversed(ladder.placement_ranks(guild_id))]
    return make_view(
        btn("reg_ok", user_id, f"Approve as {ladder.name(guild_id, rank)}"[:80], discord.ButtonStyle.success, E("accept")),
        btn("reg_no", user_id, "Reject", discord.ButtonStyle.danger, E("decline")),
        ArenaSelect("reg_rank", user_id, options, placeholder="Change placement…"),
    )


@select_handler("reg_rank")
async def change_placement(interaction: discord.Interaction, user_id: int, value: str):
    guild = interaction.guild
    if guild is None or not utils.is_staff(interaction.user, guild.id):
        await utils.say(interaction, "Only Judges or Organizers can review registrations.", "error")
        return
    try:
        tier = int(value)
    except ValueError:
        tier = -1
    if tier not in ladder.placement_ranks(guild.id):
        await utils.say(interaction, f"The top rank ({ladder.name(guild.id, ladder.top(guild.id))}) can only be won.", "error")
        return
    before = db.get_player(guild.id, user_id)
    cur = db.run("UPDATE players SET rank=? WHERE guild_id=? AND user_id=? AND status='pending'", (tier, guild.id, user_id))
    if cur.rowcount == 0:
        await utils.say(interaction, "This registration was already handled.", "error")
        return
    p = db.get_player(guild.id, user_id)
    await interaction.response.edit_message(embed=registration_card(p, user_id, "pending"),
                                            view=review_view(guild.id, user_id, tier))
    if before and before["rank"] != tier:
        await utils.log_event(guild, f"📝 {interaction.user.mention} changed <@{user_id}>'s placement: "
                                     f"{rank_label(guild.id, before['rank'])} → {rank_label(guild.id, tier)}")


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
    start = db.get_int(guild.id, "daily_coins")
    if start > 0:  # starting coins: one /daily worth (it doesn't use up their first /daily)
        with db.transaction() as c:
            have = c.execute("SELECT coins FROM players WHERE guild_id=? AND user_id=?", (guild.id, user_id)).fetchone()["coins"]
            if have < start:
                economy.change_coins(c, guild.id, user_id, start - have, "starting_coins", actor_id=interaction.user.id)
    p = db.get_player(guild.id, user_id)
    await interaction.response.edit_message(embed=registration_card(p, user_id, "active", interaction.user.id), view=None)
    await sync_rank_role(guild, user_id, p["rank"])
    await utils.safe_dm(interaction.client, user_id, embed=discord.Embed(
        title=f"{E('arena_logo')} Welcome to {brand.name()}!",
        color=config.COLOR_OK,
        description=(f"You've been placed in **{rank_label(guild.id, p['rank'])}** in **{guild.name}**."
                     + (f" You start with **{p['coins']:,} WC** for your first bet." if p["coins"] else "") + "\n\n"
                     "• `/challenge` to fight a player, or leave `opponent` empty for an open challenge "
                     "(you pick who takes it)\n"
                     "• `/update-profile` if your in-game name, title or likes change\n"
                     "• `/profile` for your stats · `/wallet` for your coins · `/store` to spend War Coins\n"
                     "• Out of coins? `/daily` gives you free ones once a day\n"
                     "• `/rules` for the full rules"),
    ))
    await utils.log_event(guild, f"📝 Registration approved: <@{user_id}> as {rank_label(guild.id, p['rank'])} by {interaction.user.mention}")
    await utils.post(guild, "ch_registration", allowed_mentions=discord.AllowedMentions(users=[discord.Object(user_id)]),
                     content=f"<@{user_id}>", embed=discord.Embed(
                         title=f"{E('arena_logo')} New challenger!", color=ladder.color(guild.id, p["rank"]),
                         description=f"<@{user_id}> joined **{brand.name()}** as **{rank_label(guild.id, p['rank'])}**.\n"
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
            description=f"Your {brand.name()} registration in **{guild.name}** was rejected.\n"
                        f"Reason: {reason}\n\nFix it and run `/register` again.",
        ))
        await utils.log_event(guild, f"📝 Registration rejected: <@{user_id}> by {modal_inter.user.mention}: {reason}")

    await interaction.response.send_modal(ReasonModal("Reject registration", "Reason (sent to the player)", done))


# ---------------------------------------------------------------- /update-profile: send to staff + review
COLUMN = {"player_name": "ingame_name", "clan_tag": "clan_tag", "title": "title", "likes": "likes"}


def update_card(member_id: int, info: dict, state: str, staff_id: int | None = None,
                reason: str | None = None) -> discord.Embed:
    color = {"pending": config.COLOR_WARN, "approved": config.COLOR_OK, "rejected": config.COLOR_BAD}[state]
    embed = discord.Embed(title="✏️ Profile Update", color=color)
    embed.add_field(name="Player", value=f"<@{member_id}>", inline=True)
    embed.add_field(name="Player ID", value=f"`{info['player_id'] or '—'}`", inline=True)
    embed.add_field(name="Rank", value=rank_label(info["guild_id"], info["rank"]), inline=True)
    lines = []
    for key in UPDATE_FIELDS:
        old, new = info["old"].get(key), info["new"].get(key)
        if (old or None) != (new or None):
            icon = SOURCE_ICON.get(info.get("source", {}).get(key), "")
            lines.append(f"**{UPDATE_LABEL[key]}:** {_shown(key, old)} → **{_shown(key, new)}** {icon}".rstrip())
    embed.add_field(name="Changes", value="\n".join(lines) or "—", inline=False)
    if state == "pending":
        suggested = suggested_rank(info["guild_id"], info["new"]["title"], info["new"]["likes"] or 0)
        hint = (f"\n{E('rank_up')} The new title/likes would place a new player at **{rank_label(info['guild_id'], suggested)}**. "
                "Rank isn't changed by this: use `/admin setrank` if you want to." if suggested > info["rank"] else "")
        embed.description = (f"{E('pending')} Check the screenshot matches the new details. "
                             f"Rank, coins and stats don't change.{hint}")
    elif state == "approved":
        embed.description = f"{E('accept')} Approved by <@{staff_id}>"
    else:
        embed.description = f"{E('decline')} Rejected by <@{staff_id}>" + (f"\nReason: {reason}" if reason else "")
    brand.footer(embed, "🤖 read from screenshot · ✏️ edited by the player · "
                          "staff can fix details with /admin edit-player")
    return embed


async def submit_update(interaction: discord.Interaction, d: Draft) -> None:
    """Confirm pressed on /update-profile: save the request and post it for staff."""
    guild = interaction.guild or interaction.client.get_guild(d.guild_id)
    if err := _update_blocked(d.guild_id, d.user_id):
        await interaction.response.edit_message(embed=utils.notice(err[0], err[1]), view=None)
        return
    changes = d.changes()
    if not changes:
        await interaction.response.edit_message(embed=update_preview_embed(d), view=PreviewView(d))
        return
    staff = utils.guild_channel(guild, "ch_staff") if guild else None
    if staff is None:
        await interaction.response.edit_message(embed=utils.notice(
            "The staff channel isn't set. Please tell an admin.", "error"), view=None)
        return
    await interaction.response.edit_message(embed=utils.notice(f"{E('pending')} Sending to staff…", "wait"), view=None)
    p = db.get_player(d.guild_id, d.user_id)
    info = {"guild_id": d.guild_id, "player_id": p["ingame_id"], "rank": p["rank"],
            "old": {k: d.old[k] for k in UPDATE_FIELDS}, "new": {k: d.values[k] for k in UPDATE_FIELDS},
            "source": {k: v for k, v in d.source.items() if k in UPDATE_FIELDS}, "ai": d.ai}
    view = make_view(
        btn("upd_ok", d.user_id, "Approve update", discord.ButtonStyle.success, E("accept")),
        btn("upd_no", d.user_id, "Reject", discord.ButtonStyle.danger, E("decline")),
    )
    try:
        msg = await staff.send(embed=update_card(d.user_id, info, "pending"),
                               file=discord.File(io.BytesIO(d.image), filename=d.filename), view=view)
    except discord.HTTPException:
        await interaction.edit_original_response(embed=utils.notice(
            "I couldn't post to the staff channel. Please tell an admin.", "error"))
        return
    info.update(channel_id=staff.id, message_id=msg.id)
    db.run("UPDATE players SET pending_update=? WHERE guild_id=? AND user_id=?",
           (json.dumps(info), d.guild_id, d.user_id))
    DRAFTS.pop((d.guild_id, d.user_id), None)
    summary = "\n".join(f"**{UPDATE_LABEL[k]}:** {_shown(k, o)} → **{_shown(k, n)}**" for k, (o, n) in changes.items())
    await interaction.edit_original_response(embed=utils.notice(
        f"{summary}\n\nStaff will check your screenshot. You'll get a DM when it's done.",
        "ok", title=f"{E('accept')} Update sent!"))
    await utils.log_event(guild, f"✏️ Profile update submitted: <@{d.user_id}> · "
                                 + "; ".join(f"{UPDATE_LABEL[k]} → {_shown(k, n)}" for k, (o, n) in changes.items()))


def _pending_update(guild_id: int, user_id: int) -> tuple[str, dict] | None:
    p = db.get_player(guild_id, user_id)
    if p is None or not p["pending_update"]:
        return None
    try:
        return p["pending_update"], json.loads(p["pending_update"])
    except (TypeError, ValueError):
        return None


@handler("upd_ok")
async def approve_update(interaction: discord.Interaction, user_id: int):
    guild = interaction.guild
    if guild is None or not utils.is_staff(interaction.user, guild.id):
        await utils.say(interaction, "Only Judges or Organizers can review profile updates.", "error")
        return
    if interaction.user.id == user_id and not utils.is_admin(interaction.user):
        await utils.say(interaction, "You can't approve your own update.", "error")
        return
    pending = _pending_update(guild.id, user_id)
    if pending is None:
        await utils.say(interaction, "This update was already handled.", "error")
        return
    raw, info = pending
    new = info["new"]
    cur = db.run(
        "UPDATE players SET ingame_name=?, clan_tag=?, title=?, likes=?, pending_update=NULL "
        "WHERE guild_id=? AND user_id=? AND pending_update=?",
        (new["player_name"] or None, new["clan_tag"] or None, new["title"] or "No title", int(new["likes"] or 0),
         guild.id, user_id, raw))
    if cur.rowcount == 0:
        await utils.say(interaction, "This update was already handled.", "error")
        return
    await interaction.response.edit_message(embed=update_card(user_id, info, "approved", interaction.user.id), view=None)
    await utils.safe_dm(interaction.client, user_id, embed=utils.notice(
        f"Your {brand.name()} profile in **{guild.name}** is updated. Check it with `/profile`.",
        "ok", title=f"{E('accept')} Profile updated"))
    await utils.log_event(guild, f"✏️ Profile update approved: <@{user_id}> by {interaction.user.mention}")


@handler("upd_no")
async def reject_update(interaction: discord.Interaction, user_id: int):
    guild = interaction.guild
    if guild is None or not utils.is_staff(interaction.user, guild.id):
        await utils.say(interaction, "Only Judges or Organizers can review profile updates.", "error")
        return

    async def done(modal_inter: discord.Interaction, reason: str):
        pending = _pending_update(guild.id, user_id)
        if pending is None:
            await utils.say(modal_inter, "This update was already handled.", "error")
            return
        raw, info = pending
        cur = db.run("UPDATE players SET pending_update=NULL WHERE guild_id=? AND user_id=? AND pending_update=?",
                     (guild.id, user_id, raw))
        if cur.rowcount == 0:
            await utils.say(modal_inter, "This update was already handled.", "error")
            return
        await modal_inter.response.edit_message(
            embed=update_card(user_id, info, "rejected", modal_inter.user.id, reason), view=None)
        await utils.safe_dm(interaction.client, user_id, embed=utils.notice(
            f"Your profile update in **{guild.name}** wasn't approved.\nReason: {reason}\n\n"
            "Your profile stays as it was. Fix it and run `/update-profile` again.",
            "error", title=f"{E('decline')} Profile update not approved"))
        await utils.log_event(guild, f"✏️ Profile update rejected: <@{user_id}> by {modal_inter.user.mention}: {reason}")

    await interaction.response.send_modal(ReasonModal("Reject profile update", "Reason (sent to the player)", done))


async def setup(bot: commands.Bot):
    await bot.add_cog(Register(bot))
