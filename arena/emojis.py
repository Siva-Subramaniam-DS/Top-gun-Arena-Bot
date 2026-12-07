"""Emoji lookup: custom emojis (by id or by name), unicode fallback otherwise."""
import logging

import discord

from . import config

log = logging.getLogger("arena.emojis")
_loaded: dict[str, str] = {}


async def load(client: discord.Client) -> None:
    """Resolve custom emojis. Looks in the bot's application emojis and in every server it's in."""
    by_id: dict[int, discord.Emoji] = {}
    by_name: dict[str, discord.Emoji] = {}
    try:
        for emoji in await client.fetch_application_emojis():
            by_id[emoji.id] = emoji
            by_name[emoji.name] = emoji
    except Exception as exc:  # pragma: no cover - network
        log.warning("Could not load application emojis: %s", exc)
    for emoji in client.emojis:  # server emojis
        by_id.setdefault(emoji.id, emoji)

    _loaded.clear()
    missing_ids = []
    for key, emoji_id in config.EMOJI_IDS.items():
        emoji = by_id.get(emoji_id)
        if emoji is not None:
            _loaded[key] = str(emoji)
        else:
            missing_ids.append(f"{key} ({emoji_id})")
    # application emojis uploaded with the exact key names also work
    for key in config.EMOJI_FALLBACK:
        if key not in _loaded and key in by_name:
            _loaded[key] = str(by_name[key])
    for key, target in config.EMOJI_ALIASES.items():
        if key not in _loaded and target in _loaded:
            _loaded[key] = _loaded[target]

    if missing_ids:
        log.warning("Custom emojis not found (bot must be in the server that owns them): %s", ", ".join(missing_ids))
    log.info("Custom emojis: %d loaded, %d using normal emoji",
             len(_loaded), len([k for k in config.EMOJI_FALLBACK if k not in _loaded]))


def E(name: str) -> str:
    return _loaded.get(name) or config.EMOJI_FALLBACK.get(name, "")


def rank_label(tier: int) -> str:
    info = config.RANKS[tier]
    return f"{E(info['emoji'])} {info['name']}"


def coins(amount: int) -> str:
    return f"{E('war_coin')} **{amount:,}** WC"
