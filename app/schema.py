"""Database schema, shared by the web app and the restore command."""

# Bump when the layout changes in a way old backups need migrating for.
SCHEMA_VERSION = 1

# The only body-part colours the app will draw. Anything else (e.g. from a hand-edited backup) is rejected.
COLORS = ["blue", "red", "yellow", "green", "black", "orange", "purple", "teal", "pink"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS body_parts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT 'blue',
    position INTEGER NOT NULL DEFAULT 0
);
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
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS exercise_parts (
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    part_id INTEGER NOT NULL REFERENCES body_parts(id) ON DELETE CASCADE,
    PRIMARY KEY (exercise_id, part_id)
);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL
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
    logged_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_date ON history(log_date);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- One row per workout the phone has saved. A retry or double tap re-sends the same id and is ignored.
CREATE TABLE IF NOT EXISTS saved_workouts (
    id TEXT PRIMARY KEY,
    saved_at TEXT NOT NULL
);
"""
