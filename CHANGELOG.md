# Changelog

All notable changes to this project are documented in this file.

The format follows Keep a Changelog and Semantic Versioning.

## [Unreleased]

### Added
- Minimal zero-dependency `pyproject.toml` (`src/` layout, `requires-python = ">=3.10"`).
- Unit tests covering Meta API network errors and watchdog alert retry after delivery failure (`tests/test_watchdog.py`, 16 tests total).

### Changed
- Enforced `LF` line endings for `*.sh`, `*.service`, and `*.timer` in `.gitattributes`.
- Documented the `db_stem` backup directory collision trade-off and updated `systemd` wording in `README.md`.

### Fixed
- Caught `URLError`, `TimeoutError`, and `OSError` in `src/pi_guardian/notifier.py` so network outages do not crash the watchdog.
- Deferred watchdog state persistence until after alert delivery in `src/pi_guardian/watchdog.py`, preserving previous status for retry if delivery fails.
- Fixed `.env`, `backups/`, and `state/` ownership when `scripts/install_pi.sh` runs under `sudo`.
- Removed broken Markdown links from the watchdog CLI example in `README.md`.

## [0.1.0] - 2026-12-29

### Added
- Zero-dependency `.env` configuration loader and typed dataclasses in `src/pi_guardian/config.py`, paired with an anonymized `.env.example` template.
- Local hot SQLite backup engine (`src/pi_guardian/sqlite_backup.py`) using `sqlite3.Connection.backup()`, `PRAGMA integrity_check`, gzip streaming, SHA-256 sidecars, atomic file replacement, and retention pruning with `min_keep` protection.
- Remote SSH backup puller (`src/pi_guardian/remote_backup.py`) that streams verified gzipped SQLite snapshots from a remote Linux host without leaving temporary files behind.
- External HTTP `GET` and TCP watchdog (`src/pi_guardian/watchdog.py`) with atomic JSON state persistence and configurable anti-flapping thresholds (`DOWN` / `RECOVERY`).
- Meta WhatsApp Cloud API notifier (`src/pi_guardian/notifier.py`) with `--dry-run` support and sanitized 2-parameter template fallback.
- Linux deployment files (`systemd/` service and timer units with `MemoryMax` limits, `scripts/install_pi.sh`) using strict `LF` line endings.
- Automated `unittest` suite (`tests/`, 14 tests) covering local backup, mocked SSH streaming, watchdog state transitions, template sanitization, and Linux deployment file checks.

### Changed
- Updated `.gitignore` to exclude runtime backup archives (`backups/`, `*.db.gz`, `*.sha256`) and watchdog state (`state/`).
- Updated `README.md` in English to document the implemented package layout, all three resilience objectives, Phase 0 completion status, measured verification benchmarks, progress log, and known deployment limits.
