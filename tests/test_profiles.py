"""Profiles: Jellyfin-style sign-in, optional passwords, shared and personal exercises and playlists.
  - a single profile with no password works with nothing to tap (how the app behaved before profiles)
  - the picker routes are public; everything else needs a profile once there are two (or a password)
  - cookies: HttpOnly, SameSite, long-lived, Secure only over HTTPS; the database keeps only a hash
  - passwords: scrypt, throttle after repeated misses, current password needed to change your own
  - history, goal, CSV and logs belong to the profile that made them
  - shared / personal exercises and playlists, and who may change what (creator and admin)
  - admin-only: profiles, backup, restore, body-part edit/delete; the last admin can't be removed
  - deleting a profile; migrating a version 1 database; restoring v1 and v2 backups; cross-site refusal
Run from the project root:  .venv/Scripts/python tests/test_profiles.py
Throwaway databases only."""
import io, os, sqlite3, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
APP = os.path.join(ROOT, "app")
tmp = tempfile.mkdtemp()
os.environ["PT_DB"] = os.path.join(tmp, "boot", "pt.db")
sys.path.insert(0, APP)
import app as A  # noqa: E402
import auth  # noqa: E402
import restore as R  # noqa: E402
import schema as S  # noqa: E402

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

_n = [0]
def fresh():
    """Point the app at a brand-new database (seeded with the test starter list) and return its path."""
    _n[0] += 1
    A.DB_PATH = os.path.join(tmp, f"db{_n[0]}", "pt.db")
    A.DATA_DIR = os.path.dirname(A.DB_PATH)
    A.init_db()
    return A.DB_PATH

def q(sql, *args):
    conn = sqlite3.connect(A.DB_PATH)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()

def browser(**headers):
    c = A.app.test_client()
    c.environ_base.update({("HTTP_" + k.upper().replace("-", "_")): v for k, v in headers.items()})
    return c

def go(c, method, path, **kw):
    r = getattr(c, method)(path, **kw)
    try:
        body = r.get_json(silent=True)
    except Exception:  # noqa: BLE001
        body = None
    return r.status_code, body, r

def signed_in(profile_id, password=None):
    c = browser()
    body = {"profile_id": profile_id}
    if password is not None:
        body["password"] = password
    st, _, _ = go(c, "post", "/api/login", json=body)
    assert st == 200, f"login failed ({st})"
    return c

def names(c, path="/api/exercises"):
    return {e["name"]: e for e in c.get(path).get_json()}

def pid_of(name):
    return q("SELECT id FROM profiles WHERE name = ?", name)[0][0]

# ======================================================================== 1. one profile, no password
fresh()
check(q("SELECT name, is_admin, weekly_goal FROM profiles") == [("Me", 1, 4)], "a new database has one admin profile called Me")
check(q("SELECT COUNT(*) FROM exercises WHERE shared = 1 AND created_by IS NULL")[0][0] == 16,
      "starter exercises are shared and belong to nobody")
check(q("PRAGMA user_version")[0][0] == S.SCHEMA_VERSION, "database is on the current version")
c1 = browser()
st, body, r = go(c1, "get", "/api/exercises")
check(st == 200 and len(body) == 16, "one profile without a password: the app works with nothing to tap")
check(r.headers.get("Cache-Control") == "no-store", "API answers are never cached (they differ by profile)")
check(go(c1, "get", "/")[0] == 200 and go(c1, "get", "/static/app.js")[0] == 200, "the page and its files are public")
st, body, r = go(c1, "get", "/api/me")
check(st == 200 and body["profile"]["name"] == "Me" and body["profile_count"] == 1 and "password_hash" not in body["profile"],
      "/api/me says who you are and never includes the hash")
cookie = r.headers.get("Set-Cookie", "")
check("pt_session=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
      and f"Max-Age={auth.COOKIE_DAYS * 86400}" in cookie and "Secure" not in cookie, f"session cookie flags over HTTP: {cookie[:150]}")
token = cookie.split("pt_session=")[1].split(";")[0]
stored = q("SELECT token_hash FROM sessions")
check(len(stored) == 1 and stored[0][0] != token and len(stored[0][0]) == 64 and token not in str(q("SELECT * FROM sessions")),
      "the database keeps only a hash of the session token")
go(c1, "get", "/api/me")
check(q("SELECT COUNT(*) FROM sessions")[0][0] == 1, "a browser that already has a session doesn't get another one")
st, _, r2 = go(browser(X_Forwarded_Proto="https"), "get", "/api/me")
check("Secure" in r2.headers.get("Set-Cookie", ""), "behind an HTTPS proxy the cookie is marked Secure")
check(go(browser(), "get", "/api/profiles")[1] == [{"id": 1, "name": "Me", "has_password": False, "is_admin": True}],
      "the picker list is names and flags only")
junk = browser()
junk.set_cookie("pt_session", "not-a-real-token")
check(go(junk, "get", "/api/exercises")[0] == 200, "a stale cookie with a single open profile still works")
check(go(browser(), "get", "/api/version")[1]["version"] == A.VERSION, "the version route is public")

# ======================================================================== 2. a second profile
admin = c1
st, body, _ = go(admin, "post", "/api/profiles", json={"name": "Sam"})
check(st == 201 and body["id"], "admin adds a profile")
check(go(admin, "post", "/api/profiles", json={"name": "sam"})[0] == 400, "names are unique, ignoring case")
check(go(admin, "post", "/api/profiles", json={"name": "   "})[0] == 400, "a blank name is refused")
check(go(admin, "post", "/api/profiles", json={"name": "Al", "password": "abc"})[0] == 400, "a too-short password is refused")
st, body, _ = go(admin, "post", "/api/profiles", json={"name": "x" * 60})
check(st == 201 and len(q("SELECT name FROM profiles WHERE id = ?", body["id"])[0][0]) == 40, "long names are cut to 40 characters")
go(admin, "delete", f"/api/profiles/{body['id']}")
anon = browser()
st, body, _ = go(anon, "get", "/api/exercises")
check(st == 401 and body["needs_login"] is True, "with two profiles, a browser with no session must pick one")
check(go(anon, "post", "/api/logs", json={"entries": []})[0] == 401 and go(anon, "get", "/api/history")[0] == 401
      and go(anon, "get", "/api/export/history.csv")[0] == 401, "...for every other route too")
check(go(anon, "get", "/api/profiles")[0] == 200 and go(anon, "get", "/api/version")[0] == 200
      and go(anon, "get", "/")[0] == 200, "...except the picker, the version and the page")
check(go(anon, "get", "/api/me")[1] == {"profile": None}, "/api/me is null until you pick")
check(go(admin, "get", "/api/exercises")[0] == 200, "the admin's existing session keeps working")
sam_id, me_id = pid_of("Sam"), pid_of("Me")
sam = signed_in(sam_id)
st, body, _ = go(sam, "get", "/api/me")
check(body["profile"]["name"] == "Sam" and body["profile"]["is_admin"] is False and body["profile_count"] == 2,
      "a passwordless profile signs in with one tap")
check(go(sam, "get", "/api/exercises")[0] == 200, "...and then has access")
junk = browser(); junk.set_cookie("pt_session", "nope")
check(go(junk, "get", "/api/exercises")[0] == 401, "a stale cookie with several profiles asks to pick")
st, body, r = go(browser(), "post", "/api/login", json={"profile_id": 999})
check(st == 404, "signing in as a profile that doesn't exist is refused")

