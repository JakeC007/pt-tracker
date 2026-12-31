"""Restore tests: the library/CLI, the app's restore endpoints, and the host helper script.
Run from the project root:  .venv/Scripts/python tests/test_restore.py
Throwaway databases only; never touches real data or the Proxmox host."""
import io, os, shutil, sqlite3, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
APP = os.path.join(ROOT, "app")
tmp = tempfile.mkdtemp()
APPDB = os.path.join(tmp, "app", "pt.db")
os.environ["PT_DB"] = APPDB
sys.path.insert(0, APP)
import app as A  # noqa: E402
import restore as R  # noqa: E402

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

def py(script, *args):
    return subprocess.run([sys.executable, os.path.join(APP, script), *args], capture_output=True, text=True)

def dump(path):
    """Every table's rows, so two databases can be compared exactly."""
    c = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        names = sorted(r[0] for r in c.execute("select name from sqlite_master where type='table' and name != 'sqlite_sequence'"))
        return {n: c.execute(f"select * from {n} order by rowid").fetchall() for n in names}
    finally:
        c.close()

def write(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)

# ---------- a live database with real-looking data, and a backup of it
c = A.app.test_client()
ex = {e["name"]: e for e in c.get("/api/exercises").get_json()}
pl = c.post("/api/playlists", json={"name": "Morning", "exercise_ids": [ex["Foxtrot lift"]["id"], ex["Golf hold"]["id"]]}).get_json()["id"]
c.post("/api/body_parts", json={"name": "Core", "color": "green"})
c.put("/api/settings", json={"weekly_goal": 5})
for d, names in [("2026-12-27", ["Foxtrot lift"]), ("2026-12-28", ["Golf hold", "Charlie raise"]), ("2026-12-29", ["Oscar band"])]:
    c.post("/api/logs", json={"date": d, "playlist_name": "Morning", "entries": [{"exercise_id": ex[n]["id"], "sets_done": 3} for n in names]})
BK = os.path.join(tmp, "backup")
check(py("backup.py", "--db", APPDB, "--out", BK).returncode == 0, "made a backup with backup.py")
original = dump(os.path.join(BK, "pt.db"))

def mutate():
    """Change the live data so a restore has something to undo."""
    c.delete(f"/api/exercises/{ex['Foxtrot lift']['id']}")
    c.delete(f"/api/playlists/{pl}")
    c.post("/api/exercises", json={"name": "Brand new thing", "sets": 1})
    c.post("/api/logs", json={"date": "2026-12-30", "entries": [{"exercise_id": ex["Charlie raise"]["id"], "sets_done": 9}]})
    c.put("/api/settings", json={"weekly_goal": 2})

# ---------- CLI: dry run changes nothing
mutate()
mutated = dump(APPDB)
check(mutated != original, "live data differs from the backup before restoring")
p = py("restore.py", "--db", APPDB, "--from", os.path.join(BK, "pt.db"))
check(p.returncode == 0 and "Nothing changed" in p.stdout and "3 playlists" not in p.stdout and "1 playlists" in p.stdout, f"dry run describes the backup ({p.stdout.strip().splitlines()[1:2]})")
check(dump(APPDB) == mutated and not os.path.exists(os.path.join(tmp, "app", "restore-points")), "dry run changed nothing and made no restore point")

# ---------- CLI: real restore
ino = os.stat(APPDB).st_ino
p = py("restore.py", "--db", APPDB, "--from", BK, "--yes")      # a folder works too
check(p.returncode == 0 and "Restored" in p.stdout, f"restore succeeds ({p.stdout.strip()[-100:]}{p.stderr.strip()})")
check(dump(APPDB) == original, "after restore, every table matches the backup exactly")
check(os.stat(APPDB).st_ino == ino, "restored in place: same file, so ownership and permissions are kept")
rp = os.path.join(tmp, "app", "restore-points"); points = os.listdir(rp)
check(len(points) == 1 and dump(os.path.join(rp, points[0])) == mutated, "restore point holds the data from just before the restore (undo is possible)")
# the app, still running on the same file, sees the restored data
check({e["name"] for e in c.get("/api/exercises").get_json()} == {n for n in ex}, "running app sees the restored exercises")
check("Brand new thing" not in str(c.get("/api/exercises").get_json()) and c.get("/api/history?today=2026-12-30").get_json()["weekly_goal"] == 5, "changes made after the backup are gone; settings restored")
n_before = len(c.get("/api/exercises").get_json()); A.init_db()
check(len(c.get("/api/exercises").get_json()) == n_before, "app restart after a restore does not re-add the starter exercises")
# undo the restore using the restore point
check(py("restore.py", "--db", APPDB, "--from", os.path.join(rp, points[0]), "--yes").returncode == 0 and dump(APPDB) == mutated, "the restore can itself be undone from its restore point")

