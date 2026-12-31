"""Browser checks for the Today page: one mark per day (the same for one exercise or ten), the "Today:" line,
the goal text, tapping a day, and the starter playlists a new install sees.
Run from the project root:  .venv/Scripts/python tests/e2e_landing.py [screenshot_dir]
Own servers + throwaway databases on ports 8769 and 8770. The browser clock is fixed to Thursday 2026-12-31."""
import datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
tmp = tempfile.mkdtemp()


def launch(port, name, seed_dir):
    env = {k: v for k, v in os.environ.items() if k != "PT_SEED_DIR"}
    env["PT_DB"] = os.path.join(tmp, name)
    if seed_dir: env["PT_SEED_DIR"] = seed_dir
    return subprocess.Popen([sys.executable, "-c", f"import app; app.app.run(port={port})"], cwd=os.path.join(ROOT, "app"),
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def caller(port):
    base = f"http://127.0.0.1:{port}"
    def call(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req))
    for _ in range(50):
        try: call("GET", "/api/exercises"); break
        except Exception: time.sleep(.2)
    return base, call


S1, S2 = launch(8769, "fixture.db", FIXTURES), launch(8770, "public.db", None)
BASE, call = caller(8769)
BASE2, call2 = caller(8770)

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

def luminance(css):
    r, g, b = [int(x) for x in re.findall(r"\d+", css)[:3]]
    f = lambda v: (v / 255 / 12.92) if v / 255 <= 0.03928 else (((v / 255) + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)

TODAY = dt.date(2026, 12, 31)                       # a Thursday; this week runs Sunday 27th to Saturday 2nd
day = lambda n: (dt.date(2026, 12, 27) + dt.timedelta(days=n)).isoformat()     # n=0 Sunday ... n=6 Saturday

try:
    ex = {e["name"]: e["id"] for e in call("GET", "/api/exercises")}
    def log(date, names):
        call("POST", "/api/logs", {"date": date, "entries": [{"exercise_id": ex[n], "sets_done": 1} for n in names]})
    log(day(1), ["Foxtrot lift"])                                                                                  # Mon: 1 exercise, Legs
    log(day(2), ["Foxtrot lift", "Golf hold", "Hotel hold", "Alpha squat", "Bravo walk", "Foxtrot lift"])        # Tue: 5 different exercises (one logged twice), Legs only
    log(day(3), ["Foxtrot lift", "Lima curl"])                                                                     # Wed: Legs + Arms

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.clock.install(time=dt.datetime(2026, 12, 31, 12, 0, 0)); page.clock.pause_at(dt.datetime(2026, 12, 31, 12, 0, 1))
        shot = lambda n: (time.sleep(.4), page.screenshot(path=os.path.join(SHOTS, n + ".png"))) if SHOTS else None
        dot = lambda i: page.locator(".week .day").nth(i).locator(".dot")
        css = lambda i, prop: dot(i).evaluate(f"e => getComputedStyle(e).{prop}")

        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week .dot")
        # ---- the first-run notice: shown once per phone, and it says the two things a stranger needs to know
        note = page.inner_text("#notice") if page.locator("#notice").count() else ""
        check("not medical advice" in note and "not a lock" in note.lower(), f"first visit: the notice says it isn't medical advice and that profiles aren't a lock")
        page.click("#notice-ok"); check(page.locator("#notice").count() == 0, "'Got it' removes the notice")
        page.goto(f"{BASE}/#/exercises"); page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week .dot")
        check(page.locator("#notice").count() == 0, "and it stays away on later visits")
        check(page.evaluate("localStorage.getItem('pt-notice-seen')") == "1", "remembered on this phone only")
        check(page.locator(".week .day").count() == 7 and page.locator(".week .dot").count() == 7, "seven days, one mark each")
        check(page.locator(".strip, .fill").count() == 0, "the fill bars are gone")
        check(page.locator(".week .day").nth(4).inner_text().strip() == "T" and "today" in page.locator(".week .day").nth(4).get_attribute("class"), "Thursday is marked as today")
        shot("1_week_before")

        # ---- one exercise looks exactly like six
        check(dot(1).get_attribute("class").split() == ["dot", "done"] and dot(2).get_attribute("class").split() == ["dot", "done"], "Monday (1 exercise) and Tuesday (5) are both plain 'done' marks")
        same = css(1, "backgroundColor") == css(2, "backgroundColor") and css(1, "borderTopWidth") == css(2, "borderTopWidth")
        b1, b2 = dot(1).bounding_box(), dot(2).bounding_box()
        check(same and abs(b1["width"] - b2["width"]) < .5 and abs(b1["height"] - b2["height"]) < .5, "one exercise and five exercises look the same")
        check(dot(1).locator("svg.tick").count() == 1 and dot(3).locator("svg.tick").count() == 1, "a trained day has a tick, whatever it held (one body part or two)")
        check(dot(0).locator(".tick").count() == 0 and dot(5).locator(".tick").count() == 0, "a rest day and a day to come have none")
        check(css(1, "backgroundImage") == "none" and css(3, "backgroundImage") == "none", "the mark is a plain box: no body-part colouring")
        pen = dot(1).locator("svg.tick").evaluate("e => getComputedStyle(e).stroke")
        check(pen != css(1, "color"), f"the tick is in pen, not in the toner colour ({pen})")
        sizes = [dot(i).bounding_box() for i in range(7)]
        check(all(abs(s["width"] - s["height"]) < .5 for s in sizes), "every mark is a square box")
        check(min(s["width"] for s in sizes) >= 44, f"every mark is at least 44px wide ({min(s['width'] for s in sizes):.0f}px)")

        # ---- the other kinds of day
        check(dot(0).get_attribute("class").strip() == "dot" and dot(0).get_attribute("href") is None, "a past day with nothing logged is a plain, empty box")
        check(dot(4).get_attribute("class").split() == ["dot", "pending"] and dot(4).get_attribute("href") is None, "today, not yet done, is a heavy empty box and not a link")
        check(all(dot(i).get_attribute("class").split() == ["dot", "future"] for i in (5, 6)), "days still to come are fainter")
        labels = [dot(i).get_attribute("aria-label") for i in range(7)]
        check(labels[1] == "Monday, Dec 28: 1 exercise, Legs" and labels[2] == "Tuesday, Dec 29: 5 exercises, Legs" and labels[3] == "Wednesday, Dec 30: 2 exercises, Legs and Arms",
              f"days are described for screen readers: {labels[1:4]}")
        check("nothing logged yet" in labels[4] and "no workout" in labels[0] and "not yet" in labels[5], "so are rest days, today and the future")
        check(page.locator(".today-line").count() == 0, "no 'Today:' line until something is logged")
        goal = page.inner_text(".goal")
        check("3 of 4 days this week" in goal and "Goal met" not in goal, f"goal text before reaching it: {goal.splitlines()[0]!r}")

        # ---- tapping a day opens it in History
        dot(1).click(); page.wait_for_selector("#day-detail .item")
        check(page.url.endswith(f"#/history/{day(1)}"), f"tapping Monday opens that day: {page.url[-22:]}")
        check("Foxtrot lift" in page.inner_text("#day-detail") and page.locator(".daybtn.picked").get_attribute("data-day") == day(1), "History shows Monday's entries, with Monday picked")
        page.go_back(); page.wait_for_selector(".week .dot")
        dot(2).click(); page.wait_for_selector("#day-detail .item")
        check(page.locator(".daybtn.picked").get_attribute("data-day") == day(2), "tapping Tuesday opens Tuesday")

        # ---- today gets logged: the line, the mark and the goal
        log(TODAY.isoformat(), ["Charlie raise"])
        page.goto(f"{BASE}/#/exercises"); page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week .dot")
        check(page.inner_text(".today-line") == "Today: Charlie raise", f"the day's exercises are named: {page.inner_text('.today-line')!r}")
        check(dot(4).get_attribute("class").split() == ["dot", "done"] and dot(4).locator(".tick").count() == 1, "today's mark fills in with a check")
        check(page.inner_text(".goal").startswith("Goal met: 4 of 4 days this week. Anything more is a bonus."), f"reaching the goal says so: {page.inner_text('.goal').splitlines()[0]!r}")
        shot("2_week_goal_met")
        log(TODAY.isoformat(), ["Golf hold", "Hotel hold", "Alpha squat", "Bravo walk", "Charlie raise"])
        page.goto(f"{BASE}/#/exercises"); page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week .dot")
        # the old Today page is still on screen until the new one has loaded, so wait for the new line
        try: page.wait_for_function("document.querySelector('.today-line') && document.querySelector('.today-line').textContent.includes('more')", timeout=5000)
        except Exception: pass  # the check below reports what was actually shown
        check(page.inner_text(".today-line") == "Today: Charlie raise, Golf hold, Hotel hold, Alpha squat and 1 more", f"a long day is shortened: {page.inner_text('.today-line')!r}")
        check("Charlie raise" in page.inner_text(".today-line") and page.inner_text(".today-line").count("Charlie raise") == 1, "an exercise logged twice is named once")
        lab = dot(4).get_attribute("aria-label")
        check("Arms" in lab and "Legs" in lab, f"today's tick is described with both body parts: {lab!r}")

        # ---- dark mode
        page.emulate_media(color_scheme="dark"); time.sleep(.3)
        tick = page.locator(".week .dot.done .tick").first.evaluate("e => [getComputedStyle(e).stroke, getComputedStyle(document.body).backgroundColor]")
        check(contrast(*tick) >= 4.5, f"dark mode: the check mark is readable ({contrast(*tick):.1f}:1)")
        shot("3_week_dark"); page.emulate_media(color_scheme="light")

        # ---- the page still works for someone with no history at all
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#app-version")
        page.wait_for_function("document.getElementById('app-version').textContent.length > 0")
        check(re.fullmatch(r"PT Tracker \d+\.\d+\.\d+", page.inner_text("#app-version")) is not None, f"the version is shown on the Exercises page: {page.inner_text('#app-version')!r}")
        check(not errors, f"no script errors {errors}")
        browser.close()

        # ---- a brand-new install: the starter playlists, with times that match the app's own arithmetic
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        page = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE2}/#/home"); page.wait_for_selector(".week .dot")
        check(page.locator("#notice").count() == 1, "new install, new phone: the notice is shown")
        check(page.locator(".week .dot.done").count() == 0 and page.locator(".dot.pending").count() == 1, "new install: no marks filled in, today waiting")
        metas = [[page.inner_text(".sheet-head"), page.inner_text(".sheet-meta")]] + page.locator(".strip").evaluate_all("els => els.map(e => [e.querySelector('b').textContent, e.querySelector('.muted').textContent])")
        check(metas == [["Gentle full-body starter", "10 exercises, about 14 min"], ["Lower body", "11 exercises, about 14 min"], ["Shoulders and posture", "8 exercises, about 12 min"]],
              f"the three starter playlists are offered (the first on the sheet, the others below), with the times worked out in the research: {metas}")
        check(page.locator(".cells li").count() == 10, "the first playlist's ten exercises are on the sheet, each with a box")
        shot("4_new_install")
        page.goto(f"{BASE2}/#/run/{call2('GET', '/api/playlists')[0]['id']}"); page.wait_for_selector(".runner")
        check("Easy walk" in page.inner_text("#view") and "Next" in page.inner_text("#view"), "a starter playlist opens in the runner on its first exercise")
        check(not errors, f"no script errors on the new install {errors}")
        browser.close()
finally:
    S1.terminate(); S2.terminate()

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
