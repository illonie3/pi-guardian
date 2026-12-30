# pi-guardian

External SQLite backup puller, HTTP/TCP availability watchdog, and out-of-band rescue node built in standard-library Python for a Raspberry Pi Zero 2 WH (512 MB RAM). It runs on separate hardware from the monitored Ubuntu home server (Dell OptiPlex 9020, 3.2 GB usable RAM) so backups, alerts, and remote recovery access remain available if the main host freezes or drops off the network.

## Overview

Hosting monitoring and backups on the monitored machine creates a single point of failure. `pi-guardian` moves three functions to an independent low-power Linux node:

- Pulls hot, consistent SQLite snapshots over SSH using Python's `sqlite3.Connection.backup()` API, validates each copy with `PRAGMA integrity_check`, streams gzip output back without leaving files on the source host, writes SHA-256 sidecars, and prunes old archives while preserving a minimum number of copies (`min_keep`).
- Probes public HTTPS endpoints (`GET`) and optional TCP ports every 5 minutes, stores per-target failure counters atomically in a JSON state file, and sends Meta WhatsApp Cloud API alerts only on `DOWN` (after N consecutive failures) and `RECOVERY` transitions.
- Provides an out-of-band SSH entry point over Tailscale to diagnose local network issues remotely and trigger Wake-on-LAN on the primary server when needed.

All Python modules rely exclusively on the standard library to stay within strict systemd memory caps (`64 MB` for the watchdog, `128 MB` for backups) and avoid virtualenv write churn on a microSD card.

Related repository: the same Raspberry Pi is also planned to host the LoRa 868 MHz receiver for `lora-weather-station` as an isolated service.

## Architecture

```mermaid
flowchart LR
    OP["Remote Operator (4G/5G)"]
    PI["Raspberry Pi Zero 2 WH<br/>pi-guardian (systemd timers)"]
    MS["Primary Ubuntu Server<br/>3.2 GB RAM (SQLite services)"]
    WEB["Public HTTPS Endpoints"]
    WA["Meta WhatsApp Cloud API<br/>Text + 2-param template fallback"]
    SD["Local microSD Storage<br/>backups/*.db.gz + .sha256<br/>state/watchdog_state.json"]

    OP -- "Out-of-band SSH over Tailscale" --> PI
    PI -- "SSH over Tailscale<br/>(hot sqlite3.backup + gzip stream / WoL)" --> MS
    PI -- "HTTP GET / TCP probes (5 min)" --> WEB
    PI -- "DOWN / RECOVERY alerts" --> WA
    PI -- "Atomic writes + retention" --> SD
```

## Features and Roadmap

### Phase 0: Core Software (completed on local workstation)
- [x] Standard-library `.env` configuration loader (`src/pi_guardian/config.py`) and anonymized `.env.example` template
- [x] Local hot SQLite backup engine with `PRAGMA integrity_check`, gzip streaming, SHA-256 sidecars, and `min_keep` retention (`src/pi_guardian/sqlite_backup.py`)
- [x] Remote SSH streaming backup puller with gzip CRC verification and zero remote temporary leftovers (`src/pi_guardian/remote_backup.py`)
- [x] Stateful HTTP `GET` and TCP watchdog with anti-flapping threshold (`src/pi_guardian/watchdog.py`)
- [x] Meta WhatsApp Cloud API notifier with `--dry-run` and sanitized 2-parameter template fallback (`src/pi_guardian/notifier.py`)
- [x] Resource-capped `systemd` service/timer templates and Raspberry Pi setup script (`systemd/`, `scripts/install_pi.sh`)
- [x] Automated `unittest` suite covering backup integrity, retention, mocked SSH streaming, state transitions, notifier sanitization, and Linux `LF` line endings (`tests/`)

