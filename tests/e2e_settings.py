"""Browser checks for the Settings tab: the fifth tab at the bottom, and everything that used to sit under the Exercises page (profile and
password, body parts, backup and restore) plus the weekly goal, the history CSV and the version, all on one page.
Run from the project root:  .venv/Scripts/python tests/e2e_settings.py
Own server + throwaway database on port 8776. Never touches a real DB or the Proxmox host."""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8776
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

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def new_page(w=390, h=844, home=True):
            ctx = browser.new_context(viewport={"width": w, "height": h})
            ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            if home:
                page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
                page.evaluate("localStorage.setItem('pt-notice-seen', '1')")
            return ctx, page
        def open_settings(page):
            page.evaluate("if (location.hash !== '#/settings') document.getElementById('view').innerHTML = ''")
            page.goto(f"{BASE}/#/settings"); page.wait_for_selector("#rename")
        def toast_text(page): return page.evaluate("(document.getElementById('toast') || {textContent: ''}).textContent")
        def api(page, method, path):
            return page.evaluate("async ([m, p]) => { const r = await fetch(p, {method: m}); return [r.status, r.headers.get('content-type'), (await r.text()).slice(0, 40)]; }", [method, path])

        ctx, page = new_page()

        # ---- 1. the tab
        tabs = page.evaluate("[...document.querySelectorAll('#nav a')].map((a) => [a.textContent.trim(), a.getAttribute('href')])")
        check(tabs == [["Today", "#/home"], ["Playlists", "#/playlists"], ["Exercises", "#/exercises"], ["History", "#/history"], ["Settings", "#/settings"]],
              f"the tab bar has five tabs and Settings is the last ({tabs})")
        page.click("#nav a[href='#/settings']"); page.wait_for_selector("#rename")
        check(page.inner_text("h1") == "Settings" and page.get_attribute("#nav a.active", "aria-current") == "page" and page.inner_text("#nav a.active") == "Settings",
              "tapping it opens Settings and lights its tab")

        # ---- 2. what is on the page, in order
        heads = page.locator("#view h2").all_inner_texts()
        check(heads == ["Your profile", "Weekly goal", "Workout screen", "Everyone", "Body parts", "Export and import", "About"], f"the sections, in order ({heads})")
        check(page.locator("#rename").is_visible() and page.locator("#pw-add").is_visible(), "you can rename yourself and add a password here")
        check(page.locator("#add-person").is_visible() and "Nobody else yet" in page.inner_text("#view"), "an admin can add a profile here")
        check(page.locator("#restore-btn").is_visible() and page.get_by_role("link", name="Download backup file").count() == 1
              and page.get_by_role("link", name="Download history (CSV)").count() == 1, "the downloads and the restore form are here")
        page.wait_for_function("document.getElementById('app-version').textContent.length > 0")
        check(re.fullmatch(r"PT Tracker \d+\.\d+\.\d+", page.inner_text("#app-version")) is not None, f"the version is shown ({page.inner_text('#app-version')})")

        # ---- 3. and it is gone from Exercises
        page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("#new")
        heads = page.locator("#view h2").all_inner_texts()
        body = page.inner_text("#view")
        check("Body parts" not in heads and "Profiles" not in heads and "Backup and restore" not in heads and page.locator("#restore-btn").count() == 0
              and page.locator("#parts-manager").count() == 0 and page.locator("#app-version").count() == 0, f"Exercises no longer has those sections ({heads})")
        check(page.locator("#view a[href='#/settings']").count() == 1 and "Settings" in body, "and it points to Settings")
        page.click("#new"); page.wait_for_selector("#exform")
        check(page.locator("#newpart").count() == 1 and page.locator("input[name=part]").count() >= 1, "the exercise form can still add and pick a body part")
        page.click("#cancel")

        # ---- 4. weekly goal
        open_settings(page)
        goal0 = page.input_value("#goal-n")
        check(goal0.isdigit() and 1 <= int(goal0) <= 7, f"the goal box shows the current goal ({goal0})")
        page.fill("#goal-n", "5"); page.click("#goal-form button[type=submit]")
        page.wait_for_function("(document.getElementById('toast') || {textContent: ''}).textContent.includes('Goal saved')")
        me = page.evaluate("fetch('/api/me').then((r) => r.json())")
        check(me["profile"]["weekly_goal"] == 5, f"saving it changes the goal ({me['profile']['weekly_goal']})")
        for bad in ("0", "8", "2.5", ""):
            page.fill("#goal-n", bad); page.click("#goal-form button[type=submit]"); time.sleep(.3)
            check("whole number from 1 to 7" in toast_text(page) and page.evaluate("fetch('/api/me').then((r) => r.json())")["profile"]["weekly_goal"] == 5,
                  f"'{bad}' is refused and the goal stays 5")
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".goal")
        check("of 5 days" in page.inner_text(".goal"), f"Today uses the new goal ({page.inner_text('.goal')!r})")

        # ---- 5. body parts, managed in place
        open_settings(page)
        n0 = page.locator(".part-row[data-id]").count()
        page.fill("#np-name", "Core"); page.click("#np-add")
        page.wait_for_function(f"document.querySelectorAll('.part-row[data-id]').length === {n0 + 1}")
        check(page.locator("#rename").count() == 1 and any(v == "Core" for v in page.locator("[data-name]").evaluate_all("els => els.map(e => e.value)")),
              "adding a body part adds a row without leaving the page")
        page.fill("#np-name", "core"); page.click("#np-add")
        page.wait_for_function("document.getElementById('parts-error').textContent.length > 0")
        check("already exists" in page.inner_text("#parts-error"), "a duplicate name is refused clearly")
        row = page.locator(".part-row[data-id]", has=page.locator("[data-name]")).last
        row.locator("[data-name]").fill("Trunk"); row.locator("[data-save]").click()
        page.wait_for_function("[...document.querySelectorAll('[data-name]')].some((e) => e.value === 'Trunk')")
        check(any(q["name"] == "Trunk" for q in call("GET", "/api/body_parts")["parts"]), "renaming saves it")
        page.locator(".part-row[data-id]").last.locator("[data-remove]").click()
        page.wait_for_function(f"document.querySelectorAll('.part-row[data-id]').length === {n0}")
        check(not any(q["name"] == "Trunk" for q in call("GET", "/api/body_parts")["parts"]), "deleting removes it")

        # ---- 6. the downloads work
        st = api(page, "GET", "/api/export/history.csv")
        check(st[0] == 200 and "csv" in (st[1] or ""), f"the history CSV downloads ({st})")
        st = api(page, "GET", "/api/export/backup.db")
        check(st[0] == 200 and st[2].startswith("SQLite format 3"), f"the backup file downloads ({st[0]}, {st[2][:15]!r})")

        # ---- 7. adding a profile brings up the name strip, and its link goes here
        page.fill("#ap-name", "Sam"); page.click("#add-person button[type=submit]")
        page.wait_for_selector("details.person")
        page.wait_for_selector("#who .who-name")
        check(page.get_attribute("#who .who-name", "href") == "#/settings", "the name strip at the top links to Settings")
        page.goto(f"{BASE}/#/home"); page.wait_for_selector(".week")
        page.click("#who .who-name"); page.wait_for_selector("#rename")
        check(page.inner_text("h1") == "Settings", "tapping your name opens Settings")

        # ---- 8. it fits on a small phone, with another profile listed, and the buttons are easy to hit
        for w in (390, 320):
            c2, pg = new_page(w=w, home=False)        # a new browser: with two profiles it asks who is working out
            pg.goto(f"{BASE}/#/settings"); pg.wait_for_selector(".tiles")
            pg.locator(".tile", has_text="Me").click(); pg.wait_for_selector("#who .who-name")
            pg.evaluate("document.getElementById('view').innerHTML = ''"); pg.goto(f"{BASE}/#/home"); pg.goto(f"{BASE}/#/settings"); pg.wait_for_selector("#rename")
            pg.locator("details.person").first.locator("summary").click(); time.sleep(.3)
            over = pg.evaluate("document.documentElement.scrollWidth - innerWidth")
            check(over <= 0, f"{w} px: Settings fits the screen ({over} px too wide)")
            small = pg.evaluate("""[...document.querySelectorAll('#view button, #view .btn, #view input:not([type=hidden]):not([type=checkbox]), #view select')]
                .filter((e) => e.offsetParent !== null).map((e) => [e.textContent.trim() || e.id || e.name, Math.round(e.getBoundingClientRect().height)]).filter(([, h]) => h < 44)""")
            check(not small, f"{w} px: every button and box on Settings is at least 44 px tall (smaller: {small})")
            c2.close()

        check(not errors, f"no page errors ({errors})")
        ctx.close(); browser.close()
finally:
    server.terminate()
    try: server.wait(5)
    except Exception: server.kill()

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
