"""Automated unit tests for pi_guardian.sqlite_backup."""

from __future__ import annotations

from datetime import datetime, timezone
import gzip
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pi_guardian.sqlite_backup import (  # noqa: E402
    backup_sqlite_database,
    compute_sha256,
    prune_old_backups,
    verify_sqlite_integrity,
)


def _create_sample_wal_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, label TEXT NOT NULL);")
        conn.executemany(
            "INSERT INTO records (label) VALUES (?);",
            [("record_alpha_1",), ("record_beta_42",)],
        )
        conn.commit()
    finally:
        conn.close()


class TestSqliteBackup(unittest.TestCase):
    def test_compressed_hot_backup_preserves_data_and_checksum(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_db = root / "app.db"
            out_dir = root / "backups"
            _create_sample_wal_db(src_db)

            fixed_ts = datetime(2026, 12, 29, 20, 30, 0, tzinfo=timezone.utc)
            result = backup_sqlite_database(
                src_db, out_dir, compress=True, retention_days=7, min_keep=2, timestamp=fixed_ts
            )

            self.assertTrue(result.archive_path.is_file())
            self.assertEqual(result.archive_path.name, "app_20261229T203000Z.db.gz")
            self.assertTrue(result.checksum_path.is_file())

            recorded_hash = result.checksum_path.read_text(encoding="utf-8").split()[0]
            self.assertEqual(recorded_hash, result.sha256)
            self.assertEqual(compute_sha256(result.archive_path), result.sha256)

            restored_db = root / "restored.db"
            with gzip.open(result.archive_path, "rb") as gz_in, restored_db.open("wb") as raw_out:
                raw_out.write(gz_in.read())

            self.assertTrue(verify_sqlite_integrity(restored_db))
            conn = sqlite3.connect(restored_db)
            try:
                rows = conn.execute("SELECT label FROM records ORDER BY id;").fetchall()
            finally:
                conn.close()
            self.assertEqual(rows, [("record_alpha_1",), ("record_beta_42",)])

    def test_retention_prunes_old_files_but_enforces_min_keep(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            now = time.time()
            ages_days = [1, 5, 10, 15]
            files: list[Path] = []

            for idx, age in enumerate(ages_days):
                archive = dest / f"memory_2026120{idx}T000000Z.db.gz"
                sidecar = Path(f"{archive}.sha256")
                archive.write_bytes(b"dummy")
                sidecar.write_text("abc  dummy\n", encoding="utf-8")
                mtime = now - (age * 86400)
                os.utime(archive, (mtime, mtime))
                files.append(archive)

            pruned = prune_old_backups(dest, "memory", retention_days=7, min_keep=3, now_ts=now)
            self.assertEqual(len(pruned), 1)
            self.assertEqual(pruned[0], files[3])
            self.assertFalse(Path(f"{files[3]}.sha256").exists())
            self.assertTrue(files[2].exists())

    def test_missing_source_raises_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                backup_sqlite_database(Path(tmp) / "does_not_exist.db", Path(tmp) / "out")


if __name__ == "__main__":
    unittest.main()
