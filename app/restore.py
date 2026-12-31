#!/usr/bin/env python3
"""Restore PT Tracker from a backup snapshot (the pt.db file that backup.py / the app makes).

    restore.py --from /path/to/pt.db            show what's in the backup (changes nothing)
    restore.py --from /path/to/pt.db --yes      replace the current data with it

Before replacing anything, a copy of the current database is saved in <db folder>/restore-points/
(the 5 newest are always kept, plus anything from the last 30 days), so a restore can always be undone. The data is written *into* the existing
database file, so file ownership and permissions stay as they are and the running app keeps working.

Also imported by the web app, which uses inspect() and apply() for its restore page."""
import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import exports  # noqa: E402
from schema import COLORS, SCHEMA_VERSION, migrate  # noqa: E402

DEFAULT_DB = os.environ.get("PT_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "pt.db"))
KEEP_RESTORE_POINTS = 5   # always keep at least this many
KEEP_RESTORE_DAYS = 30    # ...and everything newer than this

POINT_NAME = re.compile(r"pt-before-restore-(\d{8})-(\d{6})-(\d{6})\.db")
MAX_POINTS_LISTED = 20

REQUIRED_COLUMNS = {
    "body_parts": {"id", "name", "color", "position"},
    "exercises": {"id", "name", "sets", "reps", "reps_max", "hold_seconds", "duration_seconds",
                  "per_side", "weight_lbs", "notes", "archived"},
    "exercise_parts": {"exercise_id", "part_id"},
    "playlists": {"id", "name"},
    "playlist_items": {"id", "playlist_id", "exercise_id", "position"},
    "history": {"id", "log_date", "exercise_id", "exercise_name", "sets_done", "parts", "playlist_name", "logged_at"},
    "settings": {"key", "value"},
}
# Version 1 backups have none of these tables. If a backup does have one, it has to be the real thing.
PROFILE_COLUMNS = {
    "profiles": {"id", "name", "password_hash", "is_admin", "weekly_goal", "created_at"},
    "sessions": {"token_hash", "profile_id", "last_seen"},
    "login_failures": {"profile_id", "failures", "locked_until"},
}


class RestoreError(Exception):
    """A problem with the backup file, worded for the person who picked it."""


def inspect(path):
    """Check that `path` is a usable backup and summarise it. Never modifies the file."""
    try:
        with open(path, "rb") as f:
            magic = f.read(16)
    except OSError as e:
        raise RestoreError(f"Can't read that file: {e.strerror or e}.")
    if magic != b"SQLite format 3\x00":
        raise RestoreError("That isn't a PT Tracker backup. Choose the pt.db file from a backup.")

    # immutable=1: read the file as-is, never create journal files next to it
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestoreError("That backup file is damaged (it failed SQLite's integrity check).")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        except sqlite3.DatabaseError:
            raise RestoreError("That file isn't a readable database.")
        for table, needed in REQUIRED_COLUMNS.items():
            if table not in tables:
                raise RestoreError(f'That database isn\'t a PT Tracker backup (no "{table}" table).')
            have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if not needed <= have:
                raise RestoreError(f'That backup has an unexpected layout ("{table}" is missing '
                                   f'{", ".join(sorted(needed - have))}).')
        for table, needed in PROFILE_COLUMNS.items():
            if table in tables and not needed <= {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
                raise RestoreError(f'That backup has an unexpected layout ("{table}" is not the one this version uses).')
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RestoreError("That backup was made by a newer version of PT Tracker. Update the app first.")
        _check_values(conn)
        one = lambda sql: conn.execute(sql).fetchone()[0]
        first, last = conn.execute("SELECT MIN(log_date), MAX(log_date) FROM history").fetchone()
        return {
            "exercises": one("SELECT COUNT(*) FROM exercises WHERE archived = 0"),
            "playlists": one("SELECT COUNT(*) FROM playlists"),
            "body_parts": one("SELECT COUNT(*) FROM body_parts"),
            "history_entries": one("SELECT COUNT(*) FROM history"),
            "history_days": one("SELECT COUNT(DISTINCT log_date) FROM history"),
            "first_day": first,
            "last_day": last,
            # a version 1 backup has no profiles; restoring it makes one
            "profiles": one("SELECT COUNT(*) FROM profiles") if "profiles" in tables else 0,
            "password_profiles": one("SELECT COUNT(*) FROM profiles WHERE password_hash IS NOT NULL") if "profiles" in tables else 0,
        }
    finally:
        conn.close()


# SQLite lets any column hold any type. These must be numbers, or the pages could be made to show (or break on) text.
NUMBER_COLUMNS = {
    "body_parts": ["id", "position"],
    "exercises": ["id", "sets", "reps", "reps_max", "hold_seconds", "duration_seconds", "per_side", "weight_lbs", "archived"],
    "exercise_parts": ["exercise_id", "part_id"],
    "playlists": ["id"],
    "playlist_items": ["id", "playlist_id", "exercise_id", "position"],
    "history": ["id", "exercise_id", "sets_done"],
    "profiles": ["id", "is_admin", "weekly_goal"],
}


def _check_values(conn):
    """The table layout is right; now make sure the *values* are ones the app can safely show.
    A hand-edited or damaged backup must not be able to break the pages (or inject markup via a colour)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger', 'view') LIMIT 1").fetchone():
        raise RestoreError("That backup contains triggers or views, which PT Tracker never makes, so it can't be restored safely.")
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table, columns in NUMBER_COLUMNS.items():
        if table not in have:
            continue
        for column in columns:
            if conn.execute(f"SELECT 1 FROM {table} WHERE typeof({column}) NOT IN ('integer', 'real', 'null') LIMIT 1").fetchone():
                raise RestoreError(f'That backup has text where a number belongs ("{table}", "{column}"), so it can\'t be restored safely.')
    for (color,) in conn.execute("SELECT color FROM body_parts"):
        if color not in COLORS:
            raise RestoreError("That backup has a body part with an unknown color, so it can't be restored safely.")
    for entry_id, day, parts in conn.execute("SELECT id, log_date, parts FROM history"):
        try:
            if dt.date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except (TypeError, ValueError):
            raise RestoreError(f"That backup has a history entry with an invalid date ({day!r}), so it can't be restored.")
        try:
            items = json.loads(parts)
            valid = isinstance(items, list) and all(
                isinstance(i, dict) and isinstance(i.get("name"), str) and i.get("color") in COLORS for i in items)
        except (TypeError, ValueError):
            valid = False
        if not valid:
            raise RestoreError(f"That backup has a history entry (number {entry_id}) with damaged body part data, "
                               "so it can't be restored.")


def describe(s):
    text = f'{s["exercises"]} exercises, {s["playlists"]} playlists, {s["history_entries"]} history entries'
    if s["first_day"]:
        text += f' on {s["history_days"]} days ({s["first_day"]} to {s["last_day"]})'
    if s.get("profiles", 0) > 1:
        text += f' for {s["profiles"]} profiles'
    return text


def _match_owner(path, like_dir):
    """When this runs as root (for example through `pct exec`), files it creates would be root-owned and the
    app's own service user could no longer write them. Give them the same owner as the data folder."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        st = os.stat(like_dir)
        os.chown(path, st.st_uid, st.st_gid)
    except OSError:
        pass


def _prune(folder, keep_path):
    """Delete old restore points, but never the newest few, never anything recent, and never the file
    that was just restored from (people undo by restoring a restore point)."""
    points = sorted(f for f in os.listdir(folder) if f.startswith("pt-before-restore-") and f.endswith(".db"))
    protected = set(points[-KEEP_RESTORE_POINTS:])
    cutoff = time.time() - KEEP_RESTORE_DAYS * 86400
    keep = os.path.normcase(os.path.abspath(keep_path))
    for name in points:
        full = os.path.join(folder, name)
        if name in protected or os.path.normcase(os.path.abspath(full)) == keep or os.path.getmtime(full) > cutoff:
            continue
        os.remove(full)


def save_restore_point(db_path, prune=True):
    """Copy the current database into restore-points/ (so a restore or a deleted profile can be undone) and return
    the path. Older copies are pruned as before, except that a restore does that itself once it has succeeded
    (the file it restores from may be one of the old ones)."""
    data_dir = os.path.dirname(os.path.abspath(db_path))
    folder = os.path.join(data_dir, "restore-points")
    os.makedirs(folder, exist_ok=True)
    _match_owner(folder, data_dir)
    path = os.path.join(folder, f"pt-before-restore-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.db")
    exports.snapshot(db_path, path)
    _match_owner(path, data_dir)
    if prune:
        _prune(folder, keep_path=path)
    return path


def _prepare(conn):
    """Make a copy of a backup ready to go live: current layout, nobody signed in, no leftover wrong-password waits."""
    migrate(conn)  # an older backup (no profiles yet) is upgraded; this also gives unowned history to the admin
    # Without this flag the app would re-add the starter exercises on its next start.
    conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('seeded', '1')")
    # Nobody stays signed in across a restore: the people (and their ids) may be different now.
    conn.execute("DELETE FROM sessions")
    conn.execute("DELETE FROM login_failures")
    conn.commit()


def _deadline(seconds):
    """A progress callback that gives up. sqlite3's backup() retries forever while the database is locked."""
    end = time.monotonic() + seconds
    def check(status, remaining, total):
        if time.monotonic() > end:
            raise RestoreError("The database was busy, so the restore was stopped before it changed anything. Try again.")
    return check


def apply(db_path, backup_path):
    """Replace the data in `db_path` with the contents of `backup_path`. Returns a result dict."""
    summary = inspect(backup_path)  # refuse bad files before touching anything

    data_dir = os.path.dirname(os.path.abspath(db_path))
    created_db = not os.path.isfile(db_path)
    os.makedirs(data_dir, exist_ok=True)
    safety = None if created_db else save_restore_point(db_path, prune=False)

    # Get the backup ready in a scratch copy first, and only copy it over the live database once it is finished and
    # checked, so a problem in this step can never leave the live data half restored. SQLite's backup API copies
    # page by page inside one transaction on the destination: if it fails part-way, the live database is rolled
    # back and left as it was. Writing *into* the existing file keeps its owner and permissions.
    fd, scratch = tempfile.mkstemp(prefix="restore-", suffix=".db", dir=data_dir)
    os.close(fd)
    try:
        src = sqlite3.connect(f"file:{backup_path}?mode=ro&immutable=1", uri=True)
        work = sqlite3.connect(scratch)
        try:
            src.backup(work)
            _prepare(work)
            if work.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestoreError("The backup failed its integrity check after it was upgraded, so nothing was changed.")
        except sqlite3.Error as e:
            raise RestoreError(f"That backup couldn't be prepared ({e}), so nothing was changed.")
        finally:
            src.close()
            work.close()
        ready = sqlite3.connect(f"file:{scratch}?mode=ro", uri=True)
        dst = sqlite3.connect(db_path)
        try:
            ready.backup(dst, progress=_deadline(30))
            dst.commit()
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestoreError("The restored database failed its integrity check. Your previous data is saved at "
                                   f"{safety or 'n/a'}.")
        except sqlite3.Error as e:
            raise RestoreError(f"The restore didn't work ({e}). Your data was left as it was.")
        finally:
            ready.close()
            dst.close()
    finally:
        for leftover in (scratch, scratch + "-journal"):
            try:
                os.remove(leftover)
            except OSError:
                pass
    if created_db:
        _match_owner(db_path, data_dir)
    if safety:
        _prune(os.path.dirname(safety), keep_path=backup_path)  # only after a successful restore
    return {"restored": summary, "restore_point": os.path.basename(safety) if safety else None}


def points_folder(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "restore-points")


def list_points(db_path):
    """Earlier versions the person can go back to, newest first. A file that fails the usual checks is left out."""
    folder = points_folder(db_path)
    try:
        names = sorted((n for n in os.listdir(folder) if POINT_NAME.fullmatch(n)), reverse=True)
    except OSError:
        return []
    out = []
    for name in names[:MAX_POINTS_LISTED]:
        try:
            summary = inspect(os.path.join(folder, name))
            saved = dt.datetime.strptime(name[len("pt-before-restore-"):-len(".db")], "%Y%m%d-%H%M%S-%f")
        except (RestoreError, ValueError, sqlite3.Error):
            continue
        out.append({"name": name, "saved_at": saved.timestamp(), "summary": summary, "text": describe(summary)})
    return out


def point_path(db_path, name):
    """The full path of a restore point, only for a name this app made (no folders, no tricks)."""
    if not isinstance(name, str) or not POINT_NAME.fullmatch(name):
        raise RestoreError("That earlier version isn't available.")
    path = os.path.join(points_folder(db_path), name)
    if not os.path.isfile(path):
        raise RestoreError("That earlier version isn't there any more. Reload the page to see what's left.")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", required=True, help="the pt.db backup file, or a backup folder containing pt.db")
    ap.add_argument("--db", default=DEFAULT_DB, help="live database to replace (default: $PT_DB or app/data/pt.db)")
    ap.add_argument("--yes", action="store_true", help="actually restore (without it, only shows what's in the backup)")
    args = ap.parse_args()

    source = os.path.join(args.source, "pt.db") if os.path.isdir(args.source) else args.source
    try:
        info = inspect(source)
        print(f"Backup:  {source}\nContains: {describe(info)}")
        if os.path.isfile(args.db):
            cur = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
            try:
                now = cur.execute("SELECT (SELECT COUNT(*) FROM exercises WHERE archived = 0), "
                                  "(SELECT COUNT(*) FROM history)").fetchone()
            except sqlite3.DatabaseError:
                now = ("?", "?")  # e.g. an old-layout database; the restore replaces it anyway
            finally:
                cur.close()
            print(f"Current: {now[0]} exercises, {now[1]} history entries in {args.db}")
        else:
            print(f"Current: no database at {args.db} (a new one will be created)")
        if not args.yes:
            print("\nNothing changed. Add --yes to replace the current data with this backup.")
            return
        result = apply(args.db, source)
    except RestoreError as e:
        sys.exit(f"error: {e}")
    print(f"\nRestored. Previous data saved as restore-points/{result['restore_point']}" if result["restore_point"]
          else "\nRestored into a new database.")


if __name__ == "__main__":
    main()
