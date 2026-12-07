"""Rank rules, placement and rank-role syncing."""
import logging

import discord

from .. import config, db, utils

log = logging.getLogger("arena.players")


def suggested_rank(guild_id: int, title: str, likes: int) -> int:
    """Placement from profile title and like count. Immortal is never given by placement."""
    title = (title or "").lower()
    if title == "legend" or likes >= db.get_int(guild_id, "likes_ascendant"):
        return config.ASCENDANT
    if title == "hero" or likes >= db.get_int(guild_id, "likes_veteran"):
        return config.VETERAN
    if likes >= db.get_int(guild_id, "likes_amateur"):
        return config.AMATEUR
    return config.NEWBIE


def next_rank_state(rank: int, streak: int, won: bool, need: int) -> tuple[int, int]:
    """Return (new_rank, new_streak) after one result.

    streak > 0 is a win streak, < 0 a loss streak. Reaching `need` in a row moves
    one rank and resets the streak. At the top/bottom rank the streak keeps counting.
    """
    if won:
        streak = streak + 1 if streak > 0 else 1
    else:
        streak = streak - 1 if streak < 0 else -1

    if streak >= need and rank < config.TOP_RANK:
        return rank + 1, 0
    if streak <= -need and rank > config.BOTTOM_RANK:
        return rank - 1, 0
    return rank, streak


def can_challenge(challenger_rank: int, target_rank: int) -> bool:
    """Challenge up, never down."""
    return target_rank >= challenger_rank


def progress_text(rank: int, streak: int, need: int) -> str:
    if streak > 0:
        if rank >= config.TOP_RANK:
            return "Top rank. Defend it!"
        left = need - streak
        return f"{left} more win{'s' if left != 1 else ''} in a row to rank up"
    if streak < 0 and rank > config.BOTTOM_RANK:
        left = need + streak
        return f"{left} more loss{'es' if left != 1 else ''} in a row drops you a rank"
    if rank >= config.TOP_RANK:
        return "Top rank. Defend it!"
    return f"Win {need} in a row to rank up"


async def sync_rank_role(guild: discord.Guild, user_id: int, tier: int) -> None:
    """Give the role for `tier` and remove other rank roles (if roles are set up)."""
    member = await utils.get_member(guild, user_id)
    if member is None:
        return
    role_ids = {t: db.get_id(guild.id, key) for t, key in config.RANK_ROLE_KEYS.items()}
    want = role_ids.get(tier)
    remove = [guild.get_role(rid) for t, rid in role_ids.items() if rid and t != tier]
    remove = [r for r in remove if r is not None and r in member.roles]
    add = guild.get_role(want) if want else None
    try:
        if remove:
            await member.remove_roles(*remove, reason="Topgun Arena rank change")
        if add is not None and add not in member.roles:
            await member.add_roles(add, reason="Topgun Arena rank change")
    except discord.HTTPException as exc:
        log.warning("Role sync failed in %s for %s: %s (check bot role position / Manage Roles)", guild.id, user_id, exc)