### Phase 1: Raspberry Pi Zero 2 WH Deployment (pending hardware delivery)
- [ ] Flash headless Raspberry Pi OS Lite and enable `log2ram`
- [ ] Enroll the Pi on Tailscale with a dedicated ACL tag restricted to target port 22, and test out-of-band SSH access plus Wake-on-LAN from mobile data
- [ ] Create a dedicated non-sudo backup user with a read-only snapshot wrapper on the target host
- [ ] Run `scripts/install_pi.sh`, verify unattended `remote_backup --batch` runs, and test live WhatsApp alerting on a controlled service stop

## Prerequisites

### Hardware Target

| Component | Target Specification | Role |
| :--- | :--- | :--- |
| Linux node | Raspberry Pi Zero 2 WH (512 MB RAM) | 24/7 headless execution |
| Storage | 32 GB or 64 GB microSD (A1 / High Endurance) | OS, local backup archives, watchdog state |
| Power supply | 5 V / 3 A micro-USB adapter | Continuous power |
| Network | Wi-Fi + Tailscale WireGuard overlay | Encrypted SSH access without exposing LAN port 22 |

### Software

- Python 3.10 or newer (tested on Python 3.13.5 on Windows and system `python3` on Ubuntu Server)
- OpenSSH client (`ssh`) on the guardian node
- `python3` with the standard `sqlite3` module on the target Linux host
- Zero third-party `pip` packages

## Configuration

Copy `.env.example` to `.env`, lock its permissions, and set your local values. Never commit `.env`.

```bash
cp .env.example .env
chmod 600 .env
```

Variables defined in `.env.example`:

- `BACKUP_DB_PATHS`: comma-separated Linux paths to SQLite databases on the remote host
- `BACKUP_OUTPUT_DIR`: local target directory for timestamped `.db.gz` archives and `.sha256` sidecars
- `BACKUP_RETENTION_DAYS`, `BACKUP_MIN_KEEP`: delete archives older than N days while always keeping at least `MIN_KEEP` archives per database
- `BACKUP_COMPRESS`: toggle gzip compression for the local backup CLI (`true` by default)
- `REMOTE_SSH_HOST`, `REMOTE_SSH_USER`, `REMOTE_SSH_PORT`, `REMOTE_SSH_KEY`, `REMOTE_SSH_CONNECT_TIMEOUT`, `REMOTE_SSH_BATCH_MODE`: SSH transport parameters
- `WATCHDOG_HTTP_TARGETS`, `WATCHDOG_TCP_TARGETS`, `WATCHDOG_TIMEOUT_SECONDS`, `WATCHDOG_FAILURE_THRESHOLD`, `WATCHDOG_STATE_FILE`, `WATCHDOG_DRY_RUN`: probe list and anti-flapping threshold
- `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_RECIPIENT`, `WHATSAPP_GRAPH_API_VERSION`, `WHATSAPP_TEMPLATE_NAME`, `WHATSAPP_TEMPLATE_LANG`: Meta Graph API settings

## Installation and Usage

### Run the unit test suite

```bash
python -m unittest discover -s tests -v
```

### Pull remote SQLite backups over SSH

Linux / Raspberry Pi:

```bash
PYTHONPATH=src python3 -m pi_guardian.remote_backup --env-file .env --batch
```

Windows PowerShell (ad-hoc run):

```powershell
$env:PYTHONPATH="src"
python -m pi_guardian.remote_backup --host 100.x.y.z --user backupuser --key "$env:USERPROFILE\.ssh\id_ed25519" --db /home/backupuser/app/app.db
```

### Run a single watchdog cycle

```bash
PYTHONPATH=src python3 -m pi_guardian.watchdog --http https://service-a.example.com --http https://service-b.example.com --dry-run
```

### Install systemd timers on Raspberry Pi

```bash
chmod +x scripts/install_pi.sh
./scripts/install_pi.sh
```

The script creates `.env` (mode `600`) if missing, substitutes `__USER__` and `__INSTALL_DIR__` in the four templates under `systemd/`, installs them into `/etc/systemd/system/`, and enables `pi-guardian-watchdog.timer` (every 5 minutes) and `pi-guardian-backup.timer` (daily at 03:15).

