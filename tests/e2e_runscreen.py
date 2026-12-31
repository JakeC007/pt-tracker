"""Browser checks for the workout screen's Handout look: paper colour per playlist, a big number in seconds, Pause in
the same place in work and rest, sets as ticked boxes, a gold rest page, and a layout that keeps every button on the
screen on a small phone and with the phone on its side. Uses a fake clock for the countdowns.
Run from the project root:  .venv/Scripts/python tests/e2e_runscreen.py
Own server + throwaway database on port 8772. Never touches a real DB or the Proxmox host."""
import datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8772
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

def luminance(css):
    r, g, b = [int(x) for x in re.findall(r"\d+", css)[:3]]
    f = lambda v: (v / 255 / 12.92) if v / 255 <= 0.03928 else (((v / 255) + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)

try:
    ex = {e["name"]: e["id"] for e in call("GET", "/api/exercises")}
    balance = call("POST", "/api/exercises", {"name": "Single-leg balance", "sets": 3, "hold_seconds": 30, "per_side": True})["id"]
    walk = call("POST", "/api/exercises", {"name": "Easy walk", "sets": 1, "duration_seconds": 600})["id"]
    long_name = "Terminal knee extension with a loop band and an unreasonably long supercalifragilistic name"
    longex = call("POST", "/api/exercises", {"name": long_name, "sets": 5, "duration_seconds": 90})["id"]
    reps = call("POST", "/api/exercises", {"name": "Heel slides", "sets": 2, "reps": 10})["id"]
    # three playlists, so every paper colour is used (the colour follows the playlist id)
    pls = [call("POST", "/api/playlists", {"name": n, "exercise_ids": [balance, walk, longex, reps]})["id"] for n in ("One", "Two", "Three")]
    many = call("POST", "/api/playlists", {"name": "Many", "exercise_ids": [ex[n] for n in list(ex)[:10]]})["id"]
    PAPER = {"light": ["rgb(248, 205, 214)", "rgb(203, 232, 198)", "rgb(200, 225, 244)"],   # pink, green, blue
             "dark": ["rgb(59, 31, 39)", "rgb(27, 51, 34)", "rgb(24, 46, 64)"]}
    GOLD = {"light": "rgb(242, 182, 50)", "dark": "rgb(205, 160, 47)"}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def open_run(pl, w=390, h=844, scheme="light"):
            ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
            ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.clock.install(); page.clock.pause_at(dt.datetime.now() + dt.timedelta(seconds=2))
            page.goto(f"{BASE}/#/run/{pl}"); page.wait_for_selector(".runner")
            return ctx, page
        tap = lambda page, label: page.get_by_role("button", name=label, exact=True).first.click()
        def css(page, sel, prop):
            time.sleep(.45)   # the page colour fades over a quarter of a second; read it once it has settled
            return page.evaluate(f"getComputedStyle(document.querySelector('{sel}'))['{prop}']")
        box = lambda page, sel: page.locator(sel).first.bounding_box()
        def fits(page):
            return page.evaluate("""(() => { const H = innerHeight, W = innerWidth;
              const bad = [...document.querySelectorAll('.runner button, .runner .btn')].filter((b) => { const r = b.getBoundingClientRect(); return r.bottom > H + 0.5 || r.right > W + 0.5 || r.left < -0.5; }).length;
              return {bad, tall: document.documentElement.scrollHeight - H, wide: document.documentElement.scrollWidth - W}; })()""")

        # ---- 1. paper colour follows the playlist; rest is gold; both are readable in light and dark
        for scheme in ("light", "dark"):
            for i, pl in enumerate(pls):
                ctx, page = open_run(pl, scheme=scheme)
                tap(page, "Start")
                want = PAPER[scheme][pl % 3]
                check(css(page, "body", "backgroundColor") == want, f"{scheme}: playlist {i + 1} is on its own paper ({css(page, 'body', 'backgroundColor')} vs {want})")
                if i == 0:
                    time.sleep(.45)
                    colors = page.evaluate("(() => { const s = getComputedStyle(document.body); return [s.color, s.backgroundColor]; })()")
                    check(contrast(*colors) >= 4.5, f"{scheme}: text on the paper is readable ({contrast(*colors):.1f}:1)")
                    tick = page.evaluate("(() => { const s = getComputedStyle(document.querySelector('.runner')); return [getComputedStyle(document.body).getPropertyValue('--rpen'), getComputedStyle(document.body).backgroundColor]; })()")
                    check(page.inner_text("#clock") == "30" and "seconds to go" in page.inner_text(".unit"), f"{scheme}: a 30 second hold shows 30, not 0:30")
                    size = float(css(page, "#clock", "fontSize").replace("px", ""))
                    check(size >= 200, f"{scheme}: the number is big ({size:.0f}px)")
                    pause_work = box(page, "#pause")
                    page.clock.run_for(30500)       # left side done -> rest
                    page.wait_for_selector("text=Rest")
                    check(css(page, "body", "backgroundColor") == GOLD[scheme], f"{scheme}: rest is a page of gold")
                    time.sleep(.45)
                    colors = page.evaluate("(() => { const s = getComputedStyle(document.body); return [s.color, s.backgroundColor]; })()")
                    check(contrast(*colors) >= 4.5, f"{scheme}: text on the gold is readable ({contrast(*colors):.1f}:1)")
                    pause_rest = box(page, "#pause")
                    check(all(abs(pause_work[k] - pause_rest[k]) < 1 for k in ("x", "y", "width", "height")),
                          f"{scheme}: Pause is in exactly the same place in work and rest ({pause_work} {pause_rest})")
                    check(page.inner_text("#clock") == "15" and "of rest" in page.inner_text(".unit") and "Switch sides" in page.inner_text(".runner")
                          and page.get_by_role("button", name="Skip exercise").count() == 0 and page.get_by_role("button", name="Skip rest").count() == 1,
                          f"{scheme}: rest says switch sides, counts 15, and offers Skip rest")
                    shade = page.evaluate("document.querySelector('.next').innerText")
                    check("Single-leg balance" in shade and "Right side, set 1 of 3" in shade, f"{scheme}: rest names what is next: {shade!r}")
                ctx.close()

        # ---- 2. sets are boxes, ticked as you finish them
        ctx, page = open_run(pls[0]); tap(page, "Start")
        lab = lambda: page.locator(".sets").get_attribute("aria-label")
        ticks = lambda: page.locator(".sets li svg.tick").count()
        check(lab() == "Set 1 of 3" and ticks() == 0 and page.locator(".sets li").count() == 3, "set 1 of 3: three boxes, none ticked")
        for secs in (30500, 15500, 30500, 15500):    # left, rest, right, rest
            page.clock.run_for(secs)
        check(lab() == "Set 2 of 3" and ticks() == 1 and page.locator(".sets li:first-child svg.tick").count() == 1, f"after set 1 the first box is ticked ({lab()}, {ticks()} ticks)")
        top = page.locator(".ticks li").nth(0).get_attribute("class")
        check(page.locator(".ticks li").count() == 4 and "on" in top, "the exercise boxes at the top: four exercises, the first is current")
        ctx.close()

        # ---- 3. a long number stays on the screen; the sixth ... tenth exercise switches to a bar
        ctx, page = open_run(pls[0]); tap(page, "Skip exercise"); tap(page, "Start")
        text = page.inner_text("#clock")
        inside = page.evaluate("(() => { const r = document.createRange(); r.selectNodeContents(document.getElementById('clock')); const b = r.getBoundingClientRect(); return b.left >= 0 && b.right <= innerWidth; })()")
        check(text == "10:00" and inside, f"ten minutes shows 10:00 and fits across the screen ({text})")
        page.clock.run_for(1000)
        check(page.inner_text("#clock") == "9:59", "...and counts down as 9:59")
        tap(page, "Skip exercise"); tap(page, "Start")
        check(page.inner_text("#clock") == "1:30" and fits(page)["wide"] <= 0, "ninety seconds shows 1:30")
        check(page.locator("h1.name").inner_text() == long_name and fits(page) == {"bad": 0, "tall": 0, "wide": 0},
              f"a very long exercise name wraps and every button is still on the screen {fits(page)}")
        ctx.close()
        ctx, page = open_run(many)
        check(page.locator(".segs").count() == 1 and page.locator(".ticks").count() == 0 and "Exercise 1 of 10" in page.inner_text(".prog"),
              "ten exercises: a thin bar in place of the boxes, and the words still say where you are")
        ctx.close()

        # ---- 4. every button stays on the screen: a small phone, and a phone on its side
        for w, h, name in ((375, 667, "iPhone SE"), (320, 568, "iPhone 5"), (844, 390, "on its side"), (667, 375, "small, on its side")):
            ctx, page = open_run(pls[0], w, h)
            tap(page, "Start")
            f1 = fits(page)
            page.clock.run_for(12000); f2 = fits(page)
            page.clock.run_for(18500); f3 = fits(page)      # now in rest
            ok = all(f == {"bad": 0, "tall": 0, "wide": 0} for f in (f1, f2, f3))
            check(ok, f"{name} ({w}x{h}): ready, work and rest fit without scrolling and every button is on screen {f1} {f2} {f3}")
            if w > h:
                r, c = box(page, ".readout"), box(page, ".controls")
                check(r["x"] + r["width"] <= c["x"] + 1, f"{name}: the number has the left half and the buttons the right")
            ctx.close()

        # ---- 5. pausing fades the number and says so; leaving the screen puts the app's own colours back
        ctx, page = open_run(pls[1]); tap(page, "Start")
        tap(page, "Pause")
        check(page.inner_text(".unit") == "paused" and page.get_by_role("button", name="Resume", exact=True).count() == 1
              and float(css(page, "#clock", "opacity")) < 1, "paused: the caption says so, the number fades, Pause became Resume")
        tap(page, "Resume")
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
        check(page.evaluate("document.body.dataset.paper === undefined && !document.body.classList.contains('running')"), "leaving the workout takes the paper colour off the page")
        check(css(page, "body", "backgroundColor") != PAPER["light"][pls[1] % 3], "...and the page is back to its own background")
        ctx.close()

        check(not errors, f"no script errors: {errors[:2]}")
        browser.close()
finally:
    server.terminate()
    try: server.wait(timeout=10)
    except Exception: server.kill()

print()
print("ALL PASSED" if not failures else f"{len(failures)} FAILED:\n  " + "\n  ".join(failures))
sys.exit(1 if failures else 0)
