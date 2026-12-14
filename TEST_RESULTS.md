# Verification performed

14 backend tests passed on Python 3.12 with FastAPI 0.141.1, Uvicorn 0.52.1,
psutil 7.2.2 and httpx 0.28.1.

Covered authentication/cookies, CSRF/Origin/Host checks, password changes,
session revocation, login throttling, temporary password handling, live metrics,
file editing/revision conflicts, rename, recoverable Trash/restore, upload limits,
symlink/traversal rejection, backup exclusions, log redaction and mocked service
actions. A real Bash PTY ran a harmless printf, with working job control and
cleanup on disconnect/logout.

Local Chromium browser checks passed for sign-in, desktop metrics, file editing,
Trash/restore, the interactive browser terminal, mobile overview and mobile Files.
No uncaught JavaScript errors or CSP violations were observed. Both mobile pages
were checked at 390px width for outer horizontal overflow. xterm.js was obtained
from the official npm package with SHA-512 integrity verification.

Python compilation, JavaScript syntax and installer shell syntax checks passed.
The golden/black UI is an HTML/CSS implementation of the approved visual concept.
It is not a pixel-identical rendering of the generated mockup.

No AWS instance was provisioned, accessed or modified. No production bot/API
service was stopped or restarted. The Ubuntu/systemd installer, Nginx configuration,
public HTTPS, DNS, EC2 security groups and public IP connectivity still require
verification on the actual instance. They are not covered by the local tests.

Known UI differences include a project dropdown and navigable file table in place
of the mockup's full expandable directory tree. File revision copies are retained
privately but are not listed in the Trash UI. Service definitions must be supplied
for the actual bot/API systemd unit names.
