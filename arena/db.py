"""SQLite storage. One file, no external database server needed."""
import os
import sqlite3
import time
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id    INTEGER NOT NULL,
    key         TEXT    NOT NULL,
    value       TEXT,
    PRIMARY KEY (guild_id, key)
);

CREATE TABLE IF NOT EXISTS players (
    guild_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    ingame_id       TEXT,
    ingame_name     TEXT,
    clan_tag        TEXT,
    title           TEXT,
    likes           INTEGER DEFAULT 0,
    rank            INTEGER NOT NULL DEFAULT 0,
    status          TEXT    NOT NULL DEFAULT 'pending',   -- pending / active / rejected
    coins           INTEGER NOT NULL DEFAULT 0,
    total_earned    INTEGER NOT NULL DEFAULT 0,
    wins            INTEGER NOT NULL DEFAULT 0,
    losses          INTEGER NOT NULL DEFAULT 0,
    streak          INTEGER NOT NULL DEFAULT 0,           -- +n win streak, -n loss streak
    best_streak     INTEGER NOT NULL DEFAULT 0,
    banned          INTEGER NOT NULL DEFAULT 0,
    reg_channel_id  INTEGER,
    reg_message_id  INTEGER,
    reviewed_by     INTEGER,
    reg_source      TEXT,            -- JSON: what the AI read and which fields the player edited/typed
    pending_update  TEXT,            -- JSON: /update-profile waiting for staff
    bailout_at      INTEGER,         -- (old) last automatic top-up, replaced by /daily
    daily_at        INTEGER,         -- last /daily claim
    created_at      INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS matches (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id            INTEGER NOT NULL,
    challenger_id       INTEGER NOT NULL,
    opponent_id         INTEGER NOT NULL,
    challenger_rank     INTEGER NOT NULL,
    opponent_rank       INTEGER NOT NULL,
    status              TEXT    NOT NULL,
    -- pending -> accepted -> submitted -> judged -> approved
    -- or declined / expired / cancelled / void
    origin_channel_id   INTEGER,
    origin_message_id   INTEGER,
    dm_channel_id       INTEGER,
    dm_message_id       INTEGER,
    created_at          INTEGER NOT NULL,
    expires_at          INTEGER,
    accepted_at         INTEGER,
    winner_id           INTEGER,
    loser_id            INTEGER,
    submitted_by        INTEGER,
    submitted_at        INTEGER,
    review_channel_id   INTEGER,
    review_message_id   INTEGER,
    disputed            INTEGER NOT NULL DEFAULT 0,
    dispute_reason      TEXT,
    judge_id            INTEGER,
    judged_at           INTEGER,
    approver_id         INTEGER,
    approved_at         INTEGER,
    reject_reason       TEXT,
    coins_awarded       INTEGER,
    result_channel_id   INTEGER,
    result_message_id   INTEGER,
    reminded_at         INTEGER,          -- deadline reminder sent
    staff_reminded      TEXT,             -- status we already pinged staff about
    -- match rules picked on /challenge
    tier                TEXT,
    ship_class          TEXT,
    ship_cat            TEXT,             -- highest ship category allowed (everything above it too)
    equip_cat           TEXT,             -- highest equipment category allowed
    map                 TEXT,
    best_of             INTEGER,
    tour_name           TEXT,
    rules               TEXT,
    bet                 INTEGER NOT NULL DEFAULT 0,   -- War Coins each player stakes
    bet_held            INTEGER NOT NULL DEFAULT 0,   -- 1 while both stakes are held by the bot
    open_call           INTEGER NOT NULL DEFAULT 0,   -- 1 = open challenge: anyone can ask to take it, the poster picks (opponent_id 0 until then)
    no_coins            INTEGER NOT NULL DEFAULT 0,   -- 1 = ranks more than one apart: ranks move, no coins, no bet
    cancel_req_by       INTEGER,          -- player who pressed "Cancel match"
    cancel_req_at       INTEGER,
    cancel_reason       TEXT,
    cancel_note_channel_id INTEGER,   -- the "an Organizer must confirm" message
    cancel_note_message_id INTEGER,
    cancel_reminded     INTEGER,          -- 1 = Organizers were reminded about the cancel request
    -- private match room
    room_channel_id     INTEGER,
    closed_at           INTEGER,
    closed_by           INTEGER,
    transcript_channel_id INTEGER,
    transcript_message_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_matches_guild_status ON matches (guild_id, status);

CREATE TABLE IF NOT EXISTS match_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    INTEGER NOT NULL,
    guild_id    INTEGER NOT NULL,
    at          INTEGER NOT NULL,
    actor_id    INTEGER,
    event       TEXT    NOT NULL,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_match ON match_events (match_id);

CREATE TABLE IF NOT EXISTS transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    amount          INTEGER NOT NULL,
    balance_after   INTEGER NOT NULL,
    reason          TEXT    NOT NULL,
    ref             TEXT,
    actor_id        INTEGER,
    created_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_user ON transactions (guild_id, user_id);

CREATE TABLE IF NOT EXISTS store_stock (
    guild_id    INTEGER NOT NULL,
    item        TEXT    NOT NULL,
    remaining   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, item)
);

-- people asking to take an open challenge; the poster approves one
CREATE TABLE IF NOT EXISTS match_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id        INTEGER NOT NULL,
    guild_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'pending',   -- pending / approved / rejected / withdrawn / closed
    created_at      INTEGER NOT NULL,
    note_channel_id INTEGER,          -- the request card the poster sees (DM, or the arena channel)
    note_message_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_requests_match ON match_requests (match_id);

CREATE TABLE IF NOT EXISTS orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    item            TEXT    NOT NULL,
    price           INTEGER NOT NULL,
    month           TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'pending',   -- pending / delivered / refunded
    created_at      INTEGER NOT NULL,
    handled_by      INTEGER,
    handled_at      INTEGER,
    channel_id      INTEGER,
    message_id      INTEGER
);

