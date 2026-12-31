"""Checks the Proxmox one-line installer scripts (ct/pt-tracker.sh and install/pt-tracker-install.sh).
Run from the project root:  .venv/Scripts/python tests/test_installer.py [--release]

This cannot run the scripts for real, because that needs a Proxmox host. It checks the mistakes that break them in practice:
the file naming the engine derives, repo names that disagree, paths that don't match the service file, and the order of the
install and update steps (with every outside command replaced by a stub that records the call).
--release also fails while the OWNER/REPO placeholder is still in the scripts."""
import os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CT = os.path.join(ROOT, "ct", "pt-tracker.sh")
INSTALL = os.path.join(ROOT, "install", "pt-tracker-install.sh")
UNIT = os.path.join(ROOT, "deploy", "pt-tracker.service")
RELEASE = "--release" in sys.argv
GIT_BASH = next((b for b in ("C:/Program Files/Git/bin/bash.exe", "/bin/bash", "bash") if b == "bash" or os.path.exists(b)), "bash")
FWD = lambda path: path.replace("\\", "/")

failures = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: failures.append(msg)

def read(path):
    with open(path, "rb") as f: raw = f.read()
    return raw, raw.decode("utf-8")

ct_raw, ct = read(CT)
in_raw, inst = read(INSTALL)
unit_raw, unit = read(UNIT)

# ---- files and names
check(b"\r" not in ct_raw and b"\r" not in in_raw and b"\r" not in unit_raw, "scripts and unit file use LF line endings (a CR breaks bash on the host)")
app = re.search(r'^APP="([^"]+)"', ct, re.M).group(1)
nsapp = app.lower().replace(" ", "")
check(os.path.basename(CT) == nsapp + ".sh" and os.path.basename(INSTALL) == nsapp + "-install.sh",
      f'APP="{app}" gives NSAPP "{nsapp}", so the engine looks for ct/{nsapp}.sh and install/{nsapp}-install.sh')
check(ct.splitlines()[1].startswith('_CS_DEFAULT_URL="https://raw.githubusercontent.com/'),
      "ct line 2 sets _CS_DEFAULT_URL (without it the engine fetches the install script from community-scripts' repository)")
check("community-scripts/core" in ct and "core/build.func" in ct and "${COMMUNITY_SCRIPTS_CORE_URL:-" in ct,
      "ct bootstraps the community-scripts engine the standard way and lets COMMUNITY_SCRIPTS_CORE_URL override it")
check("source /dev/stdin <<<\"$FUNCTIONS_FILE_PATH\"" in inst, "install script loads the engine functions the standard way")

# ---- one repo name everywhere
repos = set()
repos.add(re.search(r'^_CS_DEFAULT_URL="https://raw\.githubusercontent\.com/([^/"]+/[^/"]+)/', ct, re.M).group(1))
for text in (ct, inst):
    repos.update(re.findall(r'(?:fetch_and_deploy_gh_release|check_for_gh_release) "pt-tracker" "([^"]+)"', text))
    repos.update(re.findall(r"^# Source: https://github\.com/(\S+)$", text, re.M))
check(len(repos) == 1, f"every repo reference agrees: {sorted(repos)}")
if RELEASE:
    check("OWNER/REPO" not in repos and "OWNER" not in ct + inst, "no OWNER/REPO placeholder left (--release)")
elif "OWNER/REPO" in repos:
    print("NOTE the OWNER/REPO placeholder is still in the scripts; run with --release before publishing")

# ---- agrees with the service file and the app
check("WorkingDirectory=/opt/pt-tracker/app" in unit, "service file runs from /opt/pt-tracker/app")
check(re.search(r'fetch_and_deploy_gh_release "pt-tracker" "[^"]+" "tarball"\s*$', inst, re.M) is not None,
      "release is fetched as a tarball with the default target, so the repository lands in /opt/pt-tracker")
check("/opt/pt-tracker/deploy/pt-tracker.service" in inst and os.path.exists(UNIT), "install copies the service file that exists in deploy/")
db = re.search(r"Environment=PT_DB=(\S+)", unit).group(1)
check(f"--db {db}" in ct, f"update backs up the same database the service uses ({db})")
check(os.path.exists(os.path.join(ROOT, "app", "backup.py")) and "/opt/pt-tracker/app/backup.py" in ct, "update uses app/backup.py, which exists")
port = re.search(r"--bind 0\.0\.0\.0:(\d+)", unit).group(1)
check(f"127.0.0.1:{port}/api/version" in inst and f"${{IP}}:{port}" in ct, f"scripts use the port the service listens on ({port})")
check('"/api/version"' in read(os.path.join(ROOT, "app", "app.py"))[1], "the health-check route /api/version exists in the app")
ga = read(os.path.join(ROOT, ".gitattributes"))[1]
ignored = {m.strip("/") for m in re.findall(r"^(\S+)\s+export-ignore", ga, re.M)}
check(not ({"app", "deploy"} & ignored), f"the release archive keeps app/ and deploy/ (export-ignored: {sorted(ignored)})")

# ---- syntax and lint
for path in (CT, INSTALL):
    p = subprocess.run([GIT_BASH, "-n", FWD(path)], capture_output=True, text=True)
    check(p.returncode == 0, f"bash -n {os.path.basename(path)} {p.stderr.strip()}")
sc = shutil.which("shellcheck")
if sc:
    for path in (CT, INSTALL):
        p = subprocess.run([sc, "-S", "error", "-s", "bash", path], capture_output=True, text=True)
        check(p.returncode == 0, f"shellcheck (errors only) {os.path.basename(path)} {p.stdout.strip()[:300]}")
