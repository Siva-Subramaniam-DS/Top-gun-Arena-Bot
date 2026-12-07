"""Look inside the arena database from a terminal.

    python tools/view_db.py                          # list tables + row counts (data/arena.db)
    python tools/view_db.py players                  # show a table
    python tools/view_db.py matches --limit 50
    python tools/view_db.py --db demo/arena_demo.db players
    python tools/view_db.py --sql "SELECT user_id, coins FROM players ORDER BY coins DESC"

Opens the file read-only, so it is safe to run while the bot is running.
"""
import argparse
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def show(rows, headers, max_width=28):
    if not rows:
        print("(no rows)")
        return
    cells = [[("" if v is None else str(v)).replace("\n", " ") for v in r] for r in rows]
    cells = [[c if len(c) <= max_width else c[: max_width - 1] + "…" for c in r] for r in cells]
    widths = [max(len(h), *(len(r[i]) for r in cells)) for i, h in enumerate(headers)]
    print(" | ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("-+-".join("-" * w for w in widths))
    for r in cells:
        print(" | ".join(c.ljust(w) for c, w in zip(r, widths)))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="View the Topgun Arena SQLite database")
    ap.add_argument("table", nargs="?", help="table to show")
    ap.add_argument("--db", default=os.path.join(ROOT, "data", "arena.db"), help="database file")
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--sql", help="run your own SELECT")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        sys.exit(f"No database at {args.db}. Run the bot once, or build the demo: python tools/make_demo_db.py")
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)

    if args.sql:
        cur = con.execute(args.sql)
        show(cur.fetchall(), [d[0] for d in cur.description])
        return
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    if not args.table:
        print(f"Database: {args.db}\n")
        show([(t, con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in tables], ["table", "rows"])
        print("\nShow one:  python tools/view_db.py <table>")
        return
    if args.table not in tables:
        sys.exit(f"Unknown table '{args.table}'. Tables: {', '.join(tables)}")
    order = "rowid DESC" if args.table in ("matches", "match_events", "transactions", "orders") else "rowid"
    cur = con.execute(f"SELECT * FROM {args.table} ORDER BY {order} LIMIT ?", (args.limit,))
    show(cur.fetchall(), [d[0] for d in cur.description])


if __name__ == "__main__":
    main()
