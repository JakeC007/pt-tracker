"""Browser checks for "Keep the screen on during a workout": the switch in Settings (saved on this phone only), the silent-video
fallback that runs when the page isn't on HTTPS, and the browser's own Wake Lock when it is. Run from the project root:
  .venv/Scripts/python tests/e2e_awake.py
Own server + throwaway database on port 8778. Never touches a real DB or the Proxmox host."""
import json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8778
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

# Localhost counts as a secure context, so a phone opening the app over plain http on the home network has to be imitated.
INSECURE = "Object.defineProperty(window, 'isSecureContext', {value: false});"
# A pretend Wake Lock that counts what it is asked. window.__wlFail = true makes it refuse.
FAKE_LOCK = """window.__wl = 0; window.__wlReleased = 0; window.__wlFail = false;
Object.defineProperty(navigator, 'wakeLock', {configurable: true, value: {request: async () => {
  window.__wl++; if (window.__wlFail) throw new DOMException('no', 'NotAllowedError');
  return {release() { window.__wlReleased++; }}; }}});"""
# Lets a test make the browser refuse to play a video (what iOS does when nothing was tapped).
BLOCK_VIDEO = """window.__blockVideo = false; const realPlay = HTMLMediaElement.prototype.play;
HTMLMediaElement.prototype.play = function () { if (this.tagName === 'VIDEO' && window.__blockVideo) return Promise.reject(new DOMException('no', 'NotAllowedError')); return realPlay.apply(this, arguments); };"""

