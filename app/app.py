import datetime as dt
import json
import os
import sqlite3
import tempfile
from urllib.parse import urlparse

from flask import Flask, Response, g, jsonify, request, send_from_directory

import exports
import restore
from schema import COLORS, SCHEMA, SCHEMA_VERSION

VERSION = "0.1.0"
BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("PT_DB", os.path.join(BASE, "data", "pt.db"))
# Starter data, loaded once on the first start. PT_SEED_DIR points at a different folder (the tests use their own).
SEED_DIR = os.environ.get("PT_SEED_DIR") or BASE
EXERCISES_JSON = os.path.join(SEED_DIR, "exercises.json")
SEED_PARTS_JSON = os.path.join(SEED_DIR, "seed_body_parts.json")
SEED_PLAYLISTS_JSON = os.path.join(SEED_DIR, "seed_playlists.json")  # optional

DATA_DIR = os.path.dirname(DB_PATH)

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # restore uploads; a real backup is well under 1 MB


# Extra hostnames (host[:port]) allowed to send writes, e.g. a reverse proxy that rewrites the Host header.
app.config["ALLOWED_HOSTS"] = {h.strip().lower() for h in os.environ.get("PT_ALLOWED_HOSTS", "").split(",") if h.strip()}


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="That file is too large to be a PT Tracker backup."), 413


@app.before_request
def refuse_cross_site_writes():
    """The app has no login, so without this any web page open in a browser on the same network could
    send it writes (including a restore upload). Browsers label such requests; refuse them.
    Reads are untouched, and so are non-browser clients (curl, scripts), which send neither header."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        # "same-site" includes other ports on the same machine, so it is not good enough
        return None if site in ("same-origin", "none") else (jsonify(error="Cross-site request blocked."), 403)
    origin = request.headers.get("Origin")  # older browsers: compare the Origin to the page's own host
    if origin is None:
        return None
    host = urlparse(origin).netloc.lower()
    if host == request.host.lower() or host in app.config["ALLOWED_HOSTS"]:
        return None
    return jsonify(error="Cross-site request blocked."), 403

# (schema lives in schema.py so restore.py can use it without importing the web app)


# ---------- database ----------
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def seed_if_first_run(conn):
    """Load the starter exercises, body parts and playlists once. A flag in settings stops it re-seeding later,
    even if you delete every exercise."""
    # Take the write lock *before* checking the flag. Two gunicorn workers start at once on a new database;
    # without this both see "not seeded" and the second one crashes on the duplicate body part names.
    conn.execute("BEGIN IMMEDIATE")
    try:
        _seed(conn)
    except BaseException:
        conn.rollback()
        raise


def _seed(conn):
    if conn.execute("SELECT 1 FROM settings WHERE key = 'seeded'").fetchone():
        conn.rollback()
        return
    with open(SEED_PARTS_JSON, encoding="utf-8") as f:
        seed_parts = json.load(f)
    with open(EXERCISES_JSON, encoding="utf-8") as f:
        exercises = json.load(f)

    playlists = []
    if os.path.isfile(SEED_PLAYLISTS_JSON):
        with open(SEED_PLAYLISTS_JSON, encoding="utf-8") as f:
            playlists = json.load(f)

    part_ids = {}
    for pos, part in enumerate(seed_parts["parts"]):
        cur = conn.execute(
            "INSERT INTO body_parts (name, color, position) VALUES (?,?,?)", (part["name"], part["color"], pos)
        )
        part_ids[part["name"]] = cur.lastrowid

    exercise_ids = {}
    for ex in exercises:
        cur = conn.execute(
            """INSERT INTO exercises (name, sets, reps, reps_max, hold_seconds, duration_seconds,
                                      per_side, weight_lbs, notes) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                ex["name"], ex["sets"], ex["reps"], ex["reps_max"], ex["hold_seconds"],
                ex["duration_seconds"], 1 if ex["per_side"] else 0, ex["weight_lbs"], ex["notes"],
            ),
        )
        exercise_ids[ex["name"]] = cur.lastrowid
        for part_name in seed_parts["exercise_parts"].get(ex["name"], []):
            conn.execute(
                "INSERT INTO exercise_parts (exercise_id, part_id) VALUES (?,?)", (cur.lastrowid, part_ids[part_name])
            )

    # sample playlists, in the same transaction, so a first start either has everything or nothing
    for playlist in playlists:
        cur = conn.execute("INSERT INTO playlists (name) VALUES (?)", (playlist["name"],))
        for pos, name in enumerate(playlist["exercises"]):
            if name not in exercise_ids:
                raise ValueError(f'seed_playlists.json: playlist "{playlist["name"]}" lists "{name}", which is not in exercises.json')
            conn.execute(
                "INSERT INTO playlist_items (playlist_id, exercise_id, position) VALUES (?,?,?)",
                (cur.lastrowid, exercise_ids[name], pos),
            )
    conn.execute("INSERT INTO settings (key, value) VALUES ('seeded', '1')")
    conn.commit()


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = connect()
    conn.executescript(SCHEMA)
    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    seed_if_first_run(conn)
    conn.close()


