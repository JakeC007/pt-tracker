import datetime as dt
import functools
import json
import os
import sqlite3
import tempfile
from urllib.parse import urlparse

from flask import Flask, Response, g, jsonify, request, send_from_directory

import auth
import exports
import restore
from schema import COLORS, migrate

VERSION = "0.3.0"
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
    """A browser sends its cookies (and, on a home network, can reach this app) from any web page that is open,
    so without this such a page could send writes, including a restore upload. Browsers label those requests;
    refuse them. Reads are untouched, and so are non-browser clients (curl, scripts), which send neither header."""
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


# Reachable without being signed in: the profile picker needs these.
PUBLIC_API = {("GET", "/api/version"), ("GET", "/api/profiles"), ("GET", "/api/me"),
              ("POST", "/api/login"), ("POST", "/api/logout")}
# The page sends the id of the profile it is showing in this header; requests that exist to find out who you are
# (or to change who you are) don't have to agree with it.
CLAIM_HEADER = "X-PT-Profile"
NO_CLAIM_CHECK = {("GET", "/api/version"), ("GET", "/api/profiles"), ("GET", "/api/me"), ("POST", "/api/login")}


@app.before_request
def identify():
    """Work out which profile is asking: the one in the session cookie, or, when there is exactly one profile
    and it has no password, that one (so a single-person install works as before, with nothing to tap).
    Everything under /api/ except PUBLIC_API needs a profile."""
    g.profile = None
    g.token = request.cookies.get(auth.COOKIE)
    g.implicit = False
    if not request.path.startswith("/api/"):
        return None
    g.profile = auth.session_profile(db(), g.token)
    db().commit()  # a "last seen" update is final now; left open it would hold the write lock for the whole request
    if g.profile is None:
        only = db().execute("SELECT * FROM profiles ORDER BY id LIMIT 2").fetchall()
        if len(only) == 1 and not only[0]["password_hash"]:
            g.profile, g.implicit = only[0], True
    if g.profile is None and (request.method, request.path) not in PUBLIC_API:
        return jsonify(error="Choose a profile to continue.", needs_login=True), 401
    # The page says who it thinks it is. Two tabs share one cookie, and a profile can be deleted while its phone is
    # open, so a page that is labelled "Me" must never quietly act as someone else: refuse and let it look again.
    claimed = request.headers.get(CLAIM_HEADER)
    if (g.profile is not None and claimed is not None and (request.method, request.path) not in NO_CLAIM_CHECK
            and claimed != str(g.profile["id"])):
        return jsonify(error="Someone else is signed in on this device now.", profile_changed=True), 409
    return None


@app.after_request
def no_store(resp):
    """Answers differ by who is asking, so a browser must never reuse one for another profile."""
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# (schema and migrations live in schema.py so restore.py can use them without importing the web app)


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
    migrate(conn)  # new database, version 1 database, or current: all end up on the current layout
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
    """Adds the body-part ids and, for the signed-in profile: whether it may edit the exercise, and whether it is theirs."""
    pm = parts_for([e["id"] for e in exercise_rows])
    for e in exercise_rows:
        e["per_side"] = bool(e["per_side"])
        e["parts"] = pm.get(e["id"], [])
        e["can_edit"] = can_edit(e)
        e["mine"] = e["created_by"] == me()["id"]
        e["shared"] = bool(e["shared"])
    return exercise_rows


# ---------- profiles: who is asking, and what they may touch ----------
def me():
    return g.profile


def admin_required(view):
    """Only an admin profile may call this. (Runs after identify(), so a profile is always set here.)"""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if not me()["is_admin"]:
            return jsonify(error="Only an admin can do that."), 403
        return view(*args, **kwargs)
    return wrapper


def public_profile(p):
    """What the browser may know about a profile. Never the password hash."""
    return {"id": p["id"], "name": p["name"], "has_password": bool(p["password_hash"]),
            "is_admin": bool(p["is_admin"]), "weekly_goal": p["weekly_goal"]}


