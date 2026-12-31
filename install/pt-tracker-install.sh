#!/usr/bin/env bash

# PT Tracker installer. It runs inside the new container; the ct/pt-tracker.sh script on the Proxmox host sends it in.
# The layout and helper calls follow the community-scripts templates (MIT, community-scripts ORG).
# Source: https://github.com/JakeC007/pt-tracker

source /dev/stdin <<<"$FUNCTIONS_FILE_PATH"
color
verb_ip6
catch_errors
setting_up_container
network_check
update_os

msg_info "Installing Dependencies"
$STD apt install -y python3-flask gunicorn
msg_ok "Installed Dependencies"

# The release archive holds the whole repository, so the app ends up in /opt/pt-tracker/app.
fetch_and_deploy_gh_release "pt-tracker" "JakeC007/pt-tracker" "tarball"

msg_info "Creating Service"
# The unit sets PT_DB=/var/lib/pt-tracker/pt.db, runs as a throwaway user (DynamicUser) and
# keeps the data outside /opt/pt-tracker, so an update never touches it.
cp /opt/pt-tracker/deploy/pt-tracker.service /etc/systemd/system/pt-tracker.service
systemctl enable -q --now pt-tracker
msg_ok "Created Service"

msg_info "Waiting for PT Tracker to answer"
up=0
for _ in $(seq 1 30); do
  if curl -fsS -o /dev/null http://127.0.0.1:8000/api/version 2>/dev/null; then
    up=1
    break
  fi
  sleep 1
done
if [[ "$up" != "1" ]]; then
  msg_error "PT Tracker did not start. Last lines of its log:"
  journalctl -u pt-tracker -n 30 --no-pager
  exit 1
fi
msg_ok "PT Tracker is running"

motd_ssh
customize
cleanup_lxc