-- Each server's arena logo (square PNG). Discord attachment links expire, so the image itself is kept.
CREATE TABLE IF NOT EXISTS guild_logos (
    guild_id        INTEGER PRIMARY KEY,
    image           BLOB    NOT NULL,
    updated_at      INTEGER NOT NULL
);

-- Servers the bot was removed from: their data is deleted LEFT_GUILD_KEEP_DAYS later.
CREATE TABLE IF NOT EXISTS guild_presence (
    guild_id        INTEGER PRIMARY KEY,
    left_at         INTEGER
);

-- Screenshot reads per server per day (READER_DAILY_LIMIT)
CREATE TABLE IF NOT EXISTS reader_usage (
    guild_id        INTEGER NOT NULL,
    day             TEXT    NOT NULL,
    count           INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, day)
);
"""

_conn: sqlite3.Connection | None = None


def now() -> int:
    return int(time.time())


def connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        folder = os.path.dirname(config.DB_PATH)
        if folder:
            os.makedirs(folder, exist_ok=True)
        _conn = sqlite3.connect(config.DB_PATH, isolation_level=None)  # autocommit; we use explicit BEGIN
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
        _migrate(_conn)
    return _conn


# Columns added after the first release: (table, column, type)
_ADDED_COLUMNS = [
    ("matches", "reminded_at", "INTEGER"),
    ("matches", "staff_reminded", "TEXT"),
    ("players", "clan_tag", "TEXT"),
    ("players", "reg_source", "TEXT"),
    ("matches", "tier", "TEXT"),
    ("matches", "ship_class", "TEXT"),
    ("matches", "ship_cat", "TEXT"),
    ("matches", "equip_cat", "TEXT"),
    ("matches", "map", "TEXT"),
    ("matches", "best_of", "INTEGER"),
    ("matches", "tour_name", "TEXT"),
    ("matches", "rules", "TEXT"),
    ("matches", "bet", "INTEGER NOT NULL DEFAULT 0"),
    ("matches", "bet_held", "INTEGER NOT NULL DEFAULT 0"),
    ("matches", "room_channel_id", "INTEGER"),
    ("matches", "closed_at", "INTEGER"),
    ("matches", "closed_by", "INTEGER"),
    ("matches", "transcript_channel_id", "INTEGER"),
    ("matches", "transcript_message_id", "INTEGER"),
    ("matches", "open_call", "INTEGER NOT NULL DEFAULT 0"),
    ("players", "pending_update", "TEXT"),
    ("matches", "no_coins", "INTEGER NOT NULL DEFAULT 0"),
    ("matches", "cancel_req_by", "INTEGER"),
    ("matches", "cancel_req_at", "INTEGER"),
    ("matches", "cancel_reason", "TEXT"),
    ("players", "bailout_at", "INTEGER"),
    ("players", "daily_at", "INTEGER"),
    ("matches", "cancel_note_channel_id", "INTEGER"),
    ("matches", "cancel_note_message_id", "INTEGER"),
    ("matches", "cancel_reminded", "INTEGER"),
    ("matches", "started_at", "INTEGER"),   # when the match went live (accepted_at resets on a rejected result)
]


def _migrate(c: sqlite3.Connection) -> None:
    """Bring an older database file up to date without losing data."""
    for table, column, kind in _ADDED_COLUMNS:
        existing = {row["name"] for row in c.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    # 'feed' channel was renamed to 'announcements'
    c.execute("UPDATE OR IGNORE guild_settings SET key='ch_announce' WHERE key='ch_feed'")


def conn() -> sqlite3.Connection:
    return connect()


@contextmanager
def transaction():
    """All-or-nothing block. Use for anything touching coins or stock."""
    c = conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


def one(sql: str, params=()) -> sqlite3.Row | None:
    return conn().execute(sql, params).fetchone()


def all_(sql: str, params=()) -> list[sqlite3.Row]:
    return conn().execute(sql, params).fetchall()


def run(sql: str, params=()) -> sqlite3.Cursor:
    return conn().execute(sql, params)


# ---------------------------------------------------------------- settings
def get_setting(guild_id: int, key: str):
    row = one("SELECT value FROM guild_settings WHERE guild_id=? AND key=?", (guild_id, key))
    if row is not None and row["value"] is not None:
        value = row["value"]
        if key in config.DEFAULT_SETTINGS:
            return int(value)
        return value
    return config.DEFAULT_SETTINGS.get(key)


def get_int(guild_id: int, key: str) -> int:
    return int(get_setting(guild_id, key) or 0)


def get_id(guild_id: int, key: str) -> int | None:
    """Role / channel / message ids stored as text."""
    value = get_setting(guild_id, key)
    try:
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


def set_setting(guild_id: int, key: str, value) -> None:
    run(
        "INSERT INTO guild_settings (guild_id, key, value) VALUES (?, ?, ?) "
        "ON CONFLICT(guild_id, key) DO UPDATE SET value=excluded.value",
        (guild_id, key, None if value is None else str(value)),
    )


# ---------------------------------------------------------------- players
def get_player(guild_id: int, user_id: int) -> sqlite3.Row | None:
    return one("SELECT * FROM players WHERE guild_id=? AND user_id=?", (guild_id, user_id))


def get_match(match_id: int) -> sqlite3.Row | None:
    return one("SELECT * FROM matches WHERE id=?", (match_id,))


def add_event(match_id: int, actor_id: int | None, event: str, detail: str | None = None) -> None:
    """One line in a match's timeline (used for transcripts)."""
    row = one("SELECT guild_id FROM matches WHERE id=?", (match_id,))
    if row is None:
        return
    run("INSERT INTO match_events (match_id, guild_id, at, actor_id, event, detail) VALUES (?, ?, ?, ?, ?, ?)",
        (match_id, row["guild_id"], now(), actor_id, event, detail))


