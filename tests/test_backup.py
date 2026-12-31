"""Checks CSV export, the backup command, and the exact backup.sh block (with a stubbed `pct`).
Run from the project root:  .venv/Scripts/python tests/test_backup.py
Uses throwaway databases only."""
import csv, io, os, sqlite3, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
APP = os.path.join(ROOT, "app")
tmp = tempfile.mkdtemp()
DB = os.path.join(tmp, "live", "pt.db")
os.environ["PT_DB"] = DB
sys.path.insert(0, APP)
import app as A  # noqa: E402  (creates + seeds the throwaway DB)

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

c = A.app.test_client()
ex = {e["name"]: e for e in c.get("/api/exercises").get_json()}
c.post("/api/exercises", json={"name": "=HYPERLINK(\"x\")", "sets": 1, "notes": "-2 reps, \"quoted\", comma"})
c.post("/api/logs", json={"date": "2026-12-29", "playlist_name": "Morning",
       "entries": [{"exercise_id": ex["Foxtrot lift"]["id"], "sets_done": 4}, {"exercise_id": ex["Charlie raise"]["id"], "sets_done": 3}]})
c.post("/api/logs", json={"date": "2026-12-30", "entries": [{"exercise_id": ex["Oscar band"]["id"], "sets_done": 3}]})

# ---- history CSV endpoint
evil_id = c.get("/api/exercises").get_json()
evil_id = [e for e in evil_id if "HYPERLINK" in e["name"]][0]["id"]
c.post("/api/logs", json={"date": "2026-12-30", "playlist_name": "-weird, \"quoted\"", "entries": [{"exercise_id": evil_id, "sets_done": 1}]})
check(c.get("/api/export/exercises.csv").status_code == 404, "exercises CSV export is gone (the backup file covers it)")
r = c.get("/api/export/history.csv")
check(r.status_code == 200 and r.mimetype == "text/csv" and "attachment" in r.headers["Content-Disposition"], "history.csv is a CSV download")
check(r.data.startswith(b"\xef\xbb\xbf"), "CSV has a UTF-8 BOM so Excel reads it correctly")
hist = list(csv.DictReader(io.StringIO(r.data.decode("utf-8-sig"))))
check([h["date"] for h in hist] == ["2026-12-29", "2026-12-29", "2026-12-30", "2026-12-30"], "history rows in date order")
check(hist[0]["exercise"] == "Foxtrot lift" and hist[0]["sets_completed"] == "4" and hist[0]["body_parts"] == "Legs" and hist[0]["playlist"] == "Morning", "history columns correct")
check(list(hist[0].keys()) == ["date", "exercise", "sets_completed", "body_parts", "playlist", "logged_at"], "history header as specified")
evil = hist[-1]
check(evil["exercise"].startswith("'=") and evil["playlist"].startswith("'-weird") and '"quoted"' in evil["playlist"], "formula-looking text is neutralised, quotes survive")

# ---- backup.py
def run(*args, **kw):
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, **kw)

before = (os.path.getsize(DB), os.path.getmtime(DB))
out = os.path.join(tmp, "out")
p = run(os.path.join(APP, "backup.py"), "--db", DB, "--out", out)
check(p.returncode == 0 and sorted(os.listdir(out)) == ["history.csv", "pt.db"], f"backup.py writes pt.db + history.csv ({p.stderr.strip()})")
snap = sqlite3.connect(os.path.join(out, "pt.db"))
check(snap.execute("select count(*) from exercises").fetchone()[0] == 17 and snap.execute("select count(*) from history").fetchone()[0] == 4, "snapshot has all the data")
check(snap.execute("pragma integrity_check").fetchone()[0] == "ok", "snapshot passes integrity_check")
snap.close()
check(os.path.getsize(DB) == before[0] and os.path.getmtime(DB) == before[1], "live database untouched by the backup")
missing = os.path.join(tmp, "nope", "pt.db")
p = run(os.path.join(APP, "backup.py"), "--db", missing, "--out", os.path.join(tmp, "out2"))
check(p.returncode != 0 and not os.path.exists(missing) and not os.path.exists(os.path.join(tmp, "nope")), "missing database: clear error, nothing created")

