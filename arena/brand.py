"""Per-server branding: every server's arena has its own name and logo.

Set them with /setup role-setup (arena_name:, logo:). Until then a server gets "<server name> Arena"
and its server icon, saved in the database the first time the bot sees the server. The bot also wears
them in that server: its nickname is the arena name and its server avatar is the logo.

Footers on every card and message show the arena name and logo of the server being handled. Code
that runs for an interaction or for one server's row calls use(guild_id) first, so helpers deep
down (utils.notice, ui cards) know which server it is without passing the id everywhere.
"""
import base64
import contextvars
import hashlib
import io
import logging
import re

import discord
from PIL import Image, ImageOps

from . import config, db

log = logging.getLogger("arena.brand")

NAME_KEY = "arena_name"
NICK_DONE_KEY = "brand_nick_applied"   # the arena name last put on the bot's nickname
LOGO_DONE_KEY = "brand_logo_applied"   # hash of the logo last put on the bot's server avatar
MAX_NAME = 32                          # Discord's nickname limit
LOGO_SIZE = 512
MAX_LOGO_UPLOAD = 8 * 1024 * 1024

_guild: contextvars.ContextVar[int | None] = contextvars.ContextVar("arena_guild", default=None)
_client: discord.Client | None = None


# ---------------------------------------------------------------- which server
def bind(client: discord.Client) -> None:
    global _client
    _client = client


def use(guild_id: int | None) -> int | None:
    """Mark the server being handled right now (for footers and timezones)."""
    _guild.set(guild_id)
    return guild_id


def current_guild() -> int | None:
    return _guild.get()


def _get_guild(guild_id: int | None) -> discord.Guild | None:
    return _client.get_guild(guild_id) if (_client is not None and guild_id) else None


# ---------------------------------------------------------------- name
def default_name(guild_name: str | None) -> str:
    base = re.sub(r"\s+", " ", (guild_name or "").strip()) or "Server"
    return f"{base[:MAX_NAME - len(' Arena')].rstrip()} Arena"


def clean_name(text: str | None) -> str | None:
    """Trimmed arena name, or None if it's empty. Longer than 32 characters is an error (nickname limit)."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text or None


def name(guild_id: int | None = None) -> str:
    gid = guild_id or _guild.get()
    if gid:
        value = db.get_setting(gid, NAME_KEY)
        if value:
            return value
        guild = _get_guild(gid)
        if guild is not None:
            return default_name(guild.name)
    return config.BOT_NAME


def set_name(guild_id: int, text: str) -> None:
    db.set_setting(guild_id, NAME_KEY, text)


# ---------------------------------------------------------------- logo
def prepare_logo(data: bytes) -> bytes:
    """Any image -> a square PNG of LOGO_SIZE px (centre crop). ValueError if it isn't an image."""
    if len(data) > MAX_LOGO_UPLOAD:
        raise ValueError("The logo is too big (8 MB at most).")
    try:
        im = Image.open(io.BytesIO(data))
        im.seek(0)
        im.load()
    except Exception as exc:
        raise ValueError("That file isn't an image the bot can read (use PNG, JPG, GIF or WEBP).") from exc
    im = ImageOps.fit(im.convert("RGBA"), (LOGO_SIZE, LOGO_SIZE), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()


def set_logo(guild_id: int, data: bytes) -> bytes:
    png = prepare_logo(data)
    db.run("INSERT INTO guild_logos (guild_id, image, updated_at) VALUES (?, ?, ?) "
           "ON CONFLICT(guild_id) DO UPDATE SET image=excluded.image, updated_at=excluded.updated_at",
           (guild_id, png, db.now()))
    return png


def clear_logo(guild_id: int) -> None:
    db.run("DELETE FROM guild_logos WHERE guild_id=?", (guild_id,))


def logo(guild_id: int) -> bytes | None:
    row = db.one("SELECT image FROM guild_logos WHERE guild_id=?", (guild_id,))
    return bytes(row["image"]) if row else None


def logo_data_uri(guild_id: int, size: int = LOGO_SIZE) -> str | None:
    data = logo(guild_id)
    if not data:
        return None
    if size < LOGO_SIZE:
        out = io.BytesIO()
        Image.open(io.BytesIO(data)).resize((size, size), Image.LANCZOS).save(out, "PNG", optimize=True)
        data = out.getvalue()
    return "data:image/png;base64," + base64.b64encode(data).decode()


def logo_url(guild_id: int | None = None) -> str | None:
    """A link to the logo for embeds: the bot's avatar in that server (the logo, once applied),
    else the server icon."""
    guild = _get_guild(guild_id or _guild.get())
    if guild is None:
        return None
    me = guild.me
    if me is not None and me.guild_avatar is not None:
        return me.guild_avatar.url
    return guild.icon.url if guild.icon else None


async def use_server_icon(guild: discord.Guild) -> bool:
    """Save the server icon as the logo (False if the server has no icon)."""
    if guild.icon is None:
        clear_logo(guild.id)
        return False
    try:
        set_logo(guild.id, await guild.icon.read())
        return True
    except (discord.HTTPException, ValueError) as exc:
        log.info("Could not save the icon of %s: %s", guild.id, exc)
        return False


# ---------------------------------------------------------------- embeds
def footer(embed: discord.Embed, extra: str | None = None, *, guild_id: int | None = None) -> discord.Embed:
    """'<arena name> · extra' with the logo as the footer icon."""
    text = name(guild_id) + (f" · {extra}" if extra else "")
    embed.set_footer(text=text[:2048], icon_url=logo_url(guild_id))
    return embed


def thumbnail(embed: discord.Embed, guild_id: int | None = None) -> discord.Embed:
    url = logo_url(guild_id)
    if url:
        embed.set_thumbnail(url=url)
    return embed


# ---------------------------------------------------------------- on Discord
async def ensure(guild: discord.Guild) -> None:
    """First time the bot sees a server: save '<server name> Arena' and the server icon."""
    if not db.get_setting(guild.id, NAME_KEY):
        set_name(guild.id, default_name(guild.name))
    if logo(guild.id) is None and guild.icon is not None:
        await use_server_icon(guild)


async def apply(guild: discord.Guild) -> list[str]:
    """Put the arena name and logo on the bot itself in this server (nickname + server avatar).
    Only calls Discord when something changed. Returns problems to show staff (empty = all good)."""
    me = guild.me
    if me is None:
        return []
    problems = []
    nick = name(guild.id)
    if db.get_setting(guild.id, NICK_DONE_KEY) != nick:
        try:
            if me.nick != nick:
                await me.edit(nick=nick, reason="Arena name")
            db.set_setting(guild.id, NICK_DONE_KEY, nick)
        except discord.HTTPException as exc:
            log.info("Nickname in %s failed: %s", guild.id, exc)
            problems.append("couldn't change the bot's nickname (give it **Change Nickname**)")
    img = logo(guild.id)
    digest = hashlib.sha1(img).hexdigest() if img else "none"
    if db.get_setting(guild.id, LOGO_DONE_KEY) != digest:
        try:
            if img is not None or me.guild_avatar is not None:
                await me.edit(avatar=img, reason="Arena logo")
            db.set_setting(guild.id, LOGO_DONE_KEY, digest)
        except discord.HTTPException as exc:
            log.info("Server avatar in %s failed: %s", guild.id, exc)
            problems.append("Discord didn't accept the logo as the bot's server avatar right now "
                            "(it's saved and is tried again at the next restart)")
    return problems