FINAL_STATUSES = ("approved", "void", "declined", "expired", "cancelled")


def cleanup(guild_id: int, keep_days: int, current_month: str) -> dict:
    """Delete old rows. Players (coins, rank, record), settings and stock are kept forever;
    the full story of each match lives on in Discord (results channel + HTML transcript).

    Removed after `keep_days`:
      * finished matches whose room was closed (or that never had a room) + their timeline
      * coin history (ledger)
      * delivered / refunded store orders from earlier months (this month's are needed for the limit)
      * rejected registrations
    """
    if keep_days <= 0:
        return {}
    cutoff = now() - keep_days * 86400
    finished = ",".join("?" * len(FINAL_STATUSES))
    old_matches = (
        f"SELECT id FROM matches WHERE guild_id=? AND status IN ({finished}) "
        "AND (closed_at IS NOT NULL OR room_channel_id IS NULL) "
        "AND COALESCE(closed_at, approved_at, judged_at, submitted_at, accepted_at, expires_at, created_at) < ?"
    )
    params = (guild_id, *FINAL_STATUSES, cutoff)
    out = {}
    with transaction() as c:
        out["events"] = c.execute(f"DELETE FROM match_events WHERE match_id IN ({old_matches})", params).rowcount
        c.execute(f"DELETE FROM match_requests WHERE match_id IN ({old_matches})", params)
        out["matches"] = c.execute(f"DELETE FROM matches WHERE id IN ({old_matches})", params).rowcount
        out["coin_history"] = c.execute("DELETE FROM transactions WHERE guild_id=? AND created_at < ?",
                                        (guild_id, cutoff)).rowcount
        out["orders"] = c.execute("DELETE FROM orders WHERE guild_id=? AND status!='pending' AND month!=? "
                                  "AND created_at < ?", (guild_id, current_month, cutoff)).rowcount
        out["rejected_players"] = c.execute("DELETE FROM players WHERE guild_id=? AND status='rejected' "
                                            "AND created_at < ?", (guild_id, cutoff)).rowcount
    return out