init_db()


# ---------- helpers ----------
def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def num(value, lo=0, hi=100000, kind=int):
    """Blank or invalid input becomes None; otherwise a clamped number."""
    if value is None or str(value).strip() == "":
        return None
    try:
        n = kind(value)
    except (TypeError, ValueError):
        return None
    n = max(lo, min(hi, n))
    return int(n) if kind is float and float(n).is_integer() else n


def body_part_map():
    return {r["id"]: dict(r) for r in db().execute("SELECT * FROM body_parts ORDER BY position, id")}


def parts_for(exercise_ids):
    out = {i: [] for i in exercise_ids}
    for r in db().execute("SELECT exercise_id, part_id FROM exercise_parts ORDER BY part_id"):
        if r["exercise_id"] in out:
            out[r["exercise_id"]].append(r["part_id"])
    return out


def with_parts(exercise_rows):
    pm = parts_for([e["id"] for e in exercise_rows])
    for e in exercise_rows:
        e["per_side"] = bool(e["per_side"])
        e["parts"] = pm.get(e["id"], [])
    return exercise_rows


# ---------- pages ----------
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/manifest.webmanifest")
def manifest():
    return send_from_directory(app.static_folder, "manifest.webmanifest", mimetype="application/manifest+json")


# ---------- body parts ----------
def clean_color(value):
    return value if value in COLORS else "blue"


@app.get("/api/body_parts")
def list_body_parts():
    cur = db().execute(
        """SELECT b.*, (SELECT COUNT(*) FROM exercise_parts ep JOIN exercises e ON e.id = ep.exercise_id
                        WHERE ep.part_id = b.id AND e.archived = 0) AS exercise_count
           FROM body_parts b ORDER BY position, id"""
    )
    return jsonify({"parts": rows(cur), "colors": COLORS})


@app.post("/api/body_parts")
def create_body_part():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()[:40]
    if not name:
        return jsonify(error="Enter a name for the body part."), 400
    nxt = db().execute("SELECT COALESCE(MAX(position), -1) + 1 FROM body_parts").fetchone()[0]
    try:
        cur = db().execute(
            "INSERT INTO body_parts (name, color, position) VALUES (?,?,?)", (name, clean_color(data.get("color")), nxt)
        )
    except sqlite3.IntegrityError:
        return jsonify(error=f'"{name}" already exists.'), 400
    db().commit()
    return jsonify(id=cur.lastrowid), 201


@app.put("/api/body_parts/<int:pid>")
def update_body_part(pid):
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()[:40]
    if not name:
        return jsonify(error="Enter a name for the body part."), 400
    try:
        db().execute("UPDATE body_parts SET name = ?, color = ? WHERE id = ?", (name, clean_color(data.get("color")), pid))
    except sqlite3.IntegrityError:
        return jsonify(error=f'"{name}" already exists.'), 400
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/body_parts/<int:pid>")
def delete_body_part(pid):
    db().execute("DELETE FROM body_parts WHERE id = ?", (pid,))
    db().commit()
    return jsonify(ok=True)


