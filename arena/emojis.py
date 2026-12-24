"""Emoji lookup: custom emojis (by id or by name), unicode fallback otherwise."""
import logging

import discord

from . import config

log = logging.getLogger("arena.emojis")
_loaded: dict[str, str] = {}


async def _copy_to_application(client: discord.Client, by_id: dict, by_name: dict) -> None:
    """Server emojis only show in servers where the bot may use external emojis; application emojis
    work everywhere. Copy each custom emoji the bot can see into its application emojis (once)."""
    for key, emoji_id in config.EMOJI_IDS.items():
        emoji = by_id.get(emoji_id)
        if key in by_name or emoji is None or emoji.is_application_owned():
            continue
        try:
            copy = await client.create_application_emoji(name=key, image=await emoji.read())
        except Exception as exc:  # pragma: no cover - network
            log.warning("Could not copy emoji %s to the application: %s", key, exc)
            continue
        by_name[key] = copy
        log.info("Copied emoji %s to the application emojis", key)


async def load(client: discord.Client) -> None:
    """Resolve custom emojis: the bot's application emojis named like the keys first, then the
    emoji ids in config (application or server emojis), then the unicode fallback."""
    by_id: dict[int, discord.Emoji] = {}
    by_name: dict[str, discord.Emoji] = {}
    app_ok = True
    try:
        for emoji in await client.fetch_application_emojis():
            by_id[emoji.id] = emoji
            by_name[emoji.name] = emoji
    except Exception as exc:  # pragma: no cover - network
        app_ok = False
        log.warning("Could not load application emojis: %s", exc)
    for emoji in client.emojis:  # server emojis
        by_id.setdefault(emoji.id, emoji)
    if app_ok:
        await _copy_to_application(client, by_id, by_name)

    _loaded.clear()
    missing_ids = []
    for key in config.EMOJI_FALLBACK.keys() | config.EMOJI_IDS.keys():
        if key in by_name:
            _loaded[key] = str(by_name[key])
    for key, emoji_id in config.EMOJI_IDS.items():
        if key in _loaded:
            continue
        emoji = by_id.get(emoji_id)
        if emoji is not None:
            _loaded[key] = str(emoji)
        else:
            missing_ids.append(f"{key} ({emoji_id})")
    for key, target in config.EMOJI_ALIASES.items():
        if key not in _loaded and target in _loaded:
            _loaded[key] = _loaded[target]

    if missing_ids:
        log.warning("Custom emojis not found (bot must be in the server that owns them): %s", ", ".join(missing_ids))
    log.info("Custom emojis: %d loaded, %d using normal emoji",
             len(_loaded), len([k for k in config.EMOJI_FALLBACK if k not in _loaded]))


def E(name: str) -> str:
    return _loaded.get(name) or config.EMOJI_FALLBACK.get(name, "")


def rank_label(guild_id: int, tier: int) -> str:
    """'emoji Name' of a rank on this server's ladder."""
    from . import ladder
    return ladder.label(guild_id, tier)


def coins(amount: int) -> str:
    return f"{E('war_coin')} **{amount:,}** WC"
