# PT Tracker

A small physical therapy exercise tracker that you host yourself, in a Proxmox LXC container. You keep a list of exercises, group them into playlists, and the app walks you through a playlist with a timer. It logs what you did and shows your history by body part.

The point is privacy. Your exercises and history live in one SQLite file in a container you own. There is no cloud service, no sign-up and no analytics, and the app makes no requests to anything outside the container (the fonts are bundled).

I wanted a local, private exercise tracker for me and my physical therapist, to keep me accountable. I also built it as a demo project to learn how to use Claude Code.

> **Not medical advice. Not a lock.** PT Tracker keeps track of exercises. It doesn't tell you what to do, and the starter exercises are general defaults, not a prescription. Check with your doctor or physical therapist, and stop if something hurts. Profiles can have a password, but they don't have to, and a profile without one opens with a tap. Use it on your home network or over a VPN, and keep it off the open internet.

> **Home built, and the exercises are unverified.** I made this at home. I'm not a clinician, and I can't source or verify the starter exercises or vouch that they are correct or right for you. They were gathered from public health pages with help from an AI assistant, and the pages are listed in [docs/starter-exercises.md](docs/starter-exercises.md). That is also why the app has no pictures or videos of exercises: I couldn't stand behind them. Use what your own therapist gave you.

## Using it

It is built for a phone. Open it in the browser, then add it to your home screen and run workouts from there.

You see your therapist, who gives you exercises. You add them on the Exercises page, put them in a playlist, and run the playlist at home. Adding one starts with a question, "How do you do it?": count reps, hold each rep, a timed set, or just do it. The form then asks only for the numbers that go with your answer, with big - and + buttons, and a line under them sums it up ("3 sets of 12, each side. About 3 min."). On the list, tap an exercise to open it and log it as done, edit it or delete it.

The runner shows one exercise at a time with a timer. Timed sets and holds count down. There is a 15 second rest between timed sets and between left and right sides, and you can pause or skip. The number is big enough to read from a phone propped on the floor, and turning the phone on its side gives it the left half of the screen. Each playlist has its own paper colour, finished sets are ticked off, and rest is a gold page. An exercise you skip gets an X in its box at the top instead of a tick. It tries to keep the screen on while you work out (see the HTTPS note below).

The Today page is the playlist you used last, on its paper colour, with a big Start with the timer button. Under it is your week as seven boxes, your streak and a weekly goal you can change. A day you did something gets a tick in blue pen, and one exercise looks the same as ten. Each exercise on the playlist has a "Done today" box, so you can tick off something you did without the timer (untick it to take it back). If you skipped an exercise in the timer, its box shows an X until you do it. The other playlists sit below, and "Use this" swaps one onto the page. Tap a ticked day to open it in History.

History starts with a calendar for the month, Sunday to Saturday, with a solid circle on each day you worked out. Use the arrows to go back a month. Below it is one table for each week, with the exercises you did that week down the side and the days across, and a tick where you did it. If your routine changes from week to week, each week's table shows only what you did that week. "Print for your next visit" prints the last four weeks on plain white paper, with no buttons, so you can bring it to an appointment. Some iPhone versions can't print from the home-screen app. If yours can't, the page says so and shows the address to open in Safari, where it works.

The Settings tab has your profile and password, the weekly goal, the body parts, the history as a CSV file, and the version. An admin also finds the other profiles, backup and restore there.

A new install comes with 18 general starter exercises and 3 sample playlists, so you can try the runner straight away. Edit or delete them freely. Where they came from is in [docs/starter-exercises.md](docs/starter-exercises.md).

### Profiles

If you are the only user, you can ignore this. One profile with no password opens straight away, with no sign-in.

Add a second profile (Settings tab, "Add a profile") and each browser asks "Who's working out?" and you pick one. Each profile has its own history, weekly goal and CSV export. Exercises and playlists are either "Everyone" or "Only me". The person who made a shared one can change it, and so can an admin.

A password is optional. If you set one, it is stored as a salted scrypt hash. A browser that has signed in stays signed in for up to 400 days, and is signed out after 180 days without a visit. The browser keeps a cookie, and the database keeps only a hash of it. After 5 wrong passwords in a row that profile makes you wait 30 seconds, and the wait doubles with each further miss, up to 15 minutes. An admin can set a new password for someone who forgot theirs. Anyone who can reach the app can also keep a profile waiting by typing wrong passwords. The wait clears itself within 15 minutes, and people who are already signed in aren't affected.

The first profile is the admin. Only admins can add or delete profiles, download or restore backups, and rename, recolour or delete body parts. Deleting a profile removes their history and their "Only me" items, after saving a copy that you can bring back under "Earlier versions". What they shared stays. The app won't let you delete the only profile or the only admin.

A profile without a password is not locked. Anyone who can reach the app can open it, and the list of profile names is visible before anyone signs in. That includes the admin. If the admin has no password, anyone can tap that profile, download everyone's history, and reset or remove everyone else's password. Once there is a second profile, give the admin a password (the app reminds you). A password doesn't make the app safe to put on the open internet either.

