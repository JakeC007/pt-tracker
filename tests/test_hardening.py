"""Server-side hardening checks found in the pre-deploy review:
  - two workers starting on an empty database must not crash or double-seed
  - restoring from the oldest restore point must not delete it; restore points aren't pruned too eagerly
  - writes from other websites are refused (cross-origin POST/PUT/DELETE, including restore)
  - a backup file with hostile or malformed values is refused
  - a workout save is idempotent (a retry or double tap never logs twice)
  - earlier versions: the restore-points list and "go back to this one" endpoint (names are checked, no path tricks)
  - the weekly goal is validated instead of silently replaced
Run from the project root:  .venv/Scripts/python tests/test_hardening.py
Throwaway databases only."""
import io, json, os, shutil, sqlite3, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
APP = os.path.join(ROOT, "app")
tmp = tempfile.mkdtemp()
APPDB = os.path.join(tmp, "app", "pt.db")
os.environ["PT_DB"] = APPDB
sys.path.insert(0, APP)
import app as A  # noqa: E402
import restore as R  # noqa: E402
import schema as S  # noqa: E402

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

def py(script, *args):
    return subprocess.run([sys.executable, os.path.join(APP, script), *args], capture_output=True, text=True)

def counts(path):
    c = sqlite3.connect(path)
    try:
        return tuple(c.execute(f"select count(*) from {t}").fetchone()[0] for t in ("exercises", "body_parts", "exercise_parts"))
    finally:
        c.close()