# Every table that holds a server's data (guild_id column), for purge_guild
GUILD_TABLES = ["match_events", "match_requests", "transactions", "orders", "store_stock", "matches", "players",
                "guild_logos", "reader_usage", "guild_settings", "guild_presence"]


def mark_left(guild_id: int) -> None:
    run("INSERT INTO guild_presence (guild_id, left_at) VALUES (?, ?) "
        "ON CONFLICT(guild_id) DO UPDATE SET left_at=COALESCE(guild_presence.left_at, excluded.left_at)",
        (guild_id, now()))


def mark_present(guild_id: int) -> None:
    run("DELETE FROM guild_presence WHERE guild_id=?", (guild_id,))


def known_guilds() -> set[int]:
    """Every server that has anything stored."""
    out: set[int] = set()
    for table in GUILD_TABLES:
        out |= {r["guild_id"] for r in all_(f"SELECT DISTINCT guild_id FROM {table}")}
    return out


def purge_guild(guild_id: int) -> dict:
    """Delete everything stored for one server."""
    out = {}
    with transaction() as c:
        for table in GUILD_TABLES:
            out[table] = c.execute(f"DELETE FROM {table} WHERE guild_id=?", (guild_id,)).rowcount
    return out


def purge_left_guilds(keep_days: int) -> list[int]:
    """Delete the data of servers the bot left more than `keep_days` ago."""
    cutoff = now() - keep_days * 86400
    gone = [r["guild_id"] for r in all_("SELECT guild_id FROM guild_presence WHERE left_at IS NOT NULL AND left_at < ?",
                                        (cutoff,))]
    for gid in gone:
        purge_guild(gid)
    return gone


def vacuum() -> None:
    """Give the space from deleted rows back to the disk."""
    conn().execute("VACUUM")


def backup(dest_path: str) -> str:
    """Safe online copy of the database file."""
    folder = os.path.dirname(dest_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    target = sqlite3.connect(dest_path)
    with target:
        conn().backup(target)
    target.close()
    return dest_path