If you lose the admin's password, run this inside the container. It removes that profile's password and signs it out everywhere, and you can set a new one in the app:

    python3 /opt/pt-tracker/app/reset_password.py --db /var/lib/pt-tracker/pt.db --profile Me --yes

It is also how you get back in if someone sets a password on your profile while it has none. That is possible on a new install, because one profile with no password is open to everyone on the network.

If you are upgrading from an older version, nothing is lost. An older database or backup is converted on first start into one admin profile called "Me", which owns all the old history.

## Reaching it away from home

At home, the container's address on your network is enough. But if you want to add or change exercises from your phone in the therapist's office, you need a way to reach the container from outside.

I'd use [Tailscale](https://tailscale.com/). Put Tailscale on the container and on your phone, and the app is reachable only by your own devices. Running Tailscale inside an LXC container can need extra setup (the container may need access to the TUN device), so read Tailscale's docs for that before you start.

Tailscale also helps with HTTPS. The screen Wake Lock, which keeps your phone awake during a workout, only works over HTTPS (or localhost). Over plain http, Settings has a "Keep the screen on during a workout" switch that plays a tiny silent video instead, which many iPhones treat as a reason to stay awake. I haven't been able to try it on every iPhone, so if it doesn't work for you, set Auto-Lock to Never while you train. Playing that video can also pause a podcast or music. According to Tailscale's docs, [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) can route traffic from your other devices to a local service, and it needs HTTPS certificates enabled for your tailnet ([how to enable them](https://tailscale.com/docs/how-to/set-up-https-certificates)). Read that second page before you turn it on: it says enabling HTTPS publishes your machine names on a public certificate ledger, so don't use it if your machine names are sensitive.

I would not put PT Tracker on the open internet. Profile passwords are optional and only a basic lock, and the list of profile names is public. If you do it anyway, put something with real authentication in front of it.

## Install

### One-line installer (Proxmox)

Paste this in the shell of your Proxmox VE host:

    bash -c "$(curl -fsSL https://raw.githubusercontent.com/JakeC007/pt-tracker/main/ct/pt-tracker.sh)"

