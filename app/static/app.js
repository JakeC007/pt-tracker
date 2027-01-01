"use strict";

const REST_SECONDS = 15; // rest between timed sets / sides

const $view = document.getElementById("view");
const api = async (method, url, body) => {
  const headers = body ? { "Content-Type": "application/json" } : {};
  if (profile) headers["X-PT-Profile"] = String(profile.id); // who this page thinks it is; the server refuses if that has changed
  const res = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (!res.ok) {
    const info = await res.json().catch(() => ({}));
    if (res.status === 401 && info.needs_login) { // no profile (any more): the picker takes over the screen
      profile = null;
      showPicker();
      throw Object.assign(new Error("Choose a profile to continue."), { needsLogin: true });
    }
    if (res.status === 409 && info.profile_changed) { // another tab or device switched this browser to someone else
      const was = profile;
      if (was) {
        profile = null;
        boot().then(() => { if (profile && profile.id !== was.id) toast(`You're now signed in as ${profile.name} on this device.`); });
      }
      throw Object.assign(new Error(info.error || "Someone else is signed in on this device now."), { needsLogin: true, changed: true });
    }
    throw Object.assign(new Error(info.error || res.statusText), { status: res.status, info });
  }
  return res.json();
};
/* A failed request that nothing else handles still has to tell the person. */
const explain = (err) => (err instanceof TypeError ? "No connection. Check your Wi-Fi and try again." : (err && err.message) || "Something went wrong. Try again.");
let toastTimer = null;
function toast(text) {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
  t.textContent = text; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 6000);
}
window.addEventListener("unhandledrejection", (ev) => { if (!(ev.reason && ev.reason.needsLogin)) toast(explain(ev.reason)); });
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = (n) => String(n).padStart(2, "0");
const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const parseYmd = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const fmtClock = (s) => (s < 60 ? String(s) : `${Math.floor(s / 60)}:${pad(s % 60)}`); // "18", then "1:05"
const clockChars = (t) => t.replace(":", "").length + (t.includes(":") ? 0.5 : 0); // how wide the big number is, for sizing it
const fmtDate = (s) => parseYmd(s).toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
const secs = (s) => (s >= 60 ? `${Math.floor(s / 60)} min${s % 60 ? " " + (s % 60) + " s" : ""}` : `${s} s`);
/* Only known colour names ever reach a style attribute, whatever is in the data. */
const COLOR_NAMES = ["blue", "red", "yellow", "green", "black", "orange", "purple", "teal", "pink"];
const colorVar = (c) => `var(--c-${COLOR_NAMES.includes(c) ? c : "blue"})`;
/* crypto.randomUUID() needs HTTPS; getRandomValues works on plain http too. */
const uuid = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");

/* A finished set is written to the phone straight away and removed only once the server confirms the save,
   so a dropped connection, reload or swipe-back never loses a workout. */
const PENDING_KEY = "pt-unsaved-workouts";
const readPending = () => { try { return JSON.parse(localStorage.getItem(PENDING_KEY) || "[]"); } catch (_) { return []; } };
const writePending = (list) => { try { localStorage.setItem(PENDING_KEY, JSON.stringify(list)); } catch (_) { /* storage full or blocked */ } };
const upsertPending = (w) => writePending([...readPending().filter((x) => x.id !== w.id), w]);
const removePending = (id) => writePending(readPending().filter((x) => x.id !== id));
const postWorkout = (w) => api("POST", "/api/logs", { date: w.date, workout_id: w.id, playlist_name: w.playlist_name, entries: w.entries, skipped: w.skipped || [], profile_id: w.profile }); // w.profile: who started it (older phones: none)
const list = (names) => (names.length <= 1 ? names.join("") : names.slice(0, -1).join(", ") + " and " + names[names.length - 1]);

/* ---------------- exercise model ---------------- */
const repsText = (e) => (e.reps == null ? "" : e.reps_max && e.reps_max > e.reps ? `${e.reps}-${e.reps_max}` : `${e.reps}`);
const weightText = (e) => (e.weight_lbs ? `${e.weight_lbs} lb` : "");
/* hold = countdown per rep (a set is Reps x Hold); duration = countdown for the whole set; reps = tap Done; bare = tap Done */
const kindOf = (e) => (e.hold_seconds ? "hold" : e.duration_seconds ? "duration" : e.reps != null ? "reps" : "bare");
const timerSeconds = (e) => e.hold_seconds || e.duration_seconds || 0;
const holdReps = (e) => (kindOf(e) === "hold" && e.reps > 1 ? e.reps : 1);
const runSeconds = (e) => (kindOf(e) === "hold" ? e.hold_seconds * holdReps(e) : timerSeconds(e));
const sidesOf = (e) => (e.per_side ? ["Left side", "Right side"] : [null]);
/* The four ways to do an exercise, as the form asks about them. `fields` are the numbers that matter for it, `need` the one that
   must be filled in. Nothing here is stored: kindOf() above works it out again from the numbers. */
const KINDS = {
  reps: { title: "Count reps", sub: "You tap Done after each set.", fields: ["reps", "reps_max"], need: "reps", repsLabel: "Reps",
    needMsg: "How many reps? Enter a number, or choose Just do it.", needHint: "Enter the reps and the summary shows here." },
  hold: { title: "Hold each rep", sub: "It counts down every rep.", fields: ["reps", "hold_seconds"], need: "hold_seconds", repsLabel: "Reps in each set (optional)",
    needMsg: "How many seconds is each hold?", needHint: "Enter the seconds per hold and the summary shows here." },
  duration: { title: "Timed set", sub: "One countdown for the set.", fields: ["duration_seconds", "reps"], need: "duration_seconds", repsLabel: "Reps in the set (optional)",
    needMsg: "How many seconds is the set?", needHint: "Enter the seconds per set and the summary shows here." },
  bare: { title: "Just do it", sub: "Nothing to count.", fields: [], need: null, repsLabel: "Reps" },
};

function exSummary(e) {
  const n = e.sets || 1, k = kindOf(e);
  const bits = [];
  if (k === "reps") bits.push(`${plural(n, "set")} of ${repsText(e)}`);
  else if (k === "hold") bits.push(holdReps(e) > 1 ? `${plural(n, "set")} of ${holdReps(e)}, ${secs(e.hold_seconds)} hold each` : `${plural(n, "set")}, ${secs(e.hold_seconds)} hold`);
  else if (k === "duration") bits.push(n === 1 ? secs(e.duration_seconds) : `${plural(n, "set")}, ${secs(e.duration_seconds)} each`);
  else bits.push(n === 1 ? "Do once" : plural(n, "set"));
  if (e.per_side) bits.push("each side");
  if (e.weight_lbs) bits.push(weightText(e));
  return bits.join(", ");
}
function estSeconds(e) {
  const runs = (e.sets || 1) * sidesOf(e).length, t = runSeconds(e);
  return runs * (t || 30) + (t ? (runs - 1) * REST_SECONDS : 0);
}
const estMinutes = (items) => Math.max(1, Math.round(items.reduce((a, e) => a + estSeconds(e), 0) / 60));
const playlistMeta = (p) => `${plural(p.items.length, "exercise")}, about ${estMinutes(p.items)} min`;

/* Body parts are loaded once per view; chips render a colored swatch + name. */
const partChips = (ids, parts) => {
  const picked = ids.map((id) => parts.find((p) => p.id === id)).filter(Boolean);
  return picked.length ? `<div class="chips">${picked.map((p) => `<span class="chip"><i class="swatch" style="background:${colorVar(p.color)}"></i>${esc(p.name)}</span>`).join("")}</div>` : "";
};

/* ---------------- audio / wake lock ---------------- */
let audioCtx = null, silentAudio = null;
function silentWavUrl() {
  const rate = 8000, n = rate, buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); str(8, "WAVE"); str(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, n * 2, true);
  return URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
}
/* Must be called from a tap. iOS mutes Web Audio on the silent switch unless the page is in a "playback" session. */
function unlockAudio() {
  try {
    if (navigator.audioSession) navigator.audioSession.type = "playback";
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    if (!silentAudio) {
      silentAudio = new Audio(silentWavUrl());
      silentAudio.loop = true;
    }
    silentAudio.play().catch(() => {});
  } catch (_) { /* audio unavailable */ }
}
function releaseAudio() { try { silentAudio?.pause(); } catch (_) {} }
/* A phone call, Siri or another app can stop the audio session. Bring it back (from a tap or when the page returns). */
function resumeAudio() {
  try {
    if (audioCtx && audioCtx.state !== "running") audioCtx.resume();
    if (silentAudio && silentAudio.paused) silentAudio.play().catch(() => {});
  } catch (_) { /* audio unavailable */ }
}
function beep(freq = 880, ms = 120, vol = 0.3) {
  try {
    if (!audioCtx) return;
    if (audioCtx.state !== "running") audioCtx.resume(); // "interrupted" on iOS counts too
    const o = audioCtx.createOscillator(), g = audioCtx.createGain();
    o.frequency.value = freq; o.type = "sine"; g.gain.value = vol;
    o.connect(g); g.connect(audioCtx.destination);
    o.start(); o.stop(audioCtx.currentTime + ms / 1000);
  } catch (_) { /* audio unavailable */ }
}
const endBeep = () => { beep(880, 180); setTimeout(() => beep(1175, 320), 220); };
const wakeLockAvailable = () => window.isSecureContext && "wakeLock" in navigator;
let wakeLock = null;

/* Keep the screen on during a workout. The browser's own feature needs https, which a home server usually
   doesn't have. The fallback plays a tiny silent video, the one thing iOS won't sleep through. It is a
   per-phone choice in Settings: "1" on, "0" off, nothing saved = use the browser feature if there is one. */
const KEEP_AWAKE_KEY = "pt-keep-awake";
const keepAwakeSetting = () => { try { return localStorage.getItem(KEEP_AWAKE_KEY); } catch (_) { return null; } };
const keepAwakeOn = () => { const v = keepAwakeSetting(); return v === "1" || (v == null && wakeLockAvailable()); };
const setKeepAwake = (on) => { try { localStorage.setItem(KEEP_AWAKE_KEY, on ? "1" : "0"); } catch (_) { /* storage blocked */ } };
let awakeVideo = null, awakeWarned = false;
function startAwakeVideo() {
  try {
    if (!awakeVideo) {
      // Like NoSleep.js: not in the page, no "loop" attribute (iOS ignores looping video), sound track left on.
      const v = document.createElement("video");
      v.setAttribute("playsinline", ""); v.setAttribute("webkit-playsinline", ""); v.setAttribute("title", "Keeps the screen on");
      v.src = "/static/nosleep.mp4";
      v.addEventListener("timeupdate", () => { if (v.currentTime > 0.5) v.currentTime = Math.random() * 0.4; });
      v.addEventListener("ended", () => { v.currentTime = 0; v.play().catch(() => {}); });
      awakeVideo = v;
    }
    if (!awakeVideo.paused) return;
    const played = awakeVideo.play();
    if (played && played.catch) played.catch(() => {
      if (!awakeWarned) { awakeWarned = true; toast("Couldn't keep the screen on. Turn it off in Settings if this keeps happening."); }
    });
  } catch (_) { /* no video support */ }
}
/* Called from the Start tap, so the video may play. Without the browser feature, only the video can work. */
function lockScreen() {
  if (!keepAwakeOn()) return;
  try { wakeLock?.release(); } catch (_) {} wakeLock = null;
  if (wakeLockAvailable()) {
    navigator.wakeLock.request("screen").then((l) => { if (runner && !runner.finished) wakeLock = l; else try { l.release(); } catch (_) {} }, () => { if (keepAwakeSetting() === "1") startAwakeVideo(); });
  } else startAwakeVideo();
}
function unlockScreen() {
  try { wakeLock?.release(); } catch (_) {} wakeLock = null;
  try { awakeVideo?.pause(); } catch (_) {}
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && runner && !runner.finished) { lockScreen(); resumeAudio(); runner.tick?.(); }
});

/* ---------------- who is using the app ---------------- */
let profile = null;      // the signed-in profile: {id, name, has_password, is_admin, weekly_goal}
let profileCount = 1;    // with one profile, none of the sharing choices are shown
let picking = false;
const AVATAR_COLORS = ["blue", "red", "green", "orange", "purple", "teal", "pink", "yellow"];
const avatar = (p, size = "") => `<span class="avatar ${size}" style="border-color:${colorVar(AVATAR_COLORS[(p.id - 1) % AVATAR_COLORS.length])}" aria-hidden="true">${esc([...p.name.trim()][0]?.toUpperCase() || "?")}</span>`;
const LOCK = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>';
const multi = () => profileCount > 1;
/* Who made a shared or personal exercise or playlist, in words. Only shown once there is more than one profile. */
const scopeText = (x) => !multi() ? "" : x.mine ? (x.shared ? "Shared with everyone" : "Only you") : (x.owner_name ? `Shared by ${x.owner_name}` : "Shared with everyone");
const scopeLine = (x) => (multi() ? `<div class="scope${x.mine && !x.shared ? " own" : ""}">${esc(scopeText(x))}</div>` : "");
/* The "who can see this" choice on the exercise and playlist forms. */
const scopeField = (shared) => `<div class="field"><label id="scope-label">Who can see this</label>
  <div class="checks" role="radiogroup" aria-labelledby="scope-label">
    <label class="toggle"><input type="radio" name="shared" value="1" ${shared ? "checked" : ""}><span>Everyone</span></label>
    <label class="toggle"><input type="radio" name="shared" value="0" ${shared ? "" : "checked"}><span>Only me</span></label></div></div>`;

