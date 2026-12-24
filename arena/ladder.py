"""Each server's rank ladder.

Every server starts on the built-in five ranks (Newbie -> Immortal). A server can switch to its own
ladder of 3-7 ranks with /setup role-setup: every rank is a Discord role, and the rank takes that role's
name and colour. A rank whose name contains a built-in rank name (e.g. "Immortal") keeps that rank's emoji.

Tiers count from 0 = the bottom rank up to count - 1 = the top rank, for both kinds of ladder.
"""
import json
import re
from dataclasses import dataclass

from . import config, db

MIN_RANKS, MAX_RANKS = 3, 7
LADDER_KEY = "rank_ladder"     # guild_settings: JSON list, TOP rank first: [{"role": id, "name": str, "color": int}]
CUSTOM_EMOJI = "rank_custom"   # emoji for ranks that don't match a built-in rank name
NAME_MAX = 40


@dataclass(frozen=True)
class Rank:
    tier: int
    name: str
    emoji: str   # emoji key for emojis.E()
    color: int


def builtin_match(name: str) -> int | None:
    """The built-in tier whose name is a word in `name` (e.g. '👑 Immortal' -> Immortal), else None."""
    words = set(re.findall(r"[a-z]+", (name or "").lower()))
    for tier, info in config.RANKS.items():
        if info["key"] in words:
            return tier
    return None


def custom_entries(guild_id: int) -> list[dict] | None:
    """The server's own ladder (top rank first), or None if it uses the built-in ranks."""
    raw = db.get_setting(guild_id, LADDER_KEY)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, list) or not MIN_RANKS <= len(data) <= MAX_RANKS:
        return None
    return data


def is_custom(guild_id: int) -> bool:
    return custom_entries(guild_id) is not None


def _custom_rank(tier: int, count: int, entry: dict) -> Rank:
    name = (entry.get("name") or "").strip()[:NAME_MAX] or f"Rank {count - tier}"
    match = builtin_match(name)
    emoji = config.RANKS[match]["emoji"] if match is not None else CUSTOM_EMOJI
    color = entry.get("color") or (config.RANKS[match]["color"] if match is not None else config.COLOR_MAIN)
    return Rank(tier, name, emoji, int(color))


def ranks(guild_id: int) -> list[Rank]:
    """Every rank, bottom first (list index == tier)."""
    entries = custom_entries(guild_id)
    if entries is None:
        return [Rank(t, info["name"], info["emoji"], info["color"]) for t, info in sorted(config.RANKS.items())]
    count = len(entries)
    return [_custom_rank(tier, count, e) for tier, e in enumerate(reversed(entries))]


def count(guild_id: int) -> int:
    entries = custom_entries(guild_id)
    return len(entries) if entries is not None else len(config.RANKS)


def top(guild_id: int) -> int:
    return count(guild_id) - 1


def clamp(guild_id: int, tier: int) -> int:
    return max(0, min(int(tier or 0), top(guild_id)))


def get(guild_id: int, tier: int) -> Rank:
    all_ranks = ranks(guild_id)
    return all_ranks[max(0, min(int(tier or 0), len(all_ranks) - 1))]


def name(guild_id: int, tier: int) -> str:
    return get(guild_id, tier).name


def color(guild_id: int, tier: int) -> int:
    return get(guild_id, tier).color


def label(guild_id: int, tier: int) -> str:
    from .emojis import E  # emojis imports this module
    r = get(guild_id, tier)
    return f"{E(r.emoji)} {r.name}"


def labels_desc(guild_id: int) -> list[str]:
    """'emoji Name' for every rank, top first."""
    return [label(guild_id, t) for t in reversed(range(count(guild_id)))]


def role_ids(guild_id: int) -> dict[int, int | None]:
    """tier -> the Discord role id set for it (None if not set). Not checked against the server."""
    entries = custom_entries(guild_id)
    if entries is None:
        return {t: db.get_id(guild_id, key) for t, key in config.RANK_ROLE_KEYS.items()}
    n = len(entries)
    out = {}
    for i, e in enumerate(entries):
        try:
            out[n - 1 - i] = int(e.get("role")) if e.get("role") else None
        except (TypeError, ValueError):
            out[n - 1 - i] = None
    return out


