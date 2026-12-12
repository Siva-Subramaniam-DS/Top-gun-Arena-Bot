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


COIN_RANK_GAP = 1  # coins only between players at most this many ranks apart


def coins_allowed(rank_a: int, rank_b: int) -> bool:
    """Same rank or one rank apart: a coin match. Further apart: ranks still move, but no coins
    (so higher ranks can't farm coins from Newbies)."""
    return abs(rank_a - rank_b) <= COIN_RANK_GAP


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


<<<<<<< Updated upstream
def accept_ranks(poster_rank: int) -> list[int]:
    """Ranks that may accept an open challenge: the poster's rank or lower
    (whoever accepts is challenging up, or at their own level)."""
    return [t for t in sorted(config.RANKS) if can_challenge(t, poster_rank)]
=======
def coin_ranks(rank: int) -> list[int]:
    """Ranks that play this rank for coins (own rank and one above/below)."""
    return [t for t in sorted(config.RANKS) if coins_allowed(t, rank)]
>>>>>>> Stashed changes


def _role(guild: discord.Guild, key: str) -> discord.Role | None:
    rid = db.get_id(guild.id, key)
    return guild.get_role(rid) if rid else None


async def sync_rank_role(guild: discord.Guild, user_id: int, tier: int) -> str:
    """Give the role for `tier` plus the player role (e.g. Arena Warrior), and remove the
    other rank roles. Only roles that are set up are touched.
    Returns 'ok', 'missing' (not in the server) or 'failed' (no permission)."""
    member = await utils.get_member(guild, user_id)
    if member is None:
        return "missing"
    roles = {t: _role(guild, key) for t, key in config.RANK_ROLE_KEYS.items()}
    remove = [r for t, r in roles.items() if r is not None and t != tier and r in member.roles]
    add = [r for r in (roles.get(tier), _role(guild, "role_player")) if r is not None and r not in member.roles]
    try:
        if remove:
            await member.remove_roles(*remove, reason="Topgun Arena rank change")
        if add:
            await member.add_roles(*add, reason="Topgun Arena rank / player role")
    except discord.HTTPException as exc:
        log.warning("Role sync failed in %s for %s: %s (check bot role position / Manage Roles)", guild.id, user_id, exc)
        return "failed"
    return "ok"


async def remove_arena_roles(guild: discord.Guild, user_id: int) -> None:
    """Player left the arena: take away every rank role and the player role."""
    member = await utils.get_member(guild, user_id)
    if member is None:
        return
    keys = list(config.RANK_ROLE_KEYS.values()) + ["role_player"]
    remove = [r for r in (_role(guild, k) for k in keys) if r is not None and r in member.roles]
    if not remove:
        return
    try:
        await member.remove_roles(*remove, reason="Topgun Arena: unregistered")
    except discord.HTTPException as exc:
        log.warning("Role removal failed in %s for %s: %s", guild.id, user_id, exc)
