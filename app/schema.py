"""Database schema and migrations, shared by the web app and the restore command."""
import sqlite3
import time

# Bump when the layout changes in a way old backups need migrating for, and teach migrate() the step.
#   1: exercises, playlists, history, settings (one person, no profiles)
#   2: profiles, sessions, login_failures; exercises and playlists can be shared or personal; history belongs to a profile
#   3: skips (exercises skipped in the workout screen, so Today can show an X)
SCHEMA_VERSION = 3

# The only body-part colours the app will draw. Anything else (e.g. from a hand-edited backup) is rejected.
COLORS = ["blue", "red", "yellow", "green", "black", "orange", "purple", "teal", "pink"]

# The current layout. A brand-new database gets exactly this; an older one is brought up to it by migrate().
# (Indexes on columns that an older database may not have yet are created in migrate(), after the columns exist.)
SCHEMA = """
CREATE TABLE IF NOT EXISTS body_parts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT 'blue',
    position INTEGER NOT NULL DEFAULT 0
);
-- Everyone who uses the app. A profile with no password_hash can be opened with one tap.
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT,
    is_admin INTEGER NOT NULL DEFAULT 0,
    weekly_goal INTEGER NOT NULL DEFAULT 4,
    created_at TEXT NOT NULL
);
-- One row per signed-in browser. Only a hash of the cookie's token is stored.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL
);
-- Wrong-password counter, so guessing a password slows down.
CREATE TABLE IF NOT EXISTS login_failures (
    profile_id INTEGER PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    failures INTEGER NOT NULL,
    locked_until REAL NOT NULL DEFAULT 0
);
-- shared = 1: everyone can see and use it. shared = 0: only created_by can. created_by NULL: a starter item (admin edits).
CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    sets INTEGER,
    reps INTEGER,
    reps_max INTEGER,
    hold_seconds INTEGER,
    duration_seconds INTEGER,
    per_side INTEGER NOT NULL DEFAULT 0,
    weight_lbs REAL,
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    shared INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES profiles(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS exercise_parts (
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    part_id INTEGER NOT NULL REFERENCES body_parts(id) ON DELETE CASCADE,
    PRIMARY KEY (exercise_id, part_id)
);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    shared INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES profiles(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS playlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    position INTEGER NOT NULL
);
-- Workout history. `parts` is a JSON snapshot of the exercise's body parts at log time,
-- so renaming or deleting a body part later never rewrites the past.
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    log_date TEXT NOT NULL,
    exercise_id INTEGER,
    exercise_name TEXT NOT NULL,
    sets_done INTEGER NOT NULL,
    parts TEXT NOT NULL DEFAULT '[]',
    playlist_name TEXT,
    logged_at TEXT NOT NULL,
    profile_id INTEGER REFERENCES profiles(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_history_date ON history(log_date);
-- An exercise skipped in the workout screen, so Today can draw an X in its box. Not history: it doesn't count as a workout day,
-- and it is removed when that exercise is logged on that day. Old rows are cleared as new ones are added.
CREATE TABLE IF NOT EXISTS skips (
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    log_date TEXT NOT NULL,
    exercise_id INTEGER NOT NULL,
    PRIMARY KEY (profile_id, log_date, exercise_id)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- One row per workout the phone has saved. A retry or double tap re-sends the same id and is ignored.
CREATE TABLE IF NOT EXISTS saved_workouts (
    id TEXT PRIMARY KEY,
    saved_at TEXT NOT NULL
);
"""

# Columns that version 1 databases don't have yet: (table, column, definition)
_V2_COLUMNS = [
    ("exercises", "shared", "INTEGER NOT NULL DEFAULT 1"),
    ("exercises", "created_by", "INTEGER REFERENCES profiles(id) ON DELETE SET NULL"),
    ("playlists", "shared", "INTEGER NOT NULL DEFAULT 1"),
    ("playlists", "created_by", "INTEGER REFERENCES profiles(id) ON DELETE SET NULL"),
    ("history", "profile_id", "INTEGER REFERENCES profiles(id) ON DELETE CASCADE"),
]

DEFAULT_PROFILE_NAME = "Me"
DEFAULT_WEEKLY_GOAL = 4


def _statements(sql):
    """Split a script into single statements, so they can all run inside one transaction
    (executescript() would commit first)."""
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                yield buf
            buf = ""
    if buf.strip():
        yield buf


def _columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _goal_from_settings(conn):
    r = conn.execute("SELECT value FROM settings WHERE key = 'weekly_goal'").fetchone()
    try:
        goal = int(r[0]) if r else DEFAULT_WEEKLY_GOAL
    except (TypeError, ValueError):
        goal = DEFAULT_WEEKLY_GOAL
    return goal if 1 <= goal <= 7 else DEFAULT_WEEKLY_GOAL


def ensure_profiles(conn):
    """The app always needs at least one profile and at least one admin. Called inside migrate()."""
    n = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
    if n == 0:
        conn.execute(
            "INSERT INTO profiles (name, is_admin, weekly_goal, created_at) VALUES (?, 1, ?, ?)",
            (DEFAULT_PROFILE_NAME, _goal_from_settings(conn), time.strftime("%Y-%m-%dT%H:%M:%S")),
        )
    elif not conn.execute("SELECT 1 FROM profiles WHERE is_admin = 1").fetchone():
        conn.execute("UPDATE profiles SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM profiles)")
    return conn.execute("SELECT id FROM profiles WHERE is_admin = 1 ORDER BY id LIMIT 1").fetchone()[0]


def migrate(conn):
    """Bring any database (new, version 1, or current) up to SCHEMA_VERSION. Safe to call on every start and
    safe if several processes do it at once: the work happens in one transaction that takes the write lock first
    and re-reads the version inside it.

    A version 1 database becomes: one admin profile ("Me") that owns all the history and the weekly goal, and
    every existing exercise and playlist shared with everyone (and created by that profile, so it can edit them)."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for stmt in _statements(SCHEMA):
            conn.execute(stmt)
        for table, column, definition in _V2_COLUMNS:
            if column not in _columns(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_history_profile ON history(profile_id, log_date)")
        admin_id = ensure_profiles(conn)
        # History always has an owner, so this runs every time: the 0.1.0 code writes history without one if it is put
        # back for a while and then upgraded again, and a database edited by hand can point at a profile that is gone.
        conn.execute("UPDATE history SET profile_id = ? WHERE profile_id IS NULL "
                     "OR profile_id NOT IN (SELECT id FROM profiles)", (admin_id,))
        if version < 2:
            # Only on the way up: later, exercises and playlists without an owner are starter items and must stay so.
            conn.execute("UPDATE exercises SET created_by = ? WHERE created_by IS NULL", (admin_id,))
            conn.execute("UPDATE playlists SET created_by = ? WHERE created_by IS NULL", (admin_id,))
        if version != SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