function drawWho() {
  const el = document.getElementById("who");
  if (!profile || !(multi() || profile.has_password)) { el.hidden = true; el.innerHTML = ""; return; }
  el.hidden = false;
  el.innerHTML = `<a class="who-name" href="#/settings" aria-label="Name ${esc(profile.name)}, your profile">Name <span class="hand">${esc(profile.name)}</span></a>
    <button class="link-btn" id="who-switch">${multi() ? "Switch profile" : "Sign out"}</button>`;
  document.getElementById("who-switch").onclick = () => (multi() ? showPicker() : signOut());
}
async function signOut() {
  try { await api("POST", "/api/logout"); }
  catch (err) { if (!err.needsLogin) { toast("Couldn't sign out. Check your connection and try again."); return; } }
  profile = null;
  showPicker();
}

/* The screen you see when there is no profile yet: tap yours. Profiles with a password ask for it. */
async function showPicker() {
  if (picking) return;
  picking = true;
  routeSeq++;
  if (cleanup) { cleanup(); cleanup = null; }
  document.body.classList.remove("running", "saving");
  document.body.classList.add("picking");
  delete document.body.dataset.paper;
  setPhase(null);
  document.getElementById("who").hidden = true;
  const back = profile ? '<p><button class="link-btn" id="pick-cancel">Stay as ' + esc(profile.name) + "</button></p>" : "";
  const leave = () => { picking = false; document.body.classList.remove("picking"); };
  $view.innerHTML = '<p class="empty" role="status">Loading profiles...</p>';
  let people;
  try { people = await api("GET", "/api/profiles"); } catch (err) {
    leave();
    $view.innerHTML = `<p>Couldn't load the profiles: ${esc(explain(err))}</p>
      <div class="actions"><button class="primary" id="retry">Try again</button>${profile ? '<button class="quiet" id="stay">Stay as ' + esc(profile.name) + "</button>" : ""}</div>`;
    document.getElementById("retry").onclick = showPicker;
    document.getElementById("stay")?.addEventListener("click", () => { drawWho(); route(); });
    return;
  }
  const signedIn = (r) => {
    profile = r.profile; profileCount = r.profile_count; leave(); drawWho();
    const page = location.hash.replace(/^#\//, "").split("/")[0];
    if (!["home", "exercises", "playlists", "history", "profile"].includes(page)) history.replaceState(null, "", "#/home");
    route();
  };
  const tiles = () => {
    $view.innerHTML = `<div class="picker"><h1>Who's working out?</h1>
      <p>Tap your name.</p>
      <div class="tiles">${people.map((p) => `<button class="tile" data-id="${p.id}" aria-label="${esc(p.name)}${p.has_password ? ", needs a password" : ""}">
        ${avatar(p, "lg")}<span class="tname">${esc(p.name)}</span>${p.has_password ? `<span class="lock muted">${LOCK}Password</span>` : ""}</button>`).join("")}</div>
      ${back}</div>`;
    document.getElementById("pick-cancel")?.addEventListener("click", () => { leave(); drawWho(); route(); });
    $view.querySelectorAll(".tile").forEach((b) => (b.onclick = () => choose(people.find((p) => p.id == b.dataset.id), b)));
  };
  const choose = async (p, tile) => {
    if (!p.has_password) {
      tile.disabled = true;
      try { signedIn(await api("POST", "/api/login", { profile_id: p.id })); }
      catch (err) { tile.disabled = false; if (err.status === 404) { people = people.filter((x) => x.id !== p.id); tiles(); } toast(explain(err)); }
      return;
    }
    passwordScreen(p);
  };
  const passwordScreen = (p, note) => {
    $view.innerHTML = `<form class="picker" id="pw-form" novalidate>
      ${avatar(p, "lg")}<h1 style="margin-top:.6rem">${esc(p.name)}</h1>
      <div class="field" style="margin-top:1.2rem"><label for="pw">Password</label>
        <input id="pw" type="password" autocomplete="current-password" required></div>
      <p class="error" id="pw-msg" role="alert">${esc(note || "")}</p>
      <div class="actions" style="margin-top:.4rem"><button class="primary" type="submit" id="pw-go">Sign in</button>
        <button type="button" class="quiet" id="pw-back">Back</button></div></form>`;
    const input = document.getElementById("pw"), msg = document.getElementById("pw-msg"), go = document.getElementById("pw-go");
    input.focus();
    document.getElementById("pw-back").onclick = tiles;
    /* After too many wrong tries the server asks for a wait; count it down here so the button comes back on its own. */
    let wait = null;
    const hold = (seconds) => {
      clearInterval(wait);
      let left = seconds; go.disabled = true;
      const show = () => { msg.textContent = `Too many wrong passwords. Try again in ${left} ${left === 1 ? "second" : "seconds"}.`; };
      show();
      wait = setInterval(() => { left -= 1; if (left <= 0) { clearInterval(wait); go.disabled = false; msg.textContent = ""; } else show(); }, 1000);
    };
    document.getElementById("pw-form").onsubmit = async (ev) => {
      ev.preventDefault();
      if (go.disabled) return;
      if (!input.value) { msg.textContent = "Enter the password."; return; }
      go.disabled = true; msg.textContent = "";
      try { clearInterval(wait); signedIn(await api("POST", "/api/login", { profile_id: p.id, password: input.value })); }
      catch (err) {
        go.disabled = false; input.value = ""; input.focus();
        if (err.info && err.info.retry_after) hold(err.info.retry_after); else msg.textContent = explain(err);
      }
    };
  };
  tiles();
}

/* ---------------- router ---------------- */
let cleanup = null;
/* Every navigation bumps this. A slow page that finishes loading after you've moved on checks it and stays quiet. */
let routeSeq = 0;
function setPhase(name) {
  document.body.classList.remove("phase-work", "phase-rest", "phase-ready", "phase-paused");
  if (name) document.body.classList.add("phase-" + name);
}
function route() {
  if (picking) return; // the picker is showing
  if (!profile) { boot(); return; } // not loaded yet (the first load failed, for example): find out who this is
  const seq = ++routeSeq;
  if (cleanup) { cleanup(); cleanup = null; }
  focusTick = null;
  document.body.classList.remove("running", "saving");
  setPhase(null);
  const hash = location.hash.replace(/^#/, "") || "/home";
  let [, page, arg] = hash.split("/");
  if (page === "profile") page = "settings"; // the old address of this page
  if (page !== "home" && page !== "run" && hash !== "/") delete document.body.dataset.paper; // Today and the workout screen set their own, so keep it for them (no flash of white)
  const views = { home: viewHome, exercises: viewExercises, playlists: viewPlaylists, history: viewHistory, run: viewRun, settings: viewSettings };
  document.querySelectorAll("#nav a").forEach((a) => {
    const href = a.getAttribute("href");
    const on = href === "#/" + page;
    /* an unknown address shows Today, so it lights that tab (without claiming it's the current page) */
    const lit = on || href === (views[page] ? null : "#/home");
    a.classList.toggle("active", lit);
    on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  });
  window.scrollTo(0, 0);
  (views[page] || viewHome)(arg).catch((e) => { if (e.needsLogin || seq !== routeSeq) return; $view.innerHTML = `<p>Couldn't load this page: ${esc(e.message)}. Check your connection and reload.</p>`; });
}
window.addEventListener("hashchange", route);
/* Find out who this browser is signed in as, then show the app (or the picker). */
let booting = false;
async function boot() {
  if (booting) return;
  booting = true;
  try {
    const me = await api("GET", "/api/me");
    if (!me.profile) return showPicker();
    profile = me.profile; profileCount = me.profile_count;
    drawWho();
    route();
  } catch (err) {
    if (!err.needsLogin) {
      $view.innerHTML = `<p>Couldn't load PT Tracker: ${esc(explain(err))}</p><div class="actions"><button class="primary" id="retry">Try again</button></div>`;
      document.getElementById("retry").onclick = boot;
    }
  } finally { booting = false; }
}
window.addEventListener("DOMContentLoaded", boot);

/* ---------------- today ---------------- */
function headline(h) {
  if (h.streak === 0) return h.total_days ? "Start a new streak" : "Start your first workout";
  return `${plural(h.streak, "day")} running`;
}
function subline(h) {
  if (h.done_today) return h.streak > 1 ? "You've logged today. See you tomorrow." : "You've logged today. Come back tomorrow to start a streak.";
  if (h.streak > 0) return `Best run is ${plural(h.longest_streak, "day")}. Log one exercise today to keep this one alive.`;
  if (h.total_days) return "Log one exercise today to start a new run.";
  return "Start with the timer and it walks you through every set.";
}
/* The playlist Today leads with: one you picked with "Use this" (until the page is reloaded), otherwise the one you ran last. */
let sheetChoice = null, sheetChoiceFor = null; // sheetChoiceFor: whose choice it is (another profile starts fresh)
let focusTick = null; // after a box is ticked the page redraws; this puts the cursor back on it
let homeDraw = 0;     // each redraw of Today gets a number, so a slow older one can't paint over a newer one
let homeDate = null;  // the day Today was drawn for
const ticking = new Map(); // exercise id -> the state a box is being saved as (drawn disabled until the save finishes)
const retryIds = new Map(); // exercise id -> the workout id of a save that failed, reused so a retry can't log it twice
/* A home-screen app can sit on Today overnight. Coming back on a new day, draw today's page instead of yesterday's boxes. */
const refreshOnNewDay = () => {
  if (document.visibilityState !== "visible" || !homeDate || homeDate === ymd(new Date()) || !profile || picking) return;
  if ((location.hash.replace(/^#\/?/, "").split("/")[0] || "home") === "home") route();
};
document.addEventListener("visibilitychange", refreshOnNewDay);
window.addEventListener("pageshow", refreshOnNewDay);
async function viewHome() {
  const seq = routeSeq, draw = ++homeDraw;
  const [h, playlists] = await Promise.all([api("GET", `/api/history?today=${ymd(new Date())}`), api("GET", "/api/playlists")]);
  if (seq !== routeSeq || draw !== homeDraw) return;
  homeDate = h.today;
  if (sheetChoiceFor !== profile.id) { sheetChoice = null; sheetChoiceFor = profile.id; }
  const ws = parseYmd(h.week_start);
  const letters = "SMTWTFS";
  /* The playlist you logged most recently, if it still exists (history keeps the playlist's name). */
  const lastRun = () => {
    for (const k of Object.keys(h.days).sort().reverse()) {
      const items = h.days[k].items;
      for (let i = items.length - 1; i >= 0; i--) {
        const found = items[i].playlist && playlists.find((q) => q.name === items[i].playlist);
        if (found) return found;
      }
    }
    return null;
  };
  const sheet = playlists.find((q) => q.id === sheetChoice) || lastRun() || playlists[0] || null;
  if (sheet) document.body.dataset.paper = paperOf(sheet); else delete document.body.dataset.paper;
  const doneToday = h.days[h.today]?.items || [];
  /* One box per day. Showing up is what counts, so a day with one exercise gets the same tick as a day with ten.
     Tap a ticked day to see it in History. */
  const week = Array.from({ length: 7 }, (_, i) => {
    const d = ymd(addDays(ws, i)), v = h.days[d], isToday = d === h.today, future = d > h.today;
    let mark;
    if (v) {
      const label = `${fmtDate(d)}: ${plural(v.exercises, "exercise")}${v.parts.length ? ", " + list(v.parts.map((p) => p.name)) : ""}`;
      mark = `<a class="dot done" href="#/history/${d}" aria-label="${esc(label)}">${tickSvg(i)}</a>`;
    } else if (isToday) {
      mark = '<div class="dot pending" role="img" aria-label="Today: nothing logged yet"></div>';
    } else {
      mark = `<div class="dot ${future ? "future" : ""}" role="img" aria-label="${esc(fmtDate(d))}: ${future ? "not yet" : "no workout"}"></div>`;
    }
    return `<li class="day ${isToday ? "today" : ""}"><span class="letter" aria-hidden="true">${letters[i]}</span>${mark}</li>`;
  }).join("");
  const skippedToday = new Set((h.skips && h.skips[h.today]) || []);
  const todayNames = [...new Set(doneToday.map((r) => r.name))];
  const shown = todayNames.slice(0, 4), more = todayNames.length - shown.length;
  const todayLine = todayNames.length ? `<p class="today-line">Today: ${esc(list(more ? [...shown, `${more} more`] : shown))}</p>` : "";
  const daysDone = h.week_days.length, goalMet = daysDone >= h.weekly_goal;
  const unsaved = readPending().filter((w) => w.profile == null || w.profile === profile.id); // not someone else's workout
  const NOTICE_KEY = "pt-notice-seen";
  let noticeSeen = false;
  try { noticeSeen = localStorage.getItem(NOTICE_KEY) === "1"; } catch (_) { /* storage blocked: just show it each time */ }
  const cells = sheet && sheet.items.length ? `<ol class="cells" aria-label="${esc(sheet.name)}, tick what you have done today">${sheet.items.map((x, i) => {
      const saving = ticking.has(x.id); // being saved right now: show what it is becoming, and don't take another tap yet
      const done = saving ? ticking.get(x.id) : doneToday.some((r) => r.exercise_id === x.id);
      const skipped = !done && !saving && skippedToday.has(x.id); // skipped in the workout screen and not logged since
      return `<li${skipped ? ' class="skipped"' : ""}><label><b>${i + 1}. ${esc(x.name)}</b><span class="dose">${esc(exSummary(x))}</span>
        <input type="checkbox" data-tick="${x.id}" ${done ? "checked" : ""} ${saving ? "disabled" : ""} aria-label="${esc(x.name)}, done today"${skipped ? ` aria-describedby="skip-${x.id}"` : ""}>
        <span class="done">${skipped ? `<span id="skip-${x.id}">Skipped</span>` : "Done today"}<span class="box">${skipped ? xSvg(i) : tickSvg(i)}</span></span></label></li>`;
    }).join("")}</ol>` : sheet ? `<p class="sheet-empty">This playlist has no exercises yet. <a href="#/playlists">Add some</a>.</p>` : "";
  const others = playlists.filter((q) => !sheet || q.id !== sheet.id);
  $view.innerHTML = `
    ${noticeSeen ? "" : `<div class="panel" id="notice" role="note"><b>Before you start</b>
      <p>PT Tracker only keeps track of your exercises. It is not medical advice. Check with your doctor or physical therapist before starting any exercise program, and stop if something hurts.</p>
      <p>Profiles keep each person's history apart, but they are not a lock: a profile without a password opens with one tap. Keep this on your home network, or reach it through a VPN.</p>
      <div class="actions" style="margin-top:.6rem"><button class="small" id="notice-ok">Got it</button></div></div>`}
    ${unsaved.map((w) => `<div class="panel" data-pending="${esc(w.id)}"><b>A workout hasn't been saved yet</b>
      <p>${esc(w.playlist_name || "Workout")} on ${fmtDate(w.date)}: ${w.entries.length ? `${plural(w.entries.reduce((a, e) => a + e.sets_done, 0), "set")} across ${plural(w.entries.length, "exercise")}` : `${plural((w.skipped || []).length, "exercise")} skipped`}. It is kept on this phone and isn't in your history yet.</p>
      <div class="actions" style="margin-top:.6rem"><button class="primary small" data-save-pending>Save it now</button><button class="small quiet" data-drop-pending>Discard</button></div>
      <p class="error" data-pending-msg role="alert"></p></div>`).join("")}
    <p class="date-line">${fmtDate(h.today)}</p>
    <h1 class="sheet-head">${sheet ? esc(sheet.name) : "Today"}</h1>
    ${sheet ? `<p class="sheet-meta">${playlistMeta(sheet)}</p>
      <a class="btn solid block" href="#/run/${sheet.id}" ${sheet.items.length ? "" : 'aria-disabled="true" style="pointer-events:none;opacity:.35"'}>Start with the timer</a>` : ""}
    <ol class="week" aria-label="This week">${week}</ol>
    <p class="streak"><b>${headline(h)}.</b> ${esc(subline(h))}</p>
    ${todayLine}
    <div class="goal muted"><span>${goalMet ? `Goal met: ${daysDone} of ${plural(h.weekly_goal, "day")} this week. Anything more is a bonus.` : `${daysDone} of ${plural(h.weekly_goal, "day")} this week`}</span>
      <button class="link-btn" id="goal">Change weekly goal</button></div>
    ${cells}
    ${sheet ? "" : `<p class="empty">You have no playlists yet. <a href="#/playlists">Build your first playlist</a> from your exercises.</p>`}
    ${others.length ? `<section class="others"><h2>Your other playlists</h2>${others.map((q) => `
      <div class="strip" data-paper="${paperOf(q)}"><div class="name"><b>${esc(q.name)}</b><span class="muted">${playlistMeta(q)}</span></div>
        <button class="link-btn" data-use="${q.id}" aria-label="Use this: ${esc(q.name)}">Use this</button></div>`).join("")}</section>` : ""}`;
  if (focusTick != null) { $view.querySelector(`[data-tick="${focusTick}"]`)?.focus(); focusTick = null; }
  document.getElementById("notice-ok")?.addEventListener("click", () => {
    try { localStorage.setItem(NOTICE_KEY, "1"); } catch (_) { /* storage blocked */ }
    document.getElementById("notice")?.remove();
  });
  $view.querySelectorAll("[data-use]").forEach((b) => (b.onclick = () => { sheetChoice = Number(b.dataset.use); sheetChoiceFor = profile.id; viewHome(); window.scrollTo(0, 0); }));
  /* Ticking a box logs that exercise for today, like the Log button on the Exercises page; unticking takes today's entries for it back out. */
  $view.querySelectorAll("[data-tick]").forEach((box) => box.addEventListener("change", async () => {
    const x = sheet.items.find((i) => i.id === Number(box.dataset.tick));
    if (!x || box.disabled) return;
    if (ymd(new Date()) !== h.today) { // the page was left open past midnight: these boxes are yesterday's, so don't act on them
      toast("It's a new day, so Today has been refreshed."); viewHome(); return;
    }
    const want = box.checked;
    const mine = doneToday.filter((q) => q.exercise_id === x.id);
    /* Unticking removes today's entries for it. If one of them isn't what a tick would have made (the timer logged some sets, or another
       playlist did), ask first, because ticking again can't bring those back. */
    if (!want && (mine.length > 1 || mine.some((q) => q.sets !== (x.sets || 1) || (q.playlist || "") !== sheet.name)) &&
        !confirm(`Take ${x.name} out of today? ${mine.length > 1 ? `That removes ${mine.length} entries` : "That removes the entry"} ${mine.some((q) => q.playlist && q.playlist !== sheet.name) ? "from another playlist" : "you logged earlier"}, and ticking it again won't bring ${mine.length > 1 ? "them" : "it"} back as it was.`)) {
      box.checked = true; return;
    }
    box.disabled = true; // before the request, so a double tap can't log it twice
    ticking.set(x.id, want);
    let saved = false;
    try {
      if (want) {
        const wid = retryIds.get(x.id) || uuid(); retryIds.set(x.id, wid); // the same id on a retry, so a save whose reply got lost isn't logged twice
        const r = await api("POST", "/api/logs", { date: ymd(new Date()), workout_id: wid, profile_id: profile.id, playlist_name: sheet.name,
          entries: [{ exercise_id: x.id, sets_done: x.sets || 1 }] });
        if (r.logged === 0 && !r.duplicate) toast("That exercise isn't available to you any more, so nothing was logged.");
        retryIds.delete(x.id);
      } else {
        for (const r of mine) await api("DELETE", `/api/logs/${r.id}`);
      }
      saved = true;
    } catch (err) {
      if (err.needsLogin) { ticking.delete(x.id); return; }
      toast(explain(err));
    }
    ticking.delete(x.id);
    if (seq !== routeSeq) return;
    if (!saved) box.checked = !want; // it didn't save, so the box goes back to what is true
    box.disabled = false;
    focusTick = x.id;
    viewHome().catch(() => { /* offline: the box stays as it is until the next visit */ }); // fresh numbers for the week, the streak and the boxes
  }));
  $view.querySelectorAll("[data-pending]").forEach((box) => {
    const w = unsaved.find((x) => x.id === box.dataset.pending);
    box.querySelector("[data-save-pending]").onclick = async (ev) => {
      ev.currentTarget.disabled = true;
      try { await postWorkout(w); removePending(w.id); if (seq === routeSeq) viewHome(); }
      catch (err) { ev.target.disabled = false; box.querySelector("[data-pending-msg]").textContent = "Couldn't save yet. Check your connection and try again."; }
    };
    box.querySelector("[data-drop-pending]").onclick = () => {
      if (confirm("Discard this workout? It will not be added to your history.")) { removePending(w.id); if (seq === routeSeq) viewHome(); }
    };
  });
  document.getElementById("goal").onclick = async () => {
    const v = prompt("How many days a week do you want to train? (1 to 7)", h.weekly_goal);
    if (v == null || !v.trim()) return;
    try { await api("PUT", "/api/settings", { weekly_goal: v.trim() }); if (seq === routeSeq) viewHome(); }
    catch (err) { alert(explain(err)); }
  };
}

/* ---------------- exercises + body parts ---------------- */
async function viewExercises() {
  const seq = routeSeq;
  let [exercises, bp] = await Promise.all([api("GET", "/api/exercises"), api("GET", "/api/body_parts")]);
  if (seq !== routeSeq) return;
  const reload = async () => { [exercises, bp] = await Promise.all([api("GET", "/api/exercises"), api("GET", "/api/body_parts")]); };
  const numVal = (v) => (v === "" || v == null ? null : Number(v));
  const blank = { name: "", sets: 1, reps: null, reps_max: null, hold_seconds: null, duration_seconds: null, per_side: false, weight_lbs: null, notes: "", parts: [], shared: false };

  const draw = (mode, draft, error) => {
    if (seq !== routeSeq) return; // the person has moved to another page
    // mode: null (just the list), "new", or an exercise being edited
    const editing = mode && mode !== "new" ? mode : null;
    const e = draft || editing || blank;
    const val = (v) => (v == null ? "" : esc(v));
    const kind = e.kind || (editing ? kindOf(editing) : "reps");
    /* A number you can type or nudge with - and +, so nobody has to aim at a tiny spinner on a phone. */
    const stepper = (id, name, label, value, { min = 1, step = 1, more = "More", less = "Fewer", forKinds = "reps hold duration bare" } = {}) => `
      <div class="field stepfield" data-for="${forKinds}"><label for="${id}" id="${id}-label">${label}</label>
        <div class="stepper"><button type="button" data-step="${id}" data-delta="-${step}" data-min="${min}" aria-label="${less} ${label.toLowerCase()}">&minus;</button>
          <input id="${id}" name="${name}" type="number" inputmode="numeric" min="${min}" value="${val(value)}">
          <button type="button" data-step="${id}" data-delta="${step}" data-min="${min}" aria-label="${more} ${label.toLowerCase()}">+</button></div></div>`;
    const form = mode ? `
      <form class="panel" id="exform" style="margin-top:1.2rem" novalidate>
        <h3 style="margin-top:0">${editing ? "Edit exercise" : "Add an exercise"}</h3>
        <div class="field"><label for="f-name">Name</label><input id="f-name" name="name" required value="${esc(e.name)}"></div>
        <fieldset class="kinds"><legend>How do you do it?</legend><div class="kind-grid">
          ${Object.entries(KINDS).map(([k, d]) => `<label class="kind"><input type="radio" name="kind" value="${k}" ${k === kind ? "checked" : ""}><span><b>${d.title}</b><small>${d.sub}</small></span></label>`).join("")}</div></fieldset>
        ${stepper("f-sets", "sets", "Sets", e.sets, { more: "More", less: "Fewer" })}
        ${stepper("f-hold", "hold_seconds", "Seconds per hold", e.hold_seconds, { step: 5, forKinds: "hold" })}
        ${stepper("f-dur", "duration_seconds", "Seconds per set", e.duration_seconds, { step: 5, forKinds: "duration" })}
        ${stepper("f-reps", "reps", "Reps", e.reps, { forKinds: "reps hold duration" })}
        <p class="hint" id="f-reps-hint" data-for="hold" hidden>With reps filled in, every set is that many holds in a row. Leave it empty for one hold per set.</p>
        <div class="fields">
          <div class="field" data-for="reps"><label for="f-max">Up to (optional)</label><input id="f-max" name="reps_max" type="number" inputmode="numeric" min="0" value="${val(e.reps_max)}" placeholder="10"></div>
          <div class="field" data-for="reps hold duration bare"><label for="f-wt">Weight, lb (optional)</label><input id="f-wt" name="weight_lbs" type="number" inputmode="decimal" min="0" step="any" value="${val(e.weight_lbs)}"></div>
        </div>
        <label class="check-line"><input type="checkbox" name="per_side" ${e.per_side ? "checked" : ""}> Do each set on both sides (left, then right)</label>
        <p class="sum" id="f-sum" role="status" aria-live="polite"></p>
        <div class="field"><label for="f-notes">Notes</label><textarea id="f-notes" name="notes" rows="2">${esc(e.notes)}</textarea></div>
        ${multi() && (!editing || editing.mine) ? scopeField(e.shared) : ""}
        ${editing && !editing.mine && multi() ? `<p class="hint">${editing.owner_name ? `Made by ${esc(editing.owner_name)}. ` : "A starter exercise. "}You can change it because you're an admin.</p>` : ""}
        <div class="field"><label id="parts-label">Body parts</label>
          <div class="checks" role="group" aria-labelledby="parts-label">${bp.parts.map((p) => `
            <label class="toggle"><input type="checkbox" name="part" value="${p.id}" ${e.parts.includes(p.id) ? "checked" : ""}>
              <span><i class="swatch" style="background:${colorVar(p.color)}"></i>${esc(p.name)}</span></label>`).join("")}</div>
          <div class="inline-add"><input id="newpart" placeholder="New body part, like Core" aria-label="New body part name">
            <button type="button" id="addpart">Add</button></div></div>
        ${error ? `<p class="error" role="alert">${esc(error)}</p>` : ""}
        <div class="actions" style="margin-top:0"><button class="primary" type="submit">${editing ? "Save changes" : "Add exercise"}</button>
          <button type="button" class="quiet" id="cancel">Cancel</button></div>
      </form>` : "";

    $view.innerHTML = `
      <div class="section-head" style="margin-top:0"><h1>Exercises</h1>
        ${mode ? "" : '<button class="primary" id="new">Add exercise</button>'}</div>
      ${mode || !exercises.length ? "" : '<p class="muted" style="margin-top:-.4rem">Tap one to mark it done or change it.</p>'}
      ${form}
      ${exercises.length ? `<div class="rows" style="margin-top:1.2rem">${exercises.map((x) => `
        <details class="item ex"><summary>
          <div class="body"><div class="title">${esc(x.name)}</div><div class="muted">${esc(exSummary(x))}</div>
            ${partChips(x.parts, bp.parts)}${scopeLine(x)}</div><span class="chev" aria-hidden="true"></span></summary>
          <div class="ex-more">
            ${x.notes ? `<p class="ex-notes">${esc(x.notes)}</p>` : ""}
            <button class="solid" data-log="${x.id}" aria-label="Log ${esc(x.name)} as done today">Log</button>
            ${x.can_edit ? `<div class="ex-pair"><button data-edit="${x.id}" aria-label="Edit ${esc(x.name)}">Edit</button>
              <button class="danger" data-del="${x.id}" aria-label="Delete ${esc(x.name)}">Delete</button></div>` : ""}</div></details>`).join("")}</div>`
        : '<p class="empty">No exercises yet. Add your first one.</p>'}
      <p class="muted" style="margin-top:2rem">Body parts, profiles, backups and the weekly goal are in <a href="#/settings">Settings</a>.</p>`;

    document.getElementById("new")?.addEventListener("click", () => { draw("new"); document.getElementById("f-name").focus(); });
    document.getElementById("cancel")?.addEventListener("click", () => draw(null));
    const f = document.getElementById("exform");
    /* What is on the form. Numbers that belong to another answer are dropped, unless the form is only being put back on screen
       (after a mistake, or a new body part), when they stay so that switching back finds them. */
    const readForm = (keepAll) => {
      const fd = new FormData(f), k = f.elements.kind.value, keep = KINDS[k].fields;
      const pick = (name) => (keepAll || keep.includes(name) ? numVal(fd.get(name)) : null);
      return {
        kind: k, name: fd.get("name").trim(), sets: numVal(fd.get("sets")), reps: pick("reps"), reps_max: pick("reps_max"),
        hold_seconds: pick("hold_seconds"), duration_seconds: pick("duration_seconds"),
        weight_lbs: numVal(fd.get("weight_lbs")), per_side: f.per_side.checked, notes: fd.get("notes"),
        parts: fd.getAll("part").map(Number),
        ...(fd.has("shared") ? { shared: fd.get("shared") === "1" } : {}), // only when the choice is on the form
      };
    };
    if (f) {
      /* Show only the fields that go with how you do it. What you typed stays if you switch and switch back. */
      const syncKind = () => {
        const k = f.elements.kind.value;
        f.querySelectorAll("[data-for]").forEach((el) => { el.hidden = !el.dataset.for.split(" ").includes(k); });
        document.getElementById("f-reps-label").textContent = KINDS[k].repsLabel;
      };
      const updateSum = () => {
        const d = readForm(), need = KINDS[d.kind].need, el = document.getElementById("f-sum");
        if (need && !d[need]) { el.textContent = KINDS[d.kind].needHint; return; }
        el.textContent = `${exSummary(d)}. About ${Math.max(1, Math.round(estSeconds(d) / 60))} min${timerSeconds(d) ? " with rests" : ""}.`;
      };
      f.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
        const input = document.getElementById(b.dataset.step), min = Number(b.dataset.min), delta = Number(b.dataset.delta);
        const cur = input.value === "" ? null : Number(input.value);
        input.value = cur == null ? (delta > 0 ? String(Math.max(min, delta)) : "") : String(Math.max(min, cur + delta));
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }));
      f.addEventListener("input", updateSum);
      f.addEventListener("change", () => { syncKind(); updateSum(); });
      syncKind(); updateSum();
    }
    document.getElementById("addpart")?.addEventListener("click", async (ev) => {
      const name = document.getElementById("newpart").value.trim();
      if (!name || ev.currentTarget.disabled) return;
      ev.currentTarget.disabled = true;
      const d = readForm(true);
      try {
        const used = new Set(bp.parts.map((p) => p.color));
        const color = bp.colors.find((c) => !used.has(c)) || bp.colors[bp.parts.length % bp.colors.length];
        const { id } = await api("POST", "/api/body_parts", { name, color });
        await reload();
        d.parts.push(id);
        draw(mode, d);
      } catch (err) { draw(mode, d, err.message); }
    });
    document.getElementById("newpart")?.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); document.getElementById("addpart").click(); } });
    document.getElementById("exform")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const d = readForm(), { kind: k, ...payload } = d; // "kind" is only how the form is laid out; the exercise is its numbers
      if (!d.name) return draw(mode, readForm(true), "Enter a name for the exercise.");
      if (!(d.sets >= 1)) return draw(mode, readForm(true), "How many sets? Enter 1 or more.");
      if (KINDS[k].need && !d[KINDS[k].need]) return draw(mode, readForm(true), KINDS[k].needMsg);
      /* the server keeps numbers inside these limits; say so here instead of quietly changing what was typed */
      const limits = [["sets", "Sets", 1, 99, true], ["reps", "Reps", 1, 999, true], ["reps_max", "The top of the reps range", 1, 999, true],
        ["hold_seconds", "Hold time", 1, 3600, true], ["duration_seconds", "Time", 1, 3600, true], ["weight_lbs", "Weight", 0, 2000, false]];
      for (const [key, label, lo, hi, whole] of limits) {
        const v = d[key];
        if (v == null) continue;
        if (!Number.isFinite(v) || v < lo || v > hi || (whole && !Number.isInteger(v))) return draw(mode, readForm(true), `${label} needs to be ${whole ? "a whole number" : "a number"} from ${lo} to ${hi}.`);
      }
      if (d.reps_max != null && d.reps != null && d.reps_max <= d.reps) return draw(mode, readForm(true), "The top of the range has to be higher than reps. Leave it empty if there is no range.");
      if (ev.submitter) ev.submitter.disabled = true; // a double tap must not add it twice
      try {
        if (editing) await api("PUT", `/api/exercises/${editing.id}`, payload); else await api("POST", "/api/exercises", payload);
      } catch (err) { draw(mode, readForm(true), err.message); return; }
      try { await reload(); } catch (_) { toast("Saved. The list couldn't refresh, so reload the page to see it."); } // saved is saved: don't offer to add it again
      draw(null);
    });
    $view.querySelectorAll("details.ex").forEach((d) => d.addEventListener("toggle", () => {
      if (d.open) $view.querySelectorAll("details.ex[open]").forEach((o) => { if (o !== d) o.open = false; });
    }));
    $view.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => { draw(exercises.find((x) => x.id == b.dataset.edit)); scrollTo(0, 0); }));
    $view.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
      const gone = exercises.find((x) => x.id == b.dataset.del);
      const others = gone && gone.shared && multi() ? " It will also leave every playlist that uses it, including other people's." : "";
      if (confirm("Delete this exercise? It also leaves any playlist that uses it. Your history keeps its past entries." + others)) { await api("DELETE", `/api/exercises/${b.dataset.del}`); await reload(); draw(null); }
    }));
    $view.querySelectorAll("[data-log]").forEach((b) => (b.onclick = async () => {
      if (b.disabled) return;
      b.disabled = true; // before the request, so a double tap can't log it twice
      const x = exercises.find((q) => q.id == b.dataset.log);
      b.dataset.wid = b.dataset.wid || uuid(); // kept for "Try again": a save whose reply got lost isn't logged a second time
      try {
        const r = await api("POST", "/api/logs", { date: ymd(new Date()), workout_id: b.dataset.wid, profile_id: profile.id, entries: [{ exercise_id: x.id, sets_done: x.sets || 1 }] });
        if (r.logged === 0 && !r.duplicate) { // the owner made it personal while this page was open
          toast("That exercise isn't available to you any more, so nothing was logged.");
          await reload(); draw(null);
          return;
        }
        b.textContent = "Logged";
      } catch (err) { b.disabled = false; b.textContent = "Try again"; if (err.info && err.info.wrong_profile) toast(err.message); }
    }));
  };

  draw(null);
}

/* ---------------- playlists ---------------- */
async function viewPlaylists() {
  const seq = routeSeq;
  const [playlists, exercises] = await Promise.all([api("GET", "/api/playlists"), api("GET", "/api/exercises")]);
  if (seq !== routeSeq) return;
  const reopen = () => { if (seq === routeSeq) viewPlaylists(); };
  const drawList = () => {
    if (seq !== routeSeq) return;
    $view.innerHTML = `
      <h1>Playlists</h1>
      <p>A playlist runs your exercises back to back with the timer.</p>
      <div class="actions" style="margin:1rem 0 1.4rem"><button class="primary" id="new">New playlist</button></div>
      ${playlists.length ? `<div class="rows">${playlists.map((p) => `
        <div class="item"><div class="body"><div class="title">${esc(p.name)}</div><div class="muted">${playlistMeta(p)}</div>
          <div class="muted">${p.items.map((i) => esc(i.name)).join(", ") || "No exercises yet"}</div>${scopeLine(p)}</div>
          <div class="tools" style="flex-direction:column;align-items:stretch">
            <a class="btn primary small" href="#/run/${p.id}">Start</a>
            ${p.can_edit ? `<button class="small quiet" data-edit="${p.id}" aria-label="Edit ${esc(p.name)}">Edit</button>
            <button class="small danger" data-del="${p.id}" aria-label="Delete ${esc(p.name)}">Delete</button>` : ""}</div></div>`).join("")}</div>`
        : '<p class="empty">No playlists yet. Create one to run your exercises with the timer.</p>'}`;
    document.getElementById("new").onclick = () => drawEditor(null);
    $view.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => drawEditor(playlists.find((p) => p.id == b.dataset.edit))));
    $view.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
      if (confirm("Delete this playlist? Your exercises are not affected.")) { await api("DELETE", `/api/playlists/${b.dataset.del}`); reopen(); }
    }));
  };
  const drawEditor = (existing) => {
    let ids = existing ? existing.items.map((i) => i.id) : [];
    let name = existing ? existing.name : "";
    let shared = existing ? existing.shared : !multi(); // with several profiles a new playlist starts out personal
    const askScope = multi() && (!existing || existing.mine);
    const byId = Object.fromEntries(exercises.map((e) => [e.id, e]));
    const render = () => {
      if (seq !== routeSeq) return;
      // a playlist for everyone can only hold exercises everyone can see
      const choices = shared ? exercises.filter((e) => e.shared) : exercises;
      const blocked = shared ? ids.map((id) => byId[id]).filter((e) => e && !e.shared) : [];
      $view.innerHTML = `
        <h1>${existing ? "Edit playlist" : "New playlist"}</h1>
        <div class="field" style="margin-top:1.2rem"><label for="pname">Name</label>
          <input id="pname" value="${esc(name)}" placeholder="Morning shoulder routine"></div>
        ${askScope ? scopeField(shared) : existing && !existing.mine && multi() ? `<p class="hint">Made by ${esc(existing.owner_name || "no one (a starter playlist)")}. You can change it because you're an admin.</p>` : ""}
        <h3>Order</h3>
        ${ids.length ? `<div class="rows">${ids.map((id, i) => `
          <div class="item"><div class="body"><div class="title">${i + 1}. ${esc(byId[id]?.name)}</div>
            <div class="muted">${byId[id] ? esc(exSummary(byId[id])) : ""}</div></div>
            <div class="tools"><button class="small quiet" data-up="${i}" ${i === 0 ? "disabled" : ""} aria-label="Move up">Up</button>
              <button class="small quiet" data-down="${i}" ${i === ids.length - 1 ? "disabled" : ""} aria-label="Move down">Down</button>
              <button class="small danger" data-rm="${i}" aria-label="Remove from playlist">Remove</button></div></div>`).join("")}</div>`
          : '<p class="empty">Nothing here yet. Add an exercise below.</p>'}
        ${choices.length ? `<div class="field" style="margin-top:1.2rem"><label for="addsel">Add an exercise</label>
          <div style="display:flex;gap:.6rem"><select id="addsel">${choices.map((e) => `<option value="${e.id}">${esc(e.name)}</option>`).join("")}</select>
          <button id="add">Add</button></div></div>`
          : '<p class="hint">Create exercises first on the Exercises tab.</p>'}
        ${blocked.length ? `<p class="error" role="alert">Only you can see ${esc(list(blocked.map((e) => e.name)))}, so ${blocked.length === 1 ? "it" : "they"} can't be in a playlist for everyone. Remove ${blocked.length === 1 ? "it" : "them"}, or choose Only me.</p>` : ""}
        <div class="actions"><button class="primary" id="save" ${blocked.length ? "disabled" : ""}>Save playlist</button><button class="quiet" id="cancel">Cancel</button></div>`;
      const q = (sel) => $view.querySelectorAll(sel);
      const keep = () => { name = document.getElementById("pname").value; };
      q('input[name="shared"]').forEach((r) => (r.onchange = () => { keep(); shared = r.value === "1"; render(); }));
      q("[data-up]").forEach((b) => (b.onclick = () => { keep(); const i = +b.dataset.up; [ids[i - 1], ids[i]] = [ids[i], ids[i - 1]]; render(); }));
      q("[data-down]").forEach((b) => (b.onclick = () => { keep(); const i = +b.dataset.down; [ids[i + 1], ids[i]] = [ids[i], ids[i + 1]]; render(); }));
      q("[data-rm]").forEach((b) => (b.onclick = () => { keep(); ids.splice(+b.dataset.rm, 1); render(); }));
      document.getElementById("add")?.addEventListener("click", () => { keep(); const v = +document.getElementById("addsel").value; if (v) ids.push(v); render(); });
      document.getElementById("cancel").onclick = reopen;
      document.getElementById("save").onclick = async (ev) => {
        keep();
        if (!name.trim()) return alert("Give the playlist a name before saving.");
        const btn = ev.currentTarget;
        if (btn.disabled) return;
        btn.disabled = true;
        const body = { name: name.trim(), exercise_ids: ids, ...(askScope ? { shared } : {}) };
        try {
          if (existing) await api("PUT", `/api/playlists/${existing.id}`, body); else await api("POST", "/api/playlists", body);
          reopen();
        } catch (err) {
          btn.disabled = false;
          if (err.needsLogin) return;
          alert(err instanceof TypeError ? "Couldn't save the playlist. Check your connection and try again." : `Couldn't save the playlist: ${err.message}`);
        }
      };
    };
    render();
  };
  drawList();
}

/* ---------------- history ---------------- */
const MAX_WEEKS = 52; // older weeks are in the CSV
async function viewHistory(selected) {
  const seq = routeSeq;
  const [h, bp] = await Promise.all([api("GET", `/api/history?today=${ymd(new Date())}`), api("GET", "/api/body_parts")]);
  if (seq !== routeSeq) return;
  const ws0 = parseYmd(h.week_start);
  const dayKeys = Object.keys(h.days).sort();
  const pastKeys = dayKeys.filter((k) => k <= h.today); // an entry dated ahead (a wrong phone clock) shouldn't be what History opens on
  selected = selected && h.days[selected] ? selected : pastKeys[pastKeys.length - 1] || dayKeys[dayKeys.length - 1];
  const letters = "SMTWTFS";
  const short = (d) => d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const range = (a, z) => `${short(a)} to ${a.getMonth() === z.getMonth() ? z.getDate() : short(z)}`;
  const dayLabel = (k) => { const d = h.days[k]; return `${fmtDate(k)}: ${plural(d.exercises, "exercise")}${d.parts.length ? ", " + list(d.parts.map((p) => p.name)) : ""}`; };

  /* One sheet per week, newest first: a row for each exercise you did that week and a pen tick under each day you did it. */
  const first = dayKeys.length ? parseYmd(dayKeys[0]) : ws0;
  const weeks = [];
  for (let i = 0; i < MAX_WEEKS; i++) {
    const start = addDays(ws0, -7 * i);
    weeks.push(start);
    if (start <= first) break;
  }
  const truncated = dayKeys.length && parseYmd(dayKeys[0]) < weeks[weeks.length - 1];
  const weekTable = (start) => {
    const keys = Array.from({ length: 7 }, (_, i) => ymd(addDays(start, i)));
    const rows = new Map();
    keys.forEach((k, i) => (h.days[k]?.items || []).forEach((r) => { if (!rows.has(r.name)) rows.set(r.name, new Set()); rows.get(r.name).add(i); }));
    const names = [...rows.keys()].sort((x, y) => x.localeCompare(y));
    const head = keys.map((k, i) => {
      const n = parseYmd(k).getDate(), inner = `<span aria-hidden="true">${letters[i]}</span><span>${n}</span>`;
      return h.days[k]
        ? `<th scope="col"><button class="daybtn ${k === selected ? "picked" : ""}" data-day="${k}" aria-pressed="${k === selected}" aria-label="${esc(dayLabel(k))}">${inner}</button></th>`
        : `<th scope="col" class="blank"><span class="daybtn"><span class="sr">${esc(fmtDate(k))}</span><span aria-hidden="true">${letters[i]}</span><span aria-hidden="true">${n}</span></span></th>`;
    }).join("");
    if (!names.length) return '<p class="muted wk-empty">Nothing logged this week.</p>';
    return `<table class="grid"><thead><tr><td></td>${head}</tr></thead><tbody>${names.map((nm) => `<tr><th scope="row">${esc(nm)}</th>${keys.map((k, i) =>
      rows.get(nm).has(i) ? `<td class="on">${tickSvg(i)}<span class="sr">done</span></td>` : "<td></td>").join("")}</tr>`).join("")}</tbody></table>`;
  };
  const weekBlock = (start, i) => {
    const end = addDays(start, 6), keys = Array.from({ length: 7 }, (_, j) => ymd(addDays(start, j)));
    const days = keys.filter((k) => h.days[k]).length;
    const title = i === 0 ? "This week" : i === 1 ? "Last week" : `${range(start, end)}, ${end.getFullYear()}`;
    const open = i < 2 || (selected && keys.includes(selected));
    return `<details class="wk ${i >= 4 ? "later" : ""}" ${open ? "open" : ""}><summary><span class="wk-title">${title}</span>
      <span class="wk-days">${days ? plural(days, "day") : i === 0 ? "none yet" : "Rest week"}</span><span class="chev" aria-hidden="true"></span></summary>
      <div class="wk-body">${i < 2 ? `<p class="wk-range">${range(start, end)}, ${end.getFullYear()}</p>` : ""}${weekTable(start)}</div></details>`;
  };
  const sm = h.summary;
  const name = profile.name;
  $view.innerHTML = `
    <h1>History</h1>
    <p class="print-only">Exercise record for ${esc(name)}, printed ${esc(parseYmd(h.today).toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" }))}. A tick is a day the exercise was done.</p>
    <div class="stats no-print">
      <div class="stat"><b>${h.streak}</b><span>${h.streak === 1 ? "day" : "days"} running</span></div>
      <div class="stat"><b>${h.longest_streak}</b><span>longest run</span></div>
      <div class="stat"><b>${h.total_days}</b><span>${h.total_days === 1 ? "day" : "days"} trained</span></div>
      <div class="stat"><b>${h.total_sets}</b><span>${h.total_sets === 1 ? "set" : "sets"} done</span></div>
    </div>
    <div class="cal no-print" id="cal"></div>
    <div class="no-print">
    <h3>Last 4 weeks</h3>
    ${sm.trained_days ? `<div class="mix">
      ${sm.parts.map((p) => `<div><b>${p.days}</b><span><i class="swatch" style="background:${colorVar(p.color)}"></i>${esc(p.name)} ${p.days === 1 ? "day" : "days"}</span></div>`).join("")}
      <div><b>${sm.combo_days}</b><span>${sm.combo_days === 1 ? "combo day" : "combo days"}</span></div></div>`
      : '<p class="empty" style="padding:.6rem 0">No workouts in the last 4 weeks yet.</p>'}</div>
    <div class="section-head"><h2>Week by week</h2></div>
    ${dayKeys.length ? `<div class="weeks">${weeks.map(weekBlock).join("")}</div>
      ${truncated ? '<p class="muted no-print">Older weeks are in the CSV download under Settings.</p>' : ""}` : '<p class="empty">Nothing logged yet. Finish an exercise and it will show up here.</p>'}
    <div id="day-detail" class="no-print"></div>
    <div class="actions no-print history-actions">
      <button class="solid" id="print">Print for your next visit</button></div>
    <div id="print-help" class="no-print"></div>`;
  /* A month at a glance: Sunday to Saturday, and a solid circle on every day something was logged. */
  const ym = (y, m) => `${y}-${String(m).padStart(2, "0")}`;
  const firstYM = dayKeys.length ? dayKeys[0].slice(0, 7) : h.today.slice(0, 7), lastYM = h.today.slice(0, 7);
  let calYM = (selected || h.today).slice(0, 7);
  calYM = calYM > lastYM ? lastYM : calYM < firstYM ? firstYM : calYM;
  const drawCal = () => {
    const [y, m] = calYM.split("-").map(Number);
    const first = new Date(y, m - 1, 1), dim = new Date(y, m, 0).getDate();
    const cells = Array.from({ length: first.getDay() }, () => "<td></td>");
    let trained = 0;
    for (let d = 1; d <= dim; d++) {
      const k = `${calYM}-${String(d).padStart(2, "0")}`, on = !!h.days[k];
      if (on) trained++;
      cells.push(`<td><span class="cal-day${on ? " on" : ""}${k === h.today ? " today" : ""}${k > h.today && !on ? " future" : ""}">${d}${on || k === h.today ? `<span class="sr">${on ? ", worked out" : ""}${k === h.today ? ", today" : ""}</span>` : ""}</span></td>`);
    }
    while (cells.length % 7) cells.push("<td></td>");
    const rows = Array.from({ length: cells.length / 7 }, (_, r) => `<tr>${cells.slice(r * 7, r * 7 + 7).join("")}</tr>`).join("");
    const names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"], heads = ["Su", "M", "Tu", "W", "Th", "F", "Sa"];
    $("cal").innerHTML = `<div class="cal-head">
        <button class="cal-nav" data-cal="-1" aria-label="Previous month" ${calYM <= firstYM ? "disabled" : ""}>&lsaquo;</button>
        <h2 id="cal-title" aria-live="polite">${esc(first.toLocaleDateString(undefined, { month: "long", year: "numeric" }))}</h2>
        <button class="cal-nav" data-cal="1" aria-label="Next month" ${calYM >= lastYM ? "disabled" : ""}>&rsaquo;</button></div>
      <p class="muted cal-sum">${trained ? `${plural(trained, "day")} trained` : "No workouts this month"}</p>
      <table class="cal-grid" aria-labelledby="cal-title"><thead><tr>${heads.map((t, i) => `<th scope="col" abbr="${names[i]}">${t}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>`;
    $("cal").querySelectorAll("[data-cal]").forEach((b) => (b.onclick = () => {
      const n = new Date(y, m - 1 + Number(b.dataset.cal), 1);
      calYM = ym(n.getFullYear(), n.getMonth() + 1);
      drawCal();
      $("cal").querySelector(`[data-cal="${b.dataset.cal}"]:not(:disabled)`)?.focus(); // keep your place so you can keep paging
    }));
  };
  const $ = (id) => document.getElementById(id);
  drawCal();

  /* Printing shows the last four weeks. Details that are closed print as nothing, so open those weeks first. */
  const openForPrint = () => $view.querySelectorAll("details.wk:not(.later)").forEach((d) => { d.open = true; });
  if (cleanup) cleanup(); // a redraw of this page (after Remove) must not leave the old listener behind
  window.addEventListener("beforeprint", openForPrint);
  cleanup = () => window.removeEventListener("beforeprint", openForPrint);
  /* iPhone home-screen apps can't always print (on some iOS versions window.print() does nothing and no print event fires),
     so when that happens, say so and point to Safari, where it works. */
  const standalone = () => navigator.standalone === true || (window.matchMedia && matchMedia("(display-mode: standalone)").matches);
  document.getElementById("print").onclick = () => {
    openForPrint();
    if (!standalone()) { window.print(); return; }
    let started = false;
    const saw = () => { started = true; };
    window.addEventListener("beforeprint", saw);
    window.print();
    setTimeout(() => {
      window.removeEventListener("beforeprint", saw);
      const box = document.getElementById("print-help");
      if (started || !box) return;
      const url = `${location.origin}/#/history`;
      box.innerHTML = `<div class="panel" role="status"><b>Printing doesn't work from the home-screen app</b>
        <p>Open PT Tracker in Safari instead, go to History and tap Print for your next visit. Here is the address to open:</p>
        <div class="inline-add"><input id="print-url" readonly value="${esc(url)}" aria-label="Address to open in Safari"><button class="small" id="print-copy">Copy</button></div>
        <p class="hint">Or take a screenshot of the weeks on this page.</p></div>`;
      document.getElementById("print-copy").onclick = () => {
        const input = document.getElementById("print-url");
        input.focus(); input.select(); input.setSelectionRange(0, url.length);
        let ok = false; try { ok = document.execCommand("copy"); } catch (_) { /* not allowed */ }
        toast(ok ? "Address copied." : "Press and hold the address, then tap Copy.");
      };
      box.scrollIntoView({ block: "nearest" });
    }, 900);
  };

  const showDay = (k) => {
    const root = document.getElementById("day-detail");
    if (!k) { root.innerHTML = ""; return; }
    const d = h.days[k];
    root.innerHTML = `<div class="section-head"><h2>${fmtDate(k)}</h2><span class="muted">${plural(d.exercises, "exercise")}, ${plural(d.sets, "set")}</span></div>
      <div class="rows">${d.items.map((r) => `<div class="item"><div class="body"><div class="title">${esc(r.name)}</div>
        <div class="muted">${plural(r.sets, "set")}${r.playlist ? ", from " + esc(r.playlist) : ""}</div>
        ${r.parts.length ? `<div class="chips">${r.parts.map((p) => `<span class="chip"><i class="swatch" style="background:${colorVar(p.color)}"></i>${esc(p.name)}</span>`).join("")}</div>` : ""}</div>
        <div class="tools"><button class="small danger" data-dl="${r.id}" aria-label="Remove ${esc(r.name)} from this day">Remove</button></div></div>`).join("")}</div>`;
    root.querySelectorAll("[data-dl]").forEach((b) => (b.onclick = async () => {
      if (confirm("Remove this entry from your history?")) { await api("DELETE", `/api/logs/${b.dataset.dl}`); if (seq === routeSeq) viewHistory(k); }
    }));
  };
  showDay(selected);
  $view.querySelectorAll("[data-day]").forEach((b) => (b.onclick = () => {
    $view.querySelectorAll(".daybtn.picked").forEach((c) => { c.classList.remove("picked"); c.setAttribute("aria-pressed", "false"); });
    b.classList.add("picked"); b.setAttribute("aria-pressed", "true");
    showDay(b.dataset.day);
  }));
}

