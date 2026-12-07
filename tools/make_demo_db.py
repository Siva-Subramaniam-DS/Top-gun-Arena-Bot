"""Build demo/arena_demo.db filled with sample data so you can see what the database looks like.

    python tools/make_demo_db.py

It uses the bot's real code (same tables, same coin/rank rules). It never touches data/arena.db.
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "demo", "arena_demo.db")
sys.path.insert(0, ROOT)
os.environ["DB_PATH"] = DEMO
os.makedirs(os.path.dirname(DEMO), exist_ok=True)
for suffix in ("", "-wal", "-shm"):
    if os.path.exists(DEMO + suffix):
        os.remove(DEMO + suffix)

from arena import db  # noqa: E402  (after DB_PATH is set)
from arena.cogs.results import apply_approval  # noqa: E402
from arena.services import economy, store  # noqa: E402

random.seed(7)
G = 1449000000000000000          # pretend server id
JUDGE, ORG = 9001, 9002          # pretend staff user ids
DAY = 86400
t0 = db.now() - 14 * DAY

db.connect()

# ---- server settings (what /setup channels stores)
for key, cid in {"ch_arena": 101, "ch_registration": 102, "ch_staff": 103, "ch_review": 104, "ch_results": 105,
                 "ch_announce": 106, "ch_deadline": 107, "ch_transcript": 108, "ch_orders": 109,
                 "ch_leaderboard": 110, "ch_logs": 111}.items():
    db.set_setting(G, key, cid)

# ---- players
players = [
    (1001, "SkyFalcon", "Legend", 5200), (1002, "IronWing", "Hero", 1800), (1003, "NightHawk", "No title", 1200),
    (1004, "Viper_07", "No title", 640), (1005, "MaverickX", "No title", 350), (1006, "RookieRay", "No title", 40),
    (1007, "BlazeAce", "Hero", 2100), (1008, "GhostRider", "No title", 90),
]
from arena.services.players import suggested_rank  # noqa: E402
for uid, name, title, likes in players:
    db.run("INSERT INTO players (guild_id, user_id, ingame_id, ingame_name, title, likes, rank, status, reviewed_by, created_at) "
           "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
           (G, uid, f"TG{uid}", name, title, likes, suggested_rank(G, title, likes), JUDGE, t0))
db.run("INSERT INTO players (guild_id, user_id, ingame_id, ingame_name, title, likes, rank, status, created_at) "
       "VALUES (?, 1009, 'TG1009', 'NewPilot', 'No title', 12, 0, 'pending', ?)", (G, db.now()))


def match(a, b, status, *, winner=None, days_ago=0):
    pa, pb = db.get_player(G, a), db.get_player(G, b)
    at = db.now() - days_ago * DAY
    cur = db.run("INSERT INTO matches (guild_id, challenger_id, opponent_id, challenger_rank, opponent_rank, status, "
                 "origin_channel_id, created_at, expires_at, accepted_at) VALUES (?, ?, ?, ?, ?, 'pending', 101, ?, ?, ?)",
                 (G, a, b, pa["rank"], pb["rank"], at, at + 1800, at + 300))
    mid = cur.lastrowid
    db.run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event, detail) VALUES (?, ?, ?, ?, 'created', ?)",
           (mid, G, at, a, f"{a} challenged {b}"))
    if status in ("declined", "expired", "pending"):
        db.run("UPDATE matches SET status=?, accepted_at=NULL WHERE id=?", (status, mid))
        if status != "pending":
            db.run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event) VALUES (?, ?, ?, ?, ?)",
                   (mid, G, at + 600, b if status == "declined" else None, status))
        return mid
    db.run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event) VALUES (?, ?, ?, ?, 'accepted')",
           (mid, G, at + 300, b))
    if status == "accepted":
        db.run("UPDATE matches SET status='accepted' WHERE id=?", (mid,))
        return mid
    loser = b if winner == a else a
    db.run("UPDATE matches SET status='submitted', winner_id=?, loser_id=?, submitted_by=?, submitted_at=?, "
           "review_channel_id=104, review_message_id=? WHERE id=?", (winner, loser, winner, at + 2400, 500000 + mid, mid))
    db.run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event, detail) VALUES (?, ?, ?, ?, 'submitted', ?)",
           (mid, G, at + 2400, winner, f"Claims win over {loser} with 2 screenshot(s)"))
    if status == "submitted":
        return mid
    db.run("UPDATE matches SET status='judged', judge_id=?, judged_at=? WHERE id=?", (JUDGE, at + 3600, mid))
    db.run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event) VALUES (?, ?, ?, ?, 'judge_confirmed')",
           (mid, G, at + 3600, JUDGE))
    if status == "judged":
        return mid
    apply_approval(mid, ORG)
    db.run("UPDATE matches SET approved_at=?, result_channel_id=105, result_message_id=? WHERE id=?",
           (at + 5400, 600000 + mid, mid))
    db.run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event, detail) VALUES (?, ?, ?, ?, 'approved', ?)",
           (mid, G, at + 5400, ORG, "+100 WC"))
    return mid


# ---- a couple of weeks of matches (challenge up, never down)
history = [
    (1006, 1003, 1006), (1006, 1004, 1006), (1006, 1005, 1006),   # RookieRay wins 3 in a row -> Amateur
    (1004, 1002, 1002), (1003, 1001, 1001), (1005, 1007, 1007),
    (1008, 1004, 1008), (1004, 1003, 1003), (1002, 1001, 1002),
    (1003, 1007, 1007), (1007, 1001, 1001), (1005, 1002, 1002),
    (1008, 1003, 1003), (1004, 1007, 1004), (1003, 1002, 1002),
]
for i, (a, b, w) in enumerate(history):
    match(a, b, "approved", winner=w, days_ago=14 - i * 0.8)

match(1004, 1001, "judged", winner=1001, days_ago=0.3)      # waiting for Organizer
match(1008, 1002, "submitted", winner=1002, days_ago=0.2)   # waiting for Judge
match(1005, 1003, "accepted", days_ago=0.1)                 # being played
match(1006, 1007, "pending", days_ago=0)                    # challenge sent
match(1003, 1001, "declined", days_ago=2)
match(1008, 1005, "expired", days_ago=3)

# ---- store: restock, one purchase, one admin bonus
store.restock(G)
with db.transaction() as c:
    economy.change_coins(c, G, 1002, 1500, "admin_adjust", ref="Tournament bonus", actor_id=ORG)
    cost = store.price(G, "vip")
    c.execute("UPDATE store_stock SET remaining=remaining-1 WHERE guild_id=? AND item='vip'", (G,))
    cur = c.execute("INSERT INTO orders (guild_id, user_id, item, price, month, status, created_at, handled_by, handled_at) "
                    "VALUES (?, 1002, 'vip', ?, strftime('%Y-%m','now'), 'delivered', ?, ?, ?)",
                    (G, cost, db.now() - DAY, ORG, db.now() - DAY + 3600))
    economy.change_coins(c, G, 1002, -cost, "store_purchase", ref=f"order:{cur.lastrowid}", actor_id=1002)

db.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
print(f"Demo database written to {DEMO}")
for table in ("guild_settings", "players", "matches", "match_events", "transactions", "store_stock", "orders"):
    print(f"  {table:<15} {db.one(f'SELECT COUNT(*) AS n FROM {table}')['n']:>4} rows")
