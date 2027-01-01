"""Browser checks for History: each week's table lists only the exercises done that week (so a routine that changes from week to
week doesn't leave empty rows), and the month calendar (Sunday to Saturday, a solid circle on each day something was logged,
paging between months). Uses a fake clock fixed on Thursday 31 December 2026.
Run from the project root:  .venv/Scripts/python tests/e2e_calendar.py
Own server + throwaway database on port 8777. Never touches a real DB or the Proxmox host."""
import datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8777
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

TODAY = dt.date(2026, 12, 31)   # a Thursday; that week runs Sunday 27 December to Saturday 2 January
PEN = {"light": "rgb(26, 63, 176)", "dark": "rgb(169, 190, 255)"}

try:
    ex = {e["name"]: e["id"] for e in call("GET", "/api/exercises")}
    names = list(ex)
    serial = [0]
    def log(date, exnames, playlist="Mix"):
        serial[0] += 1
        call("POST", "/api/logs", {"date": date, "workout_id": f"c{serial[0]}", "playlist_name": playlist,
                                   "entries": [{"exercise_id": ex[n], "sets_done": 2} for n in exnames]})
    # this week: two exercises. Last week: two different ones. November: one more.
    log("2026-12-28", [names[0], names[1]]); log("2026-12-30", [names[0]])
    log("2026-12-22", [names[4]]); log("2026-12-24", [names[5]])
    log("2026-11-10", [names[0]])

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def new_page(w=390, h=844, scheme="light", hash_="#/history", init=None):
            ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
            if init: ctx.add_init_script(init)
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.clock.install(time=dt.datetime(2026, 12, 31, 12, 0, 0)); page.clock.pause_at(dt.datetime(2026, 12, 31, 12, 0, 1))
            page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
            page.evaluate("localStorage.setItem('pt-notice-seen', '1')")
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
            page.goto(f"{BASE}{'/' if False else ''}{hash_}"); page.wait_for_selector("#cal .cal-grid")
            return ctx, page
        title = lambda page: page.inner_text("#cal-title")

        ctx, page = new_page()

        # ---- 1. each week's table lists only what was done that week
        def week_rows(i):
            return page.locator("details.wk").nth(i).locator("table.grid tbody th").all_inner_texts()
        this_week, last_week = sorted(week_rows(0)), sorted(week_rows(1))
        check(this_week == sorted([names[0], names[1]]), f"this week lists only this week's exercises ({this_week})")
        check(last_week == sorted([names[4], names[5]]), f"last week lists only last week's, none of this week's ({last_week})")
        check(not set(this_week) & set(last_week), "an exercise done in only one of the weeks is not a row in the other")
        marks = page.locator("details.wk").nth(0).locator("table.grid tbody tr").first.locator("td.on").count()
        check(marks >= 1, "and the ticks are there for the days it was done")

        # ---- 2. the calendar: header, alignment, circles, today
        check(title(page) == "December 2026", f"it opens on this month ({title(page)})")
        heads = page.locator(".cal-grid thead th").all_inner_texts()
        check(heads == ["Su", "M", "Tu", "W", "Th", "F", "Sa"], f"the week runs Sunday to Saturday ({heads})")
        check(page.locator(".cal-grid thead th").first.get_attribute("abbr") == "Sunday", "each letter has its full day name for screen readers")
        x = lambda sel: (lambda b: b["x"] + b["width"] / 2)(page.locator(sel).first.bounding_box())
        col_tu, col_th = x(".cal-grid thead th:nth-child(3)"), x(".cal-grid thead th:nth-child(5)")
        first_day = page.locator(".cal-day", has_text=re.compile(r"^1$")).first
        b = first_day.bounding_box()
        check(abs((b["x"] + b["width"] / 2) - col_tu) < 3, "the 1st of December (a Tuesday) sits under Tu")
        d31 = page.locator(".cal-day.today")
        b = d31.bounding_box()
        check(d31.inner_text().startswith("31") and abs((b["x"] + b["width"] / 2) - col_th) < 3, "the 31st (a Thursday) sits under Th and is marked as today")
        on = [t.split(",")[0].strip() for t in page.locator(".cal-day.on").all_inner_texts()]
        check(on == ["22", "24", "28", "30"], f"a circle on each day something was logged, and no others ({on})")
        check(page.inner_text(".cal-sum") == "4 days trained", f"the month says how many days ({page.inner_text('.cal-sum')!r})")
        st = page.evaluate("""(() => { const e = document.querySelector('.cal-day.on'), s = getComputedStyle(e), r = e.getBoundingClientRect();
            return {bg: s.backgroundColor, radius: s.borderRadius, w: Math.round(r.width), h: Math.round(r.height)}; })()""")
        check(st["bg"] == PEN["light"] and st["radius"] in ("50%", "9999px") and st["w"] == st["h"] and st["w"] >= 34, f"the circle is solid, round and big enough to see ({st})")
        plain = page.evaluate("getComputedStyle(document.querySelector('.cal-day:not(.on):not(.today):not(.future)')).backgroundColor")
        check(plain in ("rgba(0, 0, 0, 0)", "transparent"), f"days without a workout have no fill ({plain})")
        check(page.locator(".cal-day.on .sr").first.inner_text().strip(", ") == "worked out", "a worked-out day says so to screen readers")

        # ---- 3. paging
        check(page.locator("[data-cal='1']").is_disabled() and not page.locator("[data-cal='-1']").is_disabled(), "you can't page past this month; you can go back")
        page.click("[data-cal='-1']"); page.wait_for_function("document.getElementById('cal-title').textContent === 'November 2026'")
        on = [t.split(",")[0].strip() for t in page.locator(".cal-day.on").all_inner_texts()]
        check(on == ["10"] and page.inner_text(".cal-sum") == "1 day trained", f"November shows its own day ({on}, {page.inner_text('.cal-sum')!r})")
        check(page.locator("[data-cal='-1']").is_disabled() and not page.locator("[data-cal='1']").is_disabled(), "and you can't page before the first month with anything in it")
        page.click("[data-cal='1']"); page.wait_for_function("document.getElementById('cal-title').textContent === 'December 2026'")
        check(True, "paging forward comes back to December")
        sizes = page.evaluate("[...document.querySelectorAll('.cal-nav')].map((b) => Math.round(b.getBoundingClientRect().height))")
        check(min(sizes) >= 44, f"the month buttons are easy to hit ({sizes})")

        # ---- 4. not on paper, and it fits a small phone
        page.emulate_media(media="print")
        check(not page.is_visible("#cal"), "the calendar isn't part of the printout")
        page.emulate_media(media="screen")
        ctx.close()
        ctx, page = new_page(w=320)
        over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        b = page.locator(".cal-day.on").first.bounding_box()
        check(over <= 0 and b["width"] >= 30, f"320 px: the calendar fits ({over} px too wide, circles {b['width']:.0f} px)")
        ctx.close()

        # ---- 5. dark mode uses the light pen colour, with the number still readable
        ctx, page = new_page(scheme="dark")
        st = page.evaluate("(() => { const s = getComputedStyle(document.querySelector('.cal-day.on')); return [s.backgroundColor, s.color]; })()")
        check(st[0] == PEN["dark"] and st[0] != st[1], f"dark mode: solid circle in the dark-mode pen colour with a different number colour ({st})")
        ctx.close()

        # ---- 6. a link to a day in another month opens that month
        ctx, page = new_page(hash_="#/history/2026-11-10")
        check(title(page) == "November 2026", f"#/history/<date> opens the calendar on that date's month ({title(page)})")
        ctx.close()

        # ---- 7. printing from an iPhone home-screen app: say so when it doesn't work, and leave it alone when it does
        def try_print(init):
            c, pg = new_page(init=init)
            pg.click("#print"); pg.clock.run_for(1500); time.sleep(.3)
            shown = pg.is_visible("#print-help .panel")
            calls = pg.evaluate("window.__prints")
            text = pg.inner_text("#print-help") if shown else ""
            url = pg.input_value("#print-url") if shown else ""
            c.close()
            return shown, calls, text, url
        NO_PRINT = "window.__prints = 0; window.print = () => { window.__prints++; };"                                   # does nothing, like iOS 27 in a home-screen app
        WORKS = "window.__prints = 0; window.print = () => { window.__prints++; window.dispatchEvent(new Event('beforeprint')); };"
        STANDALONE = "Object.defineProperty(navigator, 'standalone', {value: true});"
        shown, calls, text, url = try_print(STANDALONE + NO_PRINT)
        check(shown and calls == 1 and "Printing doesn't work from the home-screen app" in text and "Safari" in text, f"home-screen app where print does nothing: it says so ({shown}, {calls})")
        check(url == f"{BASE}/#/history", f"...and shows the address to open in Safari ({url})")
        shown, calls, *_ = try_print(STANDALONE + WORKS)
        check(not shown and calls == 1, f"home-screen app where print works: no warning ({shown}, {calls})")
        shown, calls, *_ = try_print(NO_PRINT)
        check(not shown and calls == 1, f"an ordinary browser tab just calls print ({shown}, {calls})")
        ctx, page = new_page()
        check(page.get_by_role("link", name="Download history (CSV)").count() == 0 and page.locator("#print").count() == 1, "History keeps Print; the CSV download is under Settings")
        ctx.close()

        check(not errors, f"no page errors ({errors})")
        browser.close()
finally:
    server.terminate()
    try: server.wait(5)
    except Exception: server.kill()

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