## Verification and Benchmarks

Measured on 2026-12-29 from a Windows 11 workstation (Python 3.13.5) against the target Ubuntu host over Tailscale:

| Check | Scope | Measured Result |
| :--- | :--- | :--- |
| Unit test suite | `tests/` (4 test modules) | 16/16 passed in 0.165 s (updated 2026-12-30) |
| Remote hot backup (DB 1) | 72 KB live SQLite DB over SSH | 12,581 bytes `.db.gz` (~82% reduction), SHA-256 matched, restored `PRAGMA integrity_check` = `ok` |
| Remote hot backup (DB 2) | 72 KB live SQLite DB over SSH | 8,776 bytes `.db.gz` (~88% reduction), SHA-256 matched, restored `PRAGMA integrity_check` = `ok` |
| Live HTTP watchdog (`--dry-run`) | Primary web app HTTPS endpoint | HTTP 200 in 562 ms |
| Live HTTP watchdog (`--dry-run`) | Cloud storage HTTPS endpoint | HTTP 200 in 274 ms |

## Repository Structure

```text
pi-guardian/
├── .env.example
├── .gitattributes
├── .gitignore
├── CHANGELOG.md
├── LICENSE
├── pyproject.toml
├── README.md
├── scripts/
│   └── install_pi.sh
├── src/
│   └── pi_guardian/
│       ├── __init__.py
│       ├── config.py
│       ├── notifier.py
│       ├── remote_backup.py
│       ├── sqlite_backup.py
│       └── watchdog.py
├── systemd/
│   ├── pi-guardian-backup.service
│   ├── pi-guardian-backup.timer
│   ├── pi-guardian-watchdog.service
│   └── pi-guardian-watchdog.timer
└── tests/
    ├── test_deployment_files.py
    ├── test_remote_backup.py
    ├── test_sqlite_backup.py
    └── test_watchdog.py
```

## Progress Log

- **2026-12-28 (initialization):** Split `pi-guardian` into a dedicated repository, defined the architecture, and ordered the Raspberry Pi Zero 2 WH hardware.
- **2026-12-29 (v0.1.0):** Completed Phase 0 standard-library Python modules (local and remote SSH SQLite backups, stateful HTTP/TCP watchdog, Meta WhatsApp notifier), systemd templates, Pi bootstrap script, 14 unit tests, and initial live validation over Tailscale.
- **2026-12-30 (post-audit fixes):** Added network error handling in the WhatsApp notifier, alert retry preservation in the watchdog state cycle, `sudo` ownership fix in `scripts/install_pi.sh`, strict `LF` rules in `.gitattributes`, minimal `pyproject.toml`, and 2 additional unit tests (16/16 passing).

## Design Trade-offs and Known Issues

- SSH streaming transfers full compressed snapshots instead of binary deltas (`rsync`). This avoids leaving temporary snapshot files on the source server and works identically on Windows and Linux clients; it fits databases under 1 MB, but would become slow on multi-hundred-MB SQLite files.
- Backup subdirectories are keyed only by database filename stem (`db_stem`); backing up two distinct databases with the same filename (for example `/srv/a/app.db` and `/srv/b/app.db`) into the same output directory would cause archive collisions and mixed retention pruning.
- The built-in `.env` parser avoids `python-dotenv`, at the cost of not supporting shell variable interpolation or multiline values.
- Tailscale SSH interactive `check` mode blocks unattended `--batch` backups until the Raspberry Pi is enrolled under a dedicated non-interactive ACL tag and mapped to a non-sudo backup account on the target server.
- `scripts/install_pi.sh`, the four `systemd` units, Wake-on-LAN recovery, and live Meta WhatsApp API sends (outside `--dry-run`) have not yet been executed on Raspberry Pi OS Lite hardware.

## License

MIT. See `LICENSE`.
