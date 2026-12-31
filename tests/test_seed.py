"""Checks the starter data a brand-new install gets (the public data in app/), and how seeding behaves.
Run from the project root:  .venv/Scripts/python tests/test_seed.py
Throwaway databases only. Each case starts the app in its own process, because seeding happens at import."""
import json, os, shutil, sqlite3, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
tmp = tempfile.mkdtemp()
failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

REST = 15
def est_seconds(e):
    """The same arithmetic as estSeconds() in app.js."""
    sides = 2 if e["per_side"] else 1
    runs = (e["sets"] or 1) * sides
    hold = (e["hold_seconds"] or 0) * ((e["reps"] or 0) if (e["hold_seconds"] and (e["reps"] or 0) > 1) else 1)
    t = hold or e["duration_seconds"] or 0
    return runs * (t or 30) + ((runs - 1) * REST if t else 0)

def start(db, seed_dir=None):
    env = {k: v for k, v in os.environ.items() if k != "PT_SEED_DIR"}
    env["PT_DB"] = db
    if seed_dir: env["PT_SEED_DIR"] = seed_dir
    return subprocess.run([sys.executable, "-c", "import app"], cwd=APP, env=env, capture_output=True, text=True)

def rows(db, sql):
    c = sqlite3.connect(db)
    try: return c.execute(sql).fetchall()
    finally: c.close()

# ---- the files themselves
exs = json.load(open(os.path.join(APP, "exercises.json"), encoding="utf-8"))
parts = json.load(open(os.path.join(APP, "seed_body_parts.json"), encoding="utf-8"))
lists = json.load(open(os.path.join(APP, "seed_playlists.json"), encoding="utf-8"))
names = [e["name"] for e in exs]
KEYS = ["name", "sets", "reps", "reps_max", "hold_seconds", "duration_seconds", "per_side", "weight_lbs", "notes"]
check(all(list(e) == KEYS for e in exs), "every exercise has exactly the expected fields, in order")
check(len(names) == len(set(names)) and 15 <= len(names) <= 20, f"{len(names)} exercises with unique names")
check(all(e["name"].strip() and e["notes"].strip() and len(e["notes"]) <= 120 and e["notes"].endswith(".") for e in exs), "every exercise has a short one-sentence note")
check(all(e["weight_lbs"] is None for e in exs), "no weights in the generic list")
check(all(e["sets"] is None or 1 <= e["sets"] <= 3 for e in exs), "beginner volume: at most 3 sets")
check(all(e["reps"] is None or e["reps"] <= 12 for e in exs) and all(e["reps_max"] is None or (e["reps"] and e["reps_max"] > e["reps"]) for e in exs), "reps are modest and any range is a real range")
check(all(not (e["hold_seconds"] and e["duration_seconds"]) for e in exs), "no exercise has both a hold and a duration")
check(all((e["hold_seconds"] or 0) <= 10 and (e["duration_seconds"] or 0) <= 300 for e in exs), "holds and durations are gentle")
check(set(parts["exercise_parts"]) == set(names), "every exercise has body parts, and none for a missing exercise")
known = {p["name"] for p in parts["parts"]}
check(all(parts["exercise_parts"][n] and set(parts["exercise_parts"][n]) <= known for n in names), "every exercise is tagged with at least one known body part")
check([p["name"] for p in parts["parts"]] == ["Arms", "Legs", "Other"], "the three default body parts")
check(2 <= len(lists) <= 4 and len({p["name"] for p in lists}) == len(lists), f"{len(lists)} sample playlists with unique names")
by_name = {e["name"]: e for e in exs}
for p in lists:
    missing = [n for n in p["exercises"] if n not in by_name]
    minutes = round(sum(est_seconds(by_name[n]) for n in p["exercises"] if n in by_name) / 60)
    check(not missing and len(set(p["exercises"])) == len(p["exercises"]), f'"{p["name"]}": every exercise exists, none twice {missing}')
    check(10 <= minutes <= 20, f'"{p["name"]}": about {minutes} min (10 to 20 wanted)')
check({n for p in lists for n in p["exercises"]} == set(names), "together the playlists use every starter exercise")

# ---- a brand-new install
db = os.path.join(tmp, "fresh", "pt.db")
p = start(db)
check(p.returncode == 0, f"first start succeeds {p.stderr.strip()[-200:]}")
check(rows(db, "select count(*) from exercises")[0][0] == len(names), "all starter exercises were loaded")
check(rows(db, "select count(*) from playlists")[0][0] == len(lists), "all sample playlists were loaded")
for pl in lists:
    got = [r[0] for r in rows(db, f"select e.name from playlist_items i join exercises e on e.id = i.exercise_id join playlists p on p.id = i.playlist_id where p.name = '{pl['name']}' order by i.position")]
    check(got == pl["exercises"], f'"{pl["name"]}" has its exercises in order')
check(rows(db, "select count(*) from exercises e where not exists (select 1 from exercise_parts x where x.exercise_id = e.id)")[0][0] == 0, "no starter exercise is left untagged")
check(rows(db, "select count(*) from history")[0][0] == 0, "no history on a new install")
p = start(db)
check(p.returncode == 0 and rows(db, "select count(*) from exercises")[0][0] == len(names) and rows(db, "select count(*) from playlists")[0][0] == len(lists), "a second start doesn't load anything twice")
c = sqlite3.connect(db); c.execute("delete from playlists"); c.execute("delete from exercises"); c.commit(); c.close()
start(db)
check(rows(db, "select count(*) from exercises")[0][0] == 0 and rows(db, "select count(*) from playlists")[0][0] == 0, "deleting everything doesn't bring the starter data back")

# ---- other seed folders
fixtures = os.path.join(ROOT, "tests", "fixtures")
db2 = os.path.join(tmp, "fixture", "pt.db"); start(db2, fixtures)
check(rows(db2, "select count(*) from exercises")[0][0] == 16 and rows(db2, "select count(*) from playlists")[0][0] == 0, "a folder with no seed_playlists.json seeds no playlists")

bad = os.path.join(tmp, "badseed"); shutil.copytree(fixtures, bad)
json.dump([{"name": "Broken", "exercises": ["Foxtrot lift", "No such exercise"]}], open(os.path.join(bad, "seed_playlists.json"), "w"))
db3 = os.path.join(tmp, "bad", "pt.db"); p = start(db3, bad)
check(p.returncode != 0 and "No such exercise" in p.stderr, "a playlist naming an unknown exercise stops the start with a clear message")
check(not os.path.exists(db3) or rows(db3, "select count(*) from exercises")[0][0] == 0 and not rows(db3, "select 1 from settings where key = 'seeded'"), "...and loads nothing, not even half of it")

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
