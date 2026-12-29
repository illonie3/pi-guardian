# Changelog

All notable changes to this project are documented in this file.

The format follows Keep a Changelog and Semantic Versioning.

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
- Updated `.gitignore` to exclude runtime backup archives (`backups/`, `*.db.gz`, `*.sha256`), watchdog state (`state/`), and personal study guides (`*-pedagogique.md`).
- Updated `README.md` in English to document the implemented package layout, all three resilience objectives, Phase 0 completion status, measured verification benchmarks, progress log, and known deployment limits.