# ======================================================================== 3. what only an admin can do
checks = [
    ("post", "/api/profiles", {"json": {"name": "Zed"}}),
    ("get", "/api/export/backup.db", {}),
    ("post", "/api/restore/inspect", {}),
    ("post", "/api/restore", {}),
    ("get", "/api/restore/points", {}),
    ("post", "/api/restore/point", {"json": {"name": "x"}}),
    ("put", "/api/body_parts/1", {"json": {"name": "Neck", "color": "blue"}}),
    ("delete", "/api/body_parts/1", {}),
    ("delete", f"/api/profiles/{me_id}", {}),
]
bad = [f"{m} {p} -> {go(sam, m, p, **kw)[0]}" for m, p, kw in checks if go(sam, m, p, **kw)[0] != 403]
check(not bad, f"a non-admin is refused (403) on every admin route {bad}")
check(go(admin, "get", "/api/export/backup.db")[0] == 200 and go(admin, "get", "/api/restore/points")[0] == 200,
      "the admin can use them")
check(go(sam, "put", f"/api/profiles/{me_id}", json={"name": "Hacked"})[0] == 404
      and q("SELECT name FROM profiles WHERE id = ?", me_id)[0][0] == "Me", "you can't edit someone else's profile")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"is_admin": True})[0] == 403, "you can't make yourself an admin")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"name": "Sammy"})[0] == 200
      and q("SELECT name FROM profiles WHERE id = ?", sam_id)[0][0] == "Sammy", "you can rename yourself")
go(sam, "put", f"/api/profiles/{sam_id}", json={"name": "Sam"})
check(go(sam, "post", "/api/body_parts", json={"name": "Wrist", "color": "teal"})[0] in (200, 201),
      "anyone can still add a body part")

# ======================================================================== 4. exercises: shared and personal
starter = names(admin)
st, body, _ = go(sam, "post", "/api/exercises", json={"name": "Sam private", "sets": 2, "shared": False})
sam_private = body["id"]
st, body, _ = go(sam, "post", "/api/exercises", json={"name": "Sam shared", "sets": 2, "shared": True})
sam_shared = body["id"]
st, body, _ = go(admin, "post", "/api/exercises", json={"name": "Admin private", "sets": 2, "shared": False})
admin_private = body["id"]
st, body, _ = go(admin, "post", "/api/exercises", json={"name": "Admin shared", "sets": 2})
admin_shared = body["id"]
check(admin_shared and q("SELECT shared FROM exercises WHERE id = ?", admin_shared)[0][0] == 0,
      "with two profiles, a new exercise with no choice given is personal (a page opened before the second profile can't publish by accident)")
go(admin, "put", f"/api/exercises/{admin_shared}", json={"name": "Admin shared", "sets": 2, "shared": True})
sam_list, admin_list = names(sam), names(admin)
check("Sam private" in sam_list and "Sam private" not in admin_list, "a personal exercise is only in its owner's list")
check("Sam shared" in admin_list and "Admin shared" in sam_list and "Admin private" not in sam_list, "shared ones are in everyone's list")
check(sam_list["Sam private"]["mine"] and not sam_list["Sam private"]["shared"] and sam_list["Sam private"]["can_edit"]
      and sam_list["Sam private"]["owner_name"] == "Sam", "my personal exercise is marked mine, personal and editable")
check(not sam_list["Admin shared"]["can_edit"] and sam_list["Admin shared"]["owner_name"] == "Me", "someone else's shared exercise shows its owner and no edit rights")
check(admin_list["Sam shared"]["can_edit"], "an admin can edit a shared exercise made by someone else")
check(not sam_list[next(iter(starter))]["can_edit"] and admin_list[next(iter(starter))]["can_edit"],
      "starter exercises (no owner): admin edits, others don't")
one = {"name": "Renamed", "sets": 3}
check(go(admin, "put", f"/api/exercises/{sam_private}", json=one)[0] == 404 and go(admin, "delete", f"/api/exercises/{sam_private}")[0] == 404,
      "someone else's personal exercise looks like it isn't there (no probing)")
check(go(sam, "put", f"/api/exercises/{admin_shared}", json=one)[0] == 403 and go(sam, "delete", f"/api/exercises/{admin_shared}")[0] == 403,
      "a non-admin can't change or delete a shared exercise someone else made")