def slots(guild_id: int) -> list[int | None]:
    """Rank role ids in slot order: slot 1 (top rank) first."""
    ids = role_ids(guild_id)
    return [ids[t] for t in sorted(ids, reverse=True)]


def placement_ranks(guild_id: int) -> list[int]:
    """Ranks staff can place a new player in: every rank except the top one (that's only won)."""
    return list(range(top(guild_id)))


# ---------------------------------------------------------------- changing the ladder
def tier_map(old_slots: list[int | None], new_slots: list[int | None]) -> dict[int, int]:
    """Where players of each old tier go. A rank whose role is still in the ladder follows its role;
    otherwise players keep their slot (counted from the top), or go to the new bottom rank if that
    slot is gone."""
    old_n, new_n = len(old_slots), len(new_slots)
    out = {}
    for old_slot, role in enumerate(old_slots):
        if role and role in new_slots:
            new_slot = new_slots.index(role)
        else:
            new_slot = min(old_slot, new_n - 1)
        out[old_n - 1 - old_slot] = new_n - 1 - new_slot
    return out


def _remap(guild_id: int, mapping: dict[int, int], new_top: int) -> int:
    """Move every player and match of the server to the new tiers. Returns how many players changed rank."""
    if all(old == new for old, new in mapping.items()):
        return 0
    cases = " ".join("WHEN ? THEN ?" for _ in mapping)
    args = [x for pair in mapping.items() for x in pair]

    def case(col):
        return f"CASE {col} {cases} ELSE ? END"

    with db.transaction() as c:
        moved = c.execute(
            "SELECT COUNT(*) AS n FROM players WHERE guild_id=? AND status='active' AND rank != " + case("rank"),
            (guild_id, *args, new_top)).fetchone()["n"]
        c.execute(f"UPDATE players SET rank={case('rank')} WHERE guild_id=?", (*args, new_top, guild_id))
        c.execute(f"UPDATE matches SET challenger_rank={case('challenger_rank')}, "
                  f"opponent_rank={case('opponent_rank')} WHERE guild_id=?",
                  (*args, new_top, *args, new_top, guild_id))
    return moved


def set_custom(guild_id: int, entries: list[dict]) -> dict:
    """Switch the server to its own ladder (`entries` top rank first) and move players to match.
    Returns {"moved": players whose rank changed, "dropped_roles": rank role ids no longer used}."""
    if not MIN_RANKS <= len(entries) <= MAX_RANKS:
        raise ValueError(f"A ladder needs {MIN_RANKS}-{MAX_RANKS} ranks")
    old_slots = slots(guild_id)
    new_slots = [e.get("role") for e in entries]
    moved = _remap(guild_id, tier_map(old_slots, new_slots), len(entries) - 1)
    db.set_setting(guild_id, LADDER_KEY, json.dumps(entries))
    return {"moved": moved, "dropped_roles": [r for r in old_slots if r and r not in new_slots]}


def reset_builtin(guild_id: int) -> dict:
    """Go back to the built-in five ranks. Same return value as set_custom."""
    if not is_custom(guild_id):
        return {"moved": 0, "dropped_roles": []}
    old_slots = slots(guild_id)
    builtin_slots = [db.get_id(guild_id, config.RANK_ROLE_KEYS[t]) for t in sorted(config.RANKS, reverse=True)]
    moved = _remap(guild_id, tier_map(old_slots, builtin_slots), len(config.RANKS) - 1)
    db.set_setting(guild_id, LADDER_KEY, None)
    return {"moved": moved, "dropped_roles": [r for r in old_slots if r and r not in builtin_slots]}


def entry_for(role) -> dict:
    """Ladder entry for a discord.Role: its id, name and colour."""
    return {"role": role.id, "name": role.name.strip()[:NAME_MAX], "color": role.color.value}


def refresh_role(guild_id: int, role) -> bool:
    """A rank role was renamed or recoloured in Discord: update the rank. True if anything changed."""
    entries = custom_entries(guild_id)
    if entries is None:
        return False
    changed = False
    for e in entries:
        if e.get("role") == role.id:
            new = entry_for(role)
            if new != e:
                e.update(new)
                changed = True
    if changed:
        db.set_setting(guild_id, LADDER_KEY, json.dumps(entries))
    return changed
