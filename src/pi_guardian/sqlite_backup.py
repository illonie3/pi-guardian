"""Hot SQLite backup engine with integrity verification, SHA-256 and retention."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
import hashlib
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time

from pi_guardian.config import BackupConfig

LOGGER = logging.getLogger("pi_guardian.sqlite_backup")
CHUNK_SIZE = 65536


@dataclass(frozen=True)
class BackupResult:
    """Outcome metadata for a single database backup."""

    source_path: Path
    archive_path: Path
    checksum_path: Path
    sha256: str
    size_bytes: int
    pruned_files: tuple[Path, ...]


def verify_sqlite_integrity(db_path: Path) -> bool:
    """Run SQLite PRAGMA integrity_check and return True only on exact 'ok'."""
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        rows = conn.execute("PRAGMA integrity_check;").fetchall()
        return rows == [("ok",)]
    finally:
        conn.close()


def compute_sha256(file_path: Path) -> str:
    """Compute hex SHA-256 digest of a file in fixed-size chunks (low RAM)."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _hot_copy_sqlite(source_path: Path, snapshot_path: Path) -> None:
    """Create a consistent snapshot via SQLite Online Backup API."""
    src_conn = sqlite3.connect(source_path, timeout=30.0)
    dst_conn = sqlite3.connect(snapshot_path, timeout=30.0)
    try:
        # Small page batches with brief sleep avoid starving concurrent writers.
        src_conn.backup(dst_conn, pages=100, sleep=0.05)
    finally:
        dst_conn.close()
        src_conn.close()


def _compress_gzip(source_path: Path, gzip_path: Path) -> None:
    """Stream-compress a snapshot into a .gz archive without loading it in RAM."""
    with source_path.open("rb") as src, gzip.open(gzip_path, "wb", compresslevel=6) as dst:
        shutil.copyfileobj(src, dst, length=CHUNK_SIZE)


def prune_old_backups(
    target_dir: Path,
    db_stem: str,
    retention_days: int,
    min_keep: int = 1,
    now_ts: float | None = None,
) -> tuple[Path, ...]:
    """Delete archives older than retention_days while preserving at least min_keep."""
    now = time.time() if now_ts is None else now_ts
    cutoff_ts = now - (retention_days * 86400)

    candidates = [
        path
        for path in target_dir.iterdir()
        if path.is_file()
        and path.name.startswith(f"{db_stem}_")
        and (path.name.endswith(".db") or path.name.endswith(".db.gz"))
    ]
    candidates.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)

    pruned: list[Path] = []
    for archive in candidates[max(1, min_keep) :]:
        if archive.stat().st_mtime < cutoff_ts:
            archive.unlink(missing_ok=True)
            pruned.append(archive)

            sidecar = Path(f"{archive}.sha256")
            if sidecar.exists():
                sidecar.unlink(missing_ok=True)

    return tuple(pruned)


def backup_sqlite_database(
    source_path: Path | str,
    output_dir: Path | str,
    *,
    compress: bool = True,
    retention_days: int = 7,
    min_keep: int = 3,
    timestamp: datetime | None = None,
) -> BackupResult:
    """Perform an atomic, integrity-checked hot backup of a SQLite database."""
    src = Path(source_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source SQLite database not found: {src}")

    db_stem = src.stem
    dest_dir = Path(output_dir).expanduser().resolve() / db_stem
    dest_dir.mkdir(parents=True, exist_ok=True)

    ts = (timestamp or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    base_name = f"{db_stem}_{ts}.db"
    tmp_snapshot = dest_dir / f".{base_name}.tmp"
    tmp_archive = dest_dir / f".{base_name}.gz.tmp" if compress else tmp_snapshot
    final_archive = dest_dir / (f"{base_name}.gz" if compress else base_name)
    checksum_path = Path(f"{final_archive}.sha256")

    try:
        LOGGER.info("Starting hot SQLite backup: %s", src)
        _hot_copy_sqlite(src, tmp_snapshot)

        if not verify_sqlite_integrity(tmp_snapshot):
            raise RuntimeError(f"Integrity check failed for snapshot of {src}")

        if compress:
            _compress_gzip(tmp_snapshot, tmp_archive)
            tmp_snapshot.unlink(missing_ok=True)

        os.replace(tmp_archive, final_archive)
        sha256 = compute_sha256(final_archive)
        checksum_path.write_text(f"{sha256}  {final_archive.name}\n", encoding="utf-8")
    except Exception:
        tmp_snapshot.unlink(missing_ok=True)
        tmp_archive.unlink(missing_ok=True)
        raise

    pruned = prune_old_backups(
        dest_dir,
        db_stem=db_stem,
        retention_days=retention_days,
        min_keep=min_keep,
    )
    size_bytes = final_archive.stat().st_size
    LOGGER.info(
        "Backup succeeded: %s (%d bytes, sha256=%s..., pruned=%d)",
        final_archive.name,
        size_bytes,
        sha256[:12],
        len(pruned),
    )

    return BackupResult(
        source_path=src,
        archive_path=final_archive,
        checksum_path=checksum_path,
        sha256=sha256,
        size_bytes=size_bytes,
        pruned_files=pruned,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hot SQLite backup with PRAGMA integrity check, SHA-256 and retention."
    )
    parser.add_argument(
        "--db",
        action="append",
        dest="db_paths",
        help="Path to a SQLite database (repeatable; overrides BACKUP_DB_PATHS).",
    )
    parser.add_argument("--out", dest="output_dir", help="Output directory for archives.")
    parser.add_argument("--retention-days", type=int, help="Delete archives older than N days.")
    parser.add_argument("--min-keep", type=int, help="Minimum archives to preserve per database.")
    parser.add_argument("--no-compress", action="store_true", help="Disable gzip compression.")
    parser.add_argument("--env-file", default=".env", help="Path to .env file (default: .env).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning 0 on full success and 1 if any backup fails."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _build_parser().parse_args(argv)
    cfg = BackupConfig.from_env(args.env_file)

    db_paths = tuple(Path(p).expanduser() for p in args.db_paths) if args.db_paths else cfg.db_paths
    output_dir = Path(args.output_dir).expanduser() if args.output_dir else cfg.output_dir
    retention_days = cfg.retention_days if args.retention_days is None else args.retention_days
    min_keep = cfg.min_keep if args.min_keep is None else args.min_keep
    compress = False if args.no_compress else cfg.compress

    if not db_paths:
        LOGGER.error("No databases configured. Pass --db or set BACKUP_DB_PATHS in .env.")
        return 1

    failures = 0
    for db_path in db_paths:
        try:
            backup_sqlite_database(
                db_path,
                output_dir,
                compress=compress,
                retention_days=retention_days,
                min_keep=min_keep,
            )
        except Exception as exc:
            LOGGER.error("Backup failed for %s: %s", db_path, exc)
            failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