sid = starter[next(iter(starter))]["id"]
check(go(sam, "put", f"/api/exercises/{sid}", json=one)[0] == 403, "...or a starter one")
check(go(admin, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared (admin edit)", "sets": 2})[0] == 200
      and go(admin, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared", "sets": 2})[0] == 200, "an admin can edit someone's shared exercise")
check(go(admin, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared", "sets": 2, "shared": False})[0] == 403,
      "...but only its creator can change who can see it")
check(go(sam, "put", f"/api/exercises/{sam_private}", json={"name": "Sam private", "sets": 2, "shared": True})[0] == 200
      and go(sam, "put", f"/api/exercises/{sam_private}", json={"name": "Sam private", "sets": 2, "shared": False})[0] == 200,
      "the creator can switch it between shared and personal")

# ======================================================================== 5. playlists
st, body, _ = go(sam, "post", "/api/playlists", json={"name": "Sam mine", "shared": False, "exercise_ids": [sam_private, sam_shared]})
sam_pl_personal = body["id"]
check(st == 201, "a personal playlist can hold personal and shared exercises")
st, body, _ = go(sam, "post", "/api/playlists", json={"name": "Sam everyone", "shared": True, "exercise_ids": [sam_private]})
check(st == 400 and "can't go in a playlist that everyone can see" in body["error"], "a shared playlist can't hold a personal exercise")
st, body, _ = go(sam, "post", "/api/playlists", json={"name": "Sam everyone", "shared": True, "exercise_ids": [sam_shared, admin_shared]})
sam_pl_shared = body["id"]
check(st == 201, "a shared playlist of shared exercises is fine")
check(go(sam, "post", "/api/playlists", json={"name": "Bad", "exercise_ids": [admin_private]})[0] == 400
      and go(sam, "post", "/api/playlists", json={"name": "Bad", "exercise_ids": ["x"]})[0] == 400
      and go(sam, "post", "/api/playlists", json={"name": "Bad", "exercise_ids": [987654]})[0] == 400,
      "a playlist can't contain an exercise you can't see, or one that doesn't exist")
q("INSERT INTO playlists (name, shared, created_by) VALUES ('Starter routine', 1, NULL)")  # like the ones that ship with the app
pl_admin, pl_sam = {p["name"]: p for p in admin.get("/api/playlists").get_json()}, {p["name"]: p for p in sam.get("/api/playlists").get_json()}
check("Sam mine" not in pl_admin and "Sam mine" in pl_sam and "Sam everyone" in pl_admin, "personal playlists stay private; shared ones are visible")
check(pl_admin["Sam everyone"]["can_edit"] and not pl_admin["Sam everyone"]["mine"] and pl_admin["Sam everyone"]["owner_name"] == "Sam"
      and pl_sam["Sam everyone"]["mine"], "playlist ownership flags are right")
check([i["name"] for i in pl_sam["Sam mine"]["items"]] == ["Sam private", "Sam shared"], "playlist items keep their order")
check(go(admin, "put", f"/api/playlists/{sam_pl_personal}", json={"name": "x", "exercise_ids": []})[0] == 404
      and go(admin, "delete", f"/api/playlists/{sam_pl_personal}")[0] == 404, "someone else's personal playlist isn't reachable")
check(go(admin, "put", f"/api/playlists/{sam_pl_shared}", json={"name": "Sam everyone", "exercise_ids": [sam_shared]})[0] == 200,
      "an admin can edit a shared playlist")
check(go(admin, "put", f"/api/playlists/{sam_pl_shared}", json={"name": "Sam everyone", "shared": False, "exercise_ids": [sam_shared]})[0] == 403,
      "...but can't make it personal")
st, body, _ = go(admin, "put", f"/api/playlists/{sam_pl_shared}", json={"name": "Sam everyone", "exercise_ids": [sam_shared, sam_private]})
check(st == 400, "...and can't add an exercise they can't see")
st, body, _ = go(sam, "put", f"/api/playlists/{sam_pl_personal}", json={"name": "Sam mine", "shared": True, "exercise_ids": [sam_private]})
check(st == 400, "a personal playlist with a personal exercise can't be made shared")
star_pl = [p for p in pl_sam.values() if p["owner_name"] is None][0]
check(not star_pl["can_edit"] and go(sam, "delete", f"/api/playlists/{star_pl['id']}")[0] == 403
      and go(sam, "put", f"/api/playlists/{star_pl['id']}", json={"name": "x", "exercise_ids": []})[0] == 403,
      "a starter playlist can't be changed by a non-admin")
st, body, _ = go(sam, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared", "sets": 2, "shared": False})
check(st == 409, "an exercise in a shared playlist can't be made personal until it's taken out")
check(go(sam, "delete", f"/api/playlists/{sam_pl_shared}")[0] == 200 and go(sam, "delete", f"/api/playlists/{sam_pl_personal}")[0] == 200,
      "you can delete your own playlists")
check(go(sam, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared", "sets": 2, "shared": False})[0] == 200,
      "...after which the exercise can be made personal")
go(sam, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared", "sets": 2, "shared": True})

# ======================================================================== 6. history, goal and CSV belong to the profile
first = starter[next(iter(starter))]["id"]
go(admin, "post", "/api/logs", json={"date": "2026-12-29", "entries": [{"exercise_id": first, "sets_done": 3}, {"exercise_id": admin_private, "sets_done": 2}]})
st, body, _ = go(sam, "post", "/api/logs", json={"date": "2026-12-30", "entries": [{"exercise_id": first, "sets_done": 4}, {"exercise_id": admin_private, "sets_done": 2}, {"exercise_id": sam_private, "sets_done": 1}]})
check(body["logged"] == 2, "you can only log exercises you can see")
ha, hs = admin.get("/api/history?today=2026-12-31").get_json(), sam.get("/api/history?today=2026-12-31").get_json()
check(list(ha["days"]) == ["2026-12-29"] and list(hs["days"]) == ["2026-12-30"], "each profile's history shows only its own days")
check(ha["total_sets"] == 5 and hs["total_sets"] == 5, "...and its own totals")
csv_a, csv_s = admin.get("/api/export/history.csv").get_data(as_text=True), sam.get("/api/export/history.csv").get_data(as_text=True)
check("2026-12-29" in csv_a and "2026-12-30" not in csv_a and "2026-12-30" in csv_s and "2026-12-29" not in csv_s,
      "the CSV export has only your own rows")
admin_row = ha["days"]["2026-12-29"]["items"][0]["id"]
go(sam, "delete", f"/api/logs/{admin_row}")
check(q("SELECT COUNT(*) FROM history WHERE id = ?", admin_row)[0][0] == 1, "deleting someone else's log entry does nothing")
sam_row = hs["days"]["2026-12-30"]["items"][0]["id"]
go(sam, "delete", f"/api/logs/{sam_row}")
check(q("SELECT COUNT(*) FROM history WHERE id = ?", sam_row)[0][0] == 0, "deleting your own works")
go(sam, "post", "/api/logs", json={"date": "2026-12-30", "entries": [{"exercise_id": first, "sets_done": 4}]})
import csv as _csv, exports as _exports
_all = list(_csv.DictReader(io.StringIO(_exports.history_csv(sqlite3.connect(A.DB_PATH)))))
check(list(_all[0].keys())[-1] == "profile" and {r["profile"] for r in _all} == {"Me", "Sam"}
      and len(_all) == q("SELECT COUNT(*) FROM history")[0][0],
      "the backup's history.csv holds everyone's rows, with a last column naming the profile")
check(list(_csv.DictReader(io.StringIO(csv_a)))[0].keys().__contains__("profile") is False, "...while a person's own export keeps the original columns")
check(go(sam, "put", "/api/settings", json={"weekly_goal": 6})[0] == 200 and sam.get("/api/history").get_json()["weekly_goal"] == 6
      and admin.get("/api/history").get_json()["weekly_goal"] == 4, "the weekly goal is per profile")

# ======================================================================== 7. passwords, sessions and the throttle
sam2 = signed_in(sam_id)          # Sam on a second device
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"new_password": "abc"})[0] == 400
      and go(sam, "put", f"/api/profiles/{sam_id}", json={"new_password": "x" * 129})[0] == 400, "password length rules")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"new_password": "swordfish"})[0] == 200, "a profile can set its own password")
h = q("SELECT password_hash FROM profiles WHERE id = ?", sam_id)[0][0]
check(h.startswith("scrypt$") and "swordfish" not in h, "...stored as a salted scrypt hash")
check(go(sam, "get", "/api/exercises")[0] == 200, "the browser that set it stays signed in")
check(go(sam2, "get", "/api/exercises")[0] == 401, "...and every other browser is signed out")
check({p["name"]: p for p in go(browser(), "get", "/api/profiles")[1]}["Sam"]["has_password"] is True, "the picker shows that Sam has a password")
c = browser()
st, body, _ = go(c, "post", "/api/login", json={"profile_id": sam_id})
check(st == 401 and body["needs_password"] is True and q("SELECT COUNT(*) FROM login_failures")[0][0] == 0,
      "signing in without a password fails, and isn't counted as a wrong guess")
for i in range(1, 5):
    st, body, _ = go(c, "post", "/api/login", json={"profile_id": sam_id, "password": f"wrong{i}"})
    check(st == 401 and body["retry_after"] == 0, f"wrong password number {i} is answered normally")
st, body, _ = go(c, "post", "/api/login", json={"profile_id": sam_id, "password": "wrong5"})
check(st == 401 and body["retry_after"] == auth.FIRST_DELAY, "the fifth wrong password starts the wait (as the README says)")
st, body, _ = go(c, "post", "/api/login", json={"profile_id": sam_id, "password": "wrong6"})
check(st == 429 and q("SELECT failures FROM login_failures")[0][0] == 5, "a sixth try during the wait is refused without being checked or counted")
st, body, _ = go(c, "post", "/api/login", json={"profile_id": sam_id, "password": "swordfish"})
check(st == 429 and 0 < body["retry_after"] <= auth.FIRST_DELAY, "during the delay even the right password is refused")
check(go(c, "get", "/api/exercises")[0] == 401, "...and nothing was signed in")
check(go(signed_in(me_id), "get", "/api/exercises")[0] == 200, "other profiles are not locked out by it")
q("UPDATE login_failures SET locked_until = 0")
st, body, r = go(c, "post", "/api/login", json={"profile_id": sam_id, "password": "swordfish"})
check(st == 200 and body["profile"]["name"] == "Sam" and "pt_session" in r.headers.get("Set-Cookie", ""), "after the wait the right password works")
check(q("SELECT COUNT(*) FROM login_failures")[0][0] == 0, "...and the miss count resets")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"new_password": "newpass1"})[0] == 401
      and go(sam, "put", f"/api/profiles/{sam_id}", json={"new_password": "newpass1", "current_password": "nope"})[0] == 401,
      "changing your own password needs the current one")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"new_password": "newpass1", "current_password": "swordfish"})[0] == 200
      and go(c, "post", "/api/login", json={"profile_id": sam_id, "password": "newpass1"})[0] == 200, "...and then it changes")
q("DELETE FROM login_failures")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"remove_password": True})[0] == 401, "removing it needs the current one too")
check(go(sam, "put", f"/api/profiles/{sam_id}", json={"remove_password": True, "current_password": "newpass1"})[0] == 200
      and q("SELECT password_hash FROM profiles WHERE id = ?", sam_id)[0][0] is None, "...and then it's gone")
