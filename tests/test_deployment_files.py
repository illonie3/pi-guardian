"""Verify Linux deployment files (systemd units and install script) use strict LF endings."""

from __future__ import annotations

from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestDeploymentFiles(unittest.TestCase):
    def test_linux_files_exist_and_have_strict_lf_line_endings(self) -> None:
        files = [
            REPO_ROOT / "scripts" / "install_pi.sh",
            REPO_ROOT / "systemd" / "pi-guardian-watchdog.service",
            REPO_ROOT / "systemd" / "pi-guardian-watchdog.timer",
            REPO_ROOT / "systemd" / "pi-guardian-backup.service",
            REPO_ROOT / "systemd" / "pi-guardian-backup.timer",
        ]
        for path in files:
            self.assertTrue(path.is_file(), f"Missing deployment file: {path}")
            raw = path.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"CRLF detected in Linux file: {path}")

    def test_systemd_services_use_expected_placeholders(self) -> None:
        for name in ("pi-guardian-watchdog.service", "pi-guardian-backup.service"):
            text = (REPO_ROOT / "systemd" / name).read_text(encoding="utf-8")
            self.assertIn("__USER__", text)
            self.assertIn("__INSTALL_DIR__", text)
            self.assertIn("MemoryMax=", text)


if __name__ == "__main__":
    unittest.main()
