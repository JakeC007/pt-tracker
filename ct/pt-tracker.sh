#!/usr/bin/env bash
_CS_DEFAULT_URL="https://raw.githubusercontent.com/JakeC007/pt-tracker/main"
_cs_boot="${COMMUNITY_SCRIPTS_CORE_DIR:-$(dirname "${BASH_SOURCE[0]}")/../../core}/core/build.func"
source "$_cs_boot" 2>/dev/null || source <(curl -fsSL "${COMMUNITY_SCRIPTS_CORE_URL:-https://raw.githubusercontent.com/community-scripts/core/main}/core/build.func")
# PT Tracker: creates a Proxmox LXC container and installs the app in it.
# The layout and helper calls follow the community-scripts templates (MIT, community-scripts ORG).
# Line 2 points the engine at this repository for the scripts. Without it, running the script through
# `bash -c "$(curl ...)"` would look for install/pt-tracker-install.sh in community-scripts' repository.
# Source: https://github.com/JakeC007/pt-tracker

APP="PT-Tracker"
var_tags="${var_tags:-health;tracker}"
var_cpu="${var_cpu:-1}"
var_ram="${var_ram:-512}"
var_disk="${var_disk:-2}"
var_os="${var_os:-debian}"
var_version="${var_version:-12}"
#var_arm64="${var_arm64:-no}" # unset = ask the user; set yes/no only when verified
var_unprivileged="${var_unprivileged:-1}"

header_info "$APP"
variables
color
catch_errors

function update_script() {
  header_info
  check_container_storage
  check_container_resources
  if [[ ! -d /opt/pt-tracker ]]; then
    msg_error "No ${APP} Installation Found!"
    exit
  fi

  if check_for_gh_release "pt-tracker" "JakeC007/pt-tracker"; then
    # The data lives in /var/lib/pt-tracker, outside the code folder, so an update does not touch it.
    # A copy goes to /root first anyway (taken while the app runs, which backup.py supports).
    msg_info "Saving a copy of your data"
    mkdir -p /root/pt-tracker-backups
    $STD python3 /opt/pt-tracker/app/backup.py --db /var/lib/pt-tracker/pt.db \
      --out "/root/pt-tracker-backups/before-update-$(date +%Y%m%d-%H%M%S)"
    msg_ok "Saved a copy of your data in /root/pt-tracker-backups"

    msg_info "Stopping Service"
    systemctl stop pt-tracker
    msg_ok "Stopped Service"

    CLEAN_INSTALL=1 fetch_and_deploy_gh_release "pt-tracker" "JakeC007/pt-tracker" "tarball"

    # A new release may change the service file.
    cp /opt/pt-tracker/deploy/pt-tracker.service /etc/systemd/system/pt-tracker.service
    systemctl daemon-reload

    msg_info "Starting Service"
    systemctl start pt-tracker
    msg_ok "Started Service"
    msg_ok "Updated successfully!"
  fi
  exit
}

start
build_container
description

msg_ok "Completed successfully!\n"
echo -e "${CREATING}${GN}${APP} setup has been successfully initialized!${CL}"
echo -e "${INFO}${YW}Access it using the following URL:${CL}"
echo -e "${GATEWAY}${BGN}http://${IP}:8000${CL}"
echo -e "${INFO}${YW}Keep PT Tracker on your home network or behind a VPN such as Tailscale, not on the open internet.${CL}"
