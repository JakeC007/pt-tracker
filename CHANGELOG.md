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
