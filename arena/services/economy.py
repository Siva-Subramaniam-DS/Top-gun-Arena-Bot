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


def bailout(c: sqlite3.Connection, guild_id: int, user_id: int) -> int:
    """Top a broke player up to min_bet, at most once per `bailout_days`. Skipped while one of their
    bets is still held (they may win it back). Call inside db.transaction(). Returns coins given."""
    floor, days = db.get_int(guild_id, "min_bet"), db.get_int(guild_id, "bailout_days")
    if floor <= 0 or days <= 0:
        return 0
    p = c.execute("SELECT coins, bailout_at, status, banned FROM players WHERE guild_id=? AND user_id=?",
                  (guild_id, user_id)).fetchone()
    if p is None or p["status"] != "active" or p["banned"] or p["coins"] >= floor:
        return 0
    if p["bailout_at"] and p["bailout_at"] > db.now() - days * 86400:
        return 0
    held = c.execute("SELECT 1 FROM matches WHERE guild_id=? AND bet_held=1 AND (challenger_id=? OR opponent_id=?)",
                     (guild_id, user_id, user_id)).fetchone()
    if held:
        return 0
    give = floor - p["coins"]
    change_coins(c, guild_id, user_id, give, "bailout")
    c.execute("UPDATE players SET bailout_at=? WHERE guild_id=? AND user_id=?", (db.now(), guild_id, user_id))
    return give


def bailout_now(guild_id: int, user_id: int) -> int:
    """bailout() in its own transaction."""
    with db.transaction() as c:
        return bailout(c, guild_id, user_id)


def next_bailout_at(guild_id: int, user_id: int) -> int | None:
    """When this player can get the next top-up (None = now, or the feature is off)."""
    days = db.get_int(guild_id, "bailout_days")
    p = db.get_player(guild_id, user_id)
    if days <= 0 or p is None or not p["bailout_at"]:
        return None
    due = p["bailout_at"] + days * 86400
    return due if due > db.now() else None
