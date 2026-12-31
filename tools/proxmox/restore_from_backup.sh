#!/usr/bin/env bash
# Restore PT Tracker (running in its LXC) from a backup made by backup_block.sh. Run this on the Proxmox host.
#
#   PT_CTID=105 BACKUP_ROOT=/path/to/backups restore_from_backup.sh [--yes] [path/to/pt.db]
#
# PT_CTID is the container's ID. With no path it uses the newest backup: $BACKUP_ROOT/pt-tracker/latest/pt.db
# Older ones live in $BACKUP_ROOT/pt-tracker/snapshots/pt-YYYY-MM-DD.db
# It shows what's in the backup and asks before replacing anything (--yes skips the question).
# The current data is saved inside the container first (restore-points/), so a restore can be undone.
set -euo pipefail

PT_CTID="${PT_CTID:-}"
PT_APP_DIR="${PT_APP_DIR:-/opt/pt-tracker/app}"
PT_DB_PATH="${PT_DB_PATH:-/var/lib/pt-tracker/pt.db}"
BACKUP_ROOT="${BACKUP_ROOT:-}"
PT_RESTORE_TMP="${PT_RESTORE_TMP:-/tmp/pt-restore.db}"

YES=0
if [ "${1:-}" = "--yes" ]; then YES=1; shift; fi

if [ -z "$PT_CTID" ]; then
  echo "ERROR: set PT_CTID to the ID of the PT Tracker container, for example: PT_CTID=105 $0" >&2
  exit 1
fi
if [ -z "${1:-}" ] && [ -z "$BACKUP_ROOT" ]; then
  echo "ERROR: give the path of a pt.db backup, or set BACKUP_ROOT to the folder your backups go in." >&2
  exit 1
fi
SRC="${1:-$BACKUP_ROOT/pt-tracker/latest/pt.db}"

if [ ! -f "$SRC" ]; then
  echo "ERROR: no backup file at $SRC" >&2
  exit 1
fi

pct push "$PT_CTID" "$SRC" "$PT_RESTORE_TMP"
trap 'pct exec "$PT_CTID" -- rm -f "$PT_RESTORE_TMP" || true' EXIT

# Shows what's in the backup and what's there now. Changes nothing, and refuses a bad file.
pct exec "$PT_CTID" -- python3 "$PT_APP_DIR/restore.py" --db "$PT_DB_PATH" --from "$PT_RESTORE_TMP"

if [ "$YES" -ne 1 ]; then
  read -r -p "Replace the current PT Tracker data with this backup? [y/N] " ANSWER
  if [ "$ANSWER" != "y" ] && [ "$ANSWER" != "Y" ]; then
    echo "Cancelled. Nothing changed."
    exit 0
  fi
fi

pct exec "$PT_CTID" -- python3 "$PT_APP_DIR/restore.py" --db "$PT_DB_PATH" --from "$PT_RESTORE_TMP" --yes