check(go(admin, "put", f"/api/profiles/{sam_id}", json={"new_password": "resetbyadmin"})[0] == 200
      and go(browser(), "post", "/api/login", json={"profile_id": sam_id, "password": "resetbyadmin"})[0] == 200,
      "an admin can set a password for someone who forgot theirs")
check(q("SELECT COUNT(*) FROM sessions WHERE profile_id = ?", sam_id)[0][0] == 1 and go(sam, "get", "/api/exercises")[0] == 401,
      "...which signs that profile out everywhere (only the new sign-in remains)")
go(admin, "put", f"/api/profiles/{sam_id}", json={"remove_password": True})
check(q("SELECT password_hash FROM profiles WHERE id = ?", sam_id)[0][0] is None, "an admin can remove a password")
sam = signed_in(sam_id)
check(go(sam, "post", "/api/logout")[0] == 200 and go(sam, "get", "/api/exercises")[0] == 401, "signing out ends the session")
check(go(browser(), "post", "/api/logout")[0] == 200, "signing out with no session is harmless")
sam = signed_in(sam_id)

# ======================================================================== 8. admins and deleting profiles
check(go(admin, "put", f"/api/profiles/{me_id}", json={"is_admin": False})[0] == 400, "the only admin can't step down")
check(go(admin, "delete", f"/api/profiles/{me_id}")[0] == 400, "...or be deleted")
check(go(admin, "put", f"/api/profiles/{sam_id}", json={"is_admin": True})[0] == 200 and go(sam, "get", "/api/export/backup.db")[0] == 200,
      "an admin can make someone else an admin")
check(go(sam, "put", f"/api/profiles/{me_id}", json={"is_admin": False})[0] == 200
      and go(sam, "put", f"/api/profiles/{sam_id}", json={"is_admin": False})[0] == 400, "...and with two admins one can step down, the last can't")
go(sam, "put", f"/api/profiles/{me_id}", json={"is_admin": True})
go(admin, "put", f"/api/profiles/{sam_id}", json={"is_admin": False})
sam_exercises = q("SELECT id FROM exercises WHERE created_by = ?", sam_id)
go(sam, "post", "/api/playlists", json={"name": "Sam mine 2", "shared": False, "exercise_ids": [sam_private]})
go(sam, "post", "/api/playlists", json={"name": "Sam everyone 2", "shared": True, "exercise_ids": [sam_shared]})
check(go(admin, "delete", f"/api/profiles/{sam_id}")[0] == 200, "an admin can delete a profile")
check(q("SELECT COUNT(*) FROM history WHERE profile_id = ?", sam_id)[0][0] == 0 and q("SELECT COUNT(*) FROM sessions WHERE profile_id = ?", sam_id)[0][0] == 0,
      "...which removes their history and sign-ins")
check(q("SELECT COUNT(*) FROM history WHERE profile_id IS NULL")[0][0] == 0 and q("SELECT COUNT(*) FROM history")[0][0] == 2,
      "...and nobody else's history")
check(q("SELECT archived FROM exercises WHERE id = ?", sam_private)[0][0] == 1 and q("SELECT COUNT(*) FROM playlists WHERE name = 'Sam mine 2'")[0][0] == 0,
      "their personal exercises and playlists go with them")
check(q("SELECT archived, created_by FROM exercises WHERE id = ?", sam_shared)[0] == (0, None)
      and q("SELECT COUNT(*) FROM playlists WHERE name = 'Sam everyone 2' AND created_by IS NULL")[0][0] == 1,
      "what they shared stays for everyone, owned by nobody")
check("Sam shared" in names(admin) and go(admin, "put", f"/api/exercises/{sam_shared}", json={"name": "Sam shared", "sets": 2})[0] == 200,
      "...and an admin can still edit it")
check(go(sam, "get", "/api/exercises")[0] == 200, "with one profile left and no password, the old browser is simply let in")
check(go(admin, "delete", f"/api/profiles/{me_id}")[0] == 400, "the last profile can't be deleted")
check(go(admin, "delete", "/api/profiles/999")[0] == 404, "deleting a profile that isn't there says so")
st, body, _ = go(admin, "post", "/api/profiles", json={"name": "Pat", "password": "hunter22", "is_admin": True})
pat_id = body["id"]
check(st == 201 and q("SELECT is_admin FROM profiles WHERE id = ?", pat_id)[0][0] == 1, "profiles can be created with a password and as an admin")
pat = signed_in(pat_id, "hunter22")
st, _, r = go(pat, "delete", f"/api/profiles/{pat_id}")
check(st == 200 and "pt_session=;" in r.headers.get("Set-Cookie", "") and q("SELECT COUNT(*) FROM profiles WHERE id = ?", pat_id)[0][0] == 0,
      "an admin can delete themselves when another admin exists, and their cookie is cleared")

# ======================================================================== 9. a password on the only profile turns the picker on
fresh()
only = browser()
go(only, "get", "/api/me")
check(go(only, "put", "/api/profiles/1", json={"new_password": "opensesame"})[0] == 200, "the only profile can set a password")
check(go(only, "get", "/api/exercises")[0] == 200, "the browser that set it stays signed in")
check(go(browser(), "get", "/api/exercises")[0] == 401 and go(browser(), "get", "/api/me")[1] == {"profile": None},
      "a single profile with a password is no longer open to a browser without a session")
check(go(browser(), "post", "/api/login", json={"profile_id": 1, "password": "opensesame"})[0] == 200, "...and signs in with it")
st, _, _ = go(browser(), "post", "/api/profiles", json={"name": "Nope"})
check(st == 401, "nobody can create profiles without signing in")

# ======================================================================== 10. cross-site writes
fresh()
cs = browser(Sec_Fetch_Site="cross-site")
check(go(cs, "post", "/api/login", json={"profile_id": 1})[0] == 403 and go(cs, "post", "/api/profiles", json={"name": "Evil"})[0] == 403
      and go(cs, "put", "/api/profiles/1", json={"remove_password": True})[0] == 403, "other websites can't sign in, create or change profiles")
check(q("SELECT COUNT(*) FROM profiles")[0][0] == 1, "...and nothing was created")
check(go(browser(Sec_Fetch_Site="same-origin"), "post", "/api/login", json={"profile_id": 1})[0] == 200, "same-origin requests are fine")

# ======================================================================== 11. auth helpers on their own
check(auth.verify_password("pw12", auth.hash_password("pw12")) and not auth.verify_password("pw13", auth.hash_password("pw12")),
      "scrypt hashes verify only the right password")
check(auth.hash_password("pw12") != auth.hash_password("pw12"), "...with a different salt each time")
ok = True
for bad in (None, "", "garbage", "scrypt$1$2$3", "md5$1$1$1$AA==$AA==", "scrypt$x$8$1$AA==$AA==", "scrypt$16384$8$1$!!!$!!!"):
    ok = ok and auth.verify_password("pw12", bad) is False
check(ok, "malformed stored values never verify (and never raise)")
t0 = time.time()
check(auth.verify_password("pw12", "scrypt$1073741824$8$1$c2FsdA==$ZGlnZXN0") is False and time.time() - t0 < 2,
      "a stored value demanding huge memory is refused quickly instead of tried")
conn = sqlite3.connect(A.DB_PATH); conn.row_factory = sqlite3.Row; conn.execute("PRAGMA foreign_keys = ON")
conn.execute("DELETE FROM sessions")
tok = auth.start_session(conn, 1, now=1000.0)
check(auth.session_profile(conn, tok, now=1000.0 + 60)["id"] == 1 and conn.execute("SELECT last_seen FROM sessions").fetchone()[0] == 1000.0,
      "last_seen isn't rewritten on every request")
check(auth.session_profile(conn, tok, now=1000.0 + 2 * 86400) is not None and conn.execute("SELECT last_seen FROM sessions").fetchone()[0] == 1000.0 + 2 * 86400,
      "...but is refreshed once a day")