# ---- the real backup.sh block, with `pct` stubbed to run commands locally
bin_dir = os.path.join(tmp, "bin"); os.makedirs(bin_dir)
open(os.path.join(bin_dir, "python3"), "w", newline="\n").write(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
os.chmod(os.path.join(bin_dir, "python3"), 0o755)
GIT_BASH = next((b for b in ("C:/Program Files/Git/bin/bash.exe", "/bin/bash", "bash") if b == "bash" or os.path.exists(b)), "bash")
FWD = lambda path: path.replace("\\", "/")
def harness(ctid_ok=True, app_dir=APP, root=None, db=None, cut_tar=False, bindir=None, ctid="100"):
    """Run the real block. `pct` is stubbed to run the command here; cut_tar makes the tar stream die part-way."""
    backup_root = FWD(root or os.path.join(tmp, "usb"))
    tar_rule = 'if [ "$1" = tar ]; then "$@" | head -c 3000; return 1; fi;' if cut_tar else ""
    script = f"""set -euo pipefail
BACKUP_ROOT="{backup_root}"
pct() {{ shift 2; [ "$1" = "--" ] && shift; {'' if ctid_ok else 'return 1;'} {tar_rule} "$@"; }}
export PT_CTID="{ctid}" PT_APP_DIR="{FWD(app_dir)}" PT_DB_PATH="{FWD(db or DB)}" PT_STAGE="{FWD(tmp)}/stage"
source "{FWD(ROOT)}/tools/proxmox/backup_block.sh"
echo "SCRIPT CONTINUED"
"""
    return subprocess.run([GIT_BASH, "-c", script], capture_output=True, text=True,
                          env=dict(os.environ, PATH=FWD(bindir or bin_dir) + os.pathsep + os.environ["PATH"]))

p = harness()
dest = os.path.join(tmp, "usb", "pt-tracker")
latest = os.path.join(dest, "latest")
check(p.returncode == 0 and "SCRIPT CONTINUED" in p.stdout, f"block succeeds and the script carries on ({p.stdout.strip()[-120:]} {p.stderr.strip()[-200:]})")
check(sorted(os.listdir(latest)) == ["history.csv", "pt.db"], "latest/ has pt.db and history.csv")
snaps = os.listdir(os.path.join(dest, "snapshots"))
check(len(snaps) == 1 and snaps[0].startswith("pt-") and snaps[0].endswith(".db"), f"dated snapshot written {snaps}")
check(not os.path.exists(os.path.join(tmp, "stage")), "staging dir cleaned up")
check(sorted(os.listdir(dest)) == ["latest", "snapshots"], f"no temporary folders left behind {sorted(os.listdir(dest))}")
# old snapshots are pruned, recent ones kept
old = os.path.join(dest, "snapshots", "pt-2000-01-01.db"); open(old, "w").close()
os.utime(old, (1, 1)); harness()
check(not os.path.exists(old) and len(os.listdir(os.path.join(dest, "snapshots"))) == 1, "snapshots older than 90 days pruned, today's kept")
# failure modes must not abort the rest of the backup script
p = harness(ctid_ok=False)
check(p.returncode == 0 and "SCRIPT CONTINUED" in p.stdout and "WARNING" in p.stdout, "container stopped: warns and the script continues")
p = harness(ctid="")
check(p.returncode == 0 and "SCRIPT CONTINUED" in p.stdout and "PT_CTID" in p.stdout and "saved to" not in p.stdout, "no container ID set: warns, says what to set, and the script continues")
p = harness(app_dir=os.path.join(tmp, "not-installed"))
check(p.returncode == 0 and "SCRIPT CONTINUED" in p.stdout and "WARNING" in p.stdout, "backup.py not installed: warns and the script continues")

# ---- a failed run must leave the previous good copy exactly as it was
marker = b"PREVIOUS GOOD COPY"
def plant():
    open(os.path.join(latest, "pt.db"), "wb").write(marker); open(os.path.join(latest, "history.csv"), "wb").write(marker)
def intact():
    return (open(os.path.join(latest, "pt.db"), "rb").read() == marker and open(os.path.join(latest, "history.csv"), "rb").read() == marker
            and sorted(os.listdir(latest)) == ["history.csv", "pt.db"])
def warned(p, what):
    ok = p.returncode == 0 and "SCRIPT CONTINUED" in p.stdout and "WARNING" in p.stdout and "saved to" not in p.stdout
    return ok, f"{what}: warns, the script continues, nothing reported as saved ({p.stdout.strip()[-160:]} {p.stderr.strip()[-160:]})"
n_snaps = len(os.listdir(os.path.join(dest, "snapshots")))

plant(); p = harness(cut_tar=True)
check(*warned(p, "the copy out of the container is cut off part-way"))
check(intact(), "cut-off copy: latest/ still holds the previous backup")
check(sorted(os.listdir(dest)) == ["latest", "snapshots"] and len(os.listdir(os.path.join(dest, "snapshots"))) == n_snaps, "cut-off copy: partial files cleaned up and no bogus daily snapshot")

plant(); p = harness(db=os.path.join(tmp, "no-such", "pt.db"))
check(*warned(p, "backup.py itself fails (database missing)"))
check(intact(), "backup.py failure: latest/ still holds the previous backup")

fake = os.path.join(tmp, "fakebin"); os.makedirs(fake)
open(os.path.join(fake, "python3"), "w", newline="\n").write(
    '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = "--out" ] && out="$2"; shift; done\nmkdir -p "$out"; : > "$out/pt.db"\n')
os.chmod(os.path.join(fake, "python3"), 0o755)
plant(); p = harness(bindir=fake)
check(*warned(p, "backup.py produces an empty pt.db"))
check(intact(), "empty pt.db: latest/ still holds the previous backup")

blocker = os.path.join(tmp, "a-file"); open(blocker, "w").write("x")
p = harness(root=os.path.join(blocker, "usb"))
check(*warned(p, "the backup folder can't be created (read-only or full USB)"))
check(not os.path.exists(os.path.join(tmp, "stage")), "unwritable destination: container staging still cleaned up")

# and the next good run replaces the planted copy and publishes normally
plant(); p = harness()
check(p.returncode == 0 and "saved to" in p.stdout and open(os.path.join(latest, "pt.db"), "rb").read()[:15] == b"SQLite format 3", "after failures, the next good run publishes a real backup")
check(sorted(os.listdir(dest)) == ["latest", "snapshots"], "...and leaves no temporary folders")
# leftovers from an earlier crash are cleared, not tripped over
os.makedirs(os.path.join(dest, ".incoming")); open(os.path.join(dest, ".incoming", "junk"), "w").write("x"); os.makedirs(os.path.join(dest, "latest.old"))
p = harness()
check(p.returncode == 0 and "saved to" in p.stdout and sorted(os.listdir(dest)) == ["latest", "snapshots"], "leftovers from a crashed earlier run are cleaned up")

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
