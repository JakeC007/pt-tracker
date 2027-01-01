"""Browser checks for profiles: nothing changes for one person, then the picker, a password, the wrong-password wait,
who can see and change what, and what only an admin sees.
Run from the project root:  .venv/Scripts/python tests/e2e_profiles.py
Own server + throwaway database on port 8769."""
import json, os, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")  # the tests run on a fixed starter list, not the public one
PORT = 8769
BASE = f"http://127.0.0.1:{PORT}"
tmp = tempfile.mkdtemp()
server = subprocess.Popen([sys.executable, "-c", f"import app; app.app.run(port={PORT})"], cwd=os.path.join(ROOT, "app"),
                          env=dict(os.environ, PT_DB=os.path.join(tmp, "p.db")), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))

for _ in range(50):
    try: call("GET", "/api/version"); break
    except Exception: time.sleep(.2)

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        ctx = browser.new_context(viewport={"width": 390, "height": 844})
        ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
        text = lambda sel: page.inner_text(sel)
        visible = lambda sel: page.locator(sel).count() > 0 and page.locator(sel).first.is_visible()
        toast = lambda: page.inner_text("#toast")

        def open_page(hash_, wait):
            # the old page stays on screen until the new one has loaded, and Exercises and Playlists both have a #new: clear it so only the new page can match
            page.evaluate(f"if (location.hash !== '#/{hash_}') document.getElementById('view').innerHTML = ''")
            page.goto(f"{BASE}/#/{hash_}"); page.wait_for_selector(wait)
        def add_profile(name, password=None, admin=False):
            open_page("profile", "#add-person")
            page.fill("#ap-name", name)
            if password: page.fill("#ap-pw", password)
            if admin: page.check("#ap-admin")
            page.click("#add-person button[type=submit]")
            page.wait_for_function(f"(document.getElementById('toast') || {{textContent: ''}}).textContent.includes('{name} was added')")
        def pick(name):
            page.click("#who-switch"); page.wait_for_selector(".tiles")
            page.locator(".tile", has_text=name).click()
        def add_exercise(name, shared=None):
            open_page("exercises", "#new"); page.click("#new"); page.fill("#f-name", name); page.click(".kind:has-text('Just do it')")
            if shared is not None: page.check(f'input[name="shared"][value="{"1" if shared else "0"}"]')
            page.click("#exform button[type=submit]"); page.wait_for_selector(f".item .title:text-is('{name}')")

        # ---- 1. one person, no password: the app opens as it always did
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
        check(not visible("#who") and not visible(".picker"), "one profile, no password: no picker and no profile bar")
        cookies = {c["name"]: c for c in ctx.cookies()}
        check("pt_session" in cookies and cookies["pt_session"]["httpOnly"] and cookies["pt_session"]["sameSite"] == "Lax",
              "the browser was given a session cookie it can't read from scripts")
        open_page("exercises", "#new")
        check(not visible('input[name="shared"]') and not visible(".scope"), "...no sharing choice and no labels")
        open_page("settings", "#restore-btn")
        check("Export and import" in text("#view") and "Everyone" in text("#view"), "...and the admin sections are under Settings")
        open_page("exercises", "#new")
        page.click("#new")
        check(page.locator('input[name="shared"]').count() == 0, "...the exercise form has no 'who can see this' choice")
        page.click("#cancel")

        # ---- 2. add a second profile
        add_profile("Sam")
        page.wait_for_selector("#who:not([hidden])")  # the page redraws a moment after the confirmation
        check(visible("#who") and "Me" in text("#who") and "Switch profile" in text("#who"), "with two profiles the bar shows who you are and a way to switch")
        open_page("profile", "#add-person")
        check("Your profile has no password" in text("#view"), "an admin with no password is told what that means once there are two profiles")
        open_page("exercises", "#new"); page.click("#new")
        check(page.locator('input[name="shared"][value="0"]').is_checked(), "a new exercise starts out as Only me once there are two profiles")
        page.click("#cancel")
        add_exercise("Me only move")
        check("Only you" in text(".item:has(.title:text-is('Me only move'))"), "your personal exercise is labelled Only you")
        add_exercise("Me shared move", shared=True)
        check("Shared with everyone" in text(".item:has(.title:text-is('Me shared move'))"), "a shared one says so")

        # ---- 3. the picker
        page.click("#who-switch"); page.wait_for_selector(".tiles")
        check("Who's working out?" in text(".picker") and page.locator(".tile").count() == 2 and visible("#pick-cancel"),
              "Switch profile opens the picker with a tile per profile, and a way to stay")
        check(not visible("#nav") and not visible("#who"), "...the tab bar and profile bar are hidden behind it")
        page.click("#pick-cancel"); page.wait_for_selector("#new")
        check(visible("#nav"), "staying puts everything back")
        pick("Sam"); page.wait_for_selector("#who .who-name:has-text('Sam')")
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
        names = page.locator(".item .title").all_inner_texts()
        check("Me only move" not in names and "Me shared move" in names, f"Sam sees Me's shared exercise but not their personal one")
        open_page("settings", "#rename")
        check("Restore from a backup file" not in text("#view") and "Only an admin can download a backup" in text("#view") and "Your profile" in text("#view") and "rename, recolor or delete" in text("#view"),
              "Sam (not an admin) doesn't see backup and restore, and body parts are read-only")
        open_page("exercises", "#new")
        edit_buttons = page.locator(f".item:has(.title:text-is('Me shared move')) [data-edit]").count()
        check(edit_buttons == 0, "...and has no Edit or Delete on someone else's shared exercise")
        add_exercise("Sam only move")
        check(page.locator(".item:has(.title:text-is('Sam only move')) [data-edit]").count() == 1, "...but does on their own")

        # ---- 4. a playlist for everyone can't hold something only you can see
        open_page("playlists", "#new"); page.click("#new"); page.wait_for_selector("#pname")
        page.fill("#pname", "Sam's mix")
        page.select_option("#addsel", label="Sam only move"); page.click("#add")
        page.check('input[name="shared"][value="1"]')
        page.wait_for_selector(".error")
        check("Only you can see Sam only move" in text(".error") and page.locator("#save").is_disabled(),
              "choosing Everyone with a personal exercise in it explains the problem and blocks Save")
        check("Sam only move" not in page.locator("#addsel option").all_inner_texts(), "...and the picker offers only shared exercises")
        page.check('input[name="shared"][value="0"]'); page.wait_for_selector("#save:not([disabled])")
        page.click("#save"); page.wait_for_selector(".item .title:text-is(\"Sam's mix\")")
        check("Only you" in text(".item:has(.title:text-is(\"Sam's mix\"))"), "choosing Only me saves it, labelled Only you")

        # ---- 5. a password, and the wait after wrong guesses
        open_page("profile", "#pw-add")
        page.fill("#pw-new", "tiger22"); page.fill("#pw-again", "tiger23"); page.click("#pw-add button[type=submit]")
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('match')")
        check(visible("#pw-add") and not visible("#pw-change"), "two different passwords aren't accepted")
        page.fill("#pw-again", "tiger22"); page.click("#pw-add button[type=submit]")
        page.wait_for_selector("#pw-change")
        check("Password added" in toast(), "adding a password works")
        pick("Me"); page.wait_for_selector("#who .who-name:has-text('Me')")
        pick("Sam")
        page.wait_for_selector("#pw")
        check("Sam" in text("#pw-form h1"), "a profile with a password asks for it")
        page.fill("#pw", "wrong"); page.click("#pw-go")
        page.wait_for_function("document.getElementById('pw-msg').textContent.length > 0")
        check("isn't right" in text("#pw-msg") and page.locator("#pw").input_value() == "", "a wrong password says so and clears the field")
        page.fill("#pw", "tiger22"); page.click("#pw-go"); page.wait_for_selector("#who .who-name:has-text('Sam')")
        check(visible("#who"), "the right password signs in")

        pick("Sam"); page.wait_for_selector("#pw")
        for i in range(5):
            page.fill("#pw", f"nope{i}"); page.click("#pw-go")
            page.wait_for_function(f"document.getElementById('pw-msg').textContent.length > 0 && !document.getElementById('pw').value", timeout=5000)
            if i < 4: page.wait_for_function("!document.getElementById('pw-go').disabled")
        check("Too many wrong passwords" in text("#pw-msg") and page.locator("#pw-go").is_disabled(),
              f"the fifth wrong password starts a wait and the button is disabled: {text('#pw-msg')!r}")

        # ---- 6. someone who isn't signed in gets the picker, whatever page they open
        ctx.clear_cookies()
        page.goto(f"{BASE}/#/history"); page.reload(); page.wait_for_selector(".tiles")
        check(page.locator(".tile").count() == 2 and "Password" in text(".tile:has-text('Sam')"),
              "a browser with no session is asked who it is, and the tile for a protected profile says so")
        page.locator(".tile", has_text="Me").click(); page.wait_for_selector("h1:has-text('History')")
        check("History" in text("#view"), "signing in as Me carries on to the page that was open")

        # ---- 7. the admin manages people
        open_page("profile", "#add-person")
        check("Everyone" in text("#view") and page.locator("details.person").count() == 1, "an admin sees the list of other profiles")
        page.locator("details.person summary").click()
        page.locator("details.person [data-admin]").click()
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('Saved')")
        page.wait_for_selector("details.person summary:has-text('Admin')")
        check("Admin" in text("details.person summary"), "an admin can make someone an admin")
        page.locator("details.person summary").click()
        page.locator("details.person [data-delete]").click()
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('was deleted')")
        page.wait_for_function("document.querySelectorAll('details.person').length === 0 && document.getElementById('who').hidden")
        check(page.locator("details.person").count() == 0 and not visible("#who"), "deleting a profile removes it, and with one left the profile bar goes away")
        # ---- 8. no connection at launch: a way to try again (a home-screen app has no reload button)
        page.route("**/api/me", lambda r: r.abort())
        page.reload(); page.wait_for_selector("#retry")
        check("Couldn't load PT Tracker" in text("#view") and visible("#retry"), "if the first load fails, the screen says so and offers Try again")
        page.unroute("**/api/me")
        page.click("#retry"); page.wait_for_selector(".who-line")
        check(visible(".who-line") and not visible("#retry"), "Try again loads the app once the connection is back")

        # ---- 9. found in QA: a page can't act as someone it isn't; long names; double taps; a Log that logs nothing
        call("POST", "/api/profiles", {"name": "Sam"})  # the only profile is the admin with no password, so no sign-in is needed yet
        sam_id = [x["id"] for x in call("GET", "/api/profiles") if x["name"] == "Sam"][0]
        page.goto(f"{BASE}/#/exercises"); page.reload(); page.wait_for_selector("#new"); page.wait_for_selector("#who:not([hidden])")
        check("Me" in text("#who .who-name"), "(setup) tab one is Me")
        page2 = ctx.new_page(); page2.on("dialog", lambda d: d.accept())
        page2.goto(f"{BASE}/#/home"); page2.wait_for_selector("#who-switch")
        page2.click("#who-switch"); page2.wait_for_selector(".tiles"); page2.locator(".tile", has_text="Sam").click()
        page2.wait_for_selector("#who .who-name:has-text('Sam')")
        check("Me" in text("#who .who-name"), "(setup) tab two switched the shared cookie to Sam; tab one still says Me")
        page.locator("details.ex summary").first.click(); page.locator("[data-log]").first.click()
        page.wait_for_selector("#who .who-name:has-text('Sam')")
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('now signed in as Sam')")
        hist = page2.evaluate("fetch('/api/history').then(r => r.json())")
        check(hist["total_days"] == 0, "a Log tapped in the stale tab didn't land in Sam's history, and the tab now says it is Sam")
        page.click("#nav a[href='#/history']"); page.wait_for_selector("h1:has-text('History')")
        check("Sam" in text("#who .who-name"), "...and keeps working as Sam from there")

        # Sam is deleted on another device while this phone is open: it must not go on calling itself Sam
        ctx2 = browser.new_context(viewport={"width": 390, "height": 844})
        ctx2.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
        admin_page = ctx2.new_page()
        admin_page.goto(f"{BASE}/#/home"); admin_page.wait_for_selector(".tiles")
        admin_page.locator(".tile", has_text="Me").click(); admin_page.wait_for_selector("#who .who-name:has-text('Me')")
        gone = admin_page.evaluate(f"fetch('/api/profiles/{sam_id}', {{method: 'DELETE'}}).then(r => r.status)")
        check(gone == 200, "(setup) the admin deletes Sam from another device")
        page.click("#nav a[href='#/settings']")
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('now signed in as Me')")
        page.wait_for_function("document.getElementById('who').hidden")
        page.wait_for_selector("#restore-btn")
        check(not visible("#who") and "Restore from a backup file" in text("#view"),
              "Sam's phone is told it is Me now (the label goes away with one profile left) instead of showing Sam over Me's data")
        ctx2.close(); page2.close()

        # long names with no spaces stay on the screen
        page.set_viewport_size({"width": 320, "height": 700})
        long_a, long_e = "A" * 40, "é" * 40
        add_profile(long_a); add_profile(long_e)
        for where, wait in (("profile", "#add-person"), ("home", ".week"), ("exercises", "#new")):
            open_page(where, wait)
            wide = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            check(wide <= 0, f"at 320 px, two 40-letter names don't push the {where} page sideways ({wide} px over)")
        page.click("#who-switch"); page.wait_for_selector(".tiles"); page.locator(".tile", has_text=long_a).click()
        page.wait_for_selector(f"#who .who-name:has-text('{long_a}')")
        box = page.locator("#who-switch").bounding_box(); over = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check(over <= 0 and box["x"] + box["width"] <= 320, f"...signed in as one, the bar still shows Switch profile (over {over}, button at {box})")
        pick("Me"); page.wait_for_selector("#who .who-name:has-text('Me')")
        page.set_viewport_size({"width": 390, "height": 844})

        # a double tap on Add profile adds one person and doesn't end on an error
        open_page("profile", "#add-person")
        page.fill("#ap-name", "Dbl")
        page.dblclick("#add-person button[type=submit]")
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('Dbl was added')")
        page.wait_for_timeout(800)
        check("already" not in toast() and sum(1 for x in call("GET", "/api/profiles") if x["name"] == "Dbl") == 1,
              f"a double tap on Add profile makes one profile and ends on the success message: {toast()!r}")

        # a Log that the server skipped (made personal by its owner meanwhile) must not say Logged
        open_page("exercises", "#new")
        page.route("**/api/logs", lambda r: r.fulfill(status=201, content_type="application/json", body='{"logged": 0, "skipped": 1}'))
        page.locator("details.ex summary").first.click(); page.locator("[data-log]").first.click()
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('nothing was logged')")
        check(page.locator("[data-log]:text-is('Logged')").count() == 0, "a Log that saved nothing says so and doesn't turn into Logged")
        page.unroute("**/api/logs")

        check(not errors, f"no script errors: {errors[:2]}")
        browser.close()
finally:
    server.terminate()
    try: server.wait(timeout=10)
    except Exception: server.kill()

print()
print("ALL PASSED" if not failures else f"{len(failures)} FAILED:\n  " + "\n  ".join(failures))
sys.exit(1 if failures else 0)