check(auth.session_profile(conn, tok, now=1000.0 + 2 * 86400 + 181 * 86400) is None and conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0,
      "a browser idle for 180 days is signed out and its session removed")
check(auth.session_profile(conn, None) is None and auth.session_profile(conn, "x" * 500) is None, "empty and oversized tokens are ignored")
delays = [auth.record_failure(conn, 1, now=0.0) for _ in range(11)]
check(delays == [0, 0, 0, 0, 30, 60, 120, 240, 480, 900, 900], f"the delay doubles and is capped: {delays}")
check(auth.retry_after(conn, 1, now=100.0) == 800 and auth.retry_after(conn, 1, now=2000.0) == 0, "retry_after counts down")
for _ in range(60):
    auth.start_session(conn, 1)
auth.limit_sessions(conn, 1, keep=50)
check(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 50, "a profile never keeps more than 50 sessions")
conn.close()

# ======================================================================== 12. migrating a version 1 database
V1 = """
CREATE TABLE body_parts (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT 'blue', position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, sets INTEGER, reps INTEGER, reps_max INTEGER,
    hold_seconds INTEGER, duration_seconds INTEGER, per_side INTEGER NOT NULL DEFAULT 0, weight_lbs REAL,
    notes TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE exercise_parts (exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE,
    part_id INTEGER NOT NULL REFERENCES body_parts(id) ON DELETE CASCADE, PRIMARY KEY (exercise_id, part_id));
CREATE TABLE playlists (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL);
CREATE TABLE playlist_items (id INTEGER PRIMARY KEY AUTOINCREMENT, playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id) ON DELETE CASCADE, position INTEGER NOT NULL);
CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, log_date TEXT NOT NULL, exercise_id INTEGER, exercise_name TEXT NOT NULL,
    sets_done INTEGER NOT NULL, parts TEXT NOT NULL DEFAULT '[]', playlist_name TEXT, logged_at TEXT NOT NULL);
CREATE INDEX idx_history_date ON history(log_date);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE saved_workouts (id TEXT PRIMARY KEY, saved_at TEXT NOT NULL);
INSERT INTO body_parts (name, color, position) VALUES ('Knee', 'red', 0);
INSERT INTO exercises (name, sets) VALUES ('Old squat', 3), ('Old bridge', 2);
INSERT INTO exercise_parts VALUES (1, 1), (2, 1);
INSERT INTO playlists (name) VALUES ('Old routine');
INSERT INTO playlist_items (playlist_id, exercise_id, position) VALUES (1, 2, 0), (1, 1, 1);
INSERT INTO history (log_date, exercise_id, exercise_name, sets_done, parts, logged_at) VALUES
    ('2026-12-01', 1, 'Old squat', 3, '[{"name":"Knee","color":"red"}]', '2026-12-01T09:00:00'),
    ('2026-12-02', 2, 'Old bridge', 2, '[]', '2026-12-02T09:00:00');
INSERT INTO settings VALUES ('weekly_goal', '5'), ('seeded', '1');
PRAGMA user_version = 1;
"""
def make_v1(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path); conn.executescript(V1); conn.close()
    return path

v1 = make_v1(os.path.join(tmp, "v1", "pt.db"))
conn = sqlite3.connect(v1)
S.migrate(conn)
check(conn.execute("PRAGMA user_version").fetchone()[0] == S.SCHEMA_VERSION, "migration sets the new version")
check(conn.execute("SELECT name, is_admin, weekly_goal, password_hash FROM profiles").fetchall() == [("Me", 1, 5, None)],
      "...creates one admin profile called Me with the old weekly goal and no password")
check(conn.execute("SELECT COUNT(*) FROM history WHERE profile_id = 1").fetchone()[0] == 2, "...and gives it all the history")
check(conn.execute("SELECT COUNT(*) FROM exercises WHERE shared = 1 AND created_by = 1").fetchone()[0] == 2
      and conn.execute("SELECT COUNT(*) FROM playlists WHERE shared = 1 AND created_by = 1").fetchone()[0] == 1,
      "...and shares every existing exercise and playlist, owned by that profile")
conn.execute("INSERT INTO exercises (name, shared) VALUES ('Starter later', 1)"); conn.commit()
S.migrate(conn); S.migrate(conn)
check(conn.execute("PRAGMA user_version").fetchone()[0] == S.SCHEMA_VERSION and conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 1
      and conn.execute("SELECT created_by FROM exercises WHERE name = 'Starter later'").fetchone()[0] is None,
      "running it again changes nothing (items with no owner stay that way)")
conn.close()

A.DB_PATH = make_v1(os.path.join(tmp, "v1app", "pt.db")); A.DATA_DIR = os.path.dirname(A.DB_PATH)
A.init_db()
old = browser()
hist = old.get("/api/history?today=2026-12-02").get_json()
check(hist["weekly_goal"] == 5 and hist["total_days"] == 2 and len(names(old)) == 2,
      "the app starts on a version 1 database, with all its data, no sign-in needed, and nothing re-seeded")
check(old.get("/api/playlists").get_json()[0]["name"] == "Old routine" and old.get("/api/playlists").get_json()[0]["can_edit"],
      "...and the old playlist is editable by the one profile")

# ======================================================================== 13. restoring backups
def upload(c, path, url="/api/restore"):
    with open(path, "rb") as f:
        return go(c, "post", url, data={"file": (io.BytesIO(f.read()), "pt.db")}, content_type="multipart/form-data")

# a version 1 backup into a running version 2 app with two profiles
fresh()
a = browser()
go(a, "post", "/api/profiles", json={"name": "Sam", "password": "keepme99"})
sam = signed_in(pid_of("Sam"), "keepme99")
check(q("SELECT COUNT(*) FROM sessions")[0][0] >= 1, "(setup) sessions exist")
admin = signed_in(pid_of("Me"))
v1_backup = make_v1(os.path.join(tmp, "v1-backup", "pt.db"))  # a real version 1 file, never migrated
st, body, _ = upload(admin, v1_backup, "/api/restore/inspect")
check(st == 200 and body["summary"]["profiles"] == 0 and "profiles" not in body["text"], "inspect accepts a version 1 backup")
st, body, _ = upload(admin, v1_backup)
check(st == 200, f"restoring a version 1 backup works {body}")
check(q("SELECT name, is_admin FROM profiles") == [("Me", 1)] and q("SELECT COUNT(*) FROM sessions")[0][0] == 0,
      "...leaves one admin profile and nobody signed in")
fresh_browser = browser()
check(fresh_browser.get("/api/history").get_json()["total_days"] == 2 and q("SELECT COUNT(*) FROM history WHERE profile_id IS NULL")[0][0] == 0,
      "...and the old history is there under that profile")
check(q("SELECT COUNT(*) FROM settings WHERE key = 'seeded'")[0][0] == 1, "...and the starter exercises don't come back")

# a version 2 backup with two profiles, a password, and history, restored into a different database
fresh()
a = browser()
go(a, "post", "/api/profiles", json={"name": "Sam", "password": "keepme99"})
sam = signed_in(pid_of("Sam"), "keepme99")
ex_first = sam.get("/api/exercises").get_json()[0]["id"]
go(sam, "post", "/api/logs", json={"date": "2026-12-30", "entries": [{"exercise_id": ex_first, "sets_done": 2}]})
admin = signed_in(pid_of("Me"))
st, _, r = go(admin, "get", "/api/export/backup.db")
backup_v2 = os.path.join(tmp, "backup-v2.db")
open(backup_v2, "wb").write(r.data)
check(st == 200 and R.inspect(backup_v2)["profiles"] == 2 and "for 2 profiles" in R.describe(R.inspect(backup_v2)), "a backup says how many profiles it holds")
fresh()
admin2 = browser()
st, body, _ = upload(admin2, backup_v2)
check(st == 200 and q("SELECT COUNT(*) FROM profiles")[0][0] == 2, "restoring it brings the profiles back")
check(q("SELECT COUNT(*) FROM sessions")[0][0] == 0, "...and nobody who was signed in when the backup was made stays signed in")
check(go(browser(), "get", "/api/exercises")[0] == 401, "...and the picker is on, because there are two profiles")
sam_back = signed_in(pid_of("Sam"), "keepme99")
check(sam_back.get("/api/history").get_json()["total_days"] == 1 and browser().get("/api/profiles").get_json()[1]["has_password"],
      "...Sam signs in with the same password and still has their history")