# ---------- restore onto a fresh machine, and over an old-layout database
fresh = os.path.join(tmp, "fresh", "data", "pt.db")
p = py("restore.py", "--db", fresh, "--from", os.path.join(BK, "pt.db"), "--yes")
check(p.returncode == 0 and dump(fresh) == original, "restores into a brand-new location (folders created)")
old = os.path.join(tmp, "oldlayout", "pt.db"); os.makedirs(os.path.dirname(old))
oc = sqlite3.connect(old); oc.executescript("create table exercises(id integer primary key, name text, sets int, reps int); create table logs(id integer primary key);"); oc.commit(); oc.close()
p = py("restore.py", "--db", old, "--from", os.path.join(BK, "pt.db"), "--yes")
check(p.returncode == 0 and dump(old) == original, f"replaces a database with the old (v1) layout ({p.stderr.strip()})")

# ---------- backup without the 'seeded' flag must not cause re-seeding
noflag = os.path.join(tmp, "noflag.db"); shutil.copy(os.path.join(BK, "pt.db"), noflag)
nc = sqlite3.connect(noflag); nc.execute("delete from settings where key='seeded'"); nc.commit(); nc.close()
target = os.path.join(tmp, "noflag_live", "pt.db")
check(py("restore.py", "--db", target, "--from", noflag, "--yes").returncode == 0, "restores a backup that lacks the seeded flag")
tc = sqlite3.connect(target); seeded = tc.execute("select value from settings where key='seeded'").fetchone(); tc.close()
check(seeded == ("1",), "the seeded flag is set after restore")

# ---------- bad files are refused, with a clear message, and nothing changes
def refuse(label, path, expect):
    before = dump(APPDB); points_before = len(os.listdir(rp))
    p = py("restore.py", "--db", APPDB, "--from", path, "--yes")
    msg = p.stderr.strip()
    check(p.returncode != 0 and expect in msg and dump(APPDB) == before and len(os.listdir(rp)) == points_before, f"refuses {label}: {msg[:90]}")