It creates a new unprivileged Debian 12 container with 1 CPU core, 512 MB of RAM and a 2 GB disk. The script uses the [community-scripts](https://github.com/community-scripts) engine, which it fetches from `community-scripts/core`, to build the container. Inside it, `install/pt-tracker-install.sh` does the rest. It installs `python3-flask` and `gunicorn` with apt, downloads the latest GitHub release of this repo into `/opt/pt-tracker`, installs `deploy/pt-tracker.service` and starts it. Then it waits up to 30 seconds for the app to answer on port 8000. If it doesn't, it prints the last lines of the service log and stops. When it finishes, it prints the address, `http://<container address>:8000`.

The engine will show an "UNOFFICIAL SOURCE" prompt. That is expected, because this is not community-scripts' own repository and the engine warns you that the scripts come from somewhere else. Take the warning seriously. The script runs as root on your Proxmox host, so read `ct/pt-tracker.sh` and `install/pt-tracker-install.sh` before you paste the command. They are short.

The installer updates the container's operating system before it installs anything, as every community-scripts installer does. On an old Debian 12 template that is a lot of packages, so it can take ten minutes or more. Running `pveam update` on the host and downloading the newest Debian 12 template first makes it shorter.

You will also see a few lines like `curl: (22) The requested URL returned error: 404` near the top. The engine looks for an ASCII banner for the app in its own repository and does not find one for PT Tracker, so it draws a plain "Community Scripts" banner instead. They are harmless, and the install carries on.

The installer downloads the latest published GitHub release, not the tip of `main`. If the repo has no release yet, it has nothing to install.

To update, run `update` inside the container. It saves a copy of your data to `/root/pt-tracker-backups/` first, stops the service, swaps in the latest release, refreshes the service file and starts it again. The database is in `/var/lib/pt-tracker`, outside the code folder, so the update does not touch it.

Tested once so far, on Proxmox VE 8.4 with the Debian 12 template. The installer created the container, installed the app from the v0.1.0 release, and the app answered on port 8000 with the starter exercises. A new exercise and a logged workout survived a restart, and `backup.py` and `restore.py` run as root left the data readable and writable by the app. Running `update` when there was nothing newer fetched the script from this repo, checked the release, and left the service and data alone. An update to a newer release has not been tested yet.

### By hand

You can also do it yourself in a Debian 12 container.

1. Make a Debian LXC container and install the packages: `apt install python3-flask gunicorn`
2. Copy this repo into `/opt/pt-tracker/`, so the app ends up in `/opt/pt-tracker/app`. A fresh clone or a release download is cleanest. If you copy a working folder instead, leave out `app/data/` and `__pycache__/`, and never copy a local `pt.db` over. Move data with Download backup and Restore instead.
3. Install the service and start it:

       cp /opt/pt-tracker/deploy/pt-tracker.service /etc/systemd/system/
       systemctl daemon-reload
       systemctl enable --now pt-tracker

The app listens on port 8000 on every address the container has, so anything that can reach the container can reach the app. The database is at `/var/lib/pt-tracker/pt.db`, which the unit sets with `PT_DB`. The service runs as a throwaway user (`DynamicUser=yes`), and the code in `/opt/pt-tracker` is read-only to it.

## Backup and restore

Only an admin sees these. On the Settings tab, under "Export and import", "Download backup file" gives you `pt.db`. "Restore from a backup file" shows what is inside the file and asks before it replaces anything. Bad or damaged files are refused before anything changes.

Every restore first saves your current data to `restore-points/` next to the database. The newest 5 are kept, plus anything from the last 30 days. To undo a restore, open "Earlier versions" under the restore button and tap "Go back to this". A restore signs everyone out, so people sign in again afterwards. It also brings back the profiles and passwords exactly as they were in the backup. A backup made before you set a password has none, so after restoring it anyone can open that profile, and the app warns you before it happens. A backup from an older version is upgraded as it goes in.

On the Proxmox host, `tools/proxmox/` has two scripts. Both need `PT_CTID`, the container's ID.

- `backup_block.sh` is a block to paste into your own host backup script. That script also has to set `BACKUP_ROOT`, the folder backups go in. The block saves to `$BACKUP_ROOT/pt-tracker/latest/` and keeps a dated copy in `snapshots/` for 90 days. A failed run leaves the previous backup untouched and prints a warning.
- `restore_from_backup.sh` restores the newest backup, or the file you give it: `PT_CTID=<id> BACKUP_ROOT=<dir> tools/proxmox/restore_from_backup.sh [--yes] [path/to/pt.db]`. `BACKUP_ROOT` is only needed when you don't give a file.

Inside the container there are also `app/backup.py --db <pt.db> --out <dir>` (writes `pt.db` and `history.csv`, safe while the app runs; the CSV has everyone's rows, with a column naming the profile) and `app/restore.py --from pt.db` (shows what is inside, add `--yes` to restore).

If you installed by hand, update by copying the new code over `/opt/pt-tracker/` the same way and running `systemctl restart pt-tracker`. Your data isn't in that folder. The version number is at the bottom of the Exercises page.

## Settings

Set these as `Environment=` lines in the service file.

| Name | What it does |
|---|---|
| `PT_DB` | Path to the database. Default `app/data/pt.db`; the service file sets `/var/lib/pt-tracker/pt.db`. |
| `PT_ALLOWED_HOSTS` | Writes from a different website are refused. If a reverse proxy changes the `Host` header, list its hostname here, comma separated. |
| `PT_SEED_DIR` | Folder to load the starter data from on the first start of an empty database. Default is the `app/` folder. |

After the first start your database is the source of truth, so edit exercises in the app, not in the JSON files.

## Development and tests

It is Flask, SQLite and plain HTML, CSS and JavaScript. No build step.

    python -m venv .venv
    .venv/Scripts/pip install -r requirements-dev.txt    # .venv/bin/pip on Linux and macOS
    cd app && ../.venv/Scripts/python app.py             # http://127.0.0.1:8000

The tests use a throwaway database and their own server, so they never touch your data. The browser tests need Playwright and Microsoft Edge.

    python tests/e2e.py [screenshot_dir]
    python tests/e2e_resilience.py
    python tests/e2e_landing.py
    python tests/e2e_polish.py
    python tests/e2e_profiles.py
    python tests/e2e_runscreen.py
    python tests/e2e_exercises.py
    python tests/e2e_today.py
    python tests/e2e_taps.py
    python tests/e2e_settings.py
    python tests/e2e_calendar.py
    python tests/e2e_awake.py
    python tests/test_backup.py
    python tests/test_restore.py
    python tests/test_hardening.py
    python tests/test_profiles.py
    python tests/test_seed.py
    python tests/test_installer.py

`tests/test_installer.py` checks the installer scripts' file names, paths and step order. It does not build a container.

`tools/make_icons.py` regenerates the home-screen icons.

## Built with Claude Code

Claude Code, Anthropic's coding assistant, wrote most of the code, and I directed it. There is a test suite (above), and a separate review agent read through the project. No person has audited it for security. The password and sign-in code is the part I'd be most careful about, so read the profiles section and the warning at the top before you expose the app to anything beyond your own devices.

## Licence

PT Tracker is free software under the [GNU General Public License v3.0](LICENSE). The bundled fonts have their own licence files (SIL Open Font License) next to them in `app/static/fonts/`, and the installer scripts follow community-scripts' MIT-licensed templates, with their credit line kept in the file headers.

PT Tracker is not affiliated with or endorsed by Proxmox, Tailscale or community-scripts.