# hand-edited backups
bad = os.path.join(tmp, "bad-profiles.db")
conn = sqlite3.connect(backup_v2); conn.backup(sqlite3.connect(bad)); conn.close()
c2 = sqlite3.connect(bad); c2.execute("DROP TABLE sessions"); c2.execute("DROP TABLE login_failures"); c2.execute("DROP TABLE profiles")
c2.execute("CREATE TABLE profiles (id INTEGER PRIMARY KEY, nickname TEXT)"); c2.commit(); c2.close()
try:
    R.inspect(bad); refused = False
except R.RestoreError:
    refused = True
check(refused, "a backup whose profiles table has the wrong layout is refused")
nope = os.path.join(tmp, "no-admin.db")
conn = sqlite3.connect(backup_v2); conn.backup(sqlite3.connect(nope)); conn.close()
c3 = sqlite3.connect(nope); c3.execute("UPDATE profiles SET is_admin = 0"); c3.execute("UPDATE history SET profile_id = NULL"); c3.commit(); c3.close()
fresh()
st, body, _ = upload(browser(), nope)
check(st == 200 and q("SELECT COUNT(*) FROM profiles WHERE is_admin = 1")[0][0] == 1 and q("SELECT COUNT(*) FROM history WHERE profile_id IS NULL")[0][0] == 0,
      "a backup with no admin or with unowned history is repaired on restore")

# ======================================================================== 14. found in review
import shutil, subprocess, threading

def finishes_within(seconds, fn):
    out = []
    t = threading.Thread(target=lambda: out.append(fn()), daemon=True); t.start(); t.join(seconds)
    return (out[0] if out else None), bool(out)

# a session more than a day old must not make a restore hang (it used to hold the write lock for the whole request)
fresh()
old_c = browser(); go(old_c, "get", "/api/me")
check(q("SELECT COUNT(*) FROM sessions")[0][0] == 1, "(setup) one session")
q("UPDATE sessions SET last_seen = last_seen - 172800")
go(old_c, "get", "/api/exercises")
check(abs(q("SELECT last_seen FROM sessions")[0][0] - time.time()) < 60, "the 'last seen' time is saved even on a read-only request")
q("UPDATE sessions SET last_seen = last_seen - 172800")
bk = os.path.join(tmp, "old-session.db"); __import__("exports").snapshot(A.DB_PATH, bk)
res, done = finishes_within(25, lambda: upload(old_c, bk)[0])
check(done and res == 200, f"restoring with a day-old session finishes instead of hanging ({'ok' if done else 'HUNG'})")

# a locked database makes a restore give up instead of waiting for ever
fresh()
bk2 = os.path.join(tmp, "locked.db"); __import__("exports").snapshot(A.DB_PATH, bk2)
holder = sqlite3.connect(A.DB_PATH); holder.execute("BEGIN IMMEDIATE")
orig_deadline = R._deadline; R._deadline = lambda seconds: orig_deadline(1)
t0 = time.time()
try:
    R.apply(A.DB_PATH, bk2); gave_up = False
except R.RestoreError as e:
    gave_up = "busy" in str(e)
finally:
    R._deadline = orig_deadline; holder.rollback(); holder.close()
check(gave_up and time.time() - t0 < 20, "a restore against a locked database stops with a clear message")
check(not [f for f in os.listdir(A.DATA_DIR) if f.startswith("restore-")  and f.endswith(".db") and f != "restore-points"], "...and leaves no scratch file behind")

# a failure while preparing the backup leaves the live data exactly as it was
fresh()
def dump_live():
    cc = sqlite3.connect(A.DB_PATH)
    try: return {t: cc.execute(f"select * from {t} order by rowid").fetchall() for t in ("exercises", "profiles", "history", "settings")}
    finally: cc.close()
before = dump_live(); good = os.path.join(tmp, "prep-fails.db"); __import__("exports").snapshot(A.DB_PATH, good)
real_prepare = R._prepare
def boom(conn): raise sqlite3.OperationalError("simulated")
R._prepare = boom
try:
    R.apply(A.DB_PATH, good); failed_cleanly = False
except R.RestoreError:
    failed_cleanly = True
finally:
    R._prepare = real_prepare
check(failed_cleanly and dump_live() == before, "if preparing the backup fails, the live database is untouched and the error is readable")

# the profile list doesn't say who is an admin until you are in
fresh()
adm = browser(); go(adm, "get", "/api/me"); go(adm, "post", "/api/profiles", json={"name": "Sam"})
check(all("is_admin" not in p for p in go(browser(), "get", "/api/profiles")[1]), "before picking a profile, the list shows names and password flags only")
check(any(p.get("is_admin") for p in go(adm, "get", "/api/profiles")[1]), "...once signed in, it also says who is an admin")

# a workout started as one profile is not saved as another, and entries nobody can log are reported
me_id, sam_id = pid_of("Me"), pid_of("Sam")
samc = signed_in(sam_id)
go(adm, "post", "/api/exercises", json={"name": "Hidden from Sam", "shared": False}); hidden = q("SELECT id FROM exercises WHERE name = 'Hidden from Sam'")[0][0]
shared_ex = [e for e in samc.get("/api/exercises").get_json()][0]["id"]
st, body, _ = go(samc, "post", "/api/logs", json={"profile_id": me_id, "workout_id": "w-wrong", "entries": [{"exercise_id": shared_ex, "sets_done": 2}]})
check(st == 409 and body["wrong_profile"] and q("SELECT COUNT(*) FROM history")[0][0] == 0 and q("SELECT COUNT(*) FROM saved_workouts")[0][0] == 0,
      "a workout started as someone else is refused, and not marked as saved, so it can be sent again")
st, body, _ = go(samc, "post", "/api/logs", json={"profile_id": sam_id, "workout_id": "w-ok", "entries": [{"exercise_id": shared_ex, "sets_done": 2}, {"exercise_id": hidden, "sets_done": 3}]})
check(st == 201 and body == {"logged": 1, "skipped": 1}, f"the answer says how many entries could not be logged: {body}")
check(go(samc, "post", "/api/logs", json={"entries": [{"exercise_id": shared_ex, "sets_done": 1}]})[0] == 201, "older phones that send no profile id still work")

# a password reset clears the wait the old wrong guesses earned
pw_c = signed_in(sam_id)
go(pw_c, "put", f"/api/profiles/{sam_id}", json={"new_password": "first-pass"})
q("DELETE FROM login_failures")
statuses = []
def guess(i): statuses.append(go(browser(), "post", "/api/login", json={"profile_id": sam_id, "password": f"bad{i}"})[0])
threads = [threading.Thread(target=guess, args=(i,)) for i in range(12)]; [t.start() for t in threads]; [t.join() for t in threads]
check(sorted(statuses) == [401] * 5 + [429] * 7, f"twelve wrong guesses at once: only the first five are answered, the rest must wait {sorted(statuses)}")
check(go(browser(), "post", "/api/login", json={"profile_id": sam_id, "password": "first-pass"})[0] == 429, "(setup) Sam is now locked out")
check(go(adm, "put", f"/api/profiles/{sam_id}", json={"new_password": "reset-pass"})[0] == 200
      and go(browser(), "post", "/api/login", json={"profile_id": sam_id, "password": "reset-pass"})[0] == 200,
      "after an admin resets the password, Sam can sign in straight away")

