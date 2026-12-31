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
    """One profile's history (the app always passes one), or everyone's when profile_id is None. The everyone
    version, which backup.py writes, adds a last column saying whose each row is."""
    conn.row_factory = sqlite3.Row
    columns, rows = list(HISTORY_COLUMNS), []
    if profile_id is not None:
        sql, args = "SELECT * FROM history WHERE profile_id = ? ORDER BY log_date, id", (profile_id,)
    else:
        has_profiles = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'profiles'").fetchone()
        if has_profiles:  # a database from before profiles has no owners to name
            columns.append("profile")
            sql = ("SELECT h.*, p.name AS profile_name FROM history h LEFT JOIN profiles p ON p.id = h.profile_id "
                   "ORDER BY h.log_date, h.id")
        else:
            sql = "SELECT * FROM history ORDER BY log_date, id"
        args = ()
    for h in conn.execute(sql, args):
        body = _part_names(h["parts"])
        row = [h["log_date"], _text(h["exercise_name"]), h["sets_done"], _text(body),
               _text(h["playlist_name"]), h["logged_at"]]
        if len(columns) > len(HISTORY_COLUMNS):
            row.append(_text(h["profile_name"]))
        rows.append(row)
    return _csv(columns, rows)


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
