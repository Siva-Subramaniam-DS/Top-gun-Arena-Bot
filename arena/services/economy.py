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
