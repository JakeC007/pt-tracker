"""Browser checks for Today and History in the Handout look: the page leads with one playlist on its own paper, tick boxes
that log (and un-log) an exercise without the timer, the other playlists below, folder-style tabs, and History as one table
per week with a print layout. Uses a fake clock fixed on Thursday 31 December 2026.
Run from the project root:  .venv/Scripts/python tests/e2e_today.py
Own server + throwaway database on port 8774. Never touches a real DB or the Proxmox host."""
import datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8774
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

def lum(css):
    r, g, b = [int(x) for x in re.findall(r"\d+", css)[:3]]
    f = lambda v: (v / 255 / 12.92) if v / 255 <= 0.03928 else (((v / 255) + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)

TODAY = dt.date(2026, 12, 31)   # a Thursday
day = lambda back: (TODAY - dt.timedelta(days=back)).isoformat()
PAPER = {"light": {"pink": "rgb(248, 205, 214)", "green": "rgb(203, 232, 198)", "blue": "rgb(200, 225, 244)", "white": "rgb(255, 255, 255)"},
         "dark": {"pink": "rgb(59, 31, 39)", "green": "rgb(27, 51, 34)", "blue": "rgb(24, 46, 64)", "white": "rgb(30, 30, 32)"}}

try:
    ex = {e["name"]: e["id"] for e in call("GET", "/api/exercises")}
    names = list(ex)
    # ids 1, 2, 3 -> green, blue, pink (the colour follows the playlist id)
    one = call("POST", "/api/playlists", {"name": "One", "exercise_ids": [ex[n] for n in names[0:4]]})["id"]
    two = call("POST", "/api/playlists", {"name": "Two", "exercise_ids": [ex[n] for n in names[4:7]]})["id"]
    long_name = "Terminal knee extension with a loop band and an unreasonably long supercalifragilistic name"
    longx = call("POST", "/api/exercises", {"name": long_name, "sets": 3, "reps": 12})["id"]
    three = call("POST", "/api/playlists", {"name": "Three " + "x" * 40, "exercise_ids": [longx, ex[names[8]]]})["id"]
    empty = call("POST", "/api/playlists", {"name": "Zzz empty", "exercise_ids": []})["id"]
    paper_of = {one: "green", two: "blue", three: "pink"}
    serial = [0]
    def log(date, playlist, exnames, sets=2):
        serial[0] += 1
        call("POST", "/api/logs", {"date": date, "workout_id": f"w{serial[0]}", "playlist_name": playlist,
                                   "entries": [{"exercise_id": ex[n], "sets_done": sets} for n in exnames]})
    def today_rows():
        return call("GET", f"/api/history?today={TODAY.isoformat()}")["days"].get(TODAY.isoformat(), {}).get("items", [])
    def wait_rows(n, what):
        """Wait for the server to hold n entries for today (the box ticks at once; the save and redraw follow)."""
        for _ in range(60):
            if len(today_rows()) == n: return True
            time.sleep(.1)
        return False

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def new_page(w=390, h=844, scheme="light", accept=True):
            ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
            ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            if accept: page.on("dialog", lambda d: d.accept())
            page.clock.install(time=dt.datetime(2026, 12, 31, 12, 0, 0)); page.clock.pause_at(dt.datetime(2026, 12, 31, 12, 0, 1))
            page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
            page.evaluate("localStorage.setItem('pt-notice-seen', '1')")
            page.goto(f"{BASE}/#/exercises"); page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week"); page.wait_for_function("document.body.dataset.paper")
            return ctx, page
        def settle(page): time.sleep(.45)   # the page colour fades over a quarter of a second
        bg = lambda page, sel="body": page.evaluate(f"getComputedStyle(document.querySelector('{sel}')).backgroundColor")
        def reload_home(page):
            # the old page stays on screen until the new one has loaded; the paper is taken off on the way through Exercises and put back by the new Today
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new"); page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week"); page.wait_for_function("document.body.dataset.paper")

        # ---- 1. nothing logged yet: the first playlist leads, on its paper
        ctx, page = new_page()
        check(page.inner_text(".sheet-head") == "One" and page.get_attribute("body", "data-paper") == "green", "with no history, Today leads with the first playlist on its own paper")
        check(page.locator(".cells li").count() == 4 and page.inner_text(".sheet-meta").startswith("4 exercises"), "its exercises are the cells of the sheet")
        check(page.locator(".cells li").first.inner_text().startswith("1. Alpha squat") and "2 sets of 20, each side" in page.locator(".cells li").first.inner_text(),
              "each cell has its number, name and what to do")
        check(page.get_attribute(".btn.solid", "href") == f"#/run/{one}" and page.inner_text(".btn.solid") == "Start with the timer", "Start with the timer runs that playlist")
        settle(page); check(bg(page) == PAPER["light"]["green"], f"the page is that playlist's paper ({bg(page)})")
        check(sorted(s.get_attribute("data-paper") for s in page.locator(".strip").all()) == ["blue", "green", "pink"], "the other playlists are strips, each on its own paper")
        check(page.locator(".strip").count() == 3 and page.locator(".strip b", has_text=re.compile(r"^One$")).count() == 0, "the playlist on the sheet isn't repeated in the strips")

        # ---- 2. folder tabs: the tab for this page is the same paper as the page, the rest sit on the desk
        tab_bg = page.evaluate("getComputedStyle(document.querySelector('#nav a.active')).backgroundColor")
        desk = page.evaluate("getComputedStyle(document.getElementById('nav')).backgroundColor")
        check(tab_bg == bg(page) and desk == "rgb(211, 211, 208)", f"the current tab is the sheet, the others are on the desk ({tab_bg}, {desk})")
        check(page.locator("#nav a.active").inner_text() == "Today" and page.get_attribute("#nav a.active", "aria-current") == "page", "and it says which page you are on")
        page.click("#nav a[href='#/exercises']"); page.wait_for_selector("#new"); settle(page)
        check(bg(page) == PAPER["light"]["white"] and page.evaluate("document.body.dataset.paper === undefined"), "other pages are white paper")
        check(page.evaluate("getComputedStyle(document.querySelector('#nav a.active')).backgroundColor") == PAPER["light"]["white"], "and their tab is white too")

        # ---- 3. tick a box: it logs, the week fills in, and the cursor stays where it was
        page.click("#nav a[href='#/home']"); page.wait_for_selector(".cells")
        check(page.locator("[data-tick]:checked").count() == 0 and page.locator(".dot.pending").count() == 1, "nothing is ticked and today is waiting")
        box = page.locator("[data-tick]").nth(1)
        box.check()
        wait_rows(1, "first tick"); page.wait_for_selector(".week .dot.done")
        rows = today_rows()
        check(len(rows) == 1 and rows[0]["name"] == names[1] and rows[0]["playlist"] == "One" and rows[0]["sets"] == 1 and rows[0]["exercise_id"] == ex[names[1]],
              f"ticking logs that exercise for today, from that playlist, with its sets ({rows})")
        check(page.locator(".week .dot.done").count() == 1 and page.locator(".dot.pending").count() == 0, "today's box in the week is ticked")
        check(page.inner_text(".today-line") == f"Today: {names[1]}", "the Today line names it")
        check(page.evaluate("document.activeElement && document.activeElement.dataset.tick") == str(ex[names[1]]), "the cursor is still on the box after the page redraws")
        page.locator("[data-tick]").nth(2).check(); check(wait_rows(2, "second tick"), "a second box logs a second exercise")
        page.wait_for_function("!document.querySelector('[data-tick]:disabled')")
        page.locator("[data-tick]").nth(1).uncheck(); wait_rows(1, "untick")
        rows = today_rows()
        check(len(rows) == 1 and rows[0]["name"] == names[2], f"unticking takes only that exercise's entry back out ({[r['name'] for r in rows]})")
        page.wait_for_function("!document.querySelector('[data-tick]:disabled')")
        page.locator("[data-tick]").nth(2).uncheck(); wait_rows(0, "untick last"); page.wait_for_selector(".dot.pending")
        check(today_rows() == [] and page.locator(".dot.pending").count() == 1, "unticking the last one empties today again")

        # a tap on a tick that was logged twice (the timer, then the box) takes both out
        log(TODAY.isoformat(), "One", [names[0]]); log(TODAY.isoformat(), "One", [names[0]], sets=1)
        reload_home(page)
        check(page.locator("[data-tick]").first.is_checked(), "an exercise logged earlier today shows as ticked")
        page.locator("[data-tick]").first.uncheck(); wait_rows(0, "untick both")
        check(today_rows() == [], "unticking removes every entry for it today")

        # a rapid double tap never logs it twice
        page.locator("[data-tick]").first.dblclick(); time.sleep(.8)
        check(len([r for r in today_rows() if r["name"] == names[0]]) <= 1, "a fast double tap doesn't log it twice")
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")

        # a failed save says so and leaves the box as it was
        reload_home(page)
        page.route("**/api/logs", lambda r: r.abort())
        page.locator("[data-tick]").first.click(); page.wait_for_selector("#toast.show")   # click, not check(): the box is meant to flip back
        page.wait_for_function("document.querySelectorAll('[data-tick]:checked').length === 0")
        check("connection" in page.inner_text("#toast").lower() and today_rows() == [], f"offline: a message, nothing logged, the box is empty again ({page.inner_text('#toast')!r})")
        page.unroute("**/api/logs")
        ctx.close()

        # ---- 4. the playlist you ran last leads, and "Use this" swaps
        log(day(5), "Two", [names[4]]); log(day(3), "One", [names[0]]); log(day(1), "Two", [names[5]])
        ctx, page = new_page()
        check(page.inner_text(".sheet-head") == "Two" and page.get_attribute("body", "data-paper") == "blue", "Today leads with the playlist you logged most recently, on its paper")
        check(page.locator(".cells li").count() == 3 and page.locator(".cells li").nth(1).locator("[data-tick]").is_checked() is False, "and its own exercises are the cells")
        page.locator("[data-use]", has_text="Use this").first.click(); page.wait_for_function("document.querySelector('.sheet-head').textContent !== 'Two'")
        picked = page.inner_text(".sheet-head")
        check(picked != "Two" and page.locator(".strip", has_text="Two").count() == 1, f"Use this puts another playlist on the sheet ({picked!r}) and Two goes down to the strips")
        pid = {"One": one, "Three " + "x" * 40: three, "Zzz empty": empty}[picked]
        settle(page); check(page.get_attribute("body", "data-paper") == ["pink", "green", "blue"][pid % 3], "and the page takes on its paper")
        check(page.evaluate("scrollY") == 0, "the page is at the top after swapping")
        page.click("#nav a[href='#/history']"); page.wait_for_selector(".weeks"); page.click("#nav a[href='#/home']"); page.wait_for_selector(".cells, .sheet-empty")
        check(page.inner_text(".sheet-head") == picked, "the choice stays while you move around the app")
        # a playlist with no exercises
        page.evaluate(f"sheetChoice = {empty}; viewHome()"); page.wait_for_selector(".sheet-empty")
        check("no exercises yet" in page.inner_text(".sheet-empty") and page.get_attribute(".btn.solid", "aria-disabled") == "true", "an empty playlist says so and can't be started")
        ctx.close()

        # ---- 5. readable on every paper, light and dark
        for scheme in ("light", "dark"):
            for pl, paper in paper_of.items():
                ctx, page = new_page(scheme=scheme)
                page.evaluate(f"sheetChoice = {pl}; viewHome()"); page.wait_for_function(f"document.body.dataset.paper === '{paper}'")
                settle(page)
                sheet = bg(page)
                items = page.evaluate("""(() => { const c = (s) => getComputedStyle(document.querySelector(s)); return {
                  ink: c('.sheet-meta').color, muted: c('.date-line').color, link: c('.strip .link-btn, #goal').color, pen: getComputedStyle(document.querySelector('.cells .tick, .dot .tick') || document.body).stroke,
                  btn: c('.btn.solid').backgroundColor, btntext: c('.btn.solid').color }; })()""")
                worst = min(contrast(items["ink"], sheet), contrast(items["muted"], sheet), contrast(items["link"], sheet), contrast(items["btntext"], items["btn"]))
                check(sheet == PAPER[scheme][paper] and worst >= 4.5, f"{scheme}, {paper} paper: page colour right, text, links and button readable (worst {worst:.1f}:1)")
                check(contrast(items["pen"], sheet) >= 3, f"{scheme}, {paper} paper: the pen ticks stand out ({contrast(items['pen'], sheet):.1f}:1)")
                strips = page.evaluate("""[...document.querySelectorAll('.strip')].map((s) => { const c = getComputedStyle(s), l = getComputedStyle(s.querySelector('.link-btn')), m = getComputedStyle(s.querySelector('.muted'));
                  return [c.backgroundColor, l.color, m.color]; })""")
                bad = [x for x in strips if min(contrast(x[1], x[0]), contrast(x[2], x[0])) < 4.5]
                check(not bad, f"{scheme}, {paper} sheet: the strips' links and small print are readable on every other paper ({bad[:1]})")
                ctx.close()

        # ---- 6. a small phone: long names wrap, nothing pushes the page sideways, every box still fits
        ctx, page = new_page(w=320, h=568)
        page.locator(".strip", has_text="Three").locator("[data-use]").click(); page.wait_for_function("document.querySelector('.sheet-head').textContent.startsWith('Three')")
        over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        check(over <= 0, f"320 px wide with a very long playlist and exercise name: no sideways scroll ({over})")
        weekw = page.evaluate("[...document.querySelectorAll('.week .dot')].map((d) => Math.round(d.getBoundingClientRect().width))")
        check(min(weekw) >= 34, f"the week's boxes still fit and stay tappable at 320 px ({weekw})")
        check(page.evaluate("[...document.querySelectorAll('#nav a')].every((a) => a.getBoundingClientRect().right <= innerWidth + .5 && a.getBoundingClientRect().height >= 44)"), "all four tabs fit and are 44 px tall")
        ctx.close()

        # ---- 6b. things that go wrong in real use (found by review): midnight, no connection, quick taps, a page that fails late
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")
        ctx, page = new_page()
        page.locator("[data-tick]").nth(0).check(); wait_rows(1, "tick"); page.wait_for_selector(".week .dot.done")
        # the page is left open overnight: it must not act on yesterday's boxes
        page.clock.set_fixed_time(dt.datetime(2027, 1, 1, 0, 10, 0))
        page.locator("[data-tick]").nth(0).uncheck()
        page.wait_for_selector("#toast.show"); page.wait_for_function("document.querySelector('.day.today .letter').textContent === 'F'")
        check("new day" in page.inner_text("#toast") and len(today_rows()) == 1, "unticking on a page left open past midnight doesn't delete yesterday's entry; it refreshes instead")
        check(not page.locator("[data-tick]").first.is_checked(), "and the new day's boxes are empty")
        page.clock.set_fixed_time(dt.datetime(2026, 12, 31, 12, 0, 0)); reload_home(page)
        page.clock.set_fixed_time(dt.datetime(2027, 1, 2, 9, 0, 0))
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_function("document.querySelector('.day.today .letter').textContent === 'S'")
        check(page.locator(".week .day.today").evaluate("e => e.parentElement.children[6] === e") and page.locator("[data-tick]:checked").count() == 0,
              "coming back to the app on a new day redraws Today for that day")
        page.clock.set_fixed_time(dt.datetime(2026, 12, 31, 12, 0, 0)); reload_home(page)
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")

        # no connection at all: the box goes back and can be tapped again
        reload_home(page)
        page.route("**/api/**", lambda r: r.abort())
        page.locator("[data-tick]").nth(0).click()
        page.wait_for_selector("#toast.show"); page.wait_for_function("!document.querySelector('[data-tick]').checked && !document.querySelector('[data-tick]').disabled")
        check(today_rows() == [] and not page.locator("[data-tick]").first.is_checked(), "offline tick: nothing was logged, and the box is empty and enabled again")
        page.unroute("**/api/**")
        page.locator("[data-tick]").nth(0).check(); check(wait_rows(1, "retry"), "and the same box saves once the connection is back")
        page.wait_for_selector(".week .dot.done")
        page.wait_for_function("!document.querySelector('[data-tick]:disabled')")
        page.route("**/api/**", lambda r: r.abort())
        page.locator("[data-tick]").nth(0).click()
        page.wait_for_function("document.querySelector('[data-tick]').checked && !document.querySelector('[data-tick]').disabled")
        check(len(today_rows()) == 1, "offline untick: the box is ticked again, because nothing was removed")
        page.unroute("**/api/**")
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")

        # two quick ticks while the page is redrawing from the first
        reload_home(page)
        sheet_names = page.locator(".cells li b").evaluate_all("els => els.map((e) => e.textContent.replace(/^\\d+\\. /, ''))")
        held, held_post = [], []
        page.route("**/api/history**", lambda r: held.append(r))
        page.locator("[data-tick]").nth(0).check(); wait_rows(1, "A saved")
        for _ in range(50):
            if held: break
            time.sleep(.1)
        page.route("**/api/logs", lambda r: held_post.append(r))     # from here, B's save is slow
        page.locator("[data-tick]").nth(1).check()
        for _ in range(50):
            if held_post: break
            time.sleep(.1)
        for r in held[:1]: r.continue_()                               # the redraw that began before B was ticked now paints
        held.clear(); time.sleep(.5)
        b_box = page.locator("[data-tick]").nth(1)
        check(b_box.is_checked() and b_box.is_disabled(), "a redraw that started before the second tick still shows it ticked, and locked until its save finishes")
        for r in held_post: r.continue_()
        page.unroute("**/api/logs"); time.sleep(.3)
        for r in held: r.continue_()
        page.unroute("**/api/history**")
        wait_rows(2, "B saved"); page.wait_for_function("!document.querySelector('[data-tick]:disabled')")
        rows = today_rows()
        check(sorted(r["name"] for r in rows) == sorted(sheet_names[:2]) and page.locator("[data-tick]:checked").count() == 2,
              f"both are logged exactly once and both show ticked ({[r['name'] for r in rows]})")
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")

        # unticking something the timer logged asks first, and "Cancel" leaves it alone
        ctx.close()
        log(TODAY.isoformat(), "One", [names[0]], sets=1)   # one set done, where the playlist asks for two
        ctx, page = new_page(accept=False)
        page.evaluate(f"sheetChoice = {one}; sheetChoiceFor = profile.id; viewHome()"); page.wait_for_function("document.querySelector('.sheet-head').textContent === 'One'")
        asked = []
        page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
        page.locator("[data-tick]").first.click(); time.sleep(.5)   # click, not uncheck(): Cancel puts the tick back
        check(len(asked) == 1 and "Alpha squat" in asked[0] and len(today_rows()) == 1 and page.locator("[data-tick]").first.is_checked(),
              f"unticking an entry the timer made (1 of 2 sets) asks first, and Cancel keeps it ({asked[:1]})")
        page.once("dialog", lambda d: d.accept())
        page.locator("[data-tick]").first.uncheck(); wait_rows(0, "confirmed")
        check(today_rows() == [], "and OK removes it")
        ctx.close()

        # a timer entry that did every planned set is the same thing a tick makes, so unticking it asks nothing, and ticking again puts back the same entry
        log(TODAY.isoformat(), "One", [names[0]], sets=2)
        ctx, page = new_page(accept=False)
        page.evaluate(f"sheetChoice = {one}; sheetChoiceFor = profile.id; viewHome()"); page.wait_for_function("document.querySelector('.sheet-head').textContent === 'One'")
        before = [(r["name"], r["sets"], r["playlist"]) for r in today_rows()]
        page.locator("[data-tick]").first.uncheck(); wait_rows(0, "unticked")
        page.wait_for_function("!document.querySelector('[data-tick]:disabled')")
        page.locator("[data-tick]").first.check(); wait_rows(1, "re-ticked")
        after = [(r["name"], r["sets"], r["playlist"]) for r in today_rows()]
        check(before == after and before[0][1] == 2, f"a completed timer entry can be unticked and ticked again and comes back the same ({before} -> {after})")
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")
        ctx.close()

        # an exercise skipped in the workout screen shows an X in its box on Today, until it is done
        serial[0] += 1
        call("POST", "/api/logs", {"date": TODAY.isoformat(), "workout_id": f"skip{serial[0]}", "playlist_name": "One", "entries": [], "skipped": [ex[names[0]], ex[names[1]]]})
        ctx, page = new_page()
        page.evaluate(f"sheetChoice = {one}; sheetChoiceFor = profile.id; viewHome()"); page.wait_for_function("document.querySelector('.sheet-head').textContent === 'One'")
        cells = lambda: page.evaluate("[...document.querySelectorAll('.cells li')].map((li) => [li.classList.contains('skipped'), li.querySelector('.done').firstChild.textContent.trim() || li.querySelector('.done span[id]')?.textContent, getComputedStyle(li.querySelector('.tick')).visibility, !!li.querySelector('svg.cross'), li.querySelector('input').checked])")
        c = cells()
        check([x[0] for x in c] == [True, True, False, False] and all(x[3] for x in c[:2]) and not any(x[3] for x in c[2:]), f"the two skipped exercises have an X, the others don't ({[x[0] for x in c]})")
        check(all(x[2] == "visible" for x in c[:2]) and all(x[2] == "hidden" for x in c[2:]) and not any(x[4] for x in c), "the X shows, the empty boxes stay empty, and nothing is ticked")
        check("Skipped" in page.locator(".cells li").first.inner_text() and "Done today" not in page.locator(".cells li").first.inner_text(), "the box says Skipped")
        check(page.locator(".day.today .dot.done").count() == 0 and page.locator(".day.today .dot.pending").count() == 1, "skipping doesn't make today a workout day")
        page.locator("[data-tick]").first.check(); wait_rows(1, "skip ticked")
        page.wait_for_function("!document.querySelector('[data-tick]:disabled')")
        c = cells()
        check([x[0] for x in c] == [False, True, False, False] and c[0][4] and c[0][2] == "visible" and not c[0][3], "ticking a skipped box logs it and turns the X into a tick")
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")
        serial[0] += 1
        call("POST", "/api/logs", {"date": TODAY.isoformat(), "workout_id": f"skip{serial[0]}", "entries": [{"exercise_id": ex[names[1]], "sets_done": 1}]})   # clears the other skip
        for r in today_rows(): call("DELETE", f"/api/logs/{r['id']}")
        ctx.close()

        # a page that fails to load after you have moved on must not draw over where you are now
        ctx, page = new_page()
        held_bp = []
        page.route("**/api/body_parts", lambda r: held_bp.append(r))
        page.evaluate("location.hash = '#/history'"); time.sleep(.5)
        page.evaluate("location.hash = '#/home'"); page.wait_for_selector(".week")
        for r in held_bp: r.abort()
        time.sleep(.6)
        check(page.locator(".week").count() == 1 and "Couldn't load" not in page.inner_text("#view"), "a History load that fails after you went back to Today leaves Today alone")
        page.unroute("**/api/body_parts")
        # another person's "Use this" choice isn't carried over, and the picker has no leftover paper
        page.evaluate(f"sheetChoice = {three}; sheetChoiceFor = -1; viewHome()"); time.sleep(.5)
        check(not page.inner_text(".sheet-head").startswith("Three"), "a playlist chosen by someone else on this phone isn't shown to you")
        page.evaluate("showPicker()"); page.wait_for_selector(".tiles")
        check(page.evaluate("document.body.dataset.paper === undefined"), "the sign-in screen isn't on a playlist's paper")
        ctx.close()

        # ---- 7. History: a table for each week
        for r in [i for d in call("GET", f"/api/history?today={TODAY.isoformat()}")["days"].values() for i in d["items"]]: call("DELETE", f"/api/logs/{r['id']}")
        log(day(0), "One", [names[0], names[1]]); log(day(2), "Two", [names[4]]); log(day(8), "One", [names[0], names[5]]); log(day(40), "Two", [names[6]])
        ctx, page = new_page()
        page.goto(f"{BASE}/#/history"); page.wait_for_selector(".weeks")
        wk = page.locator("details.wk")
        check(wk.count() >= 7, f"one block per week since the first one ({wk.count()})")
        check(wk.nth(0).locator(".wk-title").inner_text() == "This week" and wk.nth(1).locator(".wk-title").inner_text() == "Last week", "this week first, then last week, then dated weeks")
        check(wk.nth(0).evaluate("e => e.open") and wk.nth(1).evaluate("e => e.open") and not wk.nth(2).evaluate("e => e.open"), "this week and last week are open, older ones are closed")
        this = wk.nth(0).locator("tbody tr")
        check([r.locator("th").inner_text() for r in this.all()] == sorted([names[0], names[1], names[4]]), f"a row for each exercise done this week, in A to Z order ({[r.locator('th').inner_text() for r in this.all()]})")
        ticks = wk.nth(0).locator("td.on").count()
        check(ticks == 3, f"a pen tick for each time it was done ({ticks})")
        alpha = wk.nth(0).locator("tbody tr", has_text=names[0]).locator("td").evaluate_all("els => els.map(e => e.classList.contains('on'))")
        check(alpha == [False, False, False, False, True, False, False], f"in the right day column: Alpha squat was Thursday only ({alpha})")
        check(wk.nth(0).locator("thead th").evaluate_all("els => els.map(e => { const c = e.cloneNode(true); c.querySelectorAll('.sr').forEach((x) => x.remove()); return c.textContent.replace(/\\s+/g, ''); })") == ["S27", "M28", "T29", "W30", "T31", "F1", "S2"], "the columns are the week's days with their dates")
        check(wk.nth(1).locator("summary .wk-days").inner_text() == "1 day" and wk.nth(6).locator("summary .wk-days").inner_text() == "1 day", "each week says how many days it holds")
        check(wk.nth(2).locator("summary .wk-days").inner_text() == "Rest week", "a week with nothing says Rest week")
        wk.nth(6).locator("summary").click()
        check(wk.nth(6).evaluate("e => e.open") and wk.nth(6).locator("td.on").count() == 1, "tapping an older week opens its table")
        # tap a day column
        wk.nth(0).locator(f"button[data-day='{day(2)}']").click()
        check(names[4] in page.inner_text("#day-detail") and page.locator(".daybtn.picked").count() == 1, "tapping a day shows that day's entries under the tables")
        # a day from Today's week box opens its week with that day picked
        page.goto(f"{BASE}/#/history/{day(40)}"); page.wait_for_selector(f".daybtn.picked[data-day='{day(40)}']")
        check(page.locator(".daybtn.picked").get_attribute("data-day") == day(40) and page.locator("details.wk:has(.daybtn.picked)").evaluate("e => e.open"), "a link to an old day opens its week and picks the day")
        # removing an entry takes it out of the history and the table
        page.goto(f"{BASE}/#/history/{day(2)}"); page.wait_for_selector(f".daybtn.picked[data-day='{day(2)}']")
        page.locator("#day-detail [data-dl]").first.click(); page.wait_for_function(f"!document.getElementById('day-detail').textContent.includes('{names[4]}')")
        check(day(2) not in call("GET", f"/api/history?today={TODAY.isoformat()}")["days"], "Remove from the day list takes the entry out of the history")

        # ---- 8. printing
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new"); page.goto(f"{BASE}/#/history"); page.wait_for_selector(".weeks")
        page.evaluate("window.__printed = 0; window.print = () => { window.__printed += 1; }")
        page.click("#print")
        check(page.evaluate("window.__printed") >= 1 and page.evaluate("[...document.querySelectorAll('details.wk:not(.later)')].every((d) => d.open)"), "Print opens the last four weeks and asks the browser to print")
        for d in page.locator("details.wk:not(.later)").all(): d.evaluate("e => { e.open = false; }")
        page.evaluate("window.dispatchEvent(new Event('beforeprint'))")
        check(page.evaluate("[...document.querySelectorAll('details.wk:not(.later)')].every((d) => d.open)"), "printing from the browser's own menu opens them too")
        check(page.locator("details.wk.later").count() >= 3 and page.evaluate("document.querySelectorAll('details.wk')[4].classList.contains('later')"), "weeks from the fifth back are left off the printout")
        page.emulate_media(media="print", color_scheme="dark")
        check(not page.is_visible("#nav") and not page.is_visible(".stats") and not page.is_visible("#print") and page.is_visible(".print-only"), "the printout has no tabs, buttons or totals, and has its own heading")
        check(page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)" and page.evaluate("getComputedStyle(document.body).color") == "rgb(0, 0, 0)", "it is black on white even when the phone is in dark mode")
        check(not page.is_visible("details.wk.later") and page.is_visible("details.wk:not(.later) table.grid"), "the last weeks' tables show, older ones don't")
        page.emulate_media(media="screen", color_scheme="light")
        ctx.close()

        # ---- 9. History on a small phone, and with nothing logged
        ctx, page = new_page(w=320, h=568)
        page.goto(f"{BASE}/#/history"); page.wait_for_selector(".weeks")
        check(page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0, "320 px wide: the week tables don't push the page sideways")
        check(not errors, f"no JavaScript errors ({errors[:2]})")
        ctx.close()
        browser.close()
finally:
    server.terminate()

print(f"\n{len(failures)} failed")
sys.exit(1 if failures else 0)