else:
    print("NOTE shellcheck is not installed, skipped")

# ---- run the install script with every outside command stubbed
tmp = tempfile.mkdtemp()
STUBS = r'''
color(){ :; }; verb_ip6(){ :; }; catch_errors(){ :; }; network_check(){ :; }; header_info(){ :; }
check_container_storage(){ :; }; check_container_resources(){ :; }
setting_up_container(){ echo "setting_up_container" >> "$LOG"; }
update_os(){ echo "update_os" >> "$LOG"; }
msg_info(){ echo "msg_info $*" >> "$LOG"; }; msg_ok(){ echo "msg_ok $*" >> "$LOG"; }; msg_error(){ echo "msg_error $*" >> "$LOG"; }
fetch_and_deploy_gh_release(){ echo "fetch ${CLEAN_INSTALL:+clean }$*" >> "$LOG"; }
check_for_gh_release(){ echo "check_for_gh_release $*" >> "$LOG"; [ "${NEW_RELEASE:-1}" = 1 ]; }
motd_ssh(){ echo "motd_ssh" >> "$LOG"; }; customize(){ echo "customize" >> "$LOG"; }; cleanup_lxc(){ echo "cleanup_lxc" >> "$LOG"; }
apt(){ echo "apt $*" >> "$LOG"; }; cp(){ echo "cp $*" >> "$LOG"; }; mkdir(){ echo "mkdir $*" >> "$LOG"; }
systemctl(){ echo "systemctl $*" >> "$LOG"; }; journalctl(){ echo "journalctl $*" >> "$LOG"; }; sleep(){ :; }
python3(){ echo "python3 $*" >> "$LOG"; [ "${BACKUP_OK:-1}" = 1 ]; }
curl(){ echo "curl $*" >> "$LOG"; [ "${CURL_OK:-1}" = 1 ]; }
'''
def run_stubbed(script_args, **flags):
    log = os.path.join(tmp, "calls.log")
    open(log, "w").close()
    env = dict(os.environ, LOG=FWD(log), STD="", FUNCTIONS_FILE_PATH=STUBS, **{k: str(v) for k, v in flags.items()})
    p = subprocess.run([GIT_BASH, "-e", *script_args], capture_output=True, text=True, env=env)
    return p, [l.strip() for l in open(log, encoding="utf-8")]

def in_order(calls, *wanted):
    """True when each wanted prefix appears, in this order."""
    pos = -1
    for w in wanted:
        nxt = next((i for i, c in enumerate(calls) if i > pos and c.startswith(w)), None)
        if nxt is None: return False
        pos = nxt
    return True

p, calls = run_stubbed([FWD(INSTALL)])
check(p.returncode == 0, f"install script runs to the end with healthy stubs (exit {p.returncode}) {p.stderr.strip()[:200]}")
check(in_order(calls, "update_os", "apt install -y python3-flask gunicorn", "fetch pt-tracker", "cp /opt/pt-tracker/deploy/pt-tracker.service /etc/systemd/system/pt-tracker.service",
               "systemctl enable -q --now pt-tracker", "curl", "motd_ssh", "customize", "cleanup_lxc"),
      "install steps happen in order: update, packages, download, service file, start, health check, finish")
p, calls = run_stubbed([FWD(INSTALL)], CURL_OK=0)
check(p.returncode == 1 and any(c.startswith("msg_error PT Tracker did not start") for c in calls) and any(c.startswith("journalctl -u pt-tracker") for c in calls)
      and not any(c in ("motd_ssh", "customize", "cleanup_lxc") for c in calls),
      "if the app never answers, the install stops with exit 1, shows the service log, and does not finish the container")

# ---- run the update function from the ct script, with the paths pointed at a scratch folder
fn = re.search(r"^function update_script\(\) \{\n.*?^\}\n", ct, re.S | re.M).group(0)
scratch = FWD(os.path.join(tmp, "root")); os.makedirs(os.path.join(tmp, "root", "opt", "pt-tracker"))
fn = fn.replace("/opt/pt-tracker", f"{scratch}/opt/pt-tracker")
harness = os.path.join(tmp, "update.sh")
with open(harness, "w", newline="\n") as f:
    f.write('source /dev/stdin <<<"$FUNCTIONS_FILE_PATH"\nAPP="PT-Tracker"\n' + fn + "update_script\n")
p, calls = run_stubbed([FWD(harness)], NEW_RELEASE=1)
check(p.returncode == 0 and in_order(calls, "check_for_gh_release pt-tracker", "mkdir -p /root/pt-tracker-backups", "python3", "systemctl stop pt-tracker", "fetch clean pt-tracker",
                                     "cp", "systemctl daemon-reload", "systemctl start pt-tracker"),
      f"update, when a release is newer: copy the data, stop, replace the code cleanly, refresh the service file, start (exit {p.returncode})")
check(any("--db /var/lib/pt-tracker/pt.db --out /root/pt-tracker-backups/before-update-" in c for c in calls), "the pre-update copy goes to /root, outside the service's own folders")
p, calls = run_stubbed([FWD(harness)], NEW_RELEASE=1, BACKUP_OK=0)
check(p.returncode != 0 and not any(c.startswith("systemctl stop") for c in calls), "if the pre-update copy fails, the update stops before touching the running app")
p, calls = run_stubbed([FWD(harness)], NEW_RELEASE=0)
check(p.returncode == 0 and not any(c.startswith(("systemctl", "fetch", "python3")) for c in calls), "no newer release: nothing is stopped, downloaded or backed up")

print("\n" + ("ALL PASSED" if not failures else f"{len(failures)} FAILED"))
sys.exit(1 if failures else 0)