# ---------- exercises ----------
def exercise_fields(data):
    name = (data.get("name") or "").strip()
    if not name:
        return None
    return (
        name[:120],
        num(data.get("sets"), 1, 99),
        num(data.get("reps"), 0, 999),
        num(data.get("reps_max"), 0, 999),
        num(data.get("hold_seconds"), 1, 3600),
        num(data.get("duration_seconds"), 1, 3600),
        1 if data.get("per_side") else 0,
        num(data.get("weight_lbs"), 0, 2000, float),
        (data.get("notes") or "")[:2000],
    )


def save_exercise_parts(eid, part_ids):
    valid = set(body_part_map())
    db().execute("DELETE FROM exercise_parts WHERE exercise_id = ?", (eid,))
    for pid in {int(p) for p in (part_ids or []) if str(p).isdigit()} & valid:
        db().execute("INSERT INTO exercise_parts (exercise_id, part_id) VALUES (?,?)", (eid, pid))


@app.get("/api/exercises")
def list_exercises():
    cur = db().execute("SELECT * FROM exercises WHERE archived = 0 ORDER BY name COLLATE NOCASE")
    return jsonify(with_parts(rows(cur)))


@app.post("/api/exercises")
def create_exercise():
    data = request.get_json(force=True, silent=True) or {}
    f = exercise_fields(data)
    if not f:
        return jsonify(error="Enter a name for the exercise."), 400
    cur = db().execute(
        """INSERT INTO exercises (name, sets, reps, reps_max, hold_seconds, duration_seconds,
                                  per_side, weight_lbs, notes) VALUES (?,?,?,?,?,?,?,?,?)""",
        f,
    )
    save_exercise_parts(cur.lastrowid, data.get("parts"))
    db().commit()
    return jsonify(id=cur.lastrowid), 201


@app.put("/api/exercises/<int:eid>")
def update_exercise(eid):
    data = request.get_json(force=True, silent=True) or {}
    f = exercise_fields(data)
    if not f:
        return jsonify(error="Enter a name for the exercise."), 400
    db().execute(
        """UPDATE exercises SET name=?, sets=?, reps=?, reps_max=?, hold_seconds=?, duration_seconds=?,
                                per_side=?, weight_lbs=?, notes=? WHERE id=?""",
        f + (eid,),
    )
    save_exercise_parts(eid, data.get("parts"))
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/exercises/<int:eid>")
def delete_exercise(eid):
    # Soft-delete so history keeps its references; drop from playlists.
    db().execute("UPDATE exercises SET archived = 1 WHERE id = ?", (eid,))
    db().execute("DELETE FROM playlist_items WHERE exercise_id = ?", (eid,))
    db().commit()
    return jsonify(ok=True)


# ---------- playlists ----------
def load_playlist(pid):
    p = db().execute("SELECT * FROM playlists WHERE id = ?", (pid,)).fetchone()
    if not p:
        return None
    items = rows(
        db().execute(
            """SELECT e.* FROM playlist_items pi JOIN exercises e ON e.id = pi.exercise_id
               WHERE pi.playlist_id = ? ORDER BY pi.position, pi.id""",
            (pid,),
        )
    )
    return {"id": p["id"], "name": p["name"], "items": with_parts(items)}


def save_items(pid, exercise_ids):
    db().execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
    for pos, eid in enumerate(exercise_ids):
        db().execute(
            "INSERT INTO playlist_items (playlist_id, exercise_id, position) VALUES (?,?,?)", (pid, int(eid), pos)
        )


@app.get("/api/playlists")
def list_playlists():
    ids = [r["id"] for r in db().execute("SELECT id FROM playlists ORDER BY name COLLATE NOCASE")]
    return jsonify([load_playlist(i) for i in ids])


@app.post("/api/playlists")
def create_playlist():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify(error="Enter a name for the playlist."), 400
    cur = db().execute("INSERT INTO playlists (name) VALUES (?)", (name[:120],))
    save_items(cur.lastrowid, data.get("exercise_ids") or [])
    db().commit()
    return jsonify(id=cur.lastrowid), 201


