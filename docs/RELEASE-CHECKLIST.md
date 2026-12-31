# Release checklist

Things to do before this folder goes on GitHub, and what to do after. Delete this file once the first release is out.

## Before anything is public

1. ~~Pick a licence.~~ Done: GPL-3.0 (`LICENSE`, text from gnu.org). The installer scripts follow community-scripts' MIT templates,
   so keep the credit line in their headers.
2. ~~Pick the repo name.~~ Done: `JakeC007/pt-tracker`, filled in on line 2, the `Source:` comments and the `fetch_and_deploy_gh_release` /
   `check_for_gh_release` calls. `python tests/test_installer.py --release` fails if a placeholder comes back.
3. **Check the starter-exercise sources** in `docs/starter-exercises.md`. Several were only seen as search summaries.
   Open every link, drop the ones that don't load or don't say what the table says, and look at the Harvard Health domain in
   particular. The easy walk has no source at all.
4. ~~**Test `DynamicUser=yes` on a throwaway container**~~ Done on Debian 12 (unprivileged, nesting on): the app wrote data, kept it across a
   restart, and `backup.py` / `restore.py` run as root left it writable by the app. Debian 13 is still untested. The original steps were: (unprivileged, nesting on; the installer defaults to Debian 12, which is
   what the app has been tested on, and Debian 13 is worth a second run): copy the repo to
   `/opt/pt-tracker`, install `python3-flask` and `gunicorn`, install `deploy/pt-tracker.service`, start it, add an exercise,
   restart, and run `backup.py` and `restore.py` as root. If the app can't write afterwards, switch to a fixed service user
   before release, because changing it later means changing data ownership.
5. **Run the installer for real.** `ct/pt-tracker.sh` and `install/pt-tracker-install.sh` are written and copy the structure of
   current community-scripts scripts (`ct/flatnotes.sh`, `install/flatnotes-install.sh`, and DevScripts' `ct/debian.sh` for the
   `_CS_DEFAULT_URL` line). So far they have only been checked by `tests/test_installer.py`: file naming, matching paths, step order
   with every outside command stubbed, plus `bash -n`. They have never run against Proxmox. On a throwaway container check that:
   the container is created unprivileged, the service answers on port 8000, the starter exercises appear, the `update` command inside
   the container fetches `ct/pt-tracker.sh` from this repository and not community-scripts', and an update to a newer release keeps
   your data and leaves a copy in `/root/pt-tracker-backups/`. Expect the "UNOFFICIAL SOURCE" prompt; that is the engine's
   normal message for any repository that is not community-scripts'. A missing banner is cosmetic. `dev_mode=keep,net,timing bash ct/pt-tracker.sh`
   keeps a failed container for inspection and logs every fetch. The scripts pull the engine from `community-scripts/core@main` like every
   official script does. If you would rather pin it to a commit, set the commit in the URL on line 4 of the `ct` script and expect to bump it.
6. **Look for leftovers.** Before the first commit, search the staged files for your own container ID, backup paths, host names,
   your name and your email. `.gitignore` already skips `private/` (your real exercise list), `app/data/` (your local database),
   `.claude/`, `.venv/` and `__pycache__/`.
7. **Set your git email to GitHub's no-reply address** before the first commit, then `git init`. Add `.gitignore` and
   `.gitattributes` first, and read `git status` before `git add`.
8. **Run every test** (the commands are in the README) and fix anything red.

## After the repo is public

1. Push, and click through the files on GitHub.
2. Publish `v0.1.0` as a full release, not a prerelease. The installer pulls the latest release.
3. Download that release's source archive and check the contents and line endings.
4. Try the one-liner on a throwaway container, then publish `v0.1.1` and try `update`.
5. Only then put the one-liner in the README.

Remember that the app comes from the latest release but the scripts come from `main`. A script change is live the moment you push
it, so publish the app release first and keep the scripts compatible with it.

## Later

- The database layout is at version 2 (profiles). `schema.migrate()` runs on every start and inside every restore. The next time
  the layout changes, add a version 3 step there and a test that upgrades a hand-built version 2 database.
- The app accepts any `Host` header. An opt-in host check would close a DNS-rebinding hole. Not needed for a first release.
