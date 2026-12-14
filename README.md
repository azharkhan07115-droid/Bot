# Sarkar Control for your own AWS Ubuntu EC2

Python backend, HTML/CSS/JavaScript frontend and a locally hosted xterm.js renderer.
The black/gold/silver/red design follows the approved mockup. It is implemented
with HTML and CSS rather than a background screenshot.

## Features

- Live host CPU, RAM, disk, uptime and process monitoring.
- Real interactive Bash PTY with keyboard input, resizing and mobile key buttons.
- Project file browser, text editing, rename, upload and download.
- Recoverable Trash and restore.
- Project source ZIP backups.
- Refreshed systemd/file logs and start/stop/restart for configured services.
- Separate dashboard systemd unit.
- SQLite settings, hashed passwords, session and audit metadata.

The terminal executes on your real EC2 instance as the dashboard service user.
The supplied unit runs as root. Commands therefore have real root privileges,
including apt and other package management commands. Root commands that kill the
dashboard, change its files or stop the machine can take it offline. The Start,
Stop and Restart **buttons** exclude the dashboard unit and target only configured
application units. They do not indiscriminately kill all server processes.

Disconnect closes the interactive shell. Use tmux for work that should survive
disconnects. Two concurrent terminal sessions are supported. Service stop also
cleans up its terminal children. Commands/output are not recorded in the audit.

## Install on your own Ubuntu 24.04 EC2

Copy/extract this source directory to the instance, then run:

```bash
sudo bash install.sh
sudoedit /etc/sarkar-control.env
sudo systemctl restart sarkar-control.service
sudo cat /var/lib/sarkar-control/initial-password.txt
```

The initial username is `Sarkar`. A random initial password is generated and
stored privately on the instance. Set `CONTROL_INITIAL_PASSWORD=Sarkar69` before
the first startup if you want that temporary default. Change the initial password
in Settings before server management access. This first-login change is a design
choice for the Internet-accessible console. Existing users are not reset when
you change the initial-password environment variable.

CONTROL_ROOTS must name your actual project directories. The Files page restricts
operations to these roots and rejects symlinks. The terminal has the Linux user's
ordinary filesystem permissions. File edits retain a private previous-version
copy but this version does not list previous revisions in the UI.

CONTROL_SERVICES names existing systemd units for your bot and API. This installer
does not create or migrate your music bot/API services. CONTROL_LOGS optionally
names file logs. Dashboard settings and sessions live in SQLite. Project files
and Trash contents remain on the filesystem, rather than inside the database.

## HTTPS / IPv4 URL

The backend binds to **127.0.0.1:8790**. Configure an HTTPS reverse proxy using
`deploy/nginx.example.conf` and a valid certificate for your hostname. Set
CONTROL_ORIGIN to the exact browser origin. WebSocket forwarding is included.
Keep port 8790 closed publicly. Allow HTTPS port 443 in your EC2 security group
for the devices that need access. GitHub hosts the source. EC2 hosts the app.

Your final URL will be `https://YOUR_HOSTNAME/`. For an IPv4 URL you need a TLS
certificate valid for that address and a reachable mapped HTTPS port. This
package does not allocate AWS IPs, DNS, certificates or change security groups.
No AWS account or instance has been accessed or modified while creating it.

For local development only, where no external credentials cross the network:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
CONTROL_ORIGIN=http://127.0.0.1:8790 CONTROL_SECURE_COOKIE=false \
  .venv/bin/python app.py
```

## Security and limits

Passwords use scrypt. Sessions last one hour and use HttpOnly, SameSite=Strict
cookies, with Secure enabled by default. Mutations require a session token and
matching Origin. Terminal WebSocket connections require the cookie, Origin and
session token. Logout/password changes revoke terminal access. Login attempts
are throttled in memory. Deploy one backend worker. Proxy traffic is not trusted
for client identity by default, so login throttling behind the proxy is shared.

Log output redacts common token/password patterns. This cannot cover every
possible secret format. The terminal is a real terminal and does not redact its
output. Source backups exclude common credential files and runtime directories.
They cannot detect every hardcoded secret in custom source. Review before sharing.
Avoid placing dashboard state inside a configured project root.

Uploads are capped at 10 MB, editor files at 1 MB and backup input at 100 MB.
ZIPs are built in memory. No permanent-delete button is included. File operations
assume other local users are trusted and not racing filesystem/symlink changes.
This is a single-owner console, not a multi-tenant hosting platform.

Metrics report EC2 host OS totals. Shared-kernel/proot/container quota accounting
is not implemented. Monitoring uses some CPU/RAM and does not itself improve
music quality or download speed.

## Test

```bash
python3 -m pip install httpx
python3 -m unittest discover -s tests -v
```

Tests use temporary projects, mock system service mutations and run only a harmless
printf in the real terminal. No AWS deployment or actual music-service restart
is part of the local test suite. Test dependencies are separate from runtime.

## Stop

```bash
sudo systemctl disable --now sarkar-control.service
```

This preserves dashboard state and project data. Remove your reverse proxy
configuration separately. No account password is embedded in this repository.

## Third-party code

xterm.js 5.5.0 from its official npm registry, MIT license under
`static/vendor/LICENSE`. Its registry SHA-512 integrity is checked when preparing
the package. No runtime CDN dependency is used.
