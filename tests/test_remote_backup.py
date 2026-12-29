"""Automated unit tests for pi_guardian.remote_backup (mocked SSH transport)."""

from __future__ import annotations

from datetime import datetime, timezone
import gzip
import io
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pi_guardian.remote_backup import (  # noqa: E402
    build_ssh_command,
    pull_remote_sqlite_backup,
)
from pi_guardian.sqlite_backup import compute_sha256, verify_sqlite_integrity  # noqa: E402


class _FakePopen:
    def __init__(self, stdout_bytes: bytes, stderr_bytes: bytes = b"", returncode: int = 0) -> None:
        self.stdout = io.BytesIO(stdout_bytes)
        self.stderr = io.BytesIO(stderr_bytes)
        self._returncode = returncode
        self._done = False

    def wait(self, timeout: int | None = None) -> int:
        self._done = True
        return self._returncode

    def poll(self) -> int | None:
        return self._returncode if self._done else None

    def kill(self) -> None:
        self._done = True


def _make_gzipped_sqlite_bytes() -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "sample.db"
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT);")
            conn.execute("INSERT INTO notes (body) VALUES ('hello from remote host');")
            conn.commit()
        finally:
            conn.close()
        return gzip.compress(db_path.read_bytes())


class TestRemoteBackup(unittest.TestCase):
    def test_build_ssh_command_includes_options_and_quotes_path(self) -> None:
        cmd = build_ssh_command(
            ssh_host="100.64.0.10",
            ssh_user="backupuser",
            remote_db_path="/home/backupuser/my dir/app.db",
            ssh_port=2222,
            ssh_key=Path("/home/pi/.ssh/id_ed25519"),
            batch_mode=True,
        )
        self.assertEqual(cmd[0], "ssh")
        self.assertIn("-p", cmd)
        self.assertIn("2222", cmd)
        self.assertIn("BatchMode=yes", cmd)
        self.assertIn("-i", cmd)
        self.assertEqual(cmd[-2], "backupuser@100.64.0.10")
        self.assertIn("'/home/backupuser/my dir/app.db'", cmd[-1])

    def test_pull_remote_backup_stores_valid_archive_and_sha256(self) -> None:
        payload = _make_gzipped_sqlite_bytes()
        fake_proc = _FakePopen(stdout_bytes=payload, returncode=0)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "backups"
            fixed_ts = datetime(2026, 12, 29, 21, 0, 0, tzinfo=timezone.utc)

            with patch("pi_guardian.remote_backup.subprocess.Popen", return_value=fake_proc):
                result = pull_remote_sqlite_backup(
                    ssh_host="100.64.0.10",
                    ssh_user="backupuser",
                    remote_db_path="/home/backupuser/app/app.db",
                    output_dir=out_dir,
                    timestamp=fixed_ts,
                )

            self.assertEqual(result.archive_path.name, "app_20261229T210000Z.db.gz")
            self.assertTrue(result.archive_path.is_file())
            self.assertEqual(compute_sha256(result.archive_path), result.sha256)

            restored = Path(tmp) / "restored.db"
            restored.write_bytes(gzip.decompress(result.archive_path.read_bytes()))
            self.assertTrue(verify_sqlite_integrity(restored))

    def test_pull_remote_backup_rejects_truncated_stream_and_cleans_tmp(self) -> None:
        truncated = _make_gzipped_sqlite_bytes()[:25]
        fake_proc = _FakePopen(stdout_bytes=truncated, returncode=0)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "backups"
            with patch("pi_guardian.remote_backup.subprocess.Popen", return_value=fake_proc):
                with self.assertRaises(RuntimeError):
                    pull_remote_sqlite_backup(
                        ssh_host="100.64.0.10",
                        ssh_user="backupuser",
                        remote_db_path="/home/backupuser/app/app.db",
                        output_dir=out_dir,
                    )

            target_dir = out_dir / "app"
            self.assertEqual(list(target_dir.iterdir()), [])

    def test_pull_remote_backup_raises_on_nonzero_exit(self) -> None:
        fake_proc = _FakePopen(stdout_bytes=b"", stderr_bytes=b"Database not found", returncode=2)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "backups"
            with patch("pi_guardian.remote_backup.subprocess.Popen", return_value=fake_proc):
                with self.assertRaises(RuntimeError) as ctx:
                    pull_remote_sqlite_backup(
                        ssh_host="100.64.0.10",
                        ssh_user="backupuser",
                        remote_db_path="/home/backupuser/missing.db",
                        output_dir=out_dir,
                    )

            self.assertIn("Database not found", str(ctx.exception))
            self.assertEqual(list((out_dir / "missing").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