# ---------- 1. two (or six) workers starting at once on an empty database
ok_all = True; detail = ""
for round_ in range(3):
    db = os.path.join(tmp, f"race{round_}", "pt.db")
    procs = [subprocess.Popen([sys.executable, "-c", "import app"], cwd=APP, env=dict(os.environ, PT_DB=db),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(6)]
    results = [(p.wait(), p.stderr.read()) for p in procs]
    bad = [r for r in results if r[0] != 0]
    if bad or counts(db) != (16, 3, 16):
        ok_all = False; detail = (bad[0][1].strip().splitlines() or ["?"])[-1] if bad else f"counts={counts(db)}"
check(ok_all, f"6 processes starting together on an empty DB all succeed and seed exactly once {detail}")

# the real race window is microseconds, so hold it open on purpose: two connections both run the seed
# step, and each pauses right after checking the "already seeded?" flag
import threading
class SlowAfterFlagCheck(sqlite3.Connection):
    def execute(self, sql, *a):
        cur = super().execute(sql, *a)
        if sql.lstrip().upper().startswith("SELECT") and "key = 'seeded'" in sql:
            time.sleep(0.4)
        return cur
slow_db = os.path.join(tmp, "slow", "pt.db"); os.makedirs(os.path.dirname(slow_db))
sc = sqlite3.connect(slow_db); S.migrate(sc); sc.close()
errors = []
def seed_once():
    conn = sqlite3.connect(slow_db, factory=SlowAfterFlagCheck, timeout=10)
    try:
        A.seed_if_first_run(conn)
    except Exception as e:  # noqa: BLE001
        errors.append(repr(e))
    finally:
        conn.close()
ts = [threading.Thread(target=seed_once) for _ in range(2)]; [t.start() for t in ts]; [t.join() for t in ts]
check(not errors and counts(slow_db) == (16, 3, 16), f"two seeders racing past the flag check: no crash, seeded once {errors[:1]} {counts(slow_db)}")

# ---------- a live database + a backup to restore from
c = A.app.test_client()
ex = {e["name"]: e for e in c.get("/api/exercises").get_json()}
c.post("/api/logs", json={"date": "2026-12-29", "entries": [{"exercise_id": ex["Foxtrot lift"]["id"], "sets_done": 4}]})
BK = os.path.join(tmp, "backup"); py("backup.py", "--db", APPDB, "--out", BK)
good = os.path.join(BK, "pt.db")
rp = os.path.join(tmp, "app", "restore-points")

# ---------- 2. restore points: undoing from the oldest must work, and nothing recent is pruned
os.makedirs(rp, exist_ok=True)
old_days = 40 * 86400
stamps = [f"2026110{i}-120000-000000" for i in range(1, 6)]       # five restore points, all 40 days old
for st in stamps:
    f = os.path.join(rp, f"pt-before-restore-{st}.db"); shutil.copy(good, f); os.utime(f, (time.time() - old_days,) * 2)
oldest = os.path.join(rp, f"pt-before-restore-{stamps[0]}.db")
p = py("restore.py", "--db", APPDB, "--from", oldest, "--yes")
check(p.returncode == 0 and "Restored" in p.stdout, f"restoring from the oldest restore point works ({p.stderr.strip()[-120:]})")
check(os.path.exists(oldest), "the restore point you restored from is not deleted by the restore")

first_points = set(os.listdir(rp))
for _ in range(8):
    py("restore.py", "--db", APPDB, "--from", good, "--yes")
now_points = set(os.listdir(rp))
check(len(now_points - first_points) == 8, f"8 restores in a row keep all 8 new restore points ({len(now_points - first_points)})")
newest_first = sorted(now_points - first_points)[0]
check(newest_first in now_points, "the restore point holding the very first pre-restore data survives a run of restores")
for f in os.listdir(rp):
    os.utime(os.path.join(rp, f), (time.time() - old_days,) * 2)
py("restore.py", "--db", APPDB, "--from", good, "--yes")
check(len(os.listdir(rp)) == R.KEEP_RESTORE_POINTS, f"old restore points are pruned down to the newest {R.KEEP_RESTORE_POINTS} ({len(os.listdir(rp))})")

# ---------- 3. cross-site writes are refused
def dump_rows(path=APPDB):
    c2 = sqlite3.connect(path); rows = c2.execute("select count(*) from exercises").fetchone()[0], c2.execute("select count(*) from history").fetchone()[0]; c2.close(); return rows
before = dump_rows()
evil = {"Origin": "http://evil.example"}
r = c.post("/api/exercises", json={"name": "pwned"}, headers=evil)
check(r.status_code == 403 and dump_rows() == before, "POST from another website's Origin is refused (403) and changes nothing")
check(c.put("/api/settings", json={"weekly_goal": 1}, headers=evil).status_code == 403, "PUT from another origin refused")
check(c.delete(f"/api/exercises/{ex['Foxtrot lift']['id']}", headers=evil).status_code == 403 and dump_rows() == before, "DELETE from another origin refused")
r = c.post("/api/restore", data={"file": (open(good, "rb"), "pt.db")}, content_type="multipart/form-data", headers=evil)
check(r.status_code == 403, "restore upload from another origin refused")
check(c.post("/api/exercises", json={"name": "x"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403, "Sec-Fetch-Site: cross-site refused")
check(c.post("/api/exercises", json={"name": "x"}, headers={"Sec-Fetch-Site": "same-site", "Origin": "http://localhost"}).status_code == 403, "same-site (e.g. another port on the same host) refused")
for label, headers in (("no Origin header (curl, scripts)", {}), ("same Origin as the page", {"Origin": "http://localhost"}),
                       ("Sec-Fetch-Site: same-origin", {"Sec-Fetch-Site": "same-origin", "Origin": "http://localhost"})):
    r = c.post("/api/exercises", json={"name": f"ok {label}"}, headers=headers)
    check(r.status_code == 201, f"allowed: {label}")
check(c.get("/api/exercises", headers=evil).status_code == 200, "reads are unaffected")
A.app.config["ALLOWED_HOSTS"] = {"pt.example.ts.net"}
check(c.post("/api/exercises", json={"name": "proxy"}, headers={"Origin": "https://pt.example.ts.net"}).status_code == 201, "a host listed in PT_ALLOWED_HOSTS is accepted (reverse proxy)")
A.app.config["ALLOWED_HOSTS"] = set()

# ---------- 4. hostile or malformed values inside a backup are refused
def tampered(label, sql, expect):
    f = os.path.join(tmp, f"t_{abs(hash(label))}.db"); shutil.copy(good, f)
    t = sqlite3.connect(f); t.execute(sql); t.commit(); t.close()
    try:
        R.inspect(f); check(False, f"refuses {label}")
    except R.RestoreError as e:
        check(expect in str(e), f"refuses {label}: {e}")
tampered("a body part with a script in its color", "update body_parts set color = '\"><img src=x onerror=alert(1)>' where id = 1", "color")
tampered("a history entry whose body-part data is not JSON", "update history set parts = 'garbage'", "history")
tampered("a history entry with a script in a part color", "update history set parts = '[{\"name\":\"A\",\"color\":\"red;x\"}]'", "history")
tampered("a history entry with a non-ISO date", "update history set log_date = '20261229'", "date")
tampered("a history entry with a nonsense date", "update history set log_date = 'yesterday'", "date")
check(R.inspect(good)["history_entries"] >= 1, "a normal backup is still accepted")

# ---------- 5. saving a workout twice never logs it twice
def entries(date):
    return [i for i in c.get(f"/api/history?today={date}").get_json()["days"].get(date, {"items": []})["items"]]
body = {"date": "2026-12-30", "workout_id": "abc-123", "playlist_name": "P", "entries": [{"exercise_id": ex["Golf hold"]["id"], "sets_done": 6}]}
r1 = c.post("/api/logs", json=body); r2 = c.post("/api/logs", json=body)
check(r1.status_code == 201 and r1.get_json()["logged"] == 1, "first save logs the workout")
check(r2.status_code == 200 and r2.get_json().get("duplicate") is True and len(entries("2026-12-30")) == 1, "second save with the same workout_id is ignored")
c.post("/api/logs", json=dict(body, workout_id="different"))
check(len(entries("2026-12-30")) == 2, "a different workout_id logs normally")
c.post("/api/logs", json={k: v for k, v in body.items() if k != "workout_id"}); c.post("/api/logs", json={k: v for k, v in body.items() if k != "workout_id"})
check(len(entries("2026-12-30")) == 4, "saves without a workout_id still work (older clients)")
c.post("/api/logs", json={"date": "20261231", "entries": [{"exercise_id": ex["Golf hold"]["id"], "sets_done": 1}]})
check("2026-12-31" in c.get("/api/history?today=2026-12-31").get_json()["days"], "a compact date like 20261231 is stored as 2026-12-31")
# the same request arriving twice at once
import threading
res = []
def hit(): res.append(A.app.test_client().post("/api/logs", json=dict(body, workout_id="concurrent", date="2026-12-28")).get_json())
ts = [threading.Thread(target=hit) for _ in range(6)]; [t.start() for t in ts]; [t.join() for t in ts]
check(len(entries("2026-12-28")) == 1 and sum(1 for x in res if x.get("logged") == 1) == 1, f"six simultaneous identical saves log exactly once ({len(entries('2026-12-28'))})")

# ---------- 6. earlier versions (restore points) from the app
def names_now(): return sorted(e["name"] for e in c.get("/api/exercises").get_json())
listing = c.get("/api/restore/points").get_json()["points"]
check(len(listing) >= 5 and all({"name", "saved_at", "text"} <= set(p) for p in listing), f"lists earlier versions with name, time and contents ({len(listing)})")
check([p["name"] for p in listing] == sorted((p["name"] for p in listing), reverse=True), "listed newest first")
check(all("exercises" in p["text"] for p in listing), "each entry says what it contains")
junk = os.path.join(rp, "pt-before-restore-20261231-235959-000000.db"); open(junk, "wb").write(b"junk")
open(os.path.join(rp, "notes.txt"), "w").write("hi")
names = [p["name"] for p in c.get("/api/restore/points").get_json()["points"]]
check(os.path.basename(junk) not in names and "notes.txt" not in names, "a damaged file or a stray file in the folder is not offered")
os.remove(junk); os.remove(os.path.join(rp, "notes.txt"))

before_names, before_points = names_now(), set(os.listdir(rp))
target = c.get("/api/restore/points").get_json()["points"][-1]["name"]   # an old one, with different data from the live DB
c.post("/api/exercises", json={"name": "Made after that point"})
live = names_now()
r = c.post("/api/restore/point", json={"name": target})
check(r.status_code == 200 and r.get_json()["restore_point"], f"go back to an earlier version works ({r.get_json()})")
check("Made after that point" in live and "Made after that point" not in names_now(), "the data is now what that version held (the later exercise is gone)")
undo = r.get_json()["restore_point"]
check(undo in os.listdir(rp) and undo in [p["name"] for p in c.get("/api/restore/points").get_json()["points"]], "going back saved the current data first, and it is listed")
r = c.post("/api/restore/point", json={"name": undo})
check(r.status_code == 200 and names_now() == live, "and going back to THAT version undoes it")

rows, points_before = dump_rows(), set(os.listdir(rp))
valid_shape_missing = "pt-before-restore-20200101-000000-000000.db"
for label, name in (("a parent folder", "../pt.db"), ("a backslash path", "..\\pt.db"), ("a name with a trailing newline", target + "\n"),
                    ("a folder hop after a valid name", target + "/../../pt.db"), ("an absolute path", os.path.join(rp, target)),
                    ("an empty name", ""), ("no name", None), ("a number", 123), ("a list", [target]),
                    ("a plain pt.db", "pt.db"), ("a valid-looking name that doesn't exist", valid_shape_missing)):
    r = c.post("/api/restore/point", json={"name": name})
    check(r.status_code == 400 and "error" in r.get_json(), f"refuses {label} ({r.status_code})")
check(dump_rows() == rows and set(os.listdir(rp)) == points_before, "refused names changed nothing and saved no restore point")
check(c.post("/api/restore/point", json={"name": target}, headers=evil).status_code == 403, "going back from another website's request is refused")

# ---------- 7. the weekly goal is checked, not silently replaced
goal = lambda: c.get("/api/history?today=2026-12-30").get_json()["weekly_goal"]
check(c.put("/api/settings", json={"weekly_goal": 5}).status_code == 200 and goal() == 5, "a valid goal is saved")
check(c.put("/api/settings", json={"weekly_goal": " 6 "}).status_code == 200 and goal() == 6, "a number typed with spaces is accepted")
for bad_goal in (0, 8, -1, "abc", "", None, 3.5, "3.5", True, [], {}):
    r = c.put("/api/settings", json={"weekly_goal": bad_goal})
    check(r.status_code == 400 and "1 to 7" in r.get_json().get("error", "") and goal() == 6, f"refuses a goal of {bad_goal!r}")
check(c.put("/api/settings", json={}).status_code == 400, "a request with no goal is refused")

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
