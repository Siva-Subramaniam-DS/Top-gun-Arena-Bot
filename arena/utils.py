"""Shared helpers: permission checks, channel lookup, safe DMs, time."""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord

from . import brand, config, db

log = logging.getLogger("arena.utils")


# ---------------------------------------------------------------- time
def valid_timezone(name: str | None) -> bool:
    try:
        ZoneInfo(name or "")
        return bool(name)
    except (ValueError, KeyError, Exception):
        return False


def owner_tz() -> ZoneInfo:
    """The bot owner's timezone (.env TIMEZONE): backups and anything not tied to one server."""
    return ZoneInfo(config.TIMEZONE)


def tz_name(guild_id: int | None = None) -> str:
    """The server's timezone (/setup role-setup timezone:), else the default from .env."""
    gid = guild_id or brand.current_guild()
    name = db.get_setting(gid, "timezone") if gid else None
    return name if valid_timezone(name) else config.TIMEZONE


def tz(guild_id: int | None = None) -> ZoneInfo:
    return ZoneInfo(tz_name(guild_id))


def current_month(guild_id: int | None = None) -> str:
    return datetime.now(tz(guild_id)).strftime("%Y-%m")


def today(guild_id: int | None = None) -> str:
    return datetime.now(tz(guild_id)).strftime("%Y-%m-%d")


def minutes_text(minutes: int) -> str:
    """60 -> "1 hour", 90 -> "90 min", 120 -> "2 hours"."""
    if minutes and minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hour" + ("s" if hours != 1 else "")
    return f"{minutes} min"


def day_bounds(guild_id: int | None = None) -> tuple[int, int]:
    """(start of today, start of tomorrow) as unix times, in the server's timezone."""
    zone = tz(guild_id)
    start = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    tomorrow = start + timedelta(days=1)  # wall-clock midnight, so right across a DST change too
    return int(start.timestamp()), int(tomorrow.timestamp())


def ts(unix: int, style: str = "R") -> str:
    """Discord timestamp markup."""
    return f"<t:{int(unix)}:{style}>"


# ---------------------------------------------------------------- staff checks
def guild_role_id(guild: discord.Guild, key: str) -> int | None:
    """The role id for `key`, only if that role really exists in this server."""
    role_id = db.get_id(guild.id, key)
    return role_id if role_id and guild.get_role(role_id) is not None else None


def _has_role(member: discord.Member, guild_id: int, key: str) -> bool:
    role_id = guild_role_id(member.guild, key)
    return bool(role_id) and any(r.id == role_id for r in member.roles)


def is_admin(member: discord.abc.User) -> bool:
    """Bot owner, Manage Server permission, or the Server Owner role: can do every step."""
    if member.id in config.OWNER_IDS:
        return True
    if not isinstance(member, discord.Member):
        return False
    return member.guild_permissions.manage_guild or _has_role(member, member.guild.id, "role_owner")


def is_org(member: discord.abc.User, guild_id: int) -> bool:
    """Organizer: final approval, store orders, /admin."""
    return is_admin(member) or (isinstance(member, discord.Member) and _has_role(member, guild_id, "role_org"))


def is_judge(member: discord.abc.User, guild_id: int) -> bool:
    return is_admin(member) or (isinstance(member, discord.Member) and _has_role(member, guild_id, "role_judge"))


def is_approver(member: discord.abc.User, guild_id: int) -> bool:
    """Stage 2 (final approval) is Organizer only."""
    return is_org(member, guild_id)


def is_staff(member: discord.abc.User, guild_id: int) -> bool:
    return is_judge(member, guild_id) or is_org(member, guild_id)


def verification_error(member: discord.abc.User, guild_id: int, you: bool = True) -> str | None:
    """Players must have the verified role (if set) and not the unverified role (if set)."""
    if not isinstance(member, discord.Member):
        return None
    who = "You need" if you else f"{member.display_name} needs"
    verified = guild_role_id(member.guild, "role_verified")
    if _has_role(member, guild_id, "role_unverified") or (verified and not _has_role(member, guild_id, "role_verified")):
        return f"{who} to be **verified** in this server before using the arena."
    return None


# ---------------------------------------------------------------- is the arena set up?
SETUP_NEEDS = [("ch_review", "Result Review channel"), ("ch_results", "Results channel"),
               ("role_judge", "Judge role"), ("role_org", "Organizer role")]


def setup_missing(guild: discord.Guild) -> list[str]:
    """What still has to be set before players can register and fight (empty = ready)."""
    out = []
    for key, label in SETUP_NEEDS:
        if key.startswith("ch_"):
            ok = guild_channel(guild, key, fallback=False) is not None
        else:
            ok = guild_role_id(guild, key) is not None
        if not ok:
            out.append(label)
    return out


def not_ready_text(guild: discord.Guild) -> str | None:
    missing = setup_missing(guild)
    if not missing:
        return None
    return ("The arena isn't set up yet (missing: " + ", ".join(f"**{m}**" for m in missing) + ").\n"
            "Ask an admin to run `/setup role-setup` and `/setup channels`.")


