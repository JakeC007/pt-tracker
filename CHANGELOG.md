# Changelog

## 0.2.0 (not released yet)

Profiles.

- Several people can use one install. Each browser picks a profile on a "Who's working out?" screen, like Jellyfin. A single profile with no password still opens with nothing to tap.
- A profile can have a password (optional). Sign-in uses a long-lived cookie, a server-side session that stores only a hash, and a wait after five wrong passwords.
- History, weekly goal and CSV export belong to each profile.
- Exercises and playlists can be shared with everyone or kept personal. The person who made a shared one, or an admin, can change it.
- The first profile is the admin. Only admins can manage profiles, download or restore backups, and rename, recolor or delete body parts.
- The `history.csv` that `backup.py` writes has a last column naming the profile.
- An older database or backup is upgraded automatically into one admin profile called "Me" that owns all the old history and the weekly goal.
- `app/reset_password.py` removes a profile's password from inside the container, for a lost admin password.
- Deleting a profile first saves a copy under "Earlier versions". A restore is prepared in a scratch copy and only then copied over the live database, gives up instead of hanging if the database is locked, and refuses backups that hide text in number columns or contain triggers or views. The restore confirmation says what happens to passwords.
- A workout is saved only to the profile that started it, and the app says how many entries could not be saved.
- The app shows a "Try again" button if the first load or the picker fails offline.
- The workout screen has a new look, the first part of a redesign called Handout. It is a sheet of coloured paper (each playlist gets its own), the countdown shows seconds alone under a minute ("18", not "0:18") in a much bigger number, sets are boxes that get ticked, and rest is a full gold page. Pause is in the same place in work and rest. With the phone on its side the number takes the left half. Every button stays on screen down to an iPhone SE. Adds the Rokkitt font (SIL Open Font License).
- The Exercises page is easier to use on a phone. Adding an exercise starts with "How do you do it?" (count reps, hold each rep, a timed set, or just do it) and shows only the fields that go with the answer, so a hold no longer has a reps box and a timed set no longer has an "up to" box. Sets, reps and seconds have - and + buttons, and a line under them says what you've made, like "3 sets of 12, each side. About 3 min.". A form that is missing something says which number it needs. The list shows each exercise on one tidy line, and tapping it opens Log, Edit and Delete as big buttons instead of three small ones on every row. Nothing is stored differently: the kind of exercise is worked out from its numbers, as before.
- A page that was open as one profile can't quietly act as another. If a second tab or device switches the browser to someone else, or deletes your profile, the next tap is refused and the page reloads as whoever you are now, and says so.
- Names that differ only by the case of a letter like É are the same name. A long name with no spaces wraps instead of pushing the page sideways. A double tap on Add profile adds one profile. Log says so when nothing was logged.

## 0.1.0

First public version.

- Exercises with sets, reps, holds, timed sets and left/right sides. Body parts you can edit.
- Playlists, and a workout runner with a timer, 15 second rests, skip and pause.
- A week view and a history heat map coloured by body part. Weekly goal and streak.
- A new install starts with 18 general exercises and 3 sample playlists (see docs/starter-exercises.md).
- Backup download, restore from a file, and "Earlier versions" to undo a restore.
- CSV export of history.
- One-line Proxmox installer scripts (`ct/` and `install/`).
- Licensed under the GNU General Public License v3.0.
