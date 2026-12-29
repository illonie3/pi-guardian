"""Remote SQLite hot-backup puller over SSH streaming (zero remote leftovers)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import gzip
import logging
import os
from pathlib import Path, PurePosixPath
import shlex
import subprocess
import sys
import zlib

from pi_guardian.config import RemoteBackupConfig
from pi_guardian.sqlite_backup import CHUNK_SIZE, compute_sha256, prune_old_backups

LOGGER = logging.getLogger("pi_guardian.remote_backup")

# Executed remotely on the target Linux host via python3 -c; avoids single quotes for clean POSIX quoting.
REMOTE_SNAPSHOT_SCRIPT = (
    "import gzip, pathlib, shutil, sqlite3, sys, tempfile\n"
    "src = pathlib.Path(sys.argv[1]).expanduser().resolve()\n"
    "if not src.is_file():\n"
    "    sys.stderr.write(f\"Database not found: {src}\\n\")\n"
    "    sys.exit(2)\n"
    "with tempfile.TemporaryDirectory(prefix=\"pi_guardian_\") as td:\n"
    "    snap = pathlib.Path(td) / \"snap.db\"\n"
    "    s = sqlite3.connect(src, timeout=30.0)\n"
    "    d = sqlite3.connect(snap, timeout=30.0)\n"
    "    try:\n"
    "        s.backup(d, pages=100, sleep=0.05)\n"
    "        rows = d.execute(\"PRAGMA integrity_check;\").fetchall()\n"
    "    finally:\n"
    "        d.close()\n"
    "        s.close()\n"
    "    if rows != [(\"ok\",)]:\n"
    "        sys.stderr.write(f\"Integrity check failed: {rows}\\n\")\n"
    "        sys.exit(3)\n"
    "    with snap.open(\"rb\") as f_in, gzip.GzipFile(fileobj=sys.stdout.buffer, mode=\"wb\", compresslevel=6) as gz:\n"
    "        shutil.copyfileobj(f_in, gz, length=65536)\n"
    "    sys.stdout.buffer.flush()\n"
)


@dataclass(frozen=True)
class RemoteBackupResult:
    """Outcome metadata for a single remotely pulled database archive."""

    remote_path: str
    archive_path: Path
    checksum_path: Path
    sha256: str
    size_bytes: int
    pruned_files: tuple[Path, ...]


def verify_gzip_archive(gzip_path: Path) -> None:
    """Stream-read a .gz file to verify gzip headers, framing and CRC32 trailer."""
    try:
        with gzip.open(gzip_path, "rb") as handle:
            while handle.read(CHUNK_SIZE):
                pass
    except (EOFError, OSError, zlib.error) as exc:
        raise RuntimeError(f"Gzip integrity check failed for {gzip_path.name}: {exc}") from exc


def build_ssh_command(
    ssh_host: str,
    ssh_user: str,
    remote_db_path: str,
    *,
    ssh_port: int = 22,
    ssh_key: Path | None = None,
    connect_timeout: int = 15,
    batch_mode: bool = False,
) -> list[str]:
    """Build the OpenSSH command executing the hot snapshot streamer remotely."""
    cmd = [
        "ssh",
        "-p",
        str(ssh_port),
        "-o",
        f"ConnectTimeout={connect_timeout}",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
    ]
    if batch_mode:
        cmd.extend(["-o", "BatchMode=yes"])
    if ssh_key is not None:
        cmd.extend(["-i", str(ssh_key)])

    remote_cmd = (
        f"python3 -c {shlex.quote(REMOTE_SNAPSHOT_SCRIPT)} {shlex.quote(remote_db_path)}"
    )
    cmd.extend([f"{ssh_user}@{ssh_host}", remote_cmd])
    return cmd


def pull_remote_sqlite_backup(
    ssh_host: str,
    ssh_user: str,
    remote_db_path: str,
    output_dir: Path | str,
    *,
    ssh_port: int = 22,
    ssh_key: Path | None = None,
    connect_timeout: int = 15,
    batch_mode: bool = False,
    retention_days: int = 7,
    min_keep: int = 3,
    timestamp: datetime | None = None,
) -> RemoteBackupResult:
    """Trigger a remote hot SQLite backup over SSH and store it atomically locally."""
    db_stem = PurePosixPath(remote_db_path).stem
    if not db_stem:
        raise ValueError(f"Invalid remote database path: {remote_db_path!r}")

    dest_dir = Path(output_dir).expanduser().resolve() / db_stem
    dest_dir.mkdir(parents=True, exist_ok=True)

    ts = (timestamp or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    final_archive = dest_dir / f"{db_stem}_{ts}.db.gz"
    tmp_archive = dest_dir / f".{final_archive.name}.tmp"
    checksum_path = Path(f"{final_archive}.sha256")

    cmd = build_ssh_command(
        ssh_host=ssh_host,
        ssh_user=ssh_user,
        remote_db_path=remote_db_path,
        ssh_port=ssh_port,
        ssh_key=ssh_key,
        connect_timeout=connect_timeout,
        batch_mode=batch_mode,
    )

    LOGGER.info("Pulling remote SQLite backup: %s@%s:%s", ssh_user, ssh_host, remote_db_path)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None and proc.stderr is not None

    try:
        with tmp_archive.open("wb") as out_file:
            while chunk := proc.stdout.read(CHUNK_SIZE):
                out_file.write(chunk)

        stderr_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
        return_code = proc.wait(timeout=30)

        if return_code != 0:
            raise RuntimeError(
                f"Remote SSH backup failed (exit={return_code}) for {remote_db_path}: {stderr_text or 'no stderr'}"
            )
        if tmp_archive.stat().st_size == 0:
            raise RuntimeError(f"Received empty archive stream for {remote_db_path}")

        verify_gzip_archive(tmp_archive)
        os.replace(tmp_archive, final_archive)
        sha256 = compute_sha256(final_archive)
        checksum_path.write_text(f"{sha256}  {final_archive.name}\n", encoding="utf-8")
    except Exception:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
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
        "Remote backup succeeded: %s (%d bytes, sha256=%s..., pruned=%d)",
        final_archive.name,
        size_bytes,
        sha256[:12],
        len(pruned),
    )

    return RemoteBackupResult(
        remote_path=remote_db_path,
        archive_path=final_archive,
        checksum_path=checksum_path,
        sha256=sha256,
        size_bytes=size_bytes,
        pruned_files=pruned,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pull hot, integrity-checked SQLite backups from a remote Linux host over SSH."
    )
    parser.add_argument("--host", help="Remote SSH host or Tailscale IP (overrides REMOTE_SSH_HOST).")
    parser.add_argument("--user", help="Remote SSH username (overrides REMOTE_SSH_USER).")
    parser.add_argument("--port", type=int, help="Remote SSH port (default: 22).")
    parser.add_argument("--key", help="Path to SSH private key (overrides REMOTE_SSH_KEY).")
    parser.add_argument(
        "--db",
        action="append",
        dest="db_paths",
        help="Remote Linux path to a SQLite database (repeatable; overrides BACKUP_DB_PATHS).",
    )
    parser.add_argument("--out", dest="output_dir", help="Local output directory for archives.")
    parser.add_argument("--retention-days", type=int, help="Delete local archives older than N days.")
    parser.add_argument("--min-keep", type=int, help="Minimum archives to preserve per database.")
    parser.add_argument(
        "--batch",
        action="store_true",
        help="Enable SSH BatchMode=yes (fail immediately instead of prompting; for systemd).",
    )
    parser.add_argument("--env-file", default=".env", help="Path to .env file (default: .env).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning 0 on full success and 1 if any pull fails."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _build_parser().parse_args(argv)
    cfg = RemoteBackupConfig.from_env(args.env_file)

    ssh_host = args.host or cfg.ssh_host
    ssh_user = args.user or cfg.ssh_user
    ssh_port = cfg.ssh_port if args.port is None else args.port
    ssh_key = Path(args.key).expanduser() if args.key else cfg.ssh_key
    db_paths = tuple(args.db_paths) if args.db_paths else cfg.remote_db_paths
    output_dir = Path(args.output_dir).expanduser() if args.output_dir else cfg.output_dir
    retention_days = cfg.retention_days if args.retention_days is None else args.retention_days
    min_keep = cfg.min_keep if args.min_keep is None else args.min_keep
    batch_mode = True if args.batch else cfg.batch_mode

    if not ssh_host or not ssh_user:
        LOGGER.error("Missing SSH target. Set REMOTE_SSH_HOST and REMOTE_SSH_USER (or pass --host/--user).")
        return 1
    if not db_paths:
        LOGGER.error("No remote databases configured. Pass --db or set BACKUP_DB_PATHS in .env.")
        return 1

    failures = 0
    for remote_path in db_paths:
        try:
            pull_remote_sqlite_backup(
                ssh_host=ssh_host,
                ssh_user=ssh_user,
                remote_db_path=remote_path,
                output_dir=output_dir,
                ssh_port=ssh_port,
                ssh_key=ssh_key,
                connect_timeout=cfg.connect_timeout,
                batch_mode=batch_mode,
                retention_days=retention_days,
                min_keep=min_keep,
            )
        except Exception as exc:
            LOGGER.error("Remote backup failed for %s: %s", remote_path, exc)
            failures += 1

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