# ---------------------------------------------------------------- channels / members
def guild_channel(guild: discord.Guild, key: str, *, fallback: bool = True) -> discord.TextChannel | None:
    """The channel set for `key`; if not set, follow config.CHANNEL_FALLBACK."""
    seen = set()
    while key and key not in seen:
        seen.add(key)
        channel_id = db.get_id(guild.id, key)
        channel = guild.get_channel(channel_id) if channel_id else None
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            return channel
        key = config.CHANNEL_FALLBACK.get(key) if fallback else None
    return None


def wrong_channel(interaction: discord.Interaction, key: str) -> str | None:
    """If `key` is set, the command must be used in that channel (or a thread inside it)."""
    channel_id = db.get_id(interaction.guild_id, key)
    if not channel_id or interaction.guild.get_channel(channel_id) is None:
        return None
    here = interaction.channel
    if here is None or here.id == channel_id or getattr(here, "parent_id", None) == channel_id:
        return None
    return f"Please use this command in <#{channel_id}>."


def players_channel_error(interaction: discord.Interaction) -> str | None:
    """Player commands (/profile, /store...) only work in Players Chat, if it's set.
    Staff can use them anywhere."""
    if is_staff(interaction.user, interaction.guild_id):
        return None
    return wrong_channel(interaction, "ch_players")


async def post(guild: discord.Guild, key: str, **kwargs) -> discord.Message | None:
    """Send to a configured channel; quietly does nothing if it isn't set."""
    channel = guild_channel(guild, key)
    if channel is None:
        return None
    kwargs.setdefault("allowed_mentions", discord.AllowedMentions.none())
    try:
        return await channel.send(**kwargs)
    except discord.HTTPException as exc:
        log.info("Post to %s in %s failed: %s", key, guild.id, exc)
        return None


async def get_member(guild: discord.Guild, user_id: int) -> discord.Member | None:
    member = guild.get_member(user_id)
    if member is None:
        try:
            member = await guild.fetch_member(user_id)
        except discord.HTTPException:
            return None
    return member


async def safe_dm(client: discord.Client, user_id: int, **kwargs) -> discord.Message | None:
    """DM a user; returns None if their DMs are closed."""
    try:
        user = client.get_user(user_id) or await client.fetch_user(user_id)
        return await user.send(**kwargs)
    except discord.HTTPException as exc:
        log.info("DM to %s failed: %s", user_id, exc)
        return None


async def fetch_message(client: discord.Client, channel_id: int | None, message_id: int | None) -> discord.Message | None:
    if not channel_id or not message_id:
        return None
    try:
        channel = client.get_channel(channel_id) or await client.fetch_channel(channel_id)
        return await channel.fetch_message(message_id)
    except (discord.HTTPException, AttributeError):
        return None


async def edit_message(client: discord.Client, channel_id, message_id, **kwargs) -> None:
    msg = await fetch_message(client, channel_id, message_id)
    if msg is not None:
        try:
            await msg.edit(**kwargs)
        except discord.HTTPException as exc:
            log.info("Edit failed for %s/%s: %s", channel_id, message_id, exc)


# ---------------------------------------------------------------- embeds for every message
KIND_COLOR = {
    "ok": config.COLOR_OK,
    "error": config.COLOR_BAD,
    "warn": config.COLOR_WARN,
    "info": config.COLOR_INFO,
    "wait": config.COLOR_MAIN,
    "log": 0x4F545C,
}


def notice(text: str, kind: str = "info", *, title: str | None = None, guild_id: int | None = None) -> discord.Embed:
    """A small embed in the bot's style. kind: ok / error / warn / info / wait / log.
    The footer shows the server's arena name and logo (the server being handled right now if not given)."""
    embed = discord.Embed(description=text[:4096], color=KIND_COLOR.get(kind, config.COLOR_INFO))
    if title:
        embed.title = title[:256]
    return brand.footer(embed, guild_id=guild_id)


ERROR_DELETE_AFTER = 20  # seconds: public error replies clean themselves up


async def say(interaction: discord.Interaction, text: str, kind: str = "info", *, title: str | None = None,
              ephemeral: bool = False, delete_after: float | None = None, **kwargs) -> None:
    """Reply to an interaction with an embed (respond, or follow up if already responded).
    Replies are public (no hidden messages). Errors in a server delete themselves after 20s
    so channels don't fill up with "wrong channel" notices."""
    embed = notice(text, kind, title=title, guild_id=interaction.guild_id)
    if delete_after is None and kind == "error" and interaction.guild is not None and not ephemeral:
        delete_after = ERROR_DELETE_AFTER
    if interaction.response.is_done():
        msg = await interaction.followup.send(embed=embed, ephemeral=ephemeral, wait=True, **kwargs)
        if delete_after:
            try:
                await msg.delete(delay=delete_after)
            except discord.HTTPException:
                pass
    else:
        await interaction.response.send_message(embed=embed, ephemeral=ephemeral, delete_after=delete_after, **kwargs)


async def log_event(guild: discord.Guild | None, text: str, kind: str = "log") -> None:
    """One embed per event in the Bot Log channel, if one is set."""
    if guild is None:
        return
    embed = notice(text, kind, guild_id=guild.id)
    embed.timestamp = discord.utils.utcnow()
    await post(guild, "ch_logs", embed=embed)


async def log_error(guild: discord.Guild | None, where: str, error: BaseException) -> None:
    """Short error notice in the Bot Log (full details stay in the console)."""
    await log_event(guild, f"**Error** in `{where}`\n`{type(error).__name__}: {str(error)[:300]}`", "error")
