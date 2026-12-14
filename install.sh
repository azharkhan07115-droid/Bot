#!/usr/bin/env bash
set -euo pipefail
if [[ ${EUID} -ne 0 ]]; then
  echo 'Run with sudo on your own Ubuntu EC2 instance.' >&2
  exit 1
fi
if ! command -v systemctl >/dev/null; then
  echo 'This deployment requires Ubuntu with systemd.' >&2
  exit 1
fi
project_directory=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
install -d -m 0755 /opt/sarkar-control
install -d -m 0700 /var/lib/sarkar-control
apt-get update
apt-get install -y python3-venv python3-pip rsync
rsync -a --exclude=.git --exclude=.venv --exclude=state --exclude=__pycache__ --exclude='*.sqlite*' --exclude=xterm.tgz --exclude=xterm-meta.json --exclude='*.zip' "${project_directory}/" /opt/sarkar-control/
python3 -m venv /opt/sarkar-control/.venv
/opt/sarkar-control/.venv/bin/python -m pip install -r /opt/sarkar-control/requirements.txt
if [[ ! -f /etc/sarkar-control.env ]]; then
  install -m 0600 /opt/sarkar-control/control.example.env /etc/sarkar-control.env
fi
install -m 0644 /opt/sarkar-control/deploy/sarkar-control.service /etc/systemd/system/sarkar-control.service
systemctl daemon-reload
systemctl enable --now sarkar-control.service
echo 'Backend installed on localhost port 8790.'
echo 'Set your origin/project paths in /etc/sarkar-control.env and configure HTTPS.'
echo 'Generated initial password is in /var/lib/sarkar-control/initial-password.txt.'
