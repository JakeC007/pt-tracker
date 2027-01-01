"""Browser checks for the smaller review items: rep holds, error toast, audio recovery, tap targets and contrast,
goal validation, undoing a restore from the phone, stale slow pages, and the tab bar during a save.
Run from the project root:  .venv/Scripts/python tests/e2e_polish.py
Own server + throwaway database on port 8768. Never touches a real DB or the Proxmox host."""
import datetime as dt, json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
PORT = 8768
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
    parts = {p["name"]: p["id"] for p in call("GET", "/api/body_parts")["parts"]}
    rep = call("POST", "/api/exercises", {"name": "Rep hold", "sets": 2, "reps": 3, "hold_seconds": 4, "parts": [parts["Legs"]]})["id"]
    pl_rep = call("POST", "/api/playlists", {"name": "Rep hold only", "exercise_ids": [rep]})["id"]
    pl_two = call("POST", "/api/playlists", {"name": "Two taps", "exercise_ids": [ex["Kilo reach"], ex["November walk"]]})["id"]
    mvp = [e for e in call("GET", "/api/exercises") if e["name"] == "Echo stretch"][0]
    check(mvp["sets"] == 3 and mvp["per_side"] is True and mvp["reps"] is None and mvp["hold_seconds"] is None, f"seeded Echo stretch is 3 sets, each side ({mvp['sets']}, {mvp['per_side']})")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        dialogs = []
        answers = []                       # what to type into a prompt(), in order
        def on_dialog(d):
            dialogs.append((d.type, d.message))
            if d.type == "prompt" and answers:
                a = answers.pop(0)
                d.dismiss() if a is None else d.accept(a)     # None = tap Cancel
            else:
                d.accept()
        page.on("dialog", on_dialog)
        text = lambda: page.inner_text("#view")
        sets_label = lambda: page.locator(".sets").get_attribute("aria-label") if page.locator(".sets").count() else ""  # the row of set boxes, in words
        tap = lambda label: page.get_by_role("button", name=label, exact=True).first.click()
        today = dt.date.today().isoformat()

        # ============ 1. reps + hold: every rep is its own countdown (fake clock)
        page.clock.install(); page.clock.pause_at(dt.datetime.now() + dt.timedelta(seconds=2))
        page.goto(f"{BASE}/#/run/{pl_rep}"); page.wait_for_selector(".runner")
        page.evaluate("window.__beeps = []; window.beep = (f) => window.__beeps.push(f)")
        check("2 sets of 3, 4 s hold each" in text(), f"Next screen says what the exercise is: {text()[:140]!r}")
        check(page.evaluate("estSeconds({sets: 2, reps: 3, hold_seconds: 4})") == 2 * 12 + 15, "estimated time counts reps x hold (and one rest)")
        check(page.evaluate("estSeconds({sets: 3, per_side: true})") == 6 * 30, "estimated time for a tap-to-finish exercise is unchanged by sides")
        check(page.evaluate("estSeconds({sets: 2, hold_seconds: 30})") == 2 * 30 + 15, "a hold with no reps is still one hold per set")
        tap("Start")
        check("Rep 1 of 3" in text() and sets_label() == "Set 1 of 2" and page.inner_text("#clock") == "4", "set 1 starts on rep 1 of 3 with a 4 countdown")
        page.clock.run_for(4400)
        check("Rep 2 of 3" in text() and page.inner_text("#clock") == "4", f"after the first hold the next rep starts (4) {page.inner_text('#clock')}")
        tap("Pause")
        check("Rep 2 of 3" in text(), "pausing keeps the rep number")
        page.clock.run_for(10000)
        check("Rep 2 of 3" in text(), "nothing advances while paused")
        tap("Resume"); page.clock.run_for(3400)
        check("Rep 2 of 3" in text(), "resuming continues the same rep, not a fresh one")
        page.clock.run_for(400)
        check("Rep 3 of 3" in text(), "then the last rep")
        beeps = page.evaluate("window.__beeps")
        check(beeps.count(660) == 2, f"one beep at each rep change ({beeps.count(660)})")
        page.clock.run_for(3300)
        beeps = page.evaluate("window.__beeps")
        check(beeps.count(700) == 3, f"3-2-1 beeps only on the last rep of the set, not every rep ({beeps.count(700)})")
        page.clock.run_for(700)
        check("Rest" in text() and page.inner_text("#clock") == "15", "rest after the set is over")
        page.clock.run_for(15300)
        check(sets_label() == "Set 2 of 2" and "Rep 1 of 3" in text(), "set 2 begins at rep 1")
        page.clock.fast_forward(9000)   # the phone slept through two reps
        check("Rep 3 of 3" in text(), f"after the phone sleeps through two reps it catches up to rep 3 ({text()[:40]!r})")
        page.clock.run_for(2600)
        page.wait_for_selector(".done-screen")
        got = {i["name"]: i["sets"] for i in call("GET", f"/api/history?today={today}")["days"][today]["items"]}
        check(got == {"Rep hold": 2}, f"both sets of the rep-hold exercise were logged ({got})")

        # the old behaviour must survive: a hold with no reps is still one countdown per set
        call("PUT", f"/api/exercises/{rep}", {"name": "Rep hold", "sets": 2, "reps": None, "hold_seconds": 4, "parts": [parts["Legs"]]})
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week"); page.goto(f"{BASE}/#/run/{pl_rep}"); page.wait_for_selector(".runner")
        check("2 sets, 4 s hold" in text() and "hold each" not in text(), "no reps: summary is the plain per-set hold")
        tap("Start")
        check(page.locator("#repline").count() == 0 and page.inner_text("#clock") == "4", "no reps: no rep counter, one countdown per set")
        call("PUT", f"/api/exercises/{rep}", {"name": "Rep hold", "sets": 2, "reps": 3, "hold_seconds": 4, "parts": [parts["Legs"]]})

        # the form explains it
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new"); page.click("#new")
        page.click(".kind:has-text('Hold each rep')")
        check("every set is that many holds" in page.inner_text("#f-reps-hint"), "the exercise form explains Reps together with Hold")

        # ============ 2. tap targets and contrast (real clock from here on)
        ctx.close()   # one tab only from here on: with several, headless Edge flips tabs between visible and hidden
        ctx2 = browser.new_context(viewport={"width": 390, "height": 844})
        ctx2.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        page2 = ctx2.new_page(); page = page2
        page.on("pageerror", lambda e: errors.append(str(e))); page.on("dialog", on_dialog)
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#np-add")   # the small buttons (body parts, profiles) are on Settings
        page.locator("details.person summary").first.click() if page.locator("details.person").count() else None
        small = page.evaluate("[...document.querySelectorAll('button.small, .btn.small')].map(b => Math.round(b.getBoundingClientRect().height))")
        check(small and min(small) >= 44, f"small buttons are at least 44px tall (smallest {min(small)}px of {len(small)})")
        page.goto(f"{BASE}/#/home"); page.wait_for_selector("#goal")
        box = page.locator("#goal").bounding_box()
        check(box["height"] >= 44, f"'Change weekly goal' has a 44px tap area ({box['height']:.0f}px)")
        tabs = page.evaluate("[...document.querySelectorAll('#nav a')].map(a => Math.round(a.getBoundingClientRect().height))")
        check(min(tabs) >= 44, f"tab bar items are at least 44px tall ({tabs})")
        page.goto(f"{BASE}/#/history"); page.wait_for_selector(".weeks")
        days = page.evaluate("[...document.querySelectorAll('button.daybtn')].map(c => { const r = c.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })")
        check(days and min(d[1] for d in days) >= 44 and min(d[0] for d in days) >= 30, f"the day buttons above the week tables are tall and wide enough to tap (smallest {min(days)} px)")
        heads = page.evaluate("[...document.querySelectorAll('details.wk > summary')].map(c => Math.round(c.getBoundingClientRect().height))")
        check(heads and min(heads) >= 44, f"the week headings are at least 44px tall ({min(heads)}px)")
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            check(page.evaluate("matchMedia('(prefers-color-scheme: dark)').matches") == (scheme == "dark"), f"{scheme} mode is really on")
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
            colors = page.evaluate("(() => { const s = getComputedStyle(document.getElementById('new')); return [s.color, s.backgroundColor]; })()")
            check(contrast(*colors) >= 4.5, f"{scheme} mode: primary button text contrast {contrast(*colors):.1f}:1")
            page.goto(f"{BASE}/#/run/{pl_two}"); page.wait_for_selector(".runner"); tap("Start"); time.sleep(.5)
            colors = page.evaluate("(() => { const s = getComputedStyle(document.body); return [s.color, s.backgroundColor]; })()")
            check(contrast(*colors) >= 4.5, f"{scheme} mode: working screen text contrast {contrast(*colors):.1f}:1")
            solid = page.evaluate("(() => { const b = document.querySelector('button.solid'); return [getComputedStyle(b.querySelector('span')).color, getComputedStyle(b).backgroundColor]; })()")
            check(contrast(*solid) >= 4.5, f"{scheme} mode: Done button label contrast {contrast(*solid):.1f}:1")
            page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
        page.emulate_media(color_scheme="light")

        # ============ 3. a failed request nothing else handles shows a message
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("[data-del]", state="attached")
        page.route("**/api/exercises/*", lambda r: r.abort() if r.request.method == "DELETE" else r.continue_())
        page.locator("details.ex summary").first.click(); page.locator("[data-del]").first.click()
        page.wait_for_selector("#toast.show")
        check("No connection" in page.inner_text("#toast"), f"offline delete shows a toast: {page.inner_text('#toast')!r}")
        check(page.get_attribute("#toast", "role") == "status", "the toast is announced to screen readers")
        page.unroute("**/api/exercises/*")
        # the aborted delete is also reported to the browser as an unhandled rejection; that is what the toast is for
        check(errors == ["Failed to fetch"], f"that was the only script error so far {errors}")
        errors.clear()

        # ============ 4. the weekly goal is checked
        page.goto(f"{BASE}/#/home"); page.wait_for_selector("#goal")
        dialogs.clear(); answers[:] = ["9"]
        page.click("#goal"); page.wait_for_timeout(400)
        alerts = [m for t, m in dialogs if t == "alert"]
        check(alerts and "1 to 7" in alerts[-1], f"a goal of 9 is explained, not silently changed: {alerts[-1:]}")
        check(call("GET", f"/api/history?today={today}")["weekly_goal"] == 4, "the goal is still 4 after the refused entry")
        dialogs.clear(); answers[:] = ["5"]
        page.click("#goal"); page.wait_for_function("document.querySelector('.goal').innerText.includes('of 5 days')")
        check(call("GET", f"/api/history?today={today}")["weekly_goal"] == 5, "a valid goal is saved and shown")
        dialogs.clear(); answers[:] = [None]
        page.click("#goal"); page.wait_for_timeout(300)
        check(not [1 for t, m in dialogs if t == "alert"], "cancelling the prompt does nothing")

        # ============ 5. undo a restore from the phone
        call("POST", "/api/exercises", {"name": "State A"})
        backup = page.request.get(f"{BASE}/api/export/backup.db").body()
        call("POST", "/api/exercises", {"name": "State B"})
        r = page.request.post(f"{BASE}/api/restore", multipart={"file": {"name": "pt.db", "mimeType": "application/octet-stream", "buffer": backup}})
        check(r.ok, "restored state A through the API (so a restore point holding state B exists)")
        names = lambda: [e["name"] for e in call("GET", "/api/exercises")]
        check("State A" in names() and "State B" not in names(), "state B is gone")
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#restore-points .item")
        check("Earlier versions" in page.inner_text("#restore-points") and "Go back to this" in page.inner_text("#restore-points"), "the Earlier versions list appears")
        dialogs.clear()
        page.get_by_role("button", name="Go back to this").first.click()
        page.wait_for_selector(".week", timeout=8000)   # "Restored. Reloading..." and the app lands on Today
        asked = [m for t, m in dialogs if t == "confirm"]
        check(asked and "replaces everything" in asked[0] and "exercises" in asked[0], f"it asks first and says what it holds: {asked[0][:70]!r}")
        check("State B" in names(), "going back to the earlier version brought state B back")
        page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#restore-points .item")
        check(page.locator("#restore-points .item").count() >= 2, "going back saved the data it replaced, so it can be undone too")
        # a point that vanished between loading the page and tapping
        for f in os.listdir(os.path.join(tmp, "restore-points")):
            os.remove(os.path.join(tmp, "restore-points", f))
        dialogs.clear()
        page.get_by_role("button", name="Go back to this").first.click()
        page.wait_for_function("document.getElementById('restore-msg').className === 'error'")
        check("isn't there any more" in page.inner_text("#restore-msg"), f"a version that was deleted explains itself: {page.inner_text('#restore-msg')!r}")

        # ============ 6. a slow page that finishes after you've moved on stays quiet
        held = []
        page.route("**/api/playlists", lambda r: held.append(r))
        page.goto(f"{BASE}/#/home"); page.wait_for_timeout(300)
        page.evaluate("location.hash = '#/history'"); page.wait_for_selector(".weeks")
        for r in held: r.continue_()
        held.clear(); page.wait_for_timeout(600)
        check(page.locator(".week").count() == 0 and page.locator(".weeks").count() == 1, "a slow Today page doesn't draw over History")
        page.evaluate(f"location.hash = '#/run/{pl_two}'"); page.wait_for_timeout(300)
        page.evaluate("location.hash = '#/exercises'"); page.wait_for_selector("[data-edit]", state="attached")
        for r in held: r.continue_()
        held.clear(); page.wait_for_timeout(600)
        check(page.locator(".runner").count() == 0 and not page.evaluate("document.body.classList.contains('running')"),
              "a slow workout screen doesn't start after you've left it (and the tab bar stays)")
        check(page.is_visible("#nav"), "the tab bar is visible")
        page.evaluate("location.hash = '#/playlists'"); page.wait_for_timeout(300)
        page.evaluate("location.hash = '#/history'"); page.wait_for_selector(".weeks")
        for r in held: r.continue_()
        held.clear(); page.wait_for_timeout(600)
        check(page.locator("text=A playlist runs your exercises").count() == 0, "a slow Playlists page doesn't draw over History")
        page.unroute("**/api/playlists")

        # ============ 7. the tab bar stays away while the workout saves
        page.evaluate("localStorage.clear()")
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
        slow = []
        page.route("**/api/logs", lambda r: slow.append(r) if r.request.method == "POST" else r.continue_())
        page.goto(f"{BASE}/#/run/{pl_two}"); page.wait_for_selector(".runner")
        tap("Start"); tap("Done"); tap("Start")
        page.get_by_role("button", name="Skip exercise", exact=True).dblclick()
        page.wait_for_selector("text=Saving your workout")
        check(not page.is_visible("#nav") and "#/run/" in page.url, "while saving, the tab bar is hidden and the page hasn't moved")
        for r in slow: r.continue_()
        page.wait_for_selector("text=Workout done")
        check(page.is_visible("#nav") and "#/run/" in page.url, "once saved, the tab bar returns on the Done screen")
        page.unroute("**/api/logs")

        # ============ 8. audio comes back after an interruption (phone call, Siri)
        # Start from a fresh page: a hash change doesn't reload it, and the chime on the Done screen above schedules beeps up to
        # 360 ms ahead that would otherwise land on the pretend audio context below and add to its counts.
        page.goto(f"{BASE}/#/home"); page.reload(); page.wait_for_selector(".week")
        page.goto(f"{BASE}/#/run/{pl_two}"); page.wait_for_selector(".runner"); tap("Start")
        # Headless Edge sometimes flips the page between visible and hidden on its own, and the app (rightly) revives the audio
        # when that happens, which would add to the counts below. Block real visibility events here; the synthetic one this test sends is let through.
        page.evaluate("window.addEventListener('visibilitychange', (e) => { if (e.isTrusted) e.stopImmediatePropagation(); }, true)")
        page.evaluate("""window.__resumed = 0; window.__played = 0;
          audioCtx = {state: 'interrupted', resume() { window.__resumed++; return Promise.resolve(); }, createOscillator() { throw new Error('stop here'); }};
          silentAudio = {paused: true, play() { window.__played++; return Promise.resolve(); }, pause() {}};""")
        counts = lambda: tuple(page.evaluate("[window.__resumed, window.__played]"))
        r0, p0 = counts()
        page.evaluate("beep()")
        r1, p1 = counts()
        check(r1 == r0 + 1, "a beep on an interrupted audio context asks it to resume")
        page.evaluate("audioCtx.state = 'running'; beep()")
        check(counts()[0] == r1, "a running audio context is left alone")
        r2, p2 = counts()
        page.evaluate("audioCtx.state = 'suspended'; document.dispatchEvent(new Event('visibilitychange'))")
        r3, p3 = counts()
        check(r3 > r2 and p3 > p2, f"coming back to the page restarts both the audio context and the silent keep-alive track ({r2},{p2} -> {r3},{p3})")
        tap("Done"); page.evaluate("audioCtx.state = 'interrupted'; silentAudio.paused = true")
        r4, p4 = counts()
        tap("Start")
        r5, p5 = counts()
        check(r5 > r4 and p5 > p4, f"tapping Start on the next exercise also revives the audio ({r4},{p4} -> {r5},{p5})")

        check(not errors, f"no page errors {errors}")
        browser.close()
finally:
    server.terminate()

print("\nFAILURES:" if failures else "\nALL PASSED"); [print(" -", f) for f in failures]
sys.exit(1 if failures else 0)
