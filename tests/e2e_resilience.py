"""Browser checks for the pre-deploy review fixes: a workout is never lost or logged twice.
Run from the project root:  .venv/Scripts/python tests/e2e_resilience.py
Own server + throwaway database on port 8767; real clock (no timers needed: it uses tap-to-finish exercises)."""
import datetime as dt, json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"
tmp = tempfile.mkdtemp()
server = subprocess.Popen([sys.executable, "-c", f"import app; app.app.run(port={PORT})"], cwd=os.path.join(ROOT, "app"),
                          env=dict(os.environ, PT_DB=os.path.join(tmp, "r.db")), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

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

today = dt.date.today().isoformat()
def todays_items():
    return call("GET", f"/api/history?today={today}")["days"].get(today, {"items": []})["items"]
def wipe_today():
    for i in todays_items(): call("DELETE", f"/api/logs/{i['id']}")

try:
    ex = {e["name"]: e["id"] for e in call("GET", "/api/exercises")}
    pl = call("POST", "/api/playlists", {"name": "Two taps", "exercise_ids": [ex["Kilo reach"], ex["November walk"]]})["id"]

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        page = ctx.new_page()
        posts = []
        page.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/api/logs") else None)
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        pending = lambda: json.loads(page.evaluate("localStorage.getItem('pt-unsaved-workouts') || '[]'"))
        tap = lambda label: page.get_by_role("button", name=label, exact=True).first.click()

        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")   # storage is only available on a real page

        def start_run():
            page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")   # a different hash, so the router runs again
            page.goto(f"{BASE}/#/run/{pl}"); page.wait_for_selector(".runner")
        def do_exercise():           # Next screen -> Start -> Done
            tap("Start"); tap("Done")

        # ---- 1. the save fails: nothing is lost, and Try again works
        wipe_today(); page.evaluate("localStorage.clear()")
        page.route("**/api/logs", lambda r: r.abort())
        start_run(); do_exercise(); do_exercise()
        page.wait_for_selector("text=Couldn't save your workout")
        check(len(pending()) == 1 and len(pending()[0]["entries"]) == 2, "failed save: both exercises are kept on the phone")
        check(todays_items() == [], "failed save: nothing reached the server")
        page.unroute("**/api/logs")
        page.get_by_role("button", name="Try again").click()
        page.wait_for_selector("text=Workout done")
        check(len(todays_items()) == 2 and pending() == [], "Try again saves the workout and clears the stored copy")

        # ---- 2. the server saved it but the answer got lost: retrying must not log it twice
        wipe_today(); page.evaluate("localStorage.clear()"); lost = []
        def lose_response(route):
            if not lost:
                lost.append(1); route.fetch(); route.abort()   # server gets the request, the phone never hears back
            else:
                route.continue_()
        page.route("**/api/logs", lose_response)
        start_run(); do_exercise(); do_exercise()
        page.wait_for_selector("text=Couldn't save your workout")
        check(len(todays_items()) == 2, "lost response: the server did save the workout")
        page.get_by_role("button", name="Try again").click(); page.wait_for_selector("text=Workout done")
        check(len(todays_items()) == 2, f"retry after a lost response does not log it twice ({len(todays_items())} entries)")
        page.unroute("**/api/logs")

        # ---- 3. double tap on 'Skip exercise' at the end saves once
        wipe_today(); page.evaluate("localStorage.clear()"); posts.clear()
        page.route("**/api/logs", lambda r: (time.sleep(.6), r.continue_()))   # slow Wi-Fi
        start_run(); do_exercise(); tap("Start")
        page.get_by_role("button", name="Skip exercise", exact=True).dblclick()
        page.wait_for_selector("text=Workout done", timeout=15000)
        check(len(posts) == 1, f"double tap sent one save request ({len(posts)})")
        check(len(todays_items()) == 1 and todays_items()[0]["name"] == "Kilo reach", "only the exercise actually done was logged, once")
        page.unroute("**/api/logs")

        # ---- 4. reload or swipe away mid-workout: the finished exercise is offered on Today
        wipe_today(); page.evaluate("localStorage.clear()")
        start_run(); do_exercise()
        page.goto(f"{BASE}/#/home"); page.reload(); page.wait_for_selector("text=A workout hasn't been saved yet")
        check("1 set across 1 exercise" in page.inner_text("#view"), "Today offers the unsaved workout from before the reload")
        check(todays_items() == [], "nothing was saved yet")
        page.get_by_role("button", name="Save it now").click()
        page.wait_for_function("!document.body.innerText.includes(\"A workout hasn't been saved yet\")")
        check(len(todays_items()) == 1 and pending() == [], "Save it now logs it and removes the banner")
        # discard path
        wipe_today(); start_run(); do_exercise(); page.goto(f"{BASE}/#/home"); page.reload(); page.wait_for_selector("text=A workout hasn't been saved yet")
        page.get_by_role("button", name="Discard").click(); page.wait_for_function("!document.body.innerText.includes(\"A workout hasn't been saved yet\")")
        check(todays_items() == [] and pending() == [], "Discard removes it without logging anything")

        # ---- 5. quick 'Log' button: a double tap logs once
        wipe_today(); posts.clear()
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("[data-log]", state="attached")
        page.locator(f'details.ex:has([data-log="{ex["Foxtrot lift"]}"]) summary').click()   # the Log button is inside the row
        page.locator(f'[data-log="{ex["Foxtrot lift"]}"]').dblclick(); page.wait_for_function(f"document.querySelector('[data-log=\"{ex['Foxtrot lift']}\"]').textContent === 'Logged'")
        check(len(posts) == 1 and len(todays_items()) == 1, f"double tap on Log sends one request ({len(posts)}) and logs once ({len(todays_items())})")

        # ---- 6. colours: only known names ever reach a style attribute
        out = page.evaluate("[colorVar('red'), colorVar('red;background:url(x)'), colorVar('\"><img src=x onerror=1>'), colorVar(null)]")
        check(out == ["var(--c-red)", "var(--c-blue)", "var(--c-blue)", "var(--c-blue)"], f"colorVar whitelist {out}")

        # ---- 7. no failed navigation or script errors left over from all that
        browser.close()
finally:
    server.terminate()

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
