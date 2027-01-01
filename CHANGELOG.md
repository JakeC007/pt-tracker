# Changelog

## Unreleased

- Settings has a new "Workout screen" section with a "Keep the screen on during a workout" switch, saved on each phone separately. On HTTPS it uses the browser's own screen-on feature, as before. On plain http, where that feature isn't available, turning the switch on plays a tiny silent video (`app/static/nosleep.mp4`, 2 KB) while you work out, which many iPhones treat as a reason to stay awake. It may not work on every phone, and it can pause a podcast or music that is playing. The workout screen's old hint about Auto-Lock now points to this switch, and is shown only to people who haven't chosen yet.

## 0.3.0

- A Settings tab at the bottom. It holds your profile and password, the weekly goal, the other profiles (admins), body parts, Export and import (the history CSV, and for an admin the backup, restore and Earlier versions) and the version. These used to be at the bottom of the Exercises page, and the CSV link used to be on History. The old `#/profile` address still opens Settings.
- History has a month calendar above the weekly tables: Sunday to Saturday, a solid circle on each day you worked out, today ringed, and arrows to go back a month. It isn't printed.
- Each week's table in History lists only the exercises done that week, so a routine that changes from week to week leaves no empty rows. (It always worked this way; there is now a test for it.)
- Skipping an exercise in the workout screen puts an X in its box instead of a tick, and the same X shows in that exercise's box on Today until you do it. Skipped exercises are saved with the workout in a small new table, so the database moves to version 3. A backup made by 0.3.0 can't be restored into 0.2.0; older backups still restore. A day with only skipped exercises isn't a workout day.
- "Print for your next visit" says so when the iPhone home-screen app can't print (on some iOS versions `window.print()` does nothing there and Apple hasn't fixed it). It shows the address to open in Safari, where printing works. Nothing changes in a normal browser tab.
- The tab bar has five tabs, with slightly smaller labels and less padding so they fit at 320 px.

## 0.2.0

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
- Today and the tab bar are in the Handout look. The tabs sit on a grey desk and the one you are on is the page itself. Today leads with the playlist you used last, on its own paper colour, with the exercises as a ruled grid. Each has a "Done today" box that logs it without the timer (and unticking takes it back out), and "Use this" swaps another playlist onto the page. The week is seven boxes with a tick in blue pen for each day you did something. The other pages are black on white, what you type is in pen, and headings use Rokkitt.
- History is a table for each week (exercises down the side, days across, a tick where you did it) instead of a calendar of coloured squares. This week and last week are open and older weeks open with a tap. "Print for your next visit" prints the last four weeks on plain white paper with no buttons. The last-four-weeks body-part totals and the day list with Remove are still there. Weeks older than a year are in the CSV download.
- Several wrong guesses at once are counted exactly: the wrong-password counter now reads the clock after it holds the database lock.
- The Barlow Condensed font is gone; the app bundles Atkinson Hyperlegible and Rokkitt.
- A page that was open as one profile can't quietly act as another. If a second tab or device switches the browser to someone else, or deletes your profile, the next tap is refused and the page reloads as whoever you are now, and says so.
- A quick second tap on the workout screen is ignored. The Start, Done, Skip and Pause buttons sit in the same place on every screen, so a double tap used to land on the next screen's button too and could log an extra set or skip two exercises. The Finish screen says "Nothing logged" when no set was finished.
- Long names and notes with no spaces wrap on every page, including an open exercise on the Exercises page. The tab labels shrink a little on a narrow phone instead of breaking mid-word. The tab for the profile page is Exercises, and an unknown address lights Today.
- The exercise form says so when a number is out of range (sets 1 to 99, reps up to 999, and so on) instead of the server quietly changing it. Deleting an exercise says it also leaves any playlist that uses it. History says "1 day" and "1 set", and opens on the latest day that isn't in the future. The unsaved-workout notice on Today is worded more gently.
- The app no longer locks the phone to portrait, asks for a white status bar in light mode and black in dark mode, and has a favicon.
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
