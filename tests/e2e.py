"""End-to-end check of the workout runner, history and body-part editing.
Run from the project root:  .venv/Scripts/python tests/e2e.py [screenshot_dir]
Starts its own Flask server on a throwaway database. Never touches a real DB or the Proxmox host."""
import datetime as dt, json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
tmp = tempfile.mkdtemp()
env = dict(os.environ, PT_DB=os.path.join(tmp, "e2e.db"))
server = subprocess.Popen(
    [sys.executable, "-c", f"import app; app.app.run(port={PORT})"], cwd=os.path.join(ROOT, "app"), env=env,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))


for _ in range(50):
    try:
        call("GET", "/api/exercises"); break
    except Exception:
        time.sleep(.2)

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

try:
    ex = {e["name"]: e for e in call("GET", "/api/exercises")}
    parts = {p["name"]: p for p in call("GET", "/api/body_parts")["parts"]}
    check(len(ex) == 16, "16 seeded exercises")
    hold = call("POST", "/api/exercises", {"name": "Hold test", "sets": 2, "hold_seconds": 5, "parts": [parts["Legs"]["id"]]})["id"]
    order = [ex["Alpha squat"]["id"], ex["Echo stretch"]["id"], ex["Mike pose"]["id"],
             ex["Lima curl"]["id"], hold, ex["Papa twist"]["id"]]
    pl = call("POST", "/api/playlists", {"name": "Test run", "exercise_ids": order})["id"]
    # history across several days for the heat map
    today = dt.date.today()
    A, L, O = parts["Arms"]["id"], parts["Legs"]["id"], parts["Other"]["id"]
    for back, names in [(1, ["Foxtrot lift", "Golf hold"]), (2, ["Charlie raise"]), (3, ["Foxtrot lift", "Charlie raise", "Echo stretch"]),
                        (5, ["Echo stretch"]), (6, ["Golf hold", "Lima curl"]), (9, ["Oscar band"])]:
        call("POST", "/api/logs", {"date": (today - dt.timedelta(days=back)).isoformat(),
                                   "entries": [{"exercise_id": ex[n]["id"], "sets_done": 3} for n in names]})

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        bad = []
        page.on("response", lambda r: bad.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 400 else None)
        page.clock.install(); page.clock.pause_at(dt.datetime.now() + dt.timedelta(seconds=2))
        shot = lambda n: (time.sleep(.5), page.screenshot(path=os.path.join(SHOTS, n + ".png"))) if SHOTS else None
        text = lambda: page.inner_text("#view")
        sets_label = lambda: page.locator(".sets").get_attribute("aria-label") if page.locator(".sets").count() else ""  # the row of set boxes, in words
        tap = lambda label: page.get_by_role("button", name=label, exact=True).first.click() if page.get_by_role("button", name=label, exact=True).count() else page.get_by_text(label, exact=True).first.click()

        page.goto(f"{BASE}/#/run/{pl}")
        page.wait_for_selector(".runner")
        t = text()
        check("Alpha squat" in t and "2 sets of 20, each side" in t, "Next screen names first exercise + summary")
        shot("1_next"); tap("Start")

        # reps + per side: 2 sets x (Left, Right), Done button, no timer
        seen = []
        for _ in range(4):
            t = text(); seen.append(("Left side" in t, "Right side" in t, sets_label() in ("Set 1 of 2", "Set 2 of 2"), "20" in t))
            check("Done with set" in t and page.locator("#clock").count() == 0, "reps exercise: Done button, no timer")
            if len(seen) == 1: shot("2_reps")
            if len(seen) == 1: check(page.evaluate("document.documentElement.scrollHeight <= window.innerHeight"), "runner fits the phone screen without scrolling")
            tap("Done with set")
        check([s[0] for s in seen] == [True, False, True, False], "per_side runs alternate Left, Right, Left, Right")

        # next screen -> bare exercise
        check("Echo stretch" in text() and "Next" in text() and "3 sets, each side" in text(), "Next screen between exercises shows Echo stretch, 3 sets each side")
        tap("Start")
        mvp = []
        for _ in range(6):
            t = text(); mvp.append(("Left side" in t, sets_label() == f"Set {len(mvp) // 2 + 1} of 3"))
            check("Done" in t and page.locator("#clock").count() == 0, "bare exercise: just a Done button, no timer")
            tap("Done")
        check(mvp == [(True, True), (False, True), (True, True), (False, True), (True, True), (False, True)], f"Echo stretch: Left, Right x 3 sets {mvp}")

        # reps range
        tap("Start")
        check("11-14" in text(), "reps_max shows as 11-14")
        shot("3_range"); tap("Done with set"); tap("Done with set"); tap("Done with set")
        check("Lima curl" in text(), "3 sets of Mike pose, then the next exercise")
        tap("Start")
        check("5 lb" in text(), "weight shown during exercise")
        for _ in range(4): tap("Done with set")

        # hold timer: 2 sets x 5s with 15s rest between
        tap("Start")
        check(page.inner_text("#clock") == "5" and sets_label() == "Set 1 of 2", "hold countdown starts at 5")
        page.clock.run_for(2000); check(page.inner_text("#clock") == "3", "countdown ticks down (3)")
        shot("4_hold")
        page.clock.run_for(3400)
        check("Rest" in text() and page.inner_text("#clock") == "15", "rest of 15 s after hold set")
        shot("5_rest")
        page.clock.run_for(1000); tap("Pause"); a = page.inner_text("#clock"); page.clock.run_for(5000)
        check(page.inner_text("#clock") == a, "pause freezes the clock"); tap("Resume")
        page.clock.run_for(14400)
        check(sets_label() == "Set 2 of 2" and page.inner_text("#clock") == "5", "second hold set starts after rest")
        page.clock.run_for(5400)
        check("Papa twist" in text() and "Next" in text(), "after last set goes to Next screen (no rest)")

        # duration + per side; skip exercise after the Left run
        tap("Start")
        check("Left side" in text() and page.inner_text("#clock") == "1:00", "duration 60s countdown, Left side")
        page.clock.run_for(60500)
        check("Switch sides" in text(), "rest between sides says Switch sides")
        page.clock.run_for(15500)
        check("Right side" in text(), "then Right side")
        tap("Skip exercise")
        page.wait_for_selector(".done-screen")
        check("Workout done" in text(), "skipping last exercise finishes the workout")
        shot("6_done")

        h = call("GET", f"/api/history?today={today.isoformat()}")["days"][today.isoformat()]
        got = {i["name"]: i["sets"] for i in h["items"]}
        check(got == {"Alpha squat": 2, "Echo stretch": 3, "Mike pose": 3, "Lima curl": 4, "Hold test": 2, "Papa twist": 1},
              f"logged sets correct (skipped exercise keeps sets already done): {got}")
        check({p["name"] for p in h["parts"]} == {"Legs", "Other", "Arms"}, "day has Arms, Legs and Other body parts")

        # history page
        page.goto(f"{BASE}/#/history"); page.wait_for_selector(".weeks")
        n = page.locator("table.grid").first.locator("button[data-day]").count()
        check(n >= 1, f"this week's sheet has a button for each day with something logged ({n})")
        check(page.locator("table.grid td.on").count() >= 6, "the day's exercises are ticked in the table")
        page.locator("button[data-day]").first.click(); check("Remove" in page.inner_text("#day-detail"), "tap a day shows its entries")
        shot("7_history")

        # exercises page: add a body part from the exercise form, tag a new exercise with it
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
        shot("8_exercises")
        page.click("#new"); page.fill("#f-name", "Dead bug"); page.fill("#f-sets", "3"); page.fill("#f-reps", "10")
        page.fill("#newpart", "Core"); page.click("#addpart")
        page.wait_for_function("document.querySelector('.checks') && document.querySelector('.checks').innerText.includes('Core')")
        check(page.locator("input[name=part]:checked").count() == 1 and "Core" in page.inner_text(".checks"), "new body part appears as a checked box")
        shot("9_form"); page.click("button[type=submit]")
        page.wait_for_selector("text=Dead bug")
        mine = [e for e in call("GET", "/api/exercises") if e["name"] == "Dead bug"][0]
        core = [q for q in call("GET", "/api/body_parts")["parts"] if q["name"] == "Core"][0]
        check(mine["parts"] == [core["id"]] and mine["sets"] == 3 and mine["reps"] == 10, "saved exercise has sets, reps and the Core tag")
        # duplicate name error
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#np-name")   # body parts are managed under Settings
        page.fill("#np-name", "arms"); page.click("#np-add")
        page.wait_for_function("document.getElementById('parts-error').textContent.length > 0")
        check("already exists" in page.inner_text("#parts-error"), "duplicate body part name is rejected clearly")
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week"); shot("10_home")
        # backup and restore through the UI
        dialogs = []
        page.on("dialog", lambda dlg: (dialogs.append(dlg.message), dlg.accept()))
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#restore-btn")
        page.click("#restore-btn")
        check("Choose a backup file first" in page.inner_text("#restore-msg"), "restore with no file chosen explains what to do")
        check(page.locator("text=Download exercises CSV").count() == 0, "exercises CSV button is gone")
        with page.expect_download() as dl: page.click("text=Download backup file")
        backup_file = dl.value.path()
        check(dl.value.suggested_filename.startswith("pt-backup-") and dl.value.suggested_filename.endswith(".db"), "backup downloads as pt-backup-DATE.db")
        names_before = sorted(e["name"] for e in call("GET", "/api/exercises"))
        call("POST", "/api/exercises", {"name": "Added after backup", "sets": 1})
        call("POST", "/api/logs", {"date": today.isoformat(), "entries": [{"exercise_id": order[0], "sets_done": 7}]})
        page.set_input_files("#restore-file", backup_file)
        page.click("#restore-btn")
        page.wait_for_function("document.getElementById('restore-msg').textContent.includes('Restored')")
        check(dialogs and "exercises" in dialogs[-1] and "replaces everything" in dialogs[-1], f"restore asks first and says what's in the file: {dialogs[-1][:80]!r}")
        page.clock.run_for(1500)  # the fake clock is frozen; let the app's "reload after restore" timer fire
        page.wait_for_selector(".week")  # the app reloads itself onto Today
        check(sorted(e["name"] for e in call("GET", "/api/exercises")) == names_before, "restore removed the exercise added after the backup")
        today_sets = call("GET", f"/api/history?today={today.isoformat()}")["days"][today.isoformat()]["sets"]
        check(today_sets == 15, f"restore removed the 7 sets logged after the backup (today has {today_sets})")
        bad_file = os.path.join(tmp, "notes.txt"); open(bad_file, "w").write("not a database")
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#restore-btn")
        page.set_input_files("#restore-file", bad_file); page.click("#restore-btn")
        page.wait_for_function("document.getElementById('restore-msg').textContent.length > 0 && document.getElementById('restore-msg').className === 'error'")
        check("isn't a PT Tracker backup" in page.inner_text("#restore-msg"), "a wrong file is rejected with a clear message")
        check(sorted(e["name"] for e in call("GET", "/api/exercises")) == names_before, "data untouched after the rejected file")
        unexpected = [b for b in bad if "favicon" not in b and not b.startswith("400 POST") ]
        check(not errors and not unexpected, f"no page errors or failed requests {errors} {unexpected}")
        browser.close()
finally:
    server.terminate()

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