/* ---------------- settings: your profile, weekly goal, everyone else (admin), body parts, export and import, about ---------------- */
async function viewSettings() {
  const seq = routeSeq;
  let [me, people, bp] = await Promise.all([api("GET", "/api/me"), api("GET", "/api/profiles"), api("GET", "/api/body_parts")]);
  if (seq !== routeSeq) return;
  if (!me.profile) { profile = null; showPicker(); return; } // signed out elsewhere (a password change on another device)
  profile = me.profile; profileCount = me.profile_count; drawWho();
  const admin = profile.is_admin;
  const reopen = () => { if (seq === routeSeq) viewSettings(); };
  /* Run a change, tell the person how it went, and redraw the page with the new state. */
  const act = async (request, done) => {
    try { await request; toast(done); reopen(); } catch (err) { if (!err.needsLogin) toast(explain(err)); }
  };
  const others = people.filter((p) => p.id !== profile.id);
  const kind = (p) => [p.is_admin ? "Admin" : "", p.has_password ? "password on" : "no password"].filter(Boolean).join(", ");

  const passwordPanel = profile.has_password ? `
      <form class="panel" id="pw-change" novalidate>
        <h3 style="margin-top:0">Password</h3>
        <div class="field"><label for="pw-cur">Current password</label><input id="pw-cur" type="password" autocomplete="current-password"></div>
        <div class="field"><label for="pw-new">New password</label><input id="pw-new" type="password" autocomplete="new-password"></div>
        <p class="hint">At least 4 characters. Changing it signs you out on your other devices.</p>
        <div class="actions" style="margin-top:0"><button class="primary" type="submit">Change password</button>
          <button type="button" class="danger" id="pw-remove">Remove password</button></div></form>`
    : `
      <form class="panel" id="pw-add" novalidate>
        <h3 style="margin-top:0">Add a password</h3>
        <p class="hint" style="margin-top:0">Optional. Without one, anyone who can open PT Tracker can pick your profile and see your history.</p>
        <div class="field"><label for="pw-new">Password</label><input id="pw-new" type="password" autocomplete="new-password"></div>
        <div class="field"><label for="pw-again">Type it again</label><input id="pw-again" type="password" autocomplete="new-password"></div>
        <div class="actions" style="margin-top:0"><button class="primary" type="submit">Add password</button></div></form>`;

  const openAdmin = admin && !profile.has_password && multi()
    ? `<div class="panel" role="note"><b>Your profile has no password</b>
        <p>As an admin you can download everyone's history and reset anyone's password, so anyone who taps your name can too. Add a password below to keep that to yourself.</p></div>` : "";
  const adminPanel = !admin ? "" : `
      <div class="section-head"><h2>Everyone</h2></div>
      <p class="muted" style="margin-top:-.4rem">Admins can add and remove profiles, back up and restore, rename or delete body parts, and change exercises and playlists that other people shared.</p>
      ${others.length ? `<div class="rows">${others.map((p) => `
        <details class="person" data-id="${p.id}"><summary>${avatar(p, "sm")}<span class="pname">${esc(p.name)}</span><span class="muted">${esc(kind(p))}</span></summary>
          <div class="person-body">
            <div class="field"><label for="np-${p.id}">${p.has_password ? "Set a new password" : "Set a password"}</label>
              <div class="inline-add" style="margin-top:0"><input id="np-${p.id}" type="password" autocomplete="new-password" data-pw>
                <button class="small" data-setpw>Set</button></div></div>
            <div class="actions" style="margin-top:0">
              ${p.has_password ? '<button class="small" data-rmpw>Remove password</button>' : ""}
              <button class="small" data-admin="${p.is_admin ? 0 : 1}">${p.is_admin ? "Make not an admin" : "Make an admin"}</button>
              <button class="small danger" data-delete>Delete profile</button></div></div></details>`).join("")}</div>` : '<p class="empty">Nobody else yet.</p>'}
      <form class="panel" id="add-person" style="margin-top:1.2rem" novalidate>
        <h3 style="margin-top:0">Add a profile</h3>
        <div class="field"><label for="ap-name">Name</label><input id="ap-name" maxlength="40" autocomplete="off"></div>
        <div class="field"><label for="ap-pw">Password (optional)</label><input id="ap-pw" type="password" autocomplete="new-password"></div>
        <p class="hint">They will see the exercises and playlists that are shared now, which is everything unless someone marked it Only me. History and weekly goals stay separate.</p>
        <label class="check-line"><input type="checkbox" id="ap-admin"> Make this person an admin</label>
        <div class="actions" style="margin-top:0"><button class="primary" type="submit">Add profile</button></div></form>`;

  const exportPanel = `
      <div class="section-head"><h2>Export and import</h2></div>
      <p class="muted" style="margin-top:-.4rem">Your own history as a file for a spreadsheet.</p>
      <a class="btn" href="/api/export/history.csv" download>Download history (CSV)</a>
      ${admin ? `<h3>Backup</h3>
      <p class="muted" style="margin-top:0">The backup file holds everything: exercises, playlists, body parts, profiles and history. Keep a copy somewhere safe.</p>
      <a class="btn" href="/api/export/backup.db" download>Download backup file</a>
      <h3>Restore from a backup file</h3>
      <p>Restoring replaces everything in the app with what's in the file. Your current data is saved first, so you can undo it under Earlier versions. Everyone is signed out afterwards.</p>
      <div class="field"><label for="restore-file">Backup file (pt.db)</label>
        <input id="restore-file" type="file" accept=".db,application/vnd.sqlite3,application/octet-stream"></div>
      <button id="restore-btn">Restore from file</button>
      <p id="restore-msg" role="status"></p>
      <div id="restore-points"></div>` : '<p class="hint">Only an admin can download a backup or restore one.</p>'}`;

  $view.innerHTML = `
    <h1>Settings</h1>
    <div class="section-head"><h2>Your profile</h2></div>
    <div class="who-line">${avatar(profile, "lg")}<div><div class="who-title">${esc(profile.name)}</div><div class="muted">${esc(kind(profile))}</div></div></div>
    <form class="panel" id="rename" style="margin-top:1.4rem" novalidate>
      <div class="field"><label for="pf-name">Name</label><input id="pf-name" value="${esc(profile.name)}" maxlength="40" autocomplete="off"></div>
      <div class="actions" style="margin-top:0"><button class="primary" type="submit">Save name</button></div></form>
    ${openAdmin}
    ${passwordPanel}
    ${multi() ? '<div class="actions" style="margin-top:0"><button id="switch">Switch profile</button><button class="quiet" id="signout">Sign out</button></div>'
      : profile.has_password ? '<div class="actions" style="margin-top:0"><button class="quiet" id="signout">Sign out</button></div>' : ""}
    <div class="section-head"><h2>Weekly goal</h2></div>
    <form class="panel" id="goal-form" novalidate>
      <div class="field"><label for="goal-n">Days a week you want to train (1 to 7)</label>
        <input id="goal-n" class="goal-input" type="number" inputmode="numeric" min="1" max="7" value="${esc(profile.weekly_goal)}"></div>
      <div class="actions" style="margin-top:0"><button class="primary" type="submit">Save goal</button></div></form>
    <div class="section-head"><h2>Workout screen</h2></div>
    <div class="panel">
      <label class="check-line" style="margin-bottom:.5rem"><input type="checkbox" id="keep-awake" ${keepAwakeOn() ? "checked" : ""}> Keep the screen on during a workout</label>
      <p class="hint" id="keep-awake-hint" style="margin:0"></p></div>
    ${adminPanel}
    <div id="parts-manager"></div>
    ${exportPanel}
    <div class="section-head"><h2>About</h2></div>
    <p class="muted" id="app-version" style="margin-top:0"></p>
    <p class="muted">PT Tracker only keeps track of your exercises. It is not medical advice. Check with your doctor or physical therapist before starting any exercise program, and stop if something hurts.</p>`;
  api("GET", "/api/version").then((v) => { const el = document.getElementById("app-version"); if (el) el.textContent = `PT Tracker ${v.version}`; }, () => {});

  const $ = (id) => document.getElementById(id);
  const put = (id, body) => api("PUT", `/api/profiles/${id}`, body);
  const awakeHint = () => {
    $("keep-awake-hint").textContent = wakeLockAvailable()
      ? "Uses your browser's screen-on feature. It applies from the next workout you start, on this phone only."
      : "This page isn't on HTTPS, so your browser's screen-on feature isn't available. With this on, PT Tracker plays a tiny silent video while you work out, which many iPhones treat as a reason to stay awake. It may not work on every phone, and it can pause a podcast or music you have playing. It applies from the next workout you start, on this phone only.";
  };
  awakeHint();
  $("keep-awake").onchange = (ev) => { setKeepAwake(ev.target.checked); toast(ev.target.checked ? "The screen will stay on during your next workout." : "The screen will dim as usual during workouts."); };
  $("rename").onsubmit = (ev) => { ev.preventDefault(); act(put(profile.id, { name: $("pf-name").value }), "Name saved."); };
  if ($("pw-change")) {
    $("pw-change").onsubmit = (ev) => {
      ev.preventDefault();
      if (!$("pw-new").value) return toast("Type the new password first.");
      act(put(profile.id, { current_password: $("pw-cur").value, new_password: $("pw-new").value }), "Password changed. Your other devices are signed out.");
    };
    $("pw-remove").onclick = () => {
      if (!$("pw-cur").value) return toast("Type your current password first, then tap Remove password.");
      if (confirm("Remove your password? Anyone who can open PT Tracker will be able to open your profile.")) act(put(profile.id, { current_password: $("pw-cur").value, remove_password: true }), "Password removed.");
    };
  } else {
    $("pw-add").onsubmit = (ev) => {
      ev.preventDefault();
      if (!$("pw-new").value) return toast("Type a password first.");
      if ($("pw-new").value !== $("pw-again").value) return toast("The two passwords don't match.");
      act(put(profile.id, { new_password: $("pw-new").value }), "Password added.");
    };
  }
  if ($("switch")) $("switch").onclick = () => showPicker();
  if ($("signout")) $("signout").onclick = () => signOut();

  $("goal-form").onsubmit = async (ev) => {
    ev.preventDefault();
    const raw = $("goal-n").value.trim(), n = Number(raw);
    if (!raw || !Number.isInteger(n) || n < 1 || n > 7) return toast("Enter a whole number from 1 to 7.");
    try { await api("PUT", "/api/settings", { weekly_goal: n }); profile.weekly_goal = n; toast("Goal saved."); }
    catch (err) { if (!err.needsLogin) toast(explain(err)); }
  };

  $view.querySelectorAll("details.person").forEach((row) => {
    const id = row.dataset.id, who = others.find((p) => p.id == id);
    row.querySelector("[data-setpw]").onclick = (ev) => {
      ev.preventDefault();
      const pw = row.querySelector("[data-pw]").value;
      if (!pw) return toast("Type a password first.");
      act(put(id, { new_password: pw }), `Password set for ${who.name}. They are signed out everywhere.`);
    };
    row.querySelector("[data-rmpw]")?.addEventListener("click", () => act(put(id, { remove_password: true }), `Password removed for ${who.name}.`));
    row.querySelector("[data-admin]").onclick = (ev) => act(put(id, { is_admin: ev.currentTarget.dataset.admin === "1" }), "Saved.");
    row.querySelector("[data-delete]").onclick = () => {
      if (confirm(`Delete ${who.name}?\n\nTheir history, goal, and any exercises and playlists only they can see are deleted. Anything they shared stays for everyone.`)) {
        act(api("DELETE", `/api/profiles/${id}`), `${who.name} was deleted.`);
      }
    };
  });
  if ($("add-person")) {
    $("add-person").onsubmit = async (ev) => {
      ev.preventDefault();
      const go = $("add-person").querySelector("button[type=submit]");
      if (go.disabled) return; // a second tap while the first is being saved would add the same name twice
      const name = $("ap-name").value.trim();
      if (!name) return toast("Enter a name for the profile.");
      go.disabled = true;
      await act(api("POST", "/api/profiles", { name, password: $("ap-pw").value || undefined, is_admin: $("ap-admin").checked }), `${name} was added.`);
      go.disabled = false;
    };
  }

  /* A restore also brings back the profiles and passwords as they were in the backup, so say so before it happens. */
  const passwordNote = (sm) => `\n\nProfiles and passwords go back to what they were in the backup, and everyone is signed out.${
    sm.password_profiles === 0 ? " This one has no passwords, so afterwards anyone who can open PT Tracker can sign in as an admin." : ""}`;
  /* restore: pick a file, show what is in it, confirm, then replace everything */
  const bindRestore = () => {
    const msg = document.getElementById("restore-msg");
    document.getElementById("restore-btn").onclick = async () => {
      const file = document.getElementById("restore-file").files[0];
      const say = (text, isError) => { msg.className = isError ? "error" : "muted"; msg.textContent = text; };
      if (!file) return say("Choose a backup file first.", true);
      const post = async (url) => {
        const fd = new FormData(); fd.append("file", file);
        const res = await fetch(url, { method: "POST", body: fd });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body.error || "The restore didn't work. Try again.");
        return body;
      };
      try {
        say("Checking the file...");
        const info = await post("/api/restore/inspect");
        if (!confirm(`Restore this backup?\n\nIt contains ${info.text}.\n\nThis replaces everything currently in the app. A copy of your current data is saved first.${passwordNote(info.summary)}`)) return say("");
        await post("/api/restore");
        say("Restored. Reloading...");
        setTimeout(() => { location.hash = "#/home"; location.reload(); }, 800);
      } catch (err) { say(err.message, true); }
    };
  };

  /* earlier versions: the copy saved just before each restore, so a restore can be undone from the phone */
  const when = (t) => new Date(t * 1000).toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const loadPoints = async () => {
    const root = document.getElementById("restore-points");
    let points = [];
    try { points = (await api("GET", "/api/restore/points")).points; } catch (_) { return; } // it's an extra; the page works without it
    if (seq !== routeSeq || !root.isConnected || !points.length) return;
    root.innerHTML = `<h3>Earlier versions</h3>
      <p class="muted">Every restore, and every deleted profile, first saves what was in the app. Go back to one of those copies if that wasn't what you wanted.</p>
      <div class="rows">${points.map((p) => `<div class="item"><div class="body"><div class="title">Your data on ${esc(when(p.saved_at))}</div>
        <div class="muted">${esc(p.text)}</div></div>
        <div class="tools"><button class="small" data-point="${esc(p.name)}">Go back to this</button></div></div>`).join("")}</div>`;
    root.querySelectorAll("[data-point]").forEach((b) => (b.onclick = async () => {
      const p = points.find((x) => x.name === b.dataset.point), msg = document.getElementById("restore-msg");
      if (!confirm(`Go back to your data from ${when(p.saved_at)}?\n\nIt contains ${p.text}.\n\nThis replaces everything currently in the app. A copy of your current data is saved first.${passwordNote(p.summary)}`)) return;
      b.disabled = true;
      try {
        await api("POST", "/api/restore/point", { name: p.name });
        msg.className = "muted"; msg.textContent = "Restored. Reloading...";
        setTimeout(() => { location.hash = "#/home"; location.reload(); }, 800);
      } catch (err) { b.disabled = false; msg.className = "error"; msg.textContent = explain(err); }
    }));
  };

  /* body parts manager: add, rename, recolor, delete */
  const drawParts = () => {
    const root = document.getElementById("parts-manager");
    const colorOptions = (sel) => bp.colors.map((c) => `<option value="${c}" ${c === sel ? "selected" : ""}>${c[0].toUpperCase() + c.slice(1)}</option>`).join("");
    root.innerHTML = `
      <div class="section-head"><h2>Body parts</h2></div>
      <p class="muted" style="margin-top:-.4rem">Tag exercises with body parts. History uses these colors so you can see arm days, leg days and combos at a glance.</p>
      <div id="parts-error" class="error" role="alert"></div>
      ${admin ? "" : '<p class="hint" style="margin:0 0 .6rem">Anyone can add a body part. Only an admin can rename, recolor or delete them.</p>'}
      <div class="rows">${bp.parts.map((p) => (admin ? `
        <div class="part-row" data-id="${p.id}"><i class="swatch" style="background:${colorVar(p.color)}"></i>
          <input value="${esc(p.name)}" aria-label="Body part name" data-name>
          <select aria-label="Color for ${esc(p.name)}" data-color>${colorOptions(p.color)}</select>
          <button class="small" data-save>Save</button>
          <button class="small danger" data-remove aria-label="Delete ${esc(p.name)}">Delete</button></div>`
        : `<div class="part-row"><i class="swatch" style="background:${colorVar(p.color)}"></i><span>${esc(p.name)}</span></div>`)).join("")}</div>
      <div class="part-row"><i class="swatch" style="background:var(--line)"></i>
        <input id="np-name" placeholder="New body part" aria-label="New body part name">
        <select id="np-color" aria-label="Color for new body part">${colorOptions(bp.colors.find((c) => !bp.parts.some((p) => p.color === c)) || "blue")}</select>
        <button class="small primary" id="np-add">Add</button></div>`;
    const fail = (err) => { document.getElementById("parts-error").textContent = err.message; };
    const refresh = async () => { bp = await api("GET", "/api/body_parts"); if (seq === routeSeq) drawParts(); };
    root.querySelectorAll(".part-row[data-id]").forEach((row) => {
      const id = row.dataset.id;
      row.querySelector("[data-save]").onclick = () => api("PUT", `/api/body_parts/${id}`, { name: row.querySelector("[data-name]").value, color: row.querySelector("[data-color]").value }).then(refresh, fail);
      row.querySelector("[data-remove]").onclick = () => {
        const p = bp.parts.find((x) => x.id == id);
        const msg = p.exercise_count ? `Remove "${p.name}" from ${plural(p.exercise_count, "exercise")} and delete it? Past history keeps it.` : `Delete "${p.name}"?`;
        if (confirm(msg)) api("DELETE", `/api/body_parts/${id}`).then(refresh, fail);
      };
    });
    document.getElementById("np-add").onclick = () => {
      const name = document.getElementById("np-name").value.trim();
      if (!name) return fail(new Error("Enter a name for the body part."));
      api("POST", "/api/body_parts", { name, color: document.getElementById("np-color").value }).then(refresh, fail);
    };
  };

  if (admin) { bindRestore(); loadPoints(); }
  drawParts();
}