try:
    quick = call("POST", "/api/exercises", {"name": "Quick one", "sets": 1, "reps": 5})["id"]
    second = call("POST", "/api/exercises", {"name": "Quick two", "sets": 1, "reps": 5})["id"]
    pl = call("POST", "/api/playlists", {"name": "Awake", "exercise_ids": [quick, second]})["id"]

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def new_page(insecure=True, lock=False, setting=None):
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")
            ctx.add_init_script(BLOCK_VIDEO)
            if insecure: ctx.add_init_script(INSECURE)
            if lock: ctx.add_init_script(FAKE_LOCK)
            if setting is not None: ctx.add_init_script(f"if (!localStorage.getItem('pt-keep-awake')) localStorage.setItem('pt-keep-awake', '{setting}')")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
            page.evaluate("localStorage.setItem('pt-notice-seen', '1')")
            return ctx, page
        setting = lambda page: page.evaluate("localStorage.getItem('pt-keep-awake')")
        toast_text = lambda page: page.evaluate("(document.getElementById('toast') || {textContent: ''}).textContent")
        def open_settings(page):
            page.evaluate("document.getElementById('view').innerHTML = ''")
            page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#keep-awake")
        def start_run(page):
            page.evaluate("document.getElementById('view').innerHTML = ''")
            page.goto(f"{BASE}/#/run/{pl}"); page.wait_for_selector(".runner.ready")
        tap = lambda page, label: page.get_by_role("button", name=label, exact=True).first.click()
        video = lambda page: page.evaluate("""typeof awakeVideo === 'undefined' || !awakeVideo ? null : {
          paused: awakeVideo.paused, time: awakeVideo.currentTime, loop: awakeVideo.loop, muted: awakeVideo.muted,
          inline: awakeVideo.hasAttribute('playsinline'), src: awakeVideo.getAttribute('src'), inPage: document.body.contains(awakeVideo)}""")

        # ---- 1. the file itself
        r = call_raw = urllib.request.urlopen(f"{BASE}/static/nosleep.mp4")
        body = r.read()
        check(r.status == 200 and r.headers.get_content_type() == "video/mp4" and body[4:8] == b"ftyp" and len(body) < 20000,
              f"the silent video is served as video/mp4 and is tiny ({len(body)} bytes)")
        req = urllib.request.Request(f"{BASE}/static/nosleep.mp4", headers={"Range": "bytes=0-99"})
        part = urllib.request.urlopen(req)
        check(part.status == 206 and len(part.read()) == 100, "it can be fetched in pieces (iPhones ask for video that way)")

        # ---- 2. the switch, on a page that isn't on HTTPS
        ctx, page = new_page(insecure=True)
        open_settings(page)
        heads = page.locator("#view h2").all_inner_texts()
        check("Workout screen" in heads and heads.index("Workout screen") == heads.index("Weekly goal") + 1, f"Settings has a Workout screen section after Weekly goal ({heads})")
        check(page.inner_text("label.check-line:has(#keep-awake)").strip() == "Keep the screen on during a workout", "the switch is worded plainly")
        check(not page.is_checked("#keep-awake") and setting(page) is None, "on plain http it starts off, and nothing is saved until you choose")
        hint = page.inner_text("#keep-awake-hint")
        check("isn't on HTTPS" in hint and "silent video" in hint and "podcast" in hint and "next workout" in hint and "this phone only" in hint,
              "the note says what it does, that it may not work everywhere and can pause a podcast")
        page.check("#keep-awake")
        check(setting(page) == "1" and "stay on" in toast_text(page), f"turning it on saves '1' and says so ({toast_text(page)!r})")
        page.reload(); page.wait_for_selector("#keep-awake")
        check(page.is_checked("#keep-awake"), "it is still on after a reload")
        page.uncheck("#keep-awake")
        check(setting(page) == "0" and "dim" in toast_text(page), f"turning it off saves '0' ({toast_text(page)!r})")
        page.reload(); page.wait_for_selector("#keep-awake")
        check(not page.is_checked("#keep-awake"), "and it stays off after a reload")
        box = page.locator("#keep-awake").bounding_box()
        check(box["width"] >= 20 and box["height"] >= 20, f"the box is big enough to tap ({box['width']:.0f}x{box['height']:.0f})")
        ctx.close()

        # ---- 3. on HTTPS with the browser feature, it starts on and the note says so
        ctx, page = new_page(insecure=False, lock=True)
        open_settings(page)
        check(page.is_checked("#keep-awake") and setting(page) is None, "with the browser's own feature it starts on without saving anything")
        check("browser's screen-on feature" in page.inner_text("#keep-awake-hint") and "HTTPS" not in page.inner_text("#keep-awake-hint"), "and the note doesn't mention the video")
        page.uncheck("#keep-awake"); check(setting(page) == "0", "it can be turned off there too")
        ctx.close()

        # ---- 4. on plain http with the switch on: Start plays the silent video
        ctx, page = new_page(insecure=True, setting="1")
        start_run(page)
        check(video(page) is None, "nothing plays before you tap Start")
        check("can't keep your screen on" not in page.inner_text(".runner"), "the warning about the screen sleeping isn't shown to someone who turned it on")
        tap(page, "Start")
        page.wait_for_function("typeof awakeVideo !== 'undefined' && awakeVideo && !awakeVideo.paused && awakeVideo.currentTime > 0", timeout=8000)
        v = video(page)
        check(v and not v["paused"] and v["src"] == "/static/nosleep.mp4", f"tapping Start plays the silent video ({v})")
        check(v and not v["loop"] and not v["muted"] and v["inline"] and not v["inPage"],
              "it has no loop attribute, keeps its (silent) sound track on, plays inline and isn't part of the page")
        time.sleep(2.6)   # the file is 1 second long
        v = video(page)
        check(v and not v["paused"] and v["time"] < 1, f"it is still playing after the file's length, because it seeks back ({v['time']:.2f}s)" if v else "video gone")
        # an exercise on, then the page hidden and shown again, as after the phone is locked
        page.evaluate("awakeVideo.pause()")
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_function("!awakeVideo.paused", timeout=5000)
        check(True, "coming back to the page starts the video again")
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
        check(video(page)["paused"], "leaving the workout stops the video")
        ctx.close()

        # ---- 5. finishing a workout stops it too
        ctx, page = new_page(insecure=True, setting="1")
        start_run(page); tap(page, "Start")
        page.wait_for_function("typeof awakeVideo !== 'undefined' && awakeVideo && !awakeVideo.paused", timeout=8000)
        page.wait_for_selector("#done"); tap(page, "Done with set")
        page.wait_for_selector("#go"); check(not video(page)["paused"], "the video keeps playing between exercises")
        tap(page, "Start"); page.wait_for_selector("#done"); tap(page, "Done with set")
        page.wait_for_function("awakeVideo.paused", timeout=8000)
        check(True, "finishing the workout stops the video")
        check(not errors, f"no page errors so far ({errors})")
        ctx.close()

        # ---- 6. switch off, or never chosen: no video
        for label, s in (("turned off", "0"), ("never chosen", None)):
            ctx, page = new_page(insecure=True, setting=s)
            start_run(page)
            hint_shown = "can't keep your screen on" in page.inner_text(".runner")
            check(hint_shown == (s is None), f"{label}: the run screen {'suggests the setting' if s is None else 'stays quiet'} ({hint_shown})")
            if s is None: check("Settings" in page.inner_text(".runner .hint-line"), "the hint points to Settings")
            tap(page, "Start"); time.sleep(.8)
            check(video(page) is None, f"{label}: no video is made on plain http")
            ctx.close()

        # ---- 7. on HTTPS the browser's feature is used, and the video isn't
        for label, s, expect in (("never chosen", None, 1), ("turned on", "1", 1), ("turned off", "0", 0)):
            ctx, page = new_page(insecure=False, lock=True, setting=s)
            start_run(page); tap(page, "Start"); time.sleep(.6)
            got = page.evaluate("window.__wl")
            check(got == expect and video(page) is None, f"HTTPS, {label}: the screen lock was asked for {got} time(s) and no video")
            if expect:
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); time.sleep(.4)
                check(page.evaluate("window.__wl") >= 2, "and it is asked for again when you come back to the page")
                page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
                check(page.evaluate("window.__wlReleased") >= 1, "and let go when you leave the workout")
            ctx.close()

        # ---- 8. the browser feature refuses: a person who turned the switch on gets the video, others don't
        for label, s, expect_video in (("turned on", "1", True), ("never chosen", None, False)):
            ctx, page = new_page(insecure=False, lock=True, setting=s)
            page.evaluate("window.__wlFail = true")
            start_run(page); tap(page, "Start"); time.sleep(1.2)
            check((video(page) is not None) == expect_video, f"the lock is refused and the switch was {label}: video {'plays' if expect_video else 'is not started'}")
            ctx.close()

        # ---- 9. the video is refused: say so once, and leave the workout running
        ctx, page = new_page(insecure=True, setting="1")
        page.evaluate("window.__blockVideo = true")
        start_run(page); tap(page, "Start")
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('keep the screen on')", timeout=5000)
        check("Turn it off in Settings" in toast_text(page), f"a refused video gives a message that says how to stop it ({toast_text(page)!r})")
        page.evaluate("document.getElementById('toast').textContent = ''")
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))"); time.sleep(.4)
        check("keep the screen on" not in toast_text(page), "and it doesn't repeat the message on every try")
        check(page.locator(".runner").count() == 1, "the workout carries on")
        ctx.close()

        check(not errors, f"no page errors ({errors})")
        browser.close()
finally:
    server.terminate()
    try: server.wait(timeout=5)
    except Exception: server.kill()

print(f"\n{len(failures)} failure(s)" if failures else "\nall passed")
sys.exit(1 if failures else 0)