@app.put("/api/playlists/<int:pid>")
def update_playlist(pid):
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify(error="Enter a name for the playlist."), 400
    db().execute("UPDATE playlists SET name = ? WHERE id = ?", (name[:120], pid))
    save_items(pid, data.get("exercise_ids") or [])
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/playlists/<int:pid>")
def delete_playlist(pid):
    db().execute("DELETE FROM playlists WHERE id = ?", (pid,))
    db().commit()
    return jsonify(ok=True)


# ---------- history CSV export ----------
def csv_download(body, name):
    # utf-8-sig adds a BOM so Excel reads accents correctly
    return Response(
        body.encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}-{dt.date.today().isoformat()}.csv"'},
    )


@app.get("/api/export/history.csv")
def export_history():
    return csv_download(exports.history_csv(db()), "pt-history")


@app.get("/api/export/backup.db")
def export_backup():
    """A full, consistent copy of the database: everything the restore page can bring back."""
    os.makedirs(DATA_DIR, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        path = os.path.join(tmp, "pt.db")
        exports.snapshot(DB_PATH, path)
        with open(path, "rb") as f:
            data = f.read()
    return Response(
        data,
        mimetype="application/vnd.sqlite3",
        headers={"Content-Disposition": f'attachment; filename="pt-backup-{dt.date.today().isoformat()}.db"'},
    )


@app.get("/api/version")
def version():
    return jsonify(version=VERSION)


# ---------- restore ----------
def save_upload(folder):
    f = request.files.get("file")
    if not f or not f.filename:
        raise restore.RestoreError("Choose a backup file first.")
    path = os.path.join(folder, "upload.db")
    f.save(path)
    return path


@app.post("/api/restore/inspect")
def restore_inspect():
    """Step 1: say what is inside the chosen file, without changing anything."""
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        try:
            summary = restore.inspect(save_upload(tmp))
        except restore.RestoreError as e:
            return jsonify(error=str(e)), 400
    return jsonify(summary=summary, text=restore.describe(summary))


@app.post("/api/restore")
def restore_apply():
    """Step 2: replace everything with the chosen backup. The current data is saved first."""
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        try:
            result = restore.apply(DB_PATH, save_upload(tmp))
        except restore.RestoreError as e:
            return jsonify(error=str(e)), 400
    return jsonify(result)


@app.get("/api/restore/points")
def restore_points():
    """Copies of the data saved just before each earlier restore, newest first."""
    return jsonify(points=restore.list_points(DB_PATH))


@app.post("/api/restore/point")
def restore_point():
    """Go back to one of those copies. Same safety net as any restore: the current data is saved first."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        return jsonify(restore.apply(DB_PATH, restore.point_path(DB_PATH, data.get("name"))))
    except restore.RestoreError as e:
        return jsonify(error=str(e)), 400


# ---------- history ----------
@app.post("/api/logs")
def create_logs():
    """{date, workout_id?, playlist_name?, entries:[{exercise_id, sets_done}]}.
    Any logged exercise counts as a workout day. If workout_id was already saved, nothing is logged again,
    so a retry after a dropped connection (or a double tap) is always safe."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        # normalise: Python accepts "20261230", which would otherwise be stored as typed
        date = dt.date.fromisoformat(str(data.get("date") or dt.date.today().isoformat())[:10]).isoformat()
    except ValueError:
        return jsonify(error="Bad date."), 400
    now = dt.datetime.now().isoformat(timespec="seconds")
    workout_id = str(data.get("workout_id") or "").strip()[:64] or None
    if workout_id:
        try:
            db().execute("INSERT INTO saved_workouts (id, saved_at) VALUES (?, ?)", (workout_id, now))
        except sqlite3.IntegrityError:
            db().rollback()
            return jsonify(logged=0, duplicate=True), 200
    parts = body_part_map()
    count = 0
    for e in data.get("entries") or []:
        sets_done = num(e.get("sets_done"), 0, 99) or 0
        if sets_done < 1:
            continue
        ex = db().execute("SELECT id, name FROM exercises WHERE id = ?", (num(e.get("exercise_id")),)).fetchone()
        if not ex:
            continue
        snapshot = [
            {"name": parts[pid]["name"], "color": parts[pid]["color"]}
            for pid in parts_for([ex["id"]])[ex["id"]]
            if pid in parts
        ]
        db().execute(
            """INSERT INTO history (log_date, exercise_id, exercise_name, sets_done, parts, playlist_name, logged_at)
               VALUES (?,?,?,?,?,?,?)""",
            (date, ex["id"], ex["name"], sets_done, json.dumps(snapshot), data.get("playlist_name"), now),
        )
        count += 1
    db().commit()
    return jsonify(logged=count), 201


@app.delete("/api/logs/<int:lid>")
def delete_log(lid):
    db().execute("DELETE FROM history WHERE id = ?", (lid,))
    db().commit()
    return jsonify(ok=True)


def get_goal():
    r = db().execute("SELECT value FROM settings WHERE key = 'weekly_goal'").fetchone()
    return num(r["value"], 1, 7) or 4 if r else 4


@app.put("/api/settings")
def put_settings():
    data = request.get_json(force=True, silent=True) or {}
    try:
        goal = int(str(data.get("weekly_goal")).strip())
    except ValueError:
        goal = 0
    if not 1 <= goal <= 7:
        return jsonify(error="Enter a whole number from 1 to 7."), 400
    db().execute(
        "INSERT INTO settings (key, value) VALUES ('weekly_goal', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(goal),),
    )
    db().commit()
    return jsonify(ok=True)


@app.get("/api/history")
def history():
    today_s = request.args.get("today") or dt.date.today().isoformat()
    try:
        today = dt.date.fromisoformat(today_s[:10])
    except ValueError:
        return jsonify(error="Bad date."), 400

    per_day = {}
    for r in db().execute("SELECT * FROM history ORDER BY log_date, id"):
        day = per_day.setdefault(r["log_date"], {"sets": 0, "names": set(), "parts": {}, "items": []})
        parts = json.loads(r["parts"])
        day["sets"] += r["sets_done"]
        day["names"].add(r["exercise_name"])
        for p in parts:
            day["parts"].setdefault(p["name"], p["color"])
        day["items"].append(
            {"id": r["id"], "name": r["exercise_name"], "sets": r["sets_done"], "playlist": r["playlist_name"], "parts": parts}
        )
    out_days = {}
    for d, v in per_day.items():
        out_days[d] = {
            "sets": v["sets"],
            "exercises": len(v["names"]),
            "parts": [{"name": n, "color": c} for n, c in v["parts"].items()],
            "items": v["items"],
        }

    active = {dt.date.fromisoformat(d) for d in out_days}
    cursor = today if today in active else today - dt.timedelta(days=1)
    streak = 0
    while cursor in active:
        streak += 1
        cursor -= dt.timedelta(days=1)

    longest = run = 0
    prev = None
    for d in sorted(active):
        run = run + 1 if prev and (d - prev).days == 1 else 1
        longest = max(longest, run)
        prev = d

    week_start = today - dt.timedelta(days=(today.weekday() + 1) % 7)  # Sunday-start week
    week_days = sorted(d.isoformat() for d in active if week_start <= d <= today)

    # last 28 days: how many days hit each body part, and how many were combos
    window_start = today - dt.timedelta(days=27)
    part_days, part_colors, combos, trained = {}, {}, 0, 0
    for d, v in out_days.items():
        if window_start <= dt.date.fromisoformat(d) <= today:
            trained += 1
            if len(v["parts"]) >= 2:
                combos += 1
            for p in v["parts"]:
                part_days[p["name"]] = part_days.get(p["name"], 0) + 1
                part_colors[p["name"]] = p["color"]
    summary = {
        "trained_days": trained,
        "combo_days": combos,
        "parts": sorted(
            ({"name": n, "color": part_colors[n], "days": c} for n, c in part_days.items()),
            key=lambda x: (-x["days"], x["name"]),
        ),
    }

    return jsonify(
        today=today.isoformat(),
        streak=streak,
        longest_streak=longest,
        weekly_goal=get_goal(),
        week_days=week_days,
        week_start=week_start.isoformat(),
        total_days=len(active),
        total_sets=sum(v["sets"] for v in out_days.values()),
        done_today=today in active,
        days=out_days,
        summary=summary,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), debug=True)
