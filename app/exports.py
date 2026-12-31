"""History CSV export and consistent SQLite snapshots.

Kept separate from app.py so the backup command can use it without importing the web app
(importing app.py would create/seed a database as a side effect)."""
import csv
import io
import json
import sqlite3

HISTORY_COLUMNS = ["date", "exercise", "sets_completed", "body_parts", "playlist", "logged_at"]


def _text(value):
    """Spreadsheet apps run cells starting with = + - @ as formulas. Prefix those with a quote."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv(columns, rows):
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(columns)
    w.writerows(rows)
    return buf.getvalue()


def _part_names(raw):
    try:
        return "; ".join(p["name"] for p in json.loads(raw or "[]"))
    except (TypeError, ValueError, KeyError):
        return ""


def history_csv(conn, profile_id=None):
    """One profile's history (the app always passes one), or everything when profile_id is None."""
    conn.row_factory = sqlite3.Row
    rows = []
    sql, args = "SELECT * FROM history ORDER BY log_date, id", ()
    if profile_id is not None:
        sql, args = "SELECT * FROM history WHERE profile_id = ? ORDER BY log_date, id", (profile_id,)
    for h in conn.execute(sql, args):
        body = _part_names(h["parts"])
        rows.append([h["log_date"], _text(h["exercise_name"]), h["sets_done"], _text(body),
                     _text(h["playlist_name"]), h["logged_at"]])
    return _csv(HISTORY_COLUMNS, rows)


def snapshot(db_path, dest_path):
    """Copy a live database safely using SQLite's online backup API (never a raw file copy).
    Opens the source read-only, so it can't create or change anything."""
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(dest_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