def profile_count():
    return db().execute("SELECT COUNT(*) FROM profiles").fetchone()[0]


def visible(table, alias=""):
    """SQL for 'this row is shared, or mine'. The caller passes me()['id'] as the one parameter."""
    a = f"{alias}." if alias else ""
    return f"({a}shared = 1 OR {a}created_by = ?)"


def can_edit(row):
    """Creator and admin may change a shared item; only the creator may change a personal one."""
    return bool(me()["is_admin"] and row["shared"]) or row["created_by"] == me()["id"]


def want_shared(data, current=None):
    """The 'who can see this' choice from the request. When it is missing, an existing item keeps its value, and a
    new one is shared if you are the only profile (what the app did before profiles existed) and personal otherwise,
    so a page that was opened before a second profile was added can't publish something by accident."""
    value = data.get("shared")
    if isinstance(value, bool) or value in (0, 1) and isinstance(value, int):
        return 1 if value else 0
    # missing, or something that isn't a plain yes or no ("0" as text, null): treat as not given
    return (1 if profile_count() <= 1 else 0) if current is None else current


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
@admin_required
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
@admin_required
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


EXERCISE_SELECT = """SELECT e.*, o.name AS owner_name FROM exercises e
                     LEFT JOIN profiles o ON o.id = e.created_by"""


def visible_exercise(eid):
    """The exercise, if it exists, isn't deleted, and this profile may see it. Otherwise None (the same
    answer for 'not there' and 'someone else's personal one', so ids can't be used to probe)."""
    return db().execute(f"{EXERCISE_SELECT} WHERE e.id = ? AND e.archived = 0 AND {visible('e')}",
                        (eid, me()["id"])).fetchone()


@app.get("/api/exercises")
def list_exercises():
    cur = db().execute(f"{EXERCISE_SELECT} WHERE e.archived = 0 AND {visible('e')} ORDER BY e.name COLLATE NOCASE",
                       (me()["id"],))
    return jsonify(with_parts(rows(cur)))


