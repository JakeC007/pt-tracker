# -------------------------------------
# PT Tracker backup (runs on the Proxmox host)
# A block to paste into your own host backup script. That script must set BACKUP_ROOT (where backups go)
# and set PT_CTID to the PT Tracker container's ID, before this block runs, like:   PT_CTID=105
#
# It makes a consistent SQLite snapshot (pt.db) plus a history.csv export inside the container, using the
# app's own backup.py, then streams them out to the host.
#   $BACKUP_ROOT/pt-tracker/latest/      replaced every run, but only once the new copy has fully arrived
#   $BACKUP_ROOT/pt-tracker/snapshots/   one pt-YYYY-MM-DD.db per day, pruned after 90 days
# Non-fatal on purpose: if this fails it prints a warning instead of aborting your whole script,
# and a failed run never touches the previous latest/.
# -------------------------------------
PT_CTID="${PT_CTID:-}"
PT_APP_DIR="${PT_APP_DIR:-/opt/pt-tracker/app}"
PT_DB_PATH="${PT_DB_PATH:-/var/lib/pt-tracker/pt.db}"
PT_STAGE="${PT_STAGE:-/tmp/pt-backup}"
PT_DEST="$BACKUP_ROOT/pt-tracker"
PT_NEW="$PT_DEST/.incoming"

# Swap the fully copied $PT_NEW in as latest/. The old latest/ is kept until the swap has worked.
pt_publish() {
  rm -rf "$PT_DEST/latest.old" || return 1
  if [ -e "$PT_DEST/latest" ]; then mv "$PT_DEST/latest" "$PT_DEST/latest.old" || return 1; fi
  if ! mv "$PT_NEW" "$PT_DEST/latest"; then
    if [ -e "$PT_DEST/latest.old" ]; then mv "$PT_DEST/latest.old" "$PT_DEST/latest"; fi
    return 1
  fi
  rm -rf "$PT_DEST/latest.old" || true
}

echo "Backing up PT Tracker from LXC ${PT_CTID:-?}"

if [ -z "$PT_CTID" ]; then
  echo "WARNING: PT Tracker backup skipped (set PT_CTID to the ID of the PT Tracker container)."
elif pct exec "$PT_CTID" -- test -f "$PT_APP_DIR/backup.py"; then
  if mkdir -p "$PT_DEST/snapshots" \
     && rm -rf "$PT_NEW" && mkdir "$PT_NEW" \
     && pct exec "$PT_CTID" -- sh -c "rm -rf '$PT_STAGE' && python3 '$PT_APP_DIR/backup.py' --db '$PT_DB_PATH' --out '$PT_STAGE'" \
     && pct exec "$PT_CTID" -- tar cf - -C "$PT_STAGE" . | tar xf - -C "$PT_NEW" \
     && [ -s "$PT_NEW/pt.db" ] \
     && pt_publish; then
    cp "$PT_DEST/latest/pt.db" "$PT_DEST/snapshots/pt-$(date +%F).db" || echo "WARNING: could not write the daily PT Tracker snapshot."
    find "$PT_DEST/snapshots" -name 'pt-*.db' -mtime +90 -delete || true
    echo "PT Tracker backup saved to $PT_DEST"
  else
    rm -rf "$PT_NEW" || true
    echo "WARNING: PT Tracker backup failed (check LXC $PT_CTID and that $PT_DEST is writable). The previous copy was left as it was. Continuing with the rest of the backup."
  fi
  pct exec "$PT_CTID" -- rm -rf "$PT_STAGE" || true
else
  echo "WARNING: PT Tracker backup skipped (LXC $PT_CTID is stopped or $PT_APP_DIR/backup.py is not installed)."
fi
