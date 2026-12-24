"""War Coins: every change goes through here and is written to the ledger."""
import sqlite3

from .. import db


class NotEnoughCoins(Exception):
    pass


def change_coins(c: sqlite3.Connection, guild_id: int, user_id: int, amount: int, reason: str,
                 *, ref: str | None = None, actor_id: int | None = None, earned: bool = False) -> int:
    """Add (or remove, if negative) coins. Must be called inside db.transaction(). Returns new balance."""
    row = c.execute("SELECT coins FROM players WHERE guild_id=? AND user_id=?", (guild_id, user_id)).fetchone()
    if row is None:
        raise ValueError("Player not registered")
    balance = row["coins"] + amount
    if balance < 0:
        raise NotEnoughCoins(row["coins"])
    c.execute(
        "UPDATE players SET coins=?, total_earned=total_earned+? WHERE guild_id=? AND user_id=?",
        (balance, amount if earned and amount > 0 else 0, guild_id, user_id),
    )
    c.execute(
        "INSERT INTO transactions (guild_id, user_id, amount, balance_after, reason, ref, actor_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (guild_id, user_id, amount, balance, reason, ref, actor_id, db.now()),
    )
    return balance


# ---------------------------------------------------------------- /daily
DAILY_SECONDS = 24 * 3600


class DailyRefused(Exception):
    """Why /daily gives nothing (safe to show to the player)."""


def daily_floor(guild_id: int) -> int:
    """/daily works below this balance: the minimum bet (or 1, i.e. only at 0, if bets are optional)."""
    return max(db.get_int(guild_id, "min_bet"), 1)


def held_bets(guild_id: int, user_id: int) -> int:
    """War Coins this player has staked in live matches (held by the bot until the result)."""
    row = db.one("SELECT COALESCE(SUM(bet), 0) AS n FROM matches WHERE guild_id=? AND bet_held=1 "
                 "AND (challenger_id=? OR opponent_id=?)", (guild_id, user_id, user_id))
    return row["n"]


def next_daily_at(guild_id: int, user_id: int) -> int | None:
    """When this player can claim /daily again (None = no wait)."""
    p = db.get_player(guild_id, user_id)
    if p is None or not p["daily_at"]:
        return None
    due = p["daily_at"] + DAILY_SECONDS
    return due if due > db.now() else None


def claim_daily(guild_id: int, user_id: int) -> tuple[int, int]:
    """Give the free daily coins. Returns (coins given, new balance) or raises DailyRefused."""
    amount, floor = db.get_int(guild_id, "daily_coins"), daily_floor(guild_id)
    if amount <= 0:
        raise DailyRefused("Daily coins are turned off on this server.")
    with db.transaction() as c:
        p = c.execute("SELECT coins, daily_at, status, banned FROM players WHERE guild_id=? AND user_id=?",
                      (guild_id, user_id)).fetchone()
        if p is None or p["status"] != "active":
            raise DailyRefused("You need to be registered and approved first. Use `/register`.")
        if p["banned"]:
            raise DailyRefused("You're banned from the arena.")
        if p["coins"] >= floor:
            raise DailyRefused(f"You still have **{p['coins']:,} WC**. `/daily` is only for players with "
                               + (f"less than **{floor:,} WC** (the minimum bet)." if floor > 1 else "**0 WC**."))
        held = c.execute("SELECT id FROM matches WHERE guild_id=? AND bet_held=1 AND (challenger_id=? OR opponent_id=?) "
                         "LIMIT 1", (guild_id, user_id, user_id)).fetchone()
        if held:
            raise DailyRefused(f"Your bet is still in play in Match **#{held['id']}**. Wait for its result.")
        if p["daily_at"] and p["daily_at"] > db.now() - DAILY_SECONDS:
            due = p["daily_at"] + DAILY_SECONDS
            raise DailyRefused(f"You already claimed today. Come back <t:{due}:R> (<t:{due}:t>).")
        balance = change_coins(c, guild_id, user_id, amount, "daily")
        c.execute("UPDATE players SET daily_at=? WHERE guild_id=? AND user_id=?", (db.now(), guild_id, user_id))
    return amount, balance


def daily_hint(guild_id: int, user_id: int) -> str:
    """One line telling a player who is short of coins about /daily ('' if it can't help)."""
    p = db.get_player(guild_id, user_id)
    if p is None or db.get_int(guild_id, "daily_coins") <= 0 or p["coins"] >= daily_floor(guild_id):
        return ""
    if due := next_daily_at(guild_id, user_id):
        return f"Your next free `/daily` ({db.get_int(guild_id, 'daily_coins'):,} WC) is ready <t:{due}:R>."
    return f"Use `/daily` to get **{db.get_int(guild_id, 'daily_coins'):,} WC** free."