@app.post("/api/exercises")
def create_exercise():
    data = request.get_json(force=True, silent=True) or {}
    f = exercise_fields(data)
    if not f:
        return jsonify(error="Enter a name for the exercise."), 400
    cur = db().execute(
        """INSERT INTO exercises (name, sets, reps, reps_max, hold_seconds, duration_seconds,
                                  per_side, weight_lbs, notes, shared, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        f + (want_shared(data), me()["id"]),
    )
    save_exercise_parts(cur.lastrowid, data.get("parts"))
    db().commit()
    return jsonify(id=cur.lastrowid), 201


@app.put("/api/exercises/<int:eid>")
def update_exercise(eid):
    data = request.get_json(force=True, silent=True) or {}
    current = visible_exercise(eid)
    if current is None:
        return jsonify(error="That exercise isn't there any more."), 404
    if not can_edit(current):
        return jsonify(error="Only the person who made this exercise, or an admin, can change it."), 403
    f = exercise_fields(data)
    if not f:
        return jsonify(error="Enter a name for the exercise."), 400
    shared = want_shared(data, current["shared"])
    if shared != current["shared"]:
        if current["created_by"] != me()["id"]:
            return jsonify(error="Only the person who made this exercise can change who can see it."), 403
        if not shared:
            # Making it personal would pull it out from under anyone else's playlist, and out of shared playlists.
            clash = db().execute(
                """SELECT 1 FROM playlist_items pi JOIN playlists pl ON pl.id = pi.playlist_id
                   WHERE pi.exercise_id = ? AND (pl.shared = 1 OR pl.created_by IS NOT ?) LIMIT 1""",
                (eid, me()["id"])).fetchone()
            if clash:
                return jsonify(error="This exercise is in a shared playlist or in someone else's playlist, so it has to stay shared."), 409
    db().execute(
        """UPDATE exercises SET name=?, sets=?, reps=?, reps_max=?, hold_seconds=?, duration_seconds=?,
                                per_side=?, weight_lbs=?, notes=?, shared=? WHERE id=?""",
        f + (shared, eid),
    )
    save_exercise_parts(eid, data.get("parts"))
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/exercises/<int:eid>")
def delete_exercise(eid):
    current = visible_exercise(eid)
    if current is None:
        return jsonify(error="That exercise isn't there any more."), 404
    if not can_edit(current):
        return jsonify(error="Only the person who made this exercise, or an admin, can delete it."), 403
    # Soft-delete so history keeps its references; drop from playlists.
    db().execute("UPDATE exercises SET archived = 1 WHERE id = ?", (eid,))
    db().execute("DELETE FROM playlist_items WHERE exercise_id = ?", (eid,))
    db().commit()
    return jsonify(ok=True)


# ---------- playlists ----------
PLAYLIST_SELECT = """SELECT pl.*, o.name AS owner_name FROM playlists pl
                     LEFT JOIN profiles o ON o.id = pl.created_by"""


def visible_playlist(pid):
    return db().execute(f"{PLAYLIST_SELECT} WHERE pl.id = ? AND {visible('pl')}", (pid, me()["id"])).fetchone()


def load_playlist(p):
    """A playlist row (from PLAYLIST_SELECT) with its exercises, as the signed-in profile sees them."""
    items = rows(
        db().execute(
            f"""SELECT e.*, o.name AS owner_name FROM playlist_items pi JOIN exercises e ON e.id = pi.exercise_id
                LEFT JOIN profiles o ON o.id = e.created_by
                WHERE pi.playlist_id = ? AND e.archived = 0 AND {visible('e')} ORDER BY pi.position, pi.id""",
            (p["id"], me()["id"]),
        )
    )
    return {"id": p["id"], "name": p["name"], "items": with_parts(items), "shared": bool(p["shared"]),
            "can_edit": can_edit(p), "mine": p["created_by"] == me()["id"], "owner_name": p["owner_name"]}


def clean_item_ids(raw, shared):
    """The exercise ids for a playlist, in order, or (None, message) if one can't be used: it has to exist, not be
    deleted, and be visible to this profile; and a playlist shared with everyone can only hold shared exercises."""
    ids = []
    for value in raw or []:
        eid = num(value)
        if eid is None:
            return None, "One of those exercises isn't valid."
        ex = visible_exercise(eid)
        if ex is None:
            return None, "One of those exercises isn't there any more."
        if shared and not ex["shared"]:
            return None, (f'"{ex["name"]}" is only visible to you, so it can\'t go in a playlist that everyone can see. '
                          "Share the exercise, or keep the playlist personal.")
        ids.append(eid)
    return ids, None


def save_items(pid, exercise_ids):
    db().execute("DELETE FROM playlist_items WHERE playlist_id = ?", (pid,))
    for pos, eid in enumerate(exercise_ids):
        db().execute("INSERT INTO playlist_items (playlist_id, exercise_id, position) VALUES (?,?,?)", (pid, eid, pos))


@app.get("/api/playlists")
def list_playlists():
    cur = db().execute(f"{PLAYLIST_SELECT} WHERE {visible('pl')} ORDER BY pl.name COLLATE NOCASE", (me()["id"],))
    return jsonify([load_playlist(p) for p in cur.fetchall()])


@app.post("/api/playlists")
def create_playlist():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify(error="Enter a name for the playlist."), 400
    shared = want_shared(data)
    ids, problem = clean_item_ids(data.get("exercise_ids"), shared)
    if problem:
        return jsonify(error=problem), 400
    cur = db().execute("INSERT INTO playlists (name, shared, created_by) VALUES (?,?,?)", (name[:120], shared, me()["id"]))
    save_items(cur.lastrowid, ids)
    db().commit()
    return jsonify(id=cur.lastrowid), 201


@app.put("/api/playlists/<int:pid>")
def update_playlist(pid):
    data = request.get_json(force=True, silent=True) or {}
    current = visible_playlist(pid)
    if current is None:
        return jsonify(error="That playlist isn't there any more."), 404
    if not can_edit(current):
        return jsonify(error="Only the person who made this playlist, or an admin, can change it."), 403
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify(error="Enter a name for the playlist."), 400
    shared = want_shared(data, current["shared"])
    if shared != current["shared"] and current["created_by"] != me()["id"]:
        return jsonify(error="Only the person who made this playlist can change who can see it."), 403
    # A playlist the editor can't see parts of (someone else's personal exercise can't be in a shared one) is never saved.
    ids, problem = clean_item_ids(data.get("exercise_ids"), shared)
    if problem:
        return jsonify(error=problem), 400
    db().execute("UPDATE playlists SET name = ?, shared = ? WHERE id = ?", (name[:120], shared, pid))
    save_items(pid, ids)
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/playlists/<int:pid>")
def delete_playlist(pid):
    current = visible_playlist(pid)
    if current is None:
        return jsonify(error="That playlist isn't there any more."), 404
    if not can_edit(current):
        return jsonify(error="Only the person who made this playlist, or an admin, can delete it."), 403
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
    return csv_download(exports.history_csv(db(), me()["id"]), "pt-history")


@app.get("/api/export/backup.db")
@admin_required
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
@admin_required
def restore_inspect():
    """Step 1: say what is inside the chosen file, without changing anything."""
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        try:
            summary = restore.inspect(save_upload(tmp))
        except restore.RestoreError as e:
            return jsonify(error=str(e)), 400
    return jsonify(summary=summary, text=restore.describe(summary))


@app.post("/api/restore")
@admin_required
def restore_apply():
    """Step 2: replace everything with the chosen backup. The current data is saved first."""
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        try:
            result = restore.apply(DB_PATH, save_upload(tmp))
        except restore.RestoreError as e:
            return jsonify(error=str(e)), 400
    return jsonify(result)


@app.get("/api/restore/points")
@admin_required
def restore_points():
    """Copies of the data saved just before each earlier restore, newest first."""
    return jsonify(points=restore.list_points(DB_PATH))


@app.post("/api/restore/point")
@admin_required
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
    claimed = num(data.get("profile_id"))
    if claimed is not None and claimed != me()["id"]:
        # The phone started this workout as someone else (another tab switched profile, or that profile was deleted).
        return jsonify(error="This workout was started as a different profile, so it wasn't saved. "
                             "Sign in as that profile to save it.", wrong_profile=True), 409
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
    count = skipped = 0
    for e in data.get("entries") or []:
        sets_done = num(e.get("sets_done"), 0, 99) or 0
        if sets_done < 1:
            continue
        ex = db().execute(f"SELECT id, name FROM exercises e WHERE id = ? AND {visible('e')}",
                          (num(e.get("exercise_id")), me()["id"])).fetchone()
        if not ex:
            skipped += 1  # made personal by someone else, or not visible to this profile, while the workout was running
            continue
        snapshot = [
            {"name": parts[pid]["name"], "color": parts[pid]["color"]}
            for pid in parts_for([ex["id"]])[ex["id"]]
            if pid in parts
        ]
        db().execute(
            """INSERT INTO history (log_date, exercise_id, exercise_name, sets_done, parts, playlist_name, logged_at, profile_id)
               VALUES (?,?,?,?,?,?,?,?)""",
            (date, ex["id"], ex["name"], sets_done, json.dumps(snapshot), data.get("playlist_name"), now, me()["id"]),
        )
        db().execute("DELETE FROM skips WHERE profile_id = ? AND log_date = ? AND exercise_id = ?", (me()["id"], date, ex["id"]))
        count += 1
    # Exercises skipped in the workout screen: Today draws an X in their box. Not when something was logged for them that day.
    raw_skips = data.get("skipped")
    for raw in (raw_skips[:200] if isinstance(raw_skips, list) else []):
        xid = num(raw)
        if xid is None or not db().execute(f"SELECT 1 FROM exercises e WHERE id = ? AND {visible('e')}", (xid, me()["id"])).fetchone():
            continue
        db().execute("""INSERT OR IGNORE INTO skips (profile_id, log_date, exercise_id)
                        SELECT ?, ?, ? WHERE NOT EXISTS
                        (SELECT 1 FROM history WHERE profile_id = ? AND log_date = ? AND exercise_id = ?)""",
                     (me()["id"], date, xid, me()["id"], date, xid))
    db().execute("DELETE FROM skips WHERE log_date < ?", ((dt.date.today() - dt.timedelta(days=60)).isoformat(),))
    db().commit()
    return jsonify(logged=count, skipped=skipped), 201


@app.delete("/api/logs/<int:lid>")
def delete_log(lid):
    # Only your own entries. Someone else's id matches nothing, and looks exactly like an id already deleted.
    db().execute("DELETE FROM history WHERE id = ? AND profile_id = ?", (lid, me()["id"]))
    db().commit()
    return jsonify(ok=True)


def get_goal():
    return num(me()["weekly_goal"], 1, 7) or 4


@app.put("/api/settings")
def put_settings():
    data = request.get_json(force=True, silent=True) or {}
    try:
        goal = int(str(data.get("weekly_goal")).strip())
    except ValueError:
        goal = 0
    if not 1 <= goal <= 7:
        return jsonify(error="Enter a whole number from 1 to 7."), 400
    db().execute("UPDATE profiles SET weekly_goal = ? WHERE id = ?", (goal, me()["id"]))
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
    for r in db().execute("SELECT * FROM history WHERE profile_id = ? ORDER BY log_date, id", (me()["id"],)):
        day = per_day.setdefault(r["log_date"], {"sets": 0, "names": set(), "parts": {}, "items": []})
        parts = json.loads(r["parts"])
        day["sets"] += r["sets_done"]
        day["names"].add(r["exercise_name"])
        for p in parts:
            day["parts"].setdefault(p["name"], p["color"])
        day["items"].append(
            {"id": r["id"], "exercise_id": r["exercise_id"], "name": r["exercise_name"], "sets": r["sets_done"],
             "playlist": r["playlist_name"], "parts": parts}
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

    skips = {}
    for r in db().execute("SELECT log_date, exercise_id FROM skips WHERE profile_id = ? ORDER BY log_date, exercise_id", (me()["id"],)):
        skips.setdefault(r["log_date"], []).append(r["exercise_id"])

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
        skips=skips,
        summary=summary,
    )


# ---------- profiles and sign-in ----------
def set_session_cookie(resp, token):
    # Secure only when the page itself came over HTTPS (directly, or through a proxy that says so)
    secure = request.is_secure or request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https"
    resp.set_cookie(auth.COOKIE, token, max_age=auth.COOKIE_DAYS * 86400, httponly=True, samesite="Lax",
                    secure=secure, path="/")
    return resp


def clean_name(raw):
    """A profile name: one line, printable characters, 1 to 40 of them. Returns (name, problem)."""
    name = "".join(ch for ch in " ".join(str(raw or "").split()) if ch.isprintable())[:40].strip()
    return (name, None) if name else (None, "Enter a name for the profile.")


def name_taken(name, ignore_id=None):
    """Is there already a profile with this name? Python's casefold also treats É and é as the same name, which
    SQLite's NOCASE does not."""
    folded = name.casefold()
    return any(row["name"].casefold() == folded for row in
               db().execute("SELECT id, name FROM profiles WHERE id IS NOT ?", (ignore_id,)))


def other_admin_exists(pid):
    return db().execute("SELECT 1 FROM profiles WHERE is_admin = 1 AND id != ?", (pid,)).fetchone() is not None


def start_attempt(profile_id):
    """Count a password try before it is checked, or refuse it while a wait is running (None means go ahead)."""
    wait = auth.begin_attempt(db(), profile_id)
    if not wait:
        return None
    return jsonify(error=f"Too many wrong passwords. Try again in {wait} seconds.", retry_after=wait), 429


@app.get("/api/me")
def whoami():
    """Who is this browser signed in as? profile is null when it needs to pick one. A browser that is only let in
    because there is a single profile with no password gets a real session now, so it stays signed in as that
    profile on the day a second profile is added."""
    p = g.profile
    if p is None:
        return jsonify(profile=None)
    resp = jsonify(profile=public_profile(p), profile_count=profile_count())
    if g.implicit:
        token = auth.start_session(db(), p["id"])
        auth.limit_sessions(db(), p["id"])
        db().commit()
        set_session_cookie(resp, token)
    return resp


@app.get("/api/profiles")
def list_profiles():
    """The picker's tiles: names only. This is public, like on Jellyfin, and never includes password hashes."""
    cur = db().execute("SELECT id, name, password_hash, is_admin FROM profiles ORDER BY name COLLATE NOCASE")
    signed_in = g.profile is not None  # who is an admin is not shown to someone who hasn't picked a profile yet
    return jsonify([{"id": r["id"], "name": r["name"], "has_password": bool(r["password_hash"]),
                     **({"is_admin": bool(r["is_admin"])} if signed_in else {})} for r in cur])


@app.post("/api/login")
def login():
    data = request.get_json(force=True, silent=True) or {}
    p = db().execute("SELECT * FROM profiles WHERE id = ?", (num(data.get("profile_id")),)).fetchone()
    if p is None:
        return jsonify(error="That profile isn't there any more."), 404
    if p["password_hash"]:
        if not data.get("password"):  # nothing was guessed, so it doesn't count as a wrong try
            return jsonify(error="Enter the password.", needs_password=True), 401
        blocked = start_attempt(p["id"])
        if blocked:
            return blocked
        if not auth.verify_password(data.get("password"), p["password_hash"]):
            return jsonify(error="That password isn't right.", retry_after=auth.attempt_delay(db(), p["id"])), 401
        auth.clear_failures(db(), p["id"])
    auth.end_session(db(), g.token)  # this browser is switching profile: drop its old session
    token = auth.start_session(db(), p["id"])
    auth.limit_sessions(db(), p["id"])
    auth.prune_sessions(db())
    db().commit()
    return set_session_cookie(jsonify(profile=public_profile(p), profile_count=profile_count()), token)


@app.post("/api/logout")
def logout():
    auth.end_session(db(), g.token)
    db().commit()
    resp = jsonify(ok=True)
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.post("/api/profiles")
@admin_required
def create_profile():
    data = request.get_json(force=True, silent=True) or {}
    name, problem = clean_name(data.get("name"))
    password = data.get("password")
    if not problem and password:
        problem = auth.password_problem(password)
    if problem:
        return jsonify(error=problem), 400
    pw_hash = auth.hash_password(password) if password else None  # slow on purpose, so not while holding the lock
    db().execute("BEGIN IMMEDIATE")
    try:
        if name_taken(name):
            raise sqlite3.IntegrityError("name taken")
        cur = db().execute(
            "INSERT INTO profiles (name, password_hash, is_admin, created_at) VALUES (?,?,?,?)",
            (name, pw_hash, 1 if data.get("is_admin") else 0, dt.datetime.now().isoformat(timespec="seconds")))
    except sqlite3.IntegrityError:
        db().rollback()
        return jsonify(error=f'There is already a profile called "{name}".'), 400
    db().commit()
    return jsonify(id=cur.lastrowid), 201


@app.put("/api/profiles/<int:pid>")
def update_profile(pid):
    """Rename, set or remove a password, or (admin only) change who is an admin. You may change your own
    profile; an admin may change anyone's. Changing your own existing password asks for the current one."""
    data = request.get_json(force=True, silent=True) or {}
    target = db().execute("SELECT * FROM profiles WHERE id = ?", (pid,)).fetchone()
    is_self = target is not None and target["id"] == me()["id"]
    if target is None or not (is_self or me()["is_admin"]):
        # a non-admin asking about someone else gets the same answer as for an id that doesn't exist
        return jsonify(error="That profile isn't there."), 404

    if "name" in data:
        name, problem = clean_name(data.get("name"))
        if problem:
            return jsonify(error=problem), 400
    else:
        name = target["name"]

    new_password, remove = data.get("new_password"), bool(data.get("remove_password"))
    changing_password = bool(new_password) or remove
    if new_password:
        problem = auth.password_problem(new_password)
        if problem:
            return jsonify(error=problem), 400
    if "is_admin" in data and bool(data.get("is_admin")) != bool(target["is_admin"]) and not me()["is_admin"]:
        return jsonify(error="Only an admin can change who is an admin."), 403

    # Changing your own existing password asks for the current one. That try is counted before it is checked.
    if changing_password and target["password_hash"] and is_self:
        blocked = start_attempt(pid)
        if blocked:
            return blocked
        if not auth.verify_password(data.get("current_password"), target["password_hash"]):
            return jsonify(error="Your current password isn't right.", retry_after=auth.attempt_delay(db(), pid)), 401
        auth.clear_failures(db(), pid)
        db().commit()

    # Take the write lock and look again, so "is there another admin" can't be raced by someone else's change.
    db().execute("BEGIN IMMEDIATE")
    target = db().execute("SELECT * FROM profiles WHERE id = ?", (pid,)).fetchone()
    if target is None:
        return jsonify(error="That profile isn't there any more."), 404
    make_admin = target["is_admin"]
    if "is_admin" in data and bool(data.get("is_admin")) != bool(target["is_admin"]):
        if target["is_admin"] and not other_admin_exists(pid):
            return jsonify(error="There has to be at least one admin."), 400
        make_admin = 1 if data.get("is_admin") else 0
    new_hash = auth.hash_password(new_password) if new_password else (None if remove else target["password_hash"])

    try:
        if name_taken(name, pid):
            raise sqlite3.IntegrityError("name taken")
        db().execute("UPDATE profiles SET name = ?, is_admin = ?, password_hash = ? WHERE id = ?",
                     (name, make_admin, new_hash, pid))
    except sqlite3.IntegrityError:
        db().rollback()
        return jsonify(error=f'There is already a profile called "{name}".'), 400
    if new_hash != target["password_hash"]:
        auth.clear_failures(db(), pid)  # a reset must not leave the person waiting out the old wrong guesses
        if new_password:  # a new password signs that profile out of every other browser
            auth.end_other_sessions(db(), pid, keep_token=g.token if is_self else None)
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/profiles/<int:pid>")
@admin_required
def delete_profile(pid):
    db().execute("BEGIN IMMEDIATE")
    target = db().execute("SELECT * FROM profiles WHERE id = ?", (pid,)).fetchone()
    if target is None:
        return jsonify(error="That profile isn't there any more."), 404
    if profile_count() <= 1:
        return jsonify(error="You can't delete the only profile."), 400
    if target["is_admin"] and not other_admin_exists(pid):
        return jsonify(error="You can't delete the only admin. Make someone else an admin first."), 400
    # Deleting someone removes their history, so save a copy first, the same safety net a restore has (Earlier versions).
    restore.save_restore_point(DB_PATH)
    # Their personal exercises and playlists go with them. Everything they shared stays for the others
    # (its creator becomes empty, so only an admin can change it). Their history and sign-ins are removed by the database.
    db().execute("DELETE FROM playlists WHERE created_by = ? AND shared = 0", (pid,))
    db().execute("DELETE FROM playlist_items WHERE exercise_id IN "
                 "(SELECT id FROM exercises WHERE created_by = ? AND shared = 0)", (pid,))
    db().execute("UPDATE exercises SET archived = 1 WHERE created_by = ? AND shared = 0", (pid,))
    db().execute("DELETE FROM profiles WHERE id = ?", (pid,))
    db().commit()
    resp = jsonify(ok=True)
    if pid == me()["id"]:
        resp.delete_cookie(auth.COOKIE, path="/")
    return resp


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), debug=True)
