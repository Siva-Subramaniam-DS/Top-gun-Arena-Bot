"""Read a player's in-game profile screenshot with Google Gemini.

Returns the player ID, name, clan tag, title and like count, or None when the key is
missing, Gemini fails, or the image isn't a profile. Callers fall back to manual entry.
"""
import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field

from .. import config, db, utils

log = logging.getLogger("arena.reader")

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# Tried in order; the next one is used if a model is busy, rate-limited or unavailable.
MODELS = [m.strip() for m in os.getenv(
    "GEMINI_MODEL", "gemini-2.5-flash,gemini-2.5-flash-lite,gemini-flash-latest,gemini-flash-lite-latest").split(",")
    if m.strip()]
API_VERSION = os.getenv("GEMINI_API_VERSION", "v1beta").strip() or "v1beta"
TIMEOUT_SECONDS = 20
RETRY_PAUSE_SECONDS = 3
MAX_IMAGE_BYTES = 15 * 1024 * 1024
SUPPORTED_TYPES = {"image/png", "image/jpeg", "image/webp", "image/heic", "image/heif"}
PLAYER_ID_RE = re.compile(r"^[0-9A-F]{16}$")

PROMPT = """You are reading a screenshot of a player's profile screen from a mobile naval warfare game.
Extract exactly what is printed on screen. Never guess or invent values.

- player_id: the value next to "Player ID" (16 characters, digits 0-9 and letters A-F, e.g. 6C9605AD8B47DD79).
  Copy it exactly, without spaces. Empty string if not visible.
- player_name: the player's name at the top, WITHOUT the clan tag in square brackets.
  Example: "[STAFF] Hokage" -> "Hokage". Empty string if not visible.
- clan_tag: the text inside the square brackets before the name, without brackets (e.g. "STAFF"). Empty string if none.
- title: the text inside the badge next to "Title" (e.g. "Legend", "Hero"). Empty string if the player has no title.
- likes: the number next to the thumbs-up icon in the top-right corner, as a whole number.
  Convert short forms: "3.2K" -> 3200. Use -1 if not visible.
- is_profile: true only if this is clearly that game's player profile screen.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "is_profile": {"type": "boolean"},
        "player_id": {"type": "string"},
        "player_name": {"type": "string"},
        "clan_tag": {"type": "string"},
        "title": {"type": "string"},
        "likes": {"type": "integer"},
    },
    "required": ["is_profile", "player_id", "player_name", "clan_tag", "title", "likes"],
}


@dataclass
class ProfileRead:
    player_id: str
    player_name: str
    clan_tag: str
    title: str           # one of config.TITLES
    title_raw: str       # exactly what was on the badge
    likes: int | None
    warnings: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return bool(self.player_id and self.player_name and self.likes is not None)

    def as_dict(self) -> dict:
        return {"player_id": self.player_id, "player_name": self.player_name, "clan_tag": self.clan_tag,
                "title": self.title, "title_raw": self.title_raw, "likes": self.likes}


_client = None


def take_daily_read(guild_id: int) -> bool:
    """Count one screenshot read for this server today. False once READER_DAILY_LIMIT is used up
    (the player types their details instead)."""
    limit = config.READER_DAILY_LIMIT
    if limit <= 0:
        return True
    day = utils.today(guild_id)
    with db.transaction() as c:
        row = c.execute("SELECT count FROM reader_usage WHERE guild_id=? AND day=?", (guild_id, day)).fetchone()
        if row is not None and row["count"] >= limit:
            return False
        c.execute("INSERT INTO reader_usage (guild_id, day, count) VALUES (?, ?, 1) "
                  "ON CONFLICT(guild_id, day) DO UPDATE SET count=count+1", (guild_id, day))
        c.execute("DELETE FROM reader_usage WHERE guild_id=? AND day!=?", (guild_id, day))
    return True


def enabled() -> bool:
    return bool(API_KEY)


def _get_client():
    global _client
    if _client is None:
        from google import genai  # imported lazily so the bot still starts without the package
        from google.genai import types
        # v1beta on every library version: newer google-genai releases default to v1, where the
        # "-latest" model names and JSON-schema replies aren't available (404 NOT_FOUND)
        _client = genai.Client(api_key=API_KEY, http_options=types.HttpOptions(api_version=API_VERSION))
    return _client


def normalize_title(raw: str) -> str:
    raw = (raw or "").strip().lower()
    for title in config.TITLES:
        if title.lower() == raw:
            return title
    return "No title"


def clean_player_id(raw: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", raw or "").upper()


def to_read(data: dict) -> ProfileRead | None:
    """Turn Gemini's JSON into a checked ProfileRead (None if it's not a profile)."""
    if not data.get("is_profile"):
        return None
    player_id = clean_player_id(data.get("player_id", ""))
    likes = data.get("likes")
    likes = likes if isinstance(likes, int) and likes >= 0 else None
    title_raw = (data.get("title") or "").strip()
    read = ProfileRead(
        player_id=player_id,
        player_name=(data.get("player_name") or "").strip()[:40],
        clan_tag=(data.get("clan_tag") or "").strip().strip("[]")[:20],
        title=normalize_title(title_raw),
        title_raw=title_raw[:40],
        likes=likes,
    )
    if player_id and not PLAYER_ID_RE.match(player_id):
        read.warnings.append("Player ID doesn't look like a normal 16-character ID. Please check it.")
    if title_raw and read.title == "No title":
        read.warnings.append(f"Title \"{title_raw}\" isn't Hero or Legend, so it counts as No title.")
    return read


async def read_profile(image: bytes, mime_type: str) -> ProfileRead | None:
    """Ask Gemini to read the screenshot. Never raises; returns None on any problem."""
    if not enabled():
        return None
    if mime_type not in SUPPORTED_TYPES or len(image) > MAX_IMAGE_BYTES:
        return None
    try:
        from google.genai import errors, types
        client = _get_client()
    except Exception as exc:
        log.warning("Gemini client unavailable: %s", exc)
        return None

    contents = [types.Part.from_bytes(data=image, mime_type=mime_type), PROMPT]
    cfg = types.GenerateContentConfig(temperature=0, response_mime_type="application/json",
                                      response_json_schema=SCHEMA)
    # every model in order, then the first one once more after a short pause if they were all just busy
    attempts = [(m, 0) for m in MODELS] + ([(MODELS[0], RETRY_PAUSE_SECONDS)] if MODELS else [])
    busy = False
    for model, pause in attempts:
        if pause:
            if not busy:
                break     # nothing was busy (models missing, bad replies): waiting won't help
            log.info("All Gemini models busy, retrying %s in %ss", model, pause)
            await asyncio.sleep(pause)
        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(model=model, contents=contents, config=cfg),
                timeout=TIMEOUT_SECONDS)
            data = json.loads(response.text or "{}")
        except asyncio.TimeoutError:
            log.warning("Gemini %s timed out, trying next model", model)
            busy = True
            continue
        except errors.APIError as exc:
            code = getattr(exc, "code", None)
            log.warning("Gemini %s failed (%s): %s", model, code, str(exc)[:200])
            if code in (404, 429, 500, 503, 504):
                busy = busy or code != 404
                continue      # busy / rate-limited / model gone: try the next model
            return None       # bad key, bad request, blocked: no point retrying
        except Exception as exc:  # network error, bad JSON...
            log.warning("Gemini %s failed: %s: %s", model, type(exc).__name__, str(exc)[:200])
            continue
        log.info("Screenshot read by %s", model)
        return to_read(data)
    return None
