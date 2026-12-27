"""Rank rules, placement and rank-role syncing."""
import logging

import discord

from .. import config, db, ladder, utils

log = logging.getLogger("arena.players")


def suggested_rank(guild_id: int, title: str, likes: int) -> int:
    """Placement from profile title and like count. Immortal is never given by placement.
    A server with its own ladder starts everyone at the bottom rank (staff can pick another)."""
    if ladder.is_custom(guild_id):
        return 0
    title = (title or "").lower()
    if title == "legend" or likes >= db.get_int(guild_id, "likes_ascendant"):
        return config.ASCENDANT
    if title == "hero" or likes >= db.get_int(guild_id, "likes_veteran"):
        return config.VETERAN
    if likes >= db.get_int(guild_id, "likes_amateur"):
        return config.AMATEUR
    return config.NEWBIE


def next_rank_state(rank: int, streak: int, won: bool, need: int, top: int) -> tuple[int, int]:
    """Return (new_rank, new_streak) after one result.

    streak > 0 is a win streak, < 0 a loss streak. Reaching `need` in a row moves
    one rank and resets the streak. At the top/bottom rank the streak keeps counting.
    `top` is the server's top tier (ladder.top).
    """
    if won:
        streak = streak + 1 if streak > 0 else 1
    else:
        streak = streak - 1 if streak < 0 else -1

    if streak >= need and rank < top:
        return rank + 1, 0
    if streak <= -need and rank > 0:
        return rank - 1, 0
    return rank, streak


# Coins only between players at most this many ranks apart. None = no limit: any two players
# can bet against each other, whatever their ranks (Topgun's rule).
COIN_RANK_GAP: int | None = None


def coins_allowed(rank_a: int, rank_b: int) -> bool:
    """Can these two ranks play for coins? With a gap set, players further apart still play for
    rank but without coins (so higher ranks can't farm coins from Newbies)."""
    return COIN_RANK_GAP is None or abs(rank_a - rank_b) <= COIN_RANK_GAP


def progress_text(rank: int, streak: int, need: int, top: int) -> str:
    if streak > 0:
        if rank >= top:
            return "Top rank. Defend it!"
        left = need - streak
        return f"{left} more win{'s' if left != 1 else ''} in a row to rank up"
    if streak < 0 and rank > 0:
        left = need + streak
        return f"{left} more loss{'es' if left != 1 else ''} in a row drops you a rank"
    if rank >= top:
        return "Top rank. Defend it!"
    return f"Win {need} in a row to rank up"


def coin_ranks(guild_id: int, rank: int) -> list[int]:
    """Ranks that play this rank for coins (own rank and one above/below)."""
    return [t for t in range(ladder.count(guild_id)) if coins_allowed(t, rank)]


def _role(guild: discord.Guild, key: str) -> discord.Role | None:
    rid = db.get_id(guild.id, key)
    return guild.get_role(rid) if rid else None


def rank_roles(guild: discord.Guild) -> dict[int, discord.Role]:
    """tier -> rank role, for the ranks whose role is set and still exists."""
    roles = {t: guild.get_role(rid) for t, rid in ladder.role_ids(guild.id).items() if rid}
    return {t: r for t, r in roles.items() if r is not None}


async def sync_rank_role(guild: discord.Guild, user_id: int, tier: int, also_remove: list[int] = ()) -> str:
    """Give the role for `tier` plus the player role (e.g. Arena Warrior), and remove the
    other rank roles (and `also_remove`: role ids of ranks that were taken off the ladder).
    Only roles that are set up are touched.
    Returns 'ok', 'missing' (not in the server) or 'failed' (no permission)."""
    member = await utils.get_member(guild, user_id)
    if member is None:
        return "missing"
    roles = rank_roles(guild)
    old = [r for r in (guild.get_role(rid) for rid in also_remove) if r is not None and r not in roles.values()]
    remove = [r for t, r in roles.items() if t != tier and r in member.roles] + [r for r in old if r in member.roles]
    add = [r for r in (roles.get(tier), _role(guild, "role_player")) if r is not None and r not in member.roles]
    try:
        if remove:
            await member.remove_roles(*remove, reason="Arena rank change")
        if add:
            await member.add_roles(*add, reason="Arena rank / player role")
    except discord.HTTPException as exc:
        log.warning("Role sync failed in %s for %s: %s (check bot role position / Manage Roles)", guild.id, user_id, exc)
        return "failed"
    return "ok"


async def remove_arena_roles(guild: discord.Guild, user_id: int) -> None:
    """Player left the arena: take away every rank role and the player role."""
    member = await utils.get_member(guild, user_id)
    if member is None:
        return
    roles = list(rank_roles(guild).values()) + [_role(guild, "role_player")]
    remove = [r for r in roles if r is not None and r in member.roles]
    if not remove:
        return
    try:
        await member.remove_roles(*remove, reason="Arena: unregistered")
    except discord.HTTPException as exc:
        log.warning("Role removal failed in %s for %s: %s", guild.id, user_id, exc)