# deleting a profile saves a copy first, so it can be undone from Earlier versions
rp = os.path.join(A.DATA_DIR, "restore-points")
n_before = len(os.listdir(rp)) if os.path.isdir(rp) else 0
go(adm, "post", "/api/logs", json={"entries": [{"exercise_id": shared_ex, "sets_done": 1}]})
go(samc, "post", "/api/logs", json={"entries": [{"exercise_id": shared_ex, "sets_done": 1}]})
st = go(adm, "delete", f"/api/profiles/{sam_id}")[0]
points = sorted(os.listdir(rp)) if os.path.isdir(rp) else []
check(st == 200 and len(points) == n_before + 1 and R.inspect(os.path.join(rp, points[-1]))["profiles"] == 2,
      "deleting a profile first saves a copy that still has them")
check(any(x["summary"]["profiles"] == 2 for x in R.list_points(A.DB_PATH)), "...and it shows up under Earlier versions")

# history never stays without an owner (0.1.0 code run for a while, or a hand edit, then upgraded again)
fresh()
conn = sqlite3.connect(A.DB_PATH)
for d in ("2026-12-01", "2026-12-02"):
    conn.execute("INSERT INTO history (log_date, exercise_name, sets_done, parts, logged_at) VALUES (?, 'x', 1, '[]', '2026-12-01T09:00:00')", (d,))
conn.execute("UPDATE history SET profile_id = 999 WHERE log_date = '2026-12-02'"); conn.commit()
S.migrate(conn)
check(conn.execute("SELECT COUNT(*) FROM history WHERE profile_id = (SELECT id FROM profiles WHERE is_admin = 1)").fetchone()[0] == 2,
      "history with no owner, or pointing at a profile that's gone, goes to the admin on the next start")
conn.close()

# hostile or damaged backups
fresh()
admin_b = browser(); go(admin_b, "get", "/api/me")
base = os.path.join(tmp, "hostile-base.db"); __import__("exports").snapshot(A.DB_PATH, base)
def variant(name, *sql):
    path = os.path.join(tmp, name); shutil.copy(base, path)
    cc = sqlite3.connect(path)
    for stmt in sql: cc.execute(stmt)
    cc.commit(); cc.close(); return path
def refused(path):
    try: R.inspect(path); return False
    except R.RestoreError: return True
check(refused(variant("text-reps.db", "UPDATE exercises SET reps = '<img src=x onerror=alert(1)>' WHERE id = 1")), "a backup with text where a number belongs is refused")
check(refused(variant("text-sets.db", "INSERT INTO history (log_date, exercise_name, sets_done, parts, logged_at) VALUES ('2026-12-01', 'x', 'many', '[]', 'now')")),
      "...also in the history")
check(refused(variant("trigger.db", "CREATE TRIGGER t AFTER INSERT ON history BEGIN SELECT 1; END")), "a backup with a trigger is refused")
check(refused(variant("view.db", "CREATE VIEW v AS SELECT 1")), "...or a view")
check(refused(variant("no-created.db", "DROP TABLE sessions", "DROP TABLE login_failures", "DROP TABLE profiles", "CREATE TABLE profiles (id INTEGER PRIMARY KEY, name TEXT, password_hash TEXT, is_admin INTEGER, weekly_goal INTEGER)")),
      "a profiles table missing a column is refused before anything is touched")
orphan = variant("orphans.db", "DELETE FROM profiles")  # foreign keys are off here, so the history stays behind
check(R.inspect(orphan)["profiles"] == 0, "(setup) a backup with no profiles")
fresh()
check(R.apply(A.DB_PATH, orphan) and q("SELECT COUNT(*), SUM(is_admin) FROM profiles")[0] == (1, 1), "restoring a backup with no profiles leaves one admin")

# the summary says how many profiles have a password, so the confirmation can warn
check(R.inspect(backup_v2)["password_profiles"] == 1 and R.inspect(v1_backup)["password_profiles"] == 0,
      "a backup reports how many of its profiles have a password")

# the lost-password command
fresh()
lost = browser(); go(lost, "get", "/api/me"); go(lost, "put", "/api/profiles/1", json={"new_password": "forgotten1"})
script = os.path.join(APP, "reset_password.py")
run = lambda *a: subprocess.run([sys.executable, script, "--db", A.DB_PATH, *a], capture_output=True, text=True)
p0 = run(); p1 = run("--profile", "me")
check(p0.returncode == 0 and "Me" in p0.stdout and "has a password" in p0.stdout, "the command lists the profiles")
check(p1.returncode == 0 and "Nothing changed" in p1.stdout and q("SELECT password_hash FROM profiles")[0][0] is not None, "without --yes it only says what it would do")
check(run("--profile", "nobody", "--yes").returncode != 0 and q("SELECT password_hash FROM profiles")[0][0] is not None, "an unknown name is refused")
p2 = run("--profile", "ME", "--yes")
check(p2.returncode == 0 and q("SELECT password_hash FROM profiles")[0][0] is None and q("SELECT COUNT(*) FROM sessions")[0][0] == 0
      and go(browser(), "get", "/api/exercises")[0] == 200, "--yes removes the password, signs the profile out everywhere, and the app is open again")

# ======================================================================== 15. found in QA
fresh()
me_id = pid_of("Me")
adm = signed_in(me_id)
go(adm, "post", "/api/profiles", json={"name": "Sam"})
sam_id = pid_of("Sam")
CLAIM = "X-PT-Profile"
def as_(c, claim, method, path, **kw):
    return go(c, method, path, headers={CLAIM: str(claim)}, **kw)

# a page that thinks it is Me must not quietly act as someone else (two tabs share one cookie)
tab = signed_in(sam_id)  # the cookie now says Sam
check(as_(tab, sam_id, "get", "/api/exercises")[0] == 200, "a page that names the right profile is served")
st, body, _ = as_(tab, me_id, "get", "/api/history")
check(st == 409 and body["profile_changed"] is True, "a page that names another profile is refused with profile_changed (reads too)")
before = q("SELECT COUNT(*) FROM exercises")[0][0]
check(as_(tab, me_id, "post", "/api/exercises", json={"name": "Not mine", "sets": 1})[0] == 409
      and q("SELECT COUNT(*) FROM exercises")[0][0] == before, "...and its writes do nothing")
check(as_(tab, me_id, "post", "/api/logout")[0] == 409 and go(tab, "get", "/api/exercises")[0] == 200,
      "...even signing out (that would end Sam's session, not Me's)")
check(go(tab, "get", "/api/exercises")[0] == 200 and go(tab, "post", "/api/exercises", json={"name": "No claim", "sets": 1})[0] == 201,
      "pages that name no profile (older phones, scripts) keep working")
check(as_(tab, me_id, "get", "/api/me")[1]["profile"]["id"] == sam_id and as_(tab, me_id, "get", "/api/profiles")[0] == 200
      and as_(tab, me_id, "get", "/api/version")[0] == 200, "/api/me, the picker list and the version answer whatever the page claims")
check(as_(browser(), me_id, "post", "/api/login", json={"profile_id": sam_id})[0] == 200, "signing in doesn't depend on the claim either")

# a profile deleted while its phone is open: with one profile left the phone falls back to that one, and says so
phone = signed_in(sam_id)
check(as_(phone, sam_id, "get", "/api/exercises")[0] == 200, "(setup) Sam's phone is working")
check(go(adm, "delete", f"/api/profiles/{sam_id}")[0] == 200, "(setup) Sam is deleted from another device")
st, body, _ = as_(phone, sam_id, "get", "/api/history")
check(st == 409 and body["profile_changed"] is True, "Sam's phone is told it isn't Sam any more instead of showing the remaining profile's history under Sam's name")
check(go(phone, "get", "/api/me")[1]["profile"]["name"] == "Me", "...and /api/me tells it the truth")