/* ---------------- workout runner ----------------
   Steps: for each exercise a "next" screen, then its runs. A run is one set (or one side of a set).
   Timed runs get a REST_SECONDS rest before the next run of the same exercise. */
let runner = null;
/* Each playlist is a sheet of its own coloured paper. Going by id keeps a playlist's colour when others come and go. */
const PAPERS = ["pink", "green", "blue"];
const paperOf = (p) => PAPERS[p.id % PAPERS.length];
/* Ticks drawn in pen: three slightly different strokes, so a row of them doesn't look stamped. */
const TICK_PATHS = ["M4 17c4 2 6 6 8 10C15 17 21 9 29 3", "M5 15c3 3 6 7 7 12C16 16 22 8 30 5", "M3 16c5 1 7 6 9 10C14 18 19 10 27 2"];
const tickSvg = (i) => `<svg class="tick" viewBox="0 0 32 32" aria-hidden="true"><path d="${TICK_PATHS[i % TICK_PATHS.length]}"/></svg>`;
/* An exercise you skipped gets a pen X in its box, not a tick. */
const X_PATHS = ["M6 6C12 11 20 21 26 26M26 5C20 12 12 20 6 27", "M5 7C11 11 19 20 27 25M27 6C21 11 13 21 5 26", "M6 5C12 12 20 20 26 27M26 6C19 11 13 20 6 26"];
const xSvg = (i) => `<svg class="tick cross" viewBox="0 0 32 32" aria-hidden="true"><path d="${X_PATHS[i % X_PATHS.length]}"/></svg>`;
function buildSteps(items) {
  const steps = [];
  items.forEach((ex, exIdx) => {
    steps.push({ kind: "next", exIdx });
    const dur = timerSeconds(ex), sets = ex.sets || 1, sides = sidesOf(ex);
    const runs = [];
    for (let s = 1; s <= sets; s++) sides.forEach((side) => runs.push({ set: s, sets, side }));
    runs.forEach((r, i) => {
      steps.push({ kind: "work", exIdx, dur, reps: holdReps(ex), ...r });
      if (dur > 0 && i < runs.length - 1) steps.push({ kind: "rest", exIdx, dur: REST_SECONDS, upcoming: runs[i + 1] });
    });
  });
  return steps;
}
async function viewRun(id) {
  const seq = routeSeq;
  const [playlists, bp] = await Promise.all([api("GET", "/api/playlists"), api("GET", "/api/body_parts")]);
  if (seq !== routeSeq) return; // never start a workout screen the person already left
  const p = playlists.find((x) => x.id == id);
  if (!p || !p.items.length) { delete document.body.dataset.paper; $view.innerHTML = '<p class="empty">This playlist is empty or missing. <a href="#/playlists">Go to playlists</a></p>'; return; }
  const R = (runner = {
    p, steps: buildSteps(p.items), i: 0, endAt: 0, remMs: 0, paused: false, started: false,
    runsDone: p.items.map(() => 0), lastBeep: null, rep: 1, timer: null, finished: false, finishing: false,
    workoutId: uuid(), date: ymd(new Date()), skipped: new Set(),
  });
  document.body.classList.add("running");
  document.body.dataset.paper = paperOf(p);
  sheetChoice = p.id; sheetChoiceFor = profile.id; // Today leads with the playlist you started last
  cleanup = () => { clearInterval(R.timer); unlockScreen(); releaseAudio(); runner = null; delete document.body.dataset.paper; };

  const cur = () => R.steps[R.i];
  const remainingSec = () => Math.max(0, Math.ceil((R.paused ? R.remMs : R.endAt - Date.now()) / 1000));

  const workoutRecord = () => ({
    id: R.workoutId, date: R.date, playlist_name: p.name, profile: profile.id,
    entries: p.items
      .map((e, i) => ({ exercise_id: e.id, sets_done: Math.ceil(R.runsDone[i] / sidesOf(e).length) }))
      .filter((e) => e.sets_done > 0),
    skipped: [...R.skipped].map((i) => p.items[i].id), // Today draws an X in these boxes
  });
  const persist = () => { const w = workoutRecord(); if (w.entries.length) upsertPending(w); };
  // The tab bar stays hidden while saving: the second tap of a double tap on "Skip exercise" lands where a tab would be.
  const savingScreen = () => { document.body.classList.add("saving"); $view.innerHTML = '<p class="empty" role="status">Saving your workout...</p>'; };

  const showDone = (early, w, h, skipped = 0) => {
    document.body.classList.remove("saving");
    const totalSets = w.entries.reduce((a, e) => a + e.sets_done, 0);
    if (w.entries.length) { beep(660, 150); setTimeout(() => beep(880, 150), 180); setTimeout(() => beep(1100, 300), 360); }
    $view.innerHTML = `<div class="done-screen">
      <p class="date-line">${esc(p.name)}</p>
      <h1>${!w.entries.length ? "Nothing logged" : early ? "Workout saved" : "Workout done"}</h1>
      <p>${w.entries.length ? `${plural(w.entries.length - skipped, "exercise")} and ${plural(totalSets, "set")} logged.` : "You didn't finish any sets, so nothing was logged."}
        ${skipped ? ` ${plural(skipped, "exercise")} couldn't be saved because ${skipped === 1 ? "it is" : "they are"} no longer visible to you.` : ""}
        ${h && h.streak ? ` That makes ${plural(h.streak, "day")} running, and ${h.week_days.length} of ${plural(h.weekly_goal, "day")} toward this week's goal.` : ""}</p>
      <div class="actions"><a class="btn primary" href="#/home">Back to today</a><a class="btn" href="#/history">See history</a></div></div>`;
  };
  const showSaveError = (early, why) => {
    document.body.classList.remove("saving");
    $view.innerHTML = `<div class="done-screen"><h1>Couldn't save your workout</h1>
      <p>${why ? esc(why) + " " : "Check your connection. "}Your sets are kept on this phone, so nothing is lost. Try again now, or go back and save it from the Today page later.</p>
      <div class="actions"><button class="primary" id="retry">Try again</button><a class="btn" href="#/home">Back to today</a></div></div>`;
    document.getElementById("retry").onclick = (ev) => { ev.currentTarget.disabled = true; savingScreen(); attemptSave(early); };
  };
  /* Safe to call again after a failure: the server ignores a workout id it has already saved. */
  const attemptSave = async (early) => {
    const w = workoutRecord();
    let skipped = 0;
    try {
      if (w.entries.length || w.skipped.length) { upsertPending(w); skipped = (await postWorkout(w)).skipped || 0; }
      removePending(w.id);
    } catch (err) { if (runner === R && !err.needsLogin) showSaveError(early, err.info && err.info.wrong_profile ? err.message : ""); return; }
    let h = null;
    try { h = await api("GET", `/api/history?today=${ymd(new Date())}`); } catch (_) { /* the summary is optional */ }
    if (runner === R) showDone(early, w, h, skipped); // not if they left the page while it saved
  };
  const finish = async (early) => {
    if (R.finishing) return; // a double tap, or the timer and a button at once
    R.finishing = R.finished = true;
    clearInterval(R.timer); unlockScreen(); releaseAudio(); setPhase(null);
    document.body.classList.remove("running");
    savingScreen(); // the buttons disappear immediately
    await attemptSave(early);
  };

  const go = (n) => {
    R.i = n;
    if (R.i >= R.steps.length) return finish(false);
    const s = cur();
    R.lastBeep = null; R.paused = false; R.rep = 1;
    if (s.dur > 0) R.endAt = Date.now() + s.dur * 1000;
    draw();
  };
  const completeStep = () => {
    const s = cur();
    if (s.kind === "work") { R.runsDone[s.exIdx]++; persist(); }
    go(R.i + 1);
  };
  const skipExercise = () => {
    const here = cur().exIdx;
    R.skipped.add(here); // its box gets an X, not a tick
    const j = R.steps.findIndex((s, idx) => idx > R.i && s.kind === "next" && s.exIdx > here);
    j === -1 ? finish(false) : go(j);
  };
  const tick = () => {
    if (R.paused || R.finished) return;
    const s = cur();
    if (!s || !(s.dur > 0) || s.kind === "next") return;
    const now = Date.now(), reps = s.kind === "work" ? s.reps || 1 : 1;
    // Each rep of a hold is its own countdown. Count from the old deadline (no drift), and catch up
    // if the phone was asleep for a few reps.
    let crossed = false;
    while (now >= R.endAt && R.rep < reps) { R.rep++; R.endAt += s.dur * 1000; crossed = true; }
    if (now >= R.endAt) { endBeep(); return completeStep(); }
    if (crossed) {
      beep(660, 120, 0.25); R.lastBeep = null; R.remaining = -1;
      const rl = document.getElementById("repline");
      if (rl) rl.textContent = `Rep ${R.rep} of ${reps}`;
    }
    const left = remainingSec();
    if (left !== R.remaining) {
      R.remaining = left;
      if (left > 0 && left <= 3 && R.rep === reps && R.lastBeep !== left) { R.lastBeep = left; beep(700, 80, 0.2); }
      paintClock(left, s.kind === "rest");
    }
  };
  R.tick = tick;

  /* The top of every screen: which exercise this is, and a row of boxes ticked in pen for the ones you have done.
     Past eight exercises the boxes would not fit beside the words, so it becomes a thin bar. */
  const segments = () => {
    const now = cur().exIdx, n = p.items.length;
    const label = `<span>Exercise ${now + 1} of ${n}</span>`;
    if (n > 8) return `<div class="prog">${label}<div class="segs" aria-hidden="true">${p.items.map((_, i) => `<span class="seg ${R.skipped.has(i) ? "skipped" : i < now ? "done" : i === now ? "now" : ""}"></span>`).join("")}</div></div>`;
    return `<div class="prog">${label}<ol class="ticks" aria-hidden="true">${p.items.map((_, i) => `<li class="box${i === now ? " on" : ""}">${i < now ? (R.skipped.has(i) ? xSvg(i) : tickSvg(i)) : ""}</li>`).join("")}</ol></div>`;
  };
  /* Sets as boxes, ticked as you finish them. The screen-reader label says where you are in words. */
  const setsRow = (s) => {
    if (!(s.sets > 1)) return "";
    const boxes = Array.from({ length: s.sets }, (_, i) => {
      const n = i + 1;
      return `<li${n === s.set ? ' class="on" aria-current="step"' : ""}><span class="box">${n < s.set ? tickSvg(i) : ""}</span>${s.sets <= 4 ? `Set ${n}` : n}</li>`;
    }).join("");
    return `<ol class="sets" aria-label="Set ${s.set} of ${s.sets}">${boxes}</ol>`;
  };
  const unitText = (secs, rest) => (R.paused ? "paused" : secs >= 60 ? (rest ? "of rest" : "to go") : `${secs === 1 ? "second" : "seconds"} ${rest ? "of rest" : "to go"}`);
  const clockHtml = (secs, rest) => {
    const t = fmtClock(secs);
    return `<div class="readout"><div class="clock" id="clock" role="timer" style="--chars:${clockChars(t)}"${t.includes(":") ? " data-m" : ""}>${t}</div><div class="unit" id="unit">${unitText(secs, rest)}</div></div>`;
  };
  const paintClock = (secs, rest) => {
    const el = document.getElementById("clock");
    if (!el) return;
    const t = fmtClock(secs);
    el.textContent = t; el.style.setProperty("--chars", clockChars(t)); el.toggleAttribute("data-m", t.includes(":"));
    const u = document.getElementById("unit");
    if (u) u.textContent = unitText(secs, rest);
  };
  const noteHtml = (ex) => (ex.notes ? `<div class="note">${esc(ex.notes)}</div>` : "");
  const endBtn = '<button id="quit"><span>End workout</span></button>';
  /* The big button is in the same place on every screen, so on a double tap the second tap lands on the next screen's button
     (Start, then Done; Done twice; Skip twice). A tap that comes right after the last one is ignored. (PT_TAP_GUARD_MS: tests set it to 0.) */
  let lastTap = -Infinity;
  const oneTap = (fn) => (ev) => {
    if (ev.timeStamp - lastTap < (window.PT_TAP_GUARD_MS ?? 350)) return;
    lastTap = ev.timeStamp;
    fn(ev);
  };
  const bindCommon = () => {
    document.getElementById("quit")?.addEventListener("click", oneTap(() => { if (confirm("End the workout now? Sets you've finished will be saved.")) finish(true); }));
    document.getElementById("skipex")?.addEventListener("click", oneTap(skipExercise));
  };

  const drawNext = (s) => {
    const ex = p.items[s.exIdx];
    setPhase("ready");
    const first = s.exIdx === 0;
    const warn = first && keepAwakeSetting() == null && !wakeLockAvailable()
      ? '<p class="hint-line">This page can\'t keep your screen on by itself. Turn on "Keep the screen on" in Settings, or set Auto-Lock to Never while you work out.</p>' : "";
    $view.innerHTML = `<div class="runner ready">
      <div class="info">
        ${segments()}
        <p class="kicker">${first ? esc(p.name) + ". " : ""}Next</p>
        <h1 class="name">${esc(ex.name)}</h1>
        <p class="facts">${esc(exSummary(ex))}</p>
        ${noteHtml(ex)}
        ${partChips(ex.parts, bp.parts).replace(/class="chip"/g, 'class="chip" style="color:inherit;opacity:.85"')}
        ${warn}
      </div>
      <div class="controls"><button class="solid wide" id="go"><span>Start</span></button>
        <button id="skipex"><span>Skip exercise</span></button>
        ${first ? '<a class="btn" href="#/home"><span>Not now</span></a>' : endBtn}</div></div>`;
    document.getElementById("go").onclick = oneTap(() => {
      if (!R.started) { R.started = true; R.date = ymd(new Date()); unlockAudio(); lockScreen(); R.timer = setInterval(tick, 250); }
      else resumeAudio();
      go(R.i + 1);
    });
    bindCommon();
  };

  const drawWork = (s) => {
    const ex = p.items[s.exIdx], k = kindOf(ex);
    setPhase("work");
    const facts = [(k === "duration" || (k === "hold" && s.reps <= 1)) && ex.reps != null ? `${repsText(ex)} reps` : "", weightText(ex)].filter(Boolean).join(", ");
    let centre, primary;
    if (s.dur > 0) {
      R.remaining = remainingSec();
      centre = clockHtml(R.remaining, false);
      primary = `<button class="solid wide" id="pause"><span>${R.paused ? "Resume" : "Pause"}</span></button>`;
    } else if (k === "reps") {
      const shown = repsText(ex);
      centre = `<div class="readout"><div class="target" style="--chars:${shown.length}">${esc(shown)}</div>
        <div class="unit">${ex.reps === 1 && !ex.reps_max ? "rep" : "reps"}${weightText(ex) ? ", " + esc(weightText(ex)) : ""}</div></div>`;
      primary = '<button class="solid wide" id="done"><span>Done with set</span></button>';
    } else {
      centre = '<div class="readout"></div>';
      primary = '<button class="solid wide" id="done"><span>Done</span></button>';
    }
    $view.innerHTML = `<div class="runner">
      <div class="info">
        ${segments()}
        <h1 class="name">${esc(ex.name)}</h1>
        ${s.side ? `<p class="side">${s.side}</p>` : ""}
        ${s.reps > 1 ? `<p class="repline" id="repline">Rep ${R.rep} of ${s.reps}</p>` : ""}
      </div>
      ${centre}
      <div class="mid">${setsRow(s)}${facts && k !== "reps" ? `<p class="facts">${esc(facts)}</p>` : ""}${noteHtml(ex)}</div>
      <div class="controls">${primary}<button id="skipex"><span>Skip exercise</span></button>${endBtn}</div></div>`;
    document.getElementById("done")?.addEventListener("click", oneTap(completeStep));
    document.getElementById("pause")?.addEventListener("click", oneTap(togglePause));
    bindCommon();
  };

  const drawRest = (s) => {
    const ex = p.items[s.exIdx], u = s.upcoming;
    setPhase("rest");
    R.remaining = remainingSec();
    const switching = u.side === "Right side"; // left just finished, same set
    const upText = [u.side, u.sets > 1 ? `set ${u.set} of ${u.sets}` : ""].filter(Boolean).join(", ");
    $view.innerHTML = `<div class="runner">
      <div class="info">
        ${segments()}
        <h1 class="rest-h">Rest</h1>
        <p class="rest-sub">${switching ? "Switch sides" : "Catch your breath"}</p>
      </div>
      ${clockHtml(R.remaining, true)}
      <div class="mid"><div class="next">Next<b>${esc(ex.name)}</b>${esc(upText)}</div></div>
      <div class="controls"><button class="solid wide" id="pause"><span>${R.paused ? "Resume" : "Pause"}</span></button>
        <button id="skiprest"><span>Skip rest</span></button>${endBtn}</div></div>`;
    document.getElementById("pause").onclick = oneTap(togglePause);
    document.getElementById("skiprest").onclick = oneTap(completeStep);
    bindCommon();
  };

  const togglePause = () => {
    if (R.paused) { R.endAt = Date.now() + R.remMs; R.paused = false; }
    else { R.remMs = Math.max(0, R.endAt - Date.now()); R.paused = true; }
    draw();
    document.body.classList.toggle("phase-paused", R.paused);
  };

  const draw = () => {
    if (R.finished) return;
    const s = cur();
    if (s.kind === "next") return drawNext(s);
    if (s.kind === "rest") return drawRest(s);
    return drawWork(s);
  };
  draw();
}
