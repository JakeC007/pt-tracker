"""Browser checks for the fixes after QA: a hurried second tap on the workout screen does one thing (not two), a long name with
no spaces doesn't push a page sideways, tab labels stay whole words on a small phone, the form says so when a number is out of
range, and the small wording and tab fixes. Real clock, the tap guard left on (the other browser tests turn it off).
Run from the project root:  .venv/Scripts/python tests/e2e_taps.py
Own server + throwaway database on port 8775. Never touches a real DB or the Proxmox host."""
import json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8775
BASE = f"http://127.0.0.1:{PORT}"
tmp = tempfile.mkdtemp()
server = subprocess.Popen([sys.executable, "-c", f"import app; app.app.run(port={PORT})"], cwd=os.path.join(ROOT, "app"),
                          env=dict(os.environ, PT_DB=os.path.join(tmp, "p.db")), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))


for _ in range(50):
    try: call("GET", "/api/exercises"); break
    except Exception: time.sleep(.2)

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

LONG = "W" * 100            # a name with no spaces to break on
LONG_NOTE = "N" * 600

try:
    ex = {e["name"]: e["id"] for e in call("GET", "/api/exercises")}
    one = call("POST", "/api/exercises", {"name": "Tap one", "sets": 3, "reps": 10})["id"]
    two = call("POST", "/api/exercises", {"name": "Tap two", "sets": 3, "reps": 10})["id"]
    three = call("POST", "/api/exercises", {"name": "Tap three", "sets": 3, "reps": 10})["id"]
    taps = call("POST", "/api/playlists", {"name": "Taps", "exercise_ids": [one, two, three]})["id"]
    ha = call("POST", "/api/exercises", {"name": "Hold A", "sets": 2, "hold_seconds": 1})["id"]
    hb = call("POST", "/api/exercises", {"name": "Hold B", "sets": 2, "hold_seconds": 1})["id"]
    holds = call("POST", "/api/playlists", {"name": "Holds", "exercise_ids": [ha, hb]})["id"]
    longex = call("POST", "/api/exercises", {"name": LONG, "sets": 2, "reps": 10, "notes": LONG_NOTE})["id"]
    longpl = call("POST", "/api/playlists", {"name": LONG, "exercise_ids": [longex, one]})["id"]

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def new_page(w=390, h=844, guard=None):
            ctx = browser.new_context(viewport={"width": w, "height": h})
            if guard is not None: ctx.add_init_script(f"window.PT_TAP_GUARD_MS = {guard}")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
            page.evaluate("localStorage.setItem('pt-notice-seen', '1')")
            return ctx, page
        def run(page, pl):
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
            page.goto(f"{BASE}/#/run/{pl}"); page.wait_for_selector("#go")
        def dbl(page, sel, gap=.12):
            """Two real taps on the same spot, `gap` seconds apart."""
            b = page.locator(sel).first.bounding_box(); x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
            page.mouse.click(x, y); time.sleep(gap); page.mouse.click(x, y)
        def logged_today():
            import datetime as dt
            return call("GET", f"/api/history?today={dt.date.today().isoformat()}")["days"].get(dt.date.today().isoformat(), {}).get("items", [])

        # ---- 1. History plurals, before anything else is logged
        call("POST", "/api/logs", {"date": __import__("datetime").date.today().isoformat(), "workout_id": "plural-1", "playlist_name": "Taps",
                                   "entries": [{"exercise_id": one, "sets_done": 1}]})
        ctx, page = new_page()
        page.goto(f"{BASE}/#/history"); page.wait_for_selector(".stat")
        stats = page.inner_text(".stats").lower().replace("\n", " ")
        check("1 day running" in stats and "1 day trained" in stats and "1 set done" in stats, f"one day, one set reads in the singular ({stats!r})")
        ctx.close()
        for e in call("GET", "/api/history?today=" + __import__("datetime").date.today().isoformat())["days"].values():
            for it in e["items"]: call("DELETE", f"/api/logs/{it['id']}")

        # ---- 2. a double tap on Start starts the first exercise and does nothing else
        ctx, page = new_page()
        run(page, taps)
        dbl(page, "#go")
        page.wait_for_selector("#done"); time.sleep(.6)
        check(page.locator("#done").count() == 1 and page.locator("#skiprest").count() == 0, "double tap on Start: you are in the first set, not past it")
        page.get_by_role("button", name="End workout").click()
        page.wait_for_selector("text=Nothing logged")
        check(page.inner_text("h1") == "Nothing logged" and len(logged_today()) == 0, "and ending now logs nothing, and the screen says so (not 'Workout saved')")
        ctx.close()

        # control: with the guard off the same double tap does record a set (so the test above is testing the guard)
        cur_set = lambda page: page.evaluate("document.querySelector('.sets li[aria-current=step]').textContent.trim()")
        ctx, page = new_page(guard=0)
        run(page, taps)
        dbl(page, "#go", gap=.15); time.sleep(.5)
        check(cur_set(page) == "Set 2", f"control: with the guard off, the second tap lands on Done and set 1 is over ({cur_set(page)!r})")
        ctx.close()

        # ---- 3. a double tap on Done ends one set, not two
        ctx, page = new_page()
        run(page, taps)
        page.click("#go"); page.wait_for_selector("#done"); time.sleep(.5)
        dbl(page, "#done"); time.sleep(.6)
        check(cur_set(page) == "Set 2", f"double tap on Done: one set done, now on {cur_set(page)!r}")
        time.sleep(.4); page.click("#done"); time.sleep(.5)
        check(cur_set(page) == "Set 3", f"a tap half a second later counts ({cur_set(page)!r})")
        ctx.close()

        # ---- 4. timed sets: a double tap on Start doesn't also pause, and a double tap on Skip rest doesn't also skip the exercise
        ctx, page = new_page()
        run(page, holds)
        dbl(page, "#go"); page.wait_for_selector("#pause"); time.sleep(.3)
        check(page.inner_text("#pause").strip() == "Pause", f"double tap on Start (timed): it is running, not paused ({page.inner_text('#pause').strip()!r})")
        page.wait_for_selector("#skiprest", timeout=8000); time.sleep(.5)
        dbl(page, "#skiprest"); time.sleep(.6)
        check(page.inner_text(".runner h1") == "Hold A" and cur_set(page) == "Set 2", f"double tap on Skip rest: set 2 of the same exercise ({page.inner_text('.runner h1')!r}, {cur_set(page)!r})")
        ctx.close()
        ctx, page = new_page(guard=0)
        run(page, holds)
        dbl(page, "#go", gap=.15); page.wait_for_selector("#pause"); time.sleep(.4)
        check(page.inner_text("#pause").strip() == "Resume", "control: with the guard off, the second tap pauses it")
        ctx.close()

        # ---- 5. Skip exercise twice skips one; two separate taps skip two
        ctx, page = new_page()
        run(page, taps)
        page.click("#go"); page.wait_for_selector("#done"); time.sleep(.5)
        dbl(page, "#skipex"); time.sleep(.6)
        check(page.inner_text(".runner h1") == "Tap two", f"double tap on Skip exercise: skipped one, now on {page.inner_text('.runner h1')!r}")
        time.sleep(.4)
        page.click("#skipex"); time.sleep(.5)
        check(page.inner_text(".runner h1") == "Tap three", "a second tap half a second later is a real second tap")
        ctx.close()

        # ---- 5b. a skipped exercise gets an X in its box, not a tick
        ctx, page = new_page()
        run(page, taps)
        page.click("#go"); page.wait_for_selector("#done"); time.sleep(.5)
        marks = lambda: page.evaluate("[...document.querySelectorAll('.ticks .box')].map((b) => b.querySelector('svg.cross') ? 'x' : b.querySelector('svg.tick') ? 'tick' : '')")
        check(marks() == ["", "", ""], f"before anything is skipped the boxes are empty ({marks()})")
        page.click("#skipex"); page.wait_for_function("document.querySelector('.runner h1').textContent === 'Tap two'"); time.sleep(.5)
        check(marks() == ["x", "", ""], f"skipping the first exercise puts an X in its box ({marks()})")
        page.click("#go"); page.wait_for_selector("#done"); time.sleep(.5)   # each exercise opens on its own Start screen
        for _ in range(3): page.click("#done"); time.sleep(.5)
        page.wait_for_function("document.querySelector('.runner h1').textContent === 'Tap three'")
        check(marks() == ["x", "tick", ""], f"an exercise you finish gets a tick, the skipped one keeps its X ({marks()})")
        page.click("#quit"); page.wait_for_selector("text=Workout saved")
        names = sorted(r["name"] for r in logged_today())
        check(names == ["Tap two"], f"only the exercise that was done is logged ({names})")
        for r in logged_today(): call("DELETE", f"/api/logs/{r['id']}")
        ctx.close()
        many = call("POST", "/api/playlists", {"name": "Nine", "exercise_ids": list(ex.values())[:9]})["id"]
        ctx, page = new_page()
        run(page, many)
        page.click("#go"); page.wait_for_selector("#skipex"); time.sleep(.5)
        page.click("#skipex"); time.sleep(.6)
        seg = page.evaluate("[...document.querySelectorAll('.segs .seg')].map((e) => e.className.replace('seg', '').trim())")
        check(seg[0] == "skipped" and seg[1] == "now" and "done" not in seg, f"with nine exercises the bar marks the skipped one differently from a done one ({seg[:3]})")
        ctx.close()

        # ---- 6. a long name with no spaces doesn't widen any page
        for w in (390, 320):
            ctx, page = new_page(w=w, h=844, guard=0)
            call("POST", "/api/logs", {"date": __import__("datetime").date.today().isoformat(), "workout_id": f"long-{w}", "playlist_name": LONG,
                                       "entries": [{"exercise_id": longex, "sets_done": 2}]})
            def wide(): return page.evaluate("document.documentElement.scrollWidth - innerWidth")
            for name, url, sel in [("Today", "#/home", ".week"), ("Exercises", "#/exercises", "#new"), ("Playlists", "#/playlists", "#new"),
                                   ("History", "#/history", ".stat"), ("Settings", "#/settings", "#rename"), ("the start screen", f"#/run/{longpl}", "#go")]:
                page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
                page.goto(f"{BASE}/{url}"); page.wait_for_selector(sel); time.sleep(.3)
                check(wide() <= 0, f"{w} px: {name} fits with a 100-character name ({wide()} px too wide)")
            # open the long exercise's row (its notes are long too)
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
            page.locator("details.ex", has_text=LONG).locator("summary").click(); time.sleep(.3)
            check(wide() <= 0, f"{w} px: an open exercise with a 600-character note fits ({wide()} px too wide)")
            page.locator("details.ex[open] [data-edit]").click(); page.wait_for_selector("#exform"); time.sleep(.3)
            check(wide() <= 0, f"{w} px: the edit form fits ({wide()} px too wide)")
            # the playlist editor
            page.goto(f"{BASE}/#/playlists"); page.wait_for_selector("#new")
            page.locator(".item", has_text=LONG).get_by_role("button", name="Edit").first.click(); time.sleep(.4)
            check(wide() <= 0, f"{w} px: the playlist editor fits ({wide()} px too wide)")
            # the workout screen, on the long exercise
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new"); page.goto(f"{BASE}/#/run/{longpl}"); page.wait_for_selector("#go")
            page.click("#go"); page.wait_for_selector("#done"); time.sleep(.3)
            check(wide() <= 0, f"{w} px: the workout screen fits ({wide()} px too wide)")
            ctx.close()

        # ---- 7. tab labels are whole words at 320 px
        ctx, page = new_page(w=320, guard=0)
        lines = page.evaluate("""[...document.querySelectorAll('#nav a')].map((a) => { const r = document.createRange(); r.selectNodeContents(a);
            return [a.textContent.trim(), r.getClientRects().length, a.scrollWidth <= a.clientWidth + 1]; })""")
        check(all(n == 1 and fit for _, n, fit in lines), f"each tab label is on one line and fits at 320 px ({lines})")
        ctx.close()

        # ---- 8. which tab is lit
        ctx, page = new_page(guard=0)
        lit = lambda: page.evaluate("[...document.querySelectorAll('#nav a.active')].map((a) => a.textContent.trim())")
        cur = lambda: page.evaluate("[...document.querySelectorAll('#nav a[aria-current]')].map((a) => a.textContent.trim())")
        page.goto(f"{BASE}/#/profile"); page.wait_for_selector("#rename", timeout=5000); time.sleep(.3)
        check(lit() == ["Settings"] and cur() == ["Settings"], f"the old profile address shows Settings and lights its tab ({lit()}, {cur()})")
        page.goto(f"{BASE}/#/nowhere"); page.wait_for_selector(".week"); time.sleep(.3)
        check(lit() == ["Today"], f"an unknown address shows Today and lights its tab ({lit()})")
        page.goto(f"{BASE}/#/history"); page.wait_for_selector(".stat"); time.sleep(.3)
        check(lit() == ["History"] and cur() == ["History"], "History lights History")
        ctx.close()

        # ---- 9. the exercise form says so when a number is out of range
        ctx, page = new_page(guard=0)
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new"); page.click("#new"); page.wait_for_selector("#exform")
        def try_save(**fields):
            for k, v in fields.items(): page.fill(f"#exform [name={k}]", str(v))
            page.click("#exform button[type=submit]"); page.wait_for_selector("#exform .error"); return page.inner_text("#exform .error")
        n0 = len(call("GET", "/api/exercises"))
        m = try_save(name="Too many", sets=100, reps=10)
        check("Sets" in m and "1 to 99" in m, f"100 sets is refused with a reason ({m!r})")
        m = try_save(sets=3, reps=1000)
        check("Reps" in m and "999" in m, f"1000 reps is refused ({m!r})")
        m = try_save(reps=10, reps_max=8)
        check("higher than reps" in m, f"an 'up to' below the reps is refused ({m!r})")
        m = try_save(reps=10.5, reps_max="")
        check("whole number" in m, f"half a rep is refused ({m!r})")
        m = try_save(reps=10, weight_lbs=-5)
        check("Weight" in m, f"a negative weight is refused ({m!r})")
        check(len(call("GET", "/api/exercises")) == n0, "none of them were saved")
        page.fill("#exform [name=weight_lbs]", "")
        page.click("#exform button[type=submit]"); page.wait_for_selector("text=Too many")
        saved = next(e for e in call("GET", "/api/exercises") if e["name"] == "Too many")
        check((saved["sets"], saved["reps"]) == (3, 10), f"with sensible numbers it saves as typed ({saved['sets']}, {saved['reps']})")
        ctx.close()

        # ---- 10. deleting an exercise says it also leaves playlists
        ctx, page = new_page(guard=0)
        said = []
        page.on("dialog", lambda d: said.append(d.message))
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
        page.locator("details.ex", has_text="Too many").locator("summary").click()
        page.locator("details.ex[open] [data-del]").click(); time.sleep(.6)
        check(any("playlist" in m for m in said), f"the delete question mentions playlists ({said})")
        ctx.close()

        check(not errors, f"no page errors ({errors})")
        browser.close()
finally:
    server.terminate()
    try: server.wait(5)
    except Exception: server.kill()

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