# a visit that only reads still counts as a visit (the 180 day sign-out is measured from the last one)
old_day = time.time() - 2 * 86400
q("UPDATE sessions SET last_seen = ?", old_day)
go(adm, "get", "/api/exercises")
check(q("SELECT MAX(last_seen) FROM sessions")[0][0] > old_day + 86000, "a read-only request refreshes 'last seen' for real (it is committed)")

# the throttle starts after five wrong passwords, as the README says
fresh()
me_id = pid_of("Me"); adm = signed_in(me_id)
go(adm, "post", "/api/profiles", json={"name": "Pat", "password": "patpass1"})
pat_id = pid_of("Pat")
res = [go(browser(), "post", "/api/login", json={"profile_id": pat_id, "password": f"x{i}"})[:2] for i in range(5)]
check([r[0] for r in res] == [401] * 5 and [r[1]["retry_after"] for r in res] == [0, 0, 0, 0, auth.FIRST_DELAY],
      "the first four wrong passwords get no wait and the fifth starts one")

# names that differ only by the case of a letter outside plain English are the same name
fresh()
adm = signed_in(pid_of("Me"))
check(go(adm, "post", "/api/profiles", json={"name": "Élodie"})[0] == 201 and go(adm, "post", "/api/profiles", json={"name": "élodie"})[0] == 400,
      "É and é are the same letter in a profile name")
go(adm, "post", "/api/profiles", json={"name": "Zoe"})
zoe = pid_of("Zoe")
check(go(adm, "put", f"/api/profiles/{zoe}", json={"name": "ÉLODIE"})[0] == 400 and go(adm, "put", f"/api/profiles/{zoe}", json={"name": "zoE"})[0] == 200,
      "...also when renaming, but you can change the case of your own name")

# only a plain yes or no sets who can see something; anything else is treated as not given
sam_c = signed_in(pid_of("Élodie"))
def made(value):
    st, body, _ = go(sam_c, "post", "/api/exercises", json={"name": f"v-{value!r}", "sets": 1, "shared": value})
    return q("SELECT shared FROM exercises WHERE id = ?", body["id"])[0][0] if st == 201 else st
check([made(v) for v in (True, 1, False, 0)] == [1, 1, 0, 0], "true/false and 1/0 mean what they say")
check([made(v) for v in ("0", "1", "false", None, [], 1.5)] == [0] * 6, "text, null and other values are ignored (personal here, as there are several profiles)")

# ======================================================================== skipped exercises (the X on Today)
fresh()
adm = signed_in(pid_of("Me"))
go(adm, "post", "/api/profiles", json={"name": "Skipper"})
skp = signed_in(pid_of("Skipper"))
exs = names(adm)
ea, eb, ec = [exs[n]["id"] for n in list(exs)[:3]]
hist = lambda cl: cl.get("/api/history?today=2026-12-31").get_json()
me_id = pid_of("Me")
st, body, _ = go(adm, "post", "/api/logs", json={"date": "2026-12-31", "workout_id": "sk1", "entries": [{"exercise_id": ea, "sets_done": 2}],
                                                 "skipped": [eb, ec, eb, "junk", None, 99999]})
check(st == 201 and sorted(q("SELECT exercise_id FROM skips WHERE profile_id = ? AND log_date = '2026-12-31'", me_id)) == sorted([(eb,), (ec,)]),
      "skipped exercises are saved with the workout (once each; junk and unknown ids are ignored)")
check(hist(adm)["skips"] == {"2026-12-31": sorted([eb, ec])} and hist(skp)["skips"] == {}, "history lists them for the profile that skipped, and only that profile")
check(len(hist(adm)["days"]["2026-12-31"]["items"]) == 1, "a skip is not a history entry")
go(adm, "post", "/api/logs", json={"date": "2026-12-31", "workout_id": "sk2", "entries": [{"exercise_id": eb, "sets_done": 1}]})
check(hist(adm)["skips"] == {"2026-12-31": [ec]}, "logging a skipped exercise that day takes its skip away")
go(adm, "post", "/api/logs", json={"date": "2026-12-31", "workout_id": "sk3", "entries": [], "skipped": [ea, eb]})
check(hist(adm)["skips"] == {"2026-12-31": [ec]}, "an exercise that was logged that day can't be marked skipped")
go(adm, "post", "/api/logs", json={"date": "2026-12-30", "workout_id": "sk4", "entries": [], "skipped": [ec]})
h2 = hist(adm)
check(h2["skips"].get("2026-12-30") == [ec] and "2026-12-30" not in h2["days"] and h2["total_days"] == 1 and h2["streak"] == 1,
      "a day with only skips is not a workout day (no streak, no tick)")
st, body, _ = go(adm, "post", "/api/logs", json={"date": "2026-12-31", "workout_id": "sk1", "entries": [], "skipped": [eb]})
check(body == {"logged": 0, "duplicate": True} and hist(adm)["skips"]["2026-12-31"] == [ec], "sending the same workout again changes nothing")
st, body, _ = go(skp, "post", "/api/exercises", json={"name": "Skipper private", "sets": 1, "shared": False})
private = body["id"]
go(adm, "post", "/api/logs", json={"date": "2026-12-29", "workout_id": "sk5", "entries": [], "skipped": [private]})
check(q("SELECT COUNT(*) FROM skips WHERE exercise_id = ?", private)[0][0] == 0, "an exercise you can't see can't be marked skipped")
q("INSERT INTO skips (profile_id, log_date, exercise_id) VALUES (?, '2020-01-01', ?)", me_id, ea)
go(adm, "post", "/api/logs", json={"date": "2026-12-31", "workout_id": "sk6", "entries": [], "skipped": []})
check(q("SELECT COUNT(*) FROM skips WHERE log_date = '2020-01-01'")[0][0] == 0, "old skips are cleared out")
go(skp, "post", "/api/logs", json={"date": "2026-12-31", "workout_id": "sk7", "entries": [], "skipped": [ea]})
check(q("SELECT COUNT(*) FROM skips WHERE profile_id = ?", pid_of("Skipper"))[0][0] == 1, "(setup) the other profile skips one too")
go(adm, "delete", f"/api/profiles/{pid_of('Skipper')}")
check(q("SELECT COUNT(*) FROM skips WHERE profile_id NOT IN (SELECT id FROM profiles)")[0][0] == 0 and q("SELECT COUNT(*) FROM skips")[0][0] >= 1,
      "deleting a profile takes its skips with it and leaves everyone else's")

# a version 2 database (no skips table yet) is upgraded
v2 = os.path.join(tmp, "v2skips", "pt.db"); os.makedirs(os.path.dirname(v2), exist_ok=True)
conn = sqlite3.connect(v2); conn.executescript(S.SCHEMA)
conn.execute("INSERT INTO profiles (name, is_admin, weekly_goal, created_at) VALUES ('Me', 1, 4, '2026-12-01T00:00:00')")
conn.execute("DROP TABLE skips"); conn.execute("PRAGMA user_version = 2"); conn.commit()
S.migrate(conn)
check(conn.execute("PRAGMA user_version").fetchone()[0] == 3 and conn.execute("SELECT COUNT(*) FROM skips").fetchone()[0] == 0
      and conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 1, "a version 2 database gets the skips table and keeps its profile")
conn.close()

print()
print("ALL PASSED" if not failures else f"{len(failures)} FAILED:\n  " + "\n  ".join(failures))
sys.exit(1 if failures else 0)
