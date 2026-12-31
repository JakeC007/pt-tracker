#!/usr/bin/env python3
"""Remove a profile's password, for when it has been lost (or when someone set one on your profile and you can't get in).

    reset_password.py                       list the profiles
    reset_password.py --profile Me          show what would change (changes nothing)
    reset_password.py --profile Me --yes    remove Me's password and sign Me out of every browser

Run it where the database is, for example inside the container:
    python3 /opt/pt-tracker/app/reset_password.py --db /var/lib/pt-tracker/pt.db --profile Me --yes
Anyone who can run it can already read the database, so it asks for no password. The profile is left with no
password; open the app and add a new one from the Profile page."""
import argparse
import os
import sqlite3
import sys

DEFAULT_DB = os.environ.get("PT_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "pt.db"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB, help="the database (default: $PT_DB or app/data/pt.db)")
    ap.add_argument("--profile", help="the profile's name (capital letters don't matter)")
    ap.add_argument("--yes", action="store_true", help="actually remove the password (without it, only shows what would change)")
    args = ap.parse_args()

    if not os.path.isfile(args.db):
        sys.exit(f"error: no database at {args.db}")
    conn = sqlite3.connect(args.db, timeout=30)
    try:
        try:
            people = conn.execute("SELECT id, name, password_hash IS NOT NULL, is_admin FROM profiles ORDER BY id").fetchall()
        except sqlite3.DatabaseError:
            sys.exit("error: that database has no profiles yet. Start the app once so it can upgrade the database.")
        if not args.profile:
            for pid, name, has_pw, is_admin in people:
                print(f"{name}  ({'admin, ' if is_admin else ''}{'has a password' if has_pw else 'no password'})")
            print("\nChoose one with --profile NAME.")
            return
        match = [p for p in people if p[1].casefold() == args.profile.strip().casefold()]
        if not match:
            sys.exit(f'error: there is no profile called "{args.profile}". Run it with no arguments to see them.')
        pid, name, has_pw, _ = match[0]
        sessions = conn.execute("SELECT COUNT(*) FROM sessions WHERE profile_id = ?", (pid,)).fetchone()[0]
        print(f'{name}: {"has a password" if has_pw else "has no password"}, signed in on {sessions} browser(s).')
        if not args.yes:
            print("Nothing changed. Add --yes to remove the password and sign them out everywhere.")
            return
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE profiles SET password_hash = NULL WHERE id = ?", (pid,))
        conn.execute("DELETE FROM sessions WHERE profile_id = ?", (pid,))
        conn.execute("DELETE FROM login_failures WHERE profile_id = ?", (pid,))
        conn.commit()
        print(f"Done. {name} now has no password and is signed out everywhere.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
