#!/usr/bin/env python3
"""Write a backup of PT Tracker into a directory:

    pt.db           consistent snapshot of the database (SQLite online backup)
    history.csv     your workout history, for spreadsheets and other experiments (the pt.db file is the real backup)

Usage: backup.py --db /var/lib/pt-tracker/pt.db --out /some/dir
Safe to run while the app is running. Never creates or modifies the live database."""
import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exports  # noqa: E402

DEFAULT_DB = os.environ.get("PT_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "pt.db"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB, help="path to pt.db (default: $PT_DB or app/data/pt.db)")
    ap.add_argument("--out", required=True, help="directory to write into (created if missing)")
    args = ap.parse_args()

    if not os.path.isfile(args.db):
        sys.exit(f"error: database not found: {args.db}")
    os.makedirs(args.out, exist_ok=True)

    exports.snapshot(args.db, os.path.join(args.out, "pt.db"))
    # Read the CSV from the snapshot so both files describe the same moment.
    snap = sqlite3.connect(os.path.join(args.out, "pt.db"))
    try:
        try:
            with open(os.path.join(args.out, "history.csv"), "w", encoding="utf-8-sig", newline="") as f:
                f.write(exports.history_csv(snap))
        except Exception as e:  # noqa: BLE001  the pt.db snapshot above is the real backup
            print(f"warning: could not write history.csv ({e}); pt.db was saved", file=sys.stderr)
    finally:
        snap.close()
    print(f"backup written to {args.out}")


if __name__ == "__main__":
    main()
