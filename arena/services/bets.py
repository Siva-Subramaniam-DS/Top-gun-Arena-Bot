"""War Coin bets on a challenge.

Both players stake the same amount. The bot holds both stakes from the moment the challenge
is accepted, so nobody can spend them mid-match:
  * accepted  -> both stakes taken          (hold)
  * approved  -> winner gets both stakes    (pay_winner, inside the approval transaction)
  * voided / closed without a result -> both stakes returned (refund)
"""
import sqlite3

from .. import db
from .economy import NotEnoughCoins, change_coins


class BetError(Exception):
    """Message is safe to show to players."""


def hold(c: sqlite3.Connection, m) -> None:
    """Take both stakes. Call inside db.transaction() together with the status change."""
    bet = m["bet"] or 0
    if bet <= 0:
        return
    gid, ref = m["guild_id"], f"match:{m['id']}"
    for uid in (m["opponent_id"], m["challenger_id"]):
        try:
            change_coins(c, gid, uid, -bet, "bet_stake", ref=ref)
        except NotEnoughCoins as exc:
            raise BetError(f"<@{uid}> needs **{bet:,} WC** for this bet but only has **{exc.args[0]:,} WC**.") from None
    c.execute("UPDATE matches SET bet_held=1 WHERE id=?", (m["id"],))


def pay_winner(c: sqlite3.Connection, m, actor_id: int | None) -> int:
    """Winner gets their stake back plus the loser's stake. Returns the winnings (loser's stake).
    Only the loser's stake counts as 'earned' for the coins leaderboard."""
    bet = m["bet"] or 0
    if bet <= 0 or not m["bet_held"]:
        return 0
    gid, ref = m["guild_id"], f"match:{m['id']}"
    change_coins(c, gid, m["winner_id"], bet, "bet_return", ref=ref, actor_id=actor_id)
    change_coins(c, gid, m["winner_id"], bet, "bet_win", ref=ref, actor_id=actor_id, earned=True)
    c.execute("UPDATE matches SET bet_held=0 WHERE id=?", (m["id"],))
    return bet


def refund(match_id: int, actor_id: int | None = None) -> int:
    """Give both stakes back (match voided / never finished). Safe to call twice. Returns the amount per player."""
    with db.transaction() as c:
        m = c.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
        if m is None or not m["bet_held"] or (m["bet"] or 0) <= 0:
            return 0
        for uid in (m["challenger_id"], m["opponent_id"]):
            exists = c.execute("SELECT 1 FROM players WHERE guild_id=? AND user_id=?", (m["guild_id"], uid)).fetchone()
            if exists:
                change_coins(c, m["guild_id"], uid, m["bet"], "bet_refund", ref=f"match:{match_id}", actor_id=actor_id)
        c.execute("UPDATE matches SET bet_held=0 WHERE id=?", (match_id,))
        return m["bet"]