write(os.path.join(tmp, "notes.txt"), b"hello, this is not a database")
refuse("a text file", os.path.join(tmp, "notes.txt"), "isn't a PT Tracker backup")
write(os.path.join(tmp, "empty.db"), b"")
refuse("an empty file", os.path.join(tmp, "empty.db"), "isn't a PT Tracker backup")
data = open(os.path.join(BK, "pt.db"), "rb").read()
write(os.path.join(tmp, "truncated.db"), data[: len(data) // 3])
refuse("a truncated/damaged backup", os.path.join(tmp, "truncated.db"), "")
other = os.path.join(tmp, "other.db"); oc = sqlite3.connect(other); oc.execute("create table recipes(id integer)"); oc.commit(); oc.close()
refuse("some other SQLite database", other, "isn't a PT Tracker backup")
newer = os.path.join(tmp, "newer.db"); shutil.copy(os.path.join(BK, "pt.db"), newer)
nc = sqlite3.connect(newer); nc.execute("pragma user_version = 99"); nc.commit(); nc.close()
refuse("a backup from a newer app version", newer, "newer version")
refuse("a missing file", os.path.join(tmp, "nope.db"), "Can't read")

# ---------- restore points: recent ones are all kept; old ones are pruned down to the newest 5
import time
for _ in range(8):
    py("restore.py", "--db", APPDB, "--from", os.path.join(BK, "pt.db"), "--yes")
check(len(os.listdir(rp)) >= 8, f"recent restore points are all kept ({len(os.listdir(rp))})")
for f in os.listdir(rp):
    os.utime(os.path.join(rp, f), (time.time() - 40 * 86400,) * 2)
py("restore.py", "--db", APPDB, "--from", os.path.join(BK, "pt.db"), "--yes")
check(len(os.listdir(rp)) == R.KEEP_RESTORE_POINTS, f"restore points older than {R.KEEP_RESTORE_DAYS} days are pruned to the newest {R.KEEP_RESTORE_POINTS} ({len(os.listdir(rp))})")

# ---------- the app's endpoints
mutate()
mutated = dump(APPDB)
r = c.get("/api/export/backup.db")
check(r.status_code == 200 and r.data[:16] == b"SQLite format 3\x00" and "attachment" in r.headers["Content-Disposition"], "Download backup file returns a SQLite database")
dl = os.path.join(tmp, "downloaded.db"); write(dl, r.data)
check(R.inspect(dl)["exercises"] == len(c.get("/api/exercises").get_json()), "the downloaded backup passes restore's own checks")
post = lambda url, data, name="pt.db": c.post(url, data={"file": (io.BytesIO(data), name)} if data is not None else {}, content_type="multipart/form-data")
r = post("/api/restore/inspect", open(os.path.join(BK, "pt.db"), "rb").read())
check(r.status_code == 200 and "history entries" in r.get_json()["text"] and dump(APPDB) == mutated, f"inspect describes the file and changes nothing ({r.get_json().get('text')})")
for label, resp in (("no file", post("/api/restore/inspect", None)), ("a text file", post("/api/restore", b"not a db", "x.txt"))):
    check(resp.status_code == 400 and resp.get_json()["error"] and dump(APPDB) == mutated, f"endpoint rejects {label}: {resp.get_json()['error']}")
r = post("/api/restore", open(os.path.join(BK, "pt.db"), "rb").read())
check(r.status_code == 200 and r.get_json()["restore_point"].startswith("pt-before-restore-") and dump(APPDB) == original, "restore endpoint brings back the backup exactly")
check(not [f for f in os.listdir(os.path.join(tmp, "app")) if f not in ("pt.db", "restore-points")], "no temp files left behind by uploads")
A.app.config["MAX_CONTENT_LENGTH"] = 2000
r = post("/api/restore/inspect", b"x" * 5000)
check(r.status_code == 413 and "too large" in r.get_json()["error"], "oversized upload is refused with a clear message")
A.app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024

# ---------- the host helper script (pct stubbed to run locally)
GIT_BASH = next((b for b in ("C:/Program Files/Git/bin/bash.exe", "/bin/bash", "bash") if b == "bash" or os.path.exists(b)), "bash")
bin_dir = os.path.join(tmp, "bin"); os.makedirs(bin_dir)
fwd = lambda p: p.replace("\\", "/")
write(os.path.join(bin_dir, "python3"), f'#!/bin/sh\nexec "{fwd(sys.executable)}" "$@"\n'.encode())
write(os.path.join(bin_dir, "pct"), b'#!/bin/sh\ncmd="$1"; shift\ncase "$cmd" in\n  push) shift; cp "$1" "$2" ;;\n  exec) shift; [ "$1" = "--" ] && shift; exec "$@" ;;\nesac\n')
for f in ("python3", "pct"): os.chmod(os.path.join(bin_dir, f), 0o755)
helper_db = os.path.join(tmp, "helper", "pt.db")
py("restore.py", "--db", helper_db, "--from", os.path.join(BK, "pt.db"), "--yes")
c2 = sqlite3.connect(helper_db); c2.execute("delete from history"); c2.commit(); c2.close()
broot = os.path.join(tmp, "usb"); write(os.path.join(broot, "pt-tracker", "latest", "pt.db"), open(os.path.join(BK, "pt.db"), "rb").read())
def helper(*args, answer="", **override):
    env = dict(os.environ, PATH=fwd(bin_dir) + os.pathsep + os.environ["PATH"], PT_APP_DIR=fwd(APP), PT_DB_PATH=fwd(helper_db),
               PT_CTID="100", BACKUP_ROOT=fwd(broot), PT_RESTORE_TMP=fwd(os.path.join(tmp, "pt-restore.db")))
    env.update(override)
    env = {k: v for k, v in env.items() if v is not None}
    # raw bytes: text mode on Windows would turn "y\n" into "y\r\n"
    p = subprocess.run([GIT_BASH, fwd(os.path.join(ROOT, "tools", "proxmox", "restore_from_backup.sh")), *args], input=answer.encode(), capture_output=True, env=env)
    p.stdout, p.stderr = p.stdout.decode(errors="replace"), p.stderr.decode(errors="replace")
    return p
empty = dump(helper_db)
p = helper("--yes", PT_CTID=None)
check(p.returncode != 0 and "PT_CTID" in p.stderr and dump(helper_db) == empty, "helper: no container ID given: a clear error, nothing changed")
p = helper("--yes", BACKUP_ROOT=None)
check(p.returncode != 0 and "BACKUP_ROOT" in p.stderr and dump(helper_db) == empty, "helper: no backup path and no BACKUP_ROOT: a clear error, nothing changed")
p = helper(answer="n\n")
check(p.returncode == 0 and "Cancelled" in p.stdout and dump(helper_db) == empty, f"helper: answering no changes nothing ({p.stdout.strip()[-60:]})")
p = helper(answer="y\n")
check(p.returncode == 0 and dump(helper_db) == original, f"helper: answering yes restores the latest backup (rc={p.returncode} out={p.stdout.strip()[-200:]!r} err={p.stderr.strip()[-200:]!r})")
check(not os.path.exists(os.path.join(tmp, "pt-restore.db")), "helper cleans up its temporary copy")
c2 = sqlite3.connect(helper_db); c2.execute("delete from history"); c2.commit(); c2.close()
p = helper("--yes", fwd(os.path.join(broot, "pt-tracker", "latest", "pt.db")))
check(p.returncode == 0 and dump(helper_db) == original, "helper: --yes with an explicit path restores without asking")
p = helper("--yes", fwd(os.path.join(tmp, "missing.db")))
check(p.returncode != 0 and "no backup file" in p.stderr, "helper: missing backup file gives a clear error")
p = helper("--yes", fwd(os.path.join(tmp, "notes.txt")))
check(p.returncode != 0 and dump(helper_db) == original, "helper: a non-backup file is refused and data stays intact")

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
