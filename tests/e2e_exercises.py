"""Browser checks for the Exercises screen: rows that open on a tap, a form that asks "How do you do it?" and shows only
the fields that go with the answer, - and + buttons, a live summary line, clear errors, and a clean payload (the kind
is only how the form is laid out, it is never sent or stored). Uses an iPhone-size window.
Run from the project root:  .venv/Scripts/python tests/e2e_exercises.py
Own server + throwaway database on port 8773. Never touches a real DB or the Proxmox host."""
import json, os, re, subprocess, sys, tempfile, time, urllib.request
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["PT_SEED_DIR"] = os.path.join(ROOT, "tests", "fixtures")
PORT = 8773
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
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=os.environ.get("PT_BROWSER_CHANNEL", "msedge") or None, headless=True)
        errors = []

        def new_page(w=390, h=844, scheme="light"):
            ctx = browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
            ctx.add_init_script("window.PT_TAP_GUARD_MS = 0")  # the runner ignores a second tap within 350 ms; tests tap fast
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.goto(f"{BASE}/#/exercises"); page.wait_for_selector("details.ex")
            return ctx, page
        def visible(page, sel): return page.locator(sel).first.is_visible()
        def pick(page, title): page.click(f".kind:has-text('{title}')")
        def row(page, name): return page.locator(f"details.ex:has(.title:text-is('{name}'))")
        def last_exercise(): return max(call("GET", "/api/exercises"), key=lambda e: e["id"])

        ctx, page = new_page()

        # ---- 1. the list: closed by default, a tap opens one, opening another closes the first
        check(page.locator("details.ex[open]").count() == 0, "every exercise row starts closed")
        check(not visible(page, ".ex-more"), "the Log, Edit and Delete buttons are tucked away until a row is opened")
        row(page, "Alpha squat").locator("summary").click()
        check(row(page, "Alpha squat").locator("[data-log]").is_visible(), "tapping a row shows its Log button")
        check(row(page, "Alpha squat").locator("[data-edit]").is_visible() and row(page, "Alpha squat").locator("[data-del]").is_visible(),
              "an exercise you can change shows Edit and Delete")
        row(page, "Charlie raise").locator("summary").click()
        page.wait_for_function("document.querySelectorAll('details.ex[open]').length === 1")
        check(row(page, "Charlie raise").evaluate("e => e.open") and not row(page, "Alpha squat").evaluate("e => e.open"),
              "opening a second row closes the first")
        check(row(page, "Charlie raise").locator(".ex-notes").inner_text() == "Test note.", "an open row shows its notes")
        sm = page.evaluate("""[...document.querySelectorAll('details.ex[open] button, details.ex > summary')].map((b) => b.getBoundingClientRect().height)""")
        check(min(sm) >= 44, f"rows and their buttons are at least 44 px tall (smallest {min(sm):.0f})")
        check(row(page, "Alpha squat").locator("summary").inner_text().count("2 sets of 20") == 1, "the row says what the exercise is, like 2 sets of 20")

        # ---- 2. the form: one question, only the fields that go with the answer
        page.click("#new"); page.wait_for_selector("#exform")
        radios = page.locator("input[name=kind]")
        check(radios.count() == 4, "the form asks how you do it, with four answers")
        check(page.locator("input[name=kind]:checked").get_attribute("value") == "reps", "a new exercise starts as Count reps")
        check(page.locator(".kind").first.bounding_box()["height"] >= 44, "each answer is a big tap target")
        shown = lambda: {k: visible(page, sel) for k, sel in {"sets": "#f-sets", "reps": "#f-reps", "max": "#f-max", "hold": "#f-hold",
                                                              "dur": "#f-dur", "wt": "#f-wt"}.items()}
        s = shown()
        check(s == {"sets": True, "reps": True, "max": True, "hold": False, "dur": False, "wt": True}, f"Count reps shows sets, reps, up-to and weight only ({s})")
        pick(page, "Hold each rep"); s = shown()
        check(s == {"sets": True, "reps": True, "max": False, "hold": True, "dur": False, "wt": True}, f"Hold each rep shows seconds per hold and optional reps ({s})")
        check(visible(page, "#f-reps-hint") and "holds in a row" in page.inner_text("#f-reps-hint"), "hold explains what reps mean for a hold")
        check("optional" in page.inner_text("#f-reps-label"), "reps is marked optional for a hold")
        pick(page, "Timed set"); s = shown()
        check(s == {"sets": True, "reps": True, "max": False, "hold": False, "dur": True, "wt": True}, f"Timed set shows seconds per set ({s})")
        check(not visible(page, "#f-reps-hint"), "the hold hint is gone for a timed set")
        pick(page, "Just do it"); s = shown()
        check(s == {"sets": True, "reps": False, "max": False, "hold": False, "dur": False, "wt": True}, f"Just do it shows only sets and weight ({s})")
        pick(page, "Count reps")
        check(page.inner_text("#f-reps-label") == "Reps", "the reps label is plain Reps for Count reps")

        # ---- 3. keyboard: arrow keys move between the answers and the fields follow
        page.focus("input[name=kind]:checked")
        page.keyboard.press("ArrowRight")
        check(page.locator("input[name=kind]:checked").get_attribute("value") == "hold" and visible(page, "#f-hold"),
              "the arrow keys change the answer and the fields follow")
        pick(page, "Count reps")

        # ---- 4. - and + buttons, the live summary, and a summary that asks for what is missing
        check("Enter the reps" in page.inner_text("#f-sum"), "with no reps the summary says what is missing")
        page.click("[data-step=f-reps][data-delta='1']")
        check(page.input_value("#f-reps") == "1", "+ on an empty reps field starts at 1")
        page.click("[data-step=f-reps][data-delta='1']"); page.click("[data-step=f-reps][data-delta='1']")
        check(page.input_value("#f-reps") == "3", "+ adds one")
        page.click("[data-step=f-reps][data-delta='-1']"); page.click("[data-step=f-reps][data-delta='-1']"); page.click("[data-step=f-reps][data-delta='-1']")
        check(page.input_value("#f-reps") == "1", "- stops at 1")
        page.click("[data-step=f-sets][data-delta='1']")
        check(page.input_value("#f-sets") == "2", "the sets - and + work (1 to 2)")
        page.fill("#f-reps", "12")
        check(page.inner_text("#f-sum").startswith("2 sets of 12."), f"the summary updates as you type ({page.inner_text('#f-sum')!r})")
        page.check("input[name=per_side]")
        check("each side" in page.inner_text("#f-sum"), "the summary mentions each side")
        pick(page, "Timed set")
        check("Enter the seconds" in page.inner_text("#f-sum"), "switching kind asks for that kind's number")
        page.click("[data-step=f-dur][data-delta='5']")
        check(page.input_value("#f-dur") == "5", "+ on seconds starts at 5")
        page.click("[data-step=f-dur][data-delta='5']")
        check(page.input_value("#f-dur") == "10", "+ on seconds adds 5")
        check("with rests" in page.inner_text("#f-sum"), "a timed exercise's summary counts the rests")
        pick(page, "Count reps")
        check(page.input_value("#f-reps") == "12", "what you typed is still there after switching kinds and back")

        # ---- 5. errors say what to fix, nothing is saved, and numbers typed under another answer are still there afterwards
        before = len(call("GET", "/api/exercises"))
        page.fill("#f-name", ""); page.click("#exform button[type=submit]")
        pick(page, "Timed set")
        check(page.input_value("#f-dur") == "10", "after a mistake the form still has what was typed under another answer")
        page.fill("#f-dur", ""); pick(page, "Count reps")
        page.fill("#f-name", ""); page.click("#exform button[type=submit]")
        check("name" in page.inner_text("#exform .error").lower(), "a blank name asks for a name")
        page.fill("#f-name", "Wall slide"); page.fill("#f-reps", ""); page.click("#exform button[type=submit]")
        check("How many reps" in page.inner_text("#exform .error"), "Count reps without reps asks how many")
        check(page.input_value("#f-name") == "Wall slide", "the name survives an error")
        pick(page, "Hold each rep"); page.click("#exform button[type=submit]")
        check("seconds is each hold" in page.inner_text("#exform .error"), "Hold each rep without seconds asks for them")
        pick(page, "Timed set"); page.click("#exform button[type=submit]")
        check("seconds is the set" in page.inner_text("#exform .error"), "Timed set without seconds asks for them")
        page.fill("#f-sets", "0"); pick(page, "Just do it"); page.click("#exform button[type=submit]")
        check("How many sets" in page.inner_text("#exform .error"), "zero sets is refused")
        check(len(call("GET", "/api/exercises")) == before, "none of those mistakes saved anything")

        # ---- 6. what is sent is only the exercise's numbers, and numbers from other kinds are dropped
        page.fill("#f-sets", "3")
        pick(page, "Count reps"); page.fill("#f-reps", "8"); page.fill("#f-max", "10")
        pick(page, "Hold each rep"); page.fill("#f-hold", "20")      # reps 8 stays as "8 holds in a row"; up-to is dropped
        sent = []
        page.on("request", lambda r: sent.append(r.post_data_json) if r.method == "POST" and r.url.endswith("/api/exercises") else None)
        page.click("#exform button[type=submit]"); page.wait_for_selector(".item .title:text-is('Wall slide')")
        made = last_exercise()
        check(sent and "kind" not in sent[0], "the kind is not sent to the server")
        check(sent and sent[0]["reps_max"] is None and sent[0]["duration_seconds"] is None and sent[0]["hold_seconds"] == 20 and sent[0]["reps"] == 8,
              f"only the hold's numbers are sent ({sent[0] if sent else None})")
        check((made["hold_seconds"], made["reps"], made["reps_max"], made["duration_seconds"], made["sets"]) == (20, 8, None, None, 3),
              f"a hold saves hold, reps and sets, and drops up-to ({made['hold_seconds']}, {made['reps']}, {made['reps_max']}, {made['duration_seconds']})")
        check("hold" in page.inner_text("details.ex:has(.title:text-is('Wall slide')) summary"), "the list describes it as a hold")

        # a timed set typed over a rep count: the reps from the other kind must not make it a rep exercise
        page.click("#new"); page.fill("#f-name", "Bike ride"); pick(page, "Count reps"); page.fill("#f-reps", "99")
        pick(page, "Timed set"); page.fill("#f-dur", "300"); page.fill("#f-reps", ""); page.click("#exform button[type=submit]")
        page.wait_for_selector(".item .title:text-is('Bike ride')")
        check(sent[1]["reps"] is None and sent[1]["duration_seconds"] == 300, f"a timed set sends no reps ({sent[1]})")
        bike = last_exercise()
        check((bike["duration_seconds"], bike["reps"], bike["hold_seconds"]) == (300, None, None), "a timed set saves only its seconds")
        page.click("#new"); page.fill("#f-name", "Walk about"); pick(page, "Count reps"); page.fill("#f-reps", "5")
        pick(page, "Just do it"); page.click("#exform button[type=submit]")
        page.wait_for_selector(".item .title:text-is('Walk about')")
        check(sent[2]["reps"] is None and sent[2]["hold_seconds"] is None and sent[2]["duration_seconds"] is None, f"Just do it sends no numbers ({sent[2]})")
        walk = last_exercise()
        check((walk["reps"], walk["reps_max"], walk["hold_seconds"], walk["duration_seconds"]) == (None, None, None, None),
              "Just do it drops the reps typed under another answer")

        # ---- 7. editing: the form opens on the right answer with the right values
        row(page, "Wall slide").locator("summary").click(); row(page, "Wall slide").locator("[data-edit]").click()
        page.wait_for_selector("#exform")
        check(page.locator("input[name=kind]:checked").get_attribute("value") == "hold", "editing a hold opens on Hold each rep")
        check(page.input_value("#f-hold") == "20" and page.input_value("#f-reps") == "8" and page.input_value("#f-sets") == "3", "its numbers are filled in")
        check(page.inner_text("#exform h3") == "Edit exercise", "the form says it is editing")
        page.fill("#f-hold", "25"); page.click("#exform button[type=submit]"); page.wait_for_selector("details.ex")
        check([e for e in call("GET", "/api/exercises") if e["id"] == made["id"]][0]["hold_seconds"] == 25, "saving an edit changes the hold")
        row(page, "Alpha squat").locator("summary").click(); row(page, "Alpha squat").locator("[data-edit]").click(); page.wait_for_selector("#exform")
        check(page.locator("input[name=kind]:checked").get_attribute("value") == "reps" and page.is_checked("input[name=per_side]"),
              "an exercise done on each side opens with that ticked")
        page.click("#cancel")
        row(page, "Echo stretch").locator("summary").click(); row(page, "Echo stretch").locator("[data-edit]").click(); page.wait_for_selector("#exform")
        check(page.locator("input[name=kind]:checked").get_attribute("value") == "bare", "an exercise with no numbers opens on Just do it")
        page.click("#cancel")

        # ---- 8. Log and Delete still work from an open row
        row(page, "Delta press").locator("summary").click(); row(page, "Delta press").locator("[data-log]").click()
        page.wait_for_function("document.querySelector('details.ex[open] [data-log]').textContent === 'Logged'")
        days = call("GET", "/api/history")["days"]
        check(any(i["name"] == "Delta press" for d in days.values() for i in d["items"]), "Log from an open row records it in the history")
        row(page, "Bike ride").locator("summary").click(); row(page, "Bike ride").locator("[data-del]").click()
        page.wait_for_function("!document.querySelector(\".item .title\") || ![...document.querySelectorAll('.item .title')].some((t) => t.textContent === 'Bike ride')")
        check(all(e["name"] != "Bike ride" for e in call("GET", "/api/exercises")), "Delete from an open row removes it")

        # ---- 9. the form fits a small phone (no sideways scroll) and nothing is cut off at the right edge
        ctx.close()
        ctx, page = new_page(w=320, h=568)
        page.click("#new"); page.wait_for_selector("#exform")
        for k in ("Count reps", "Hold each rep", "Timed set", "Just do it"):
            pick(page, k)
            over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            clipped = page.evaluate("""[...document.querySelectorAll('#exform input, #exform button, .kind span')].filter((e) => e.offsetParent && e.getBoundingClientRect().right > innerWidth + 0.5).length""")
            check(over <= 0 and clipped == 0, f"320 px wide, {k}: no sideways scroll and nothing off the edge (over {over}, clipped {clipped})")
        ctx.close()

        # ---- 10. dark mode: the chosen answer stands out and the others are readable
        ctx, page = new_page(scheme="dark")
        page.click("#new"); page.wait_for_selector("#exform")
        sel = page.evaluate("""(() => { const s = document.querySelector('.kind input:checked + span'); const c = getComputedStyle(s); const sm = getComputedStyle(s.querySelector('small'));
          return {bg: c.backgroundColor, fg: c.color, small: sm.color}; })()""")
        un = page.evaluate("""(() => { const s = document.querySelector('.kind input:not(:checked) + span'); const c = getComputedStyle(s); const sm = getComputedStyle(s.querySelector('small'));
          return {bg: c.backgroundColor, fg: c.color, small: sm.color}; })()""")
        check(contrast(sel["fg"], sel["bg"]) >= 4.5, f"dark: the chosen answer's text is readable ({contrast(sel['fg'], sel['bg']):.1f}:1)")
        check(contrast(un["small"], un["bg"]) >= 4.5, f"dark: the other answers' small text is readable ({contrast(un['small'], un['bg']):.1f}:1)")
        check(sel["bg"] != un["bg"], "dark: the chosen answer looks different from the others")
        ctx.close()

        check(not errors, f"no JavaScript errors ({errors[:2]})")
        browser.close()
finally:
    server.terminate()

print(f"\n{len(failures)} failed")
sys.exit(1 if failures else 0)
