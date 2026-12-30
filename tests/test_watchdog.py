"""Automated unit tests for pi_guardian.watchdog and pi_guardian.notifier."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from pi_guardian.config import WatchdogConfig, WhatsAppConfig  # noqa: E402
from pi_guardian.notifier import sanitize_template_param, send_whatsapp_alert  # noqa: E402
from pi_guardian.watchdog import (  # noqa: E402
    ProbeResult,
    evaluate_probes,
    format_alert_message,
    load_state,
    parse_tcp_target,
    run_watchdog_cycle,
    save_state,
)


class TestWatchdogStateMachine(unittest.TestCase):
    def test_anti_flapping_triggers_down_only_at_threshold_and_recovers_once(self) -> None:
        target = "https://service-a.example.com"
        fail = [ProbeResult(target, "http", False, 120, "HTTP 502")]
        ok = [ProbeResult(target, "http", True, 45, "HTTP 200")]

        state, events = evaluate_probes(fail, {}, failure_threshold=3, now_iso="2026-12-29T20:00:00Z")
        self.assertEqual(events, [])
        self.assertEqual(state[target]["status"], "degraded")

        state, events = evaluate_probes(fail, state, failure_threshold=3, now_iso="2026-12-29T20:05:00Z")
        self.assertEqual(events, [])
        self.assertEqual(state[target]["consecutive_failures"], 2)

        state, events = evaluate_probes(fail, state, failure_threshold=3, now_iso="2026-12-29T20:10:00Z")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, "DOWN")
        self.assertEqual(state[target]["status"], "down")
        self.assertIn("DOWN [HTTP] https://service-a.example.com", format_alert_message(events))

        state, events = evaluate_probes(fail, state, failure_threshold=3, now_iso="2026-12-29T20:15:00Z")
        self.assertEqual(events, [])
        self.assertEqual(state[target]["consecutive_failures"], 4)

        state, events = evaluate_probes(ok, state, failure_threshold=3, now_iso="2026-12-29T20:20:00Z")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].event_type, "RECOVERY")
        self.assertEqual(state[target]["status"], "up")
        self.assertEqual(state[target]["consecutive_failures"], 0)
        self.assertIn("RECOVERY [HTTP] https://service-a.example.com", format_alert_message(events))

    def test_transient_glitch_resets_without_alert(self) -> None:
        target = "https://service-b.example.com"
        fail = [ProbeResult(target, "http", False, 50, "Network error: timeout")]
        ok = [ProbeResult(target, "http", True, 30, "HTTP 200")]

        state, events = evaluate_probes(fail, {}, failure_threshold=3)
        self.assertEqual(events, [])
        state, events = evaluate_probes(ok, state, failure_threshold=3)
        self.assertEqual(events, [])
        self.assertEqual(state[target]["status"], "up")
        self.assertEqual(state[target]["consecutive_failures"], 0)

    def test_state_roundtrip_and_tcp_parser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state" / "watchdog_state.json"
            sample = {"https://service-a.example.com": {"status": "up", "consecutive_failures": 0}}
            save_state(path, sample)
            self.assertEqual(load_state(path), sample)

        self.assertEqual(parse_tcp_target("100.64.0.10:22"), ("100.64.0.10", 22))
        self.assertEqual(parse_tcp_target("[::1]:8001"), ("::1", 8001))
        with self.assertRaises(ValueError):
            parse_tcp_target("missing-port")

    def test_sanitize_template_param_strips_forbidden_whitespace(self) -> None:
        raw = "Line 1\n\tLine    2\r\nLine 3"
        clean = sanitize_template_param(raw, max_len=100)
        self.assertEqual(clean, "Line 1 | Line 2 | Line 3")
        self.assertNotIn("\n", clean)
        self.assertNotIn("\t", clean)

    def test_notifier_dry_run_and_two_param_template_fallback(self) -> None:
        cfg = WhatsAppConfig(
            token="fake-token",
            phone_number_id="123456",
            recipient="33600000000",
            template_name="watchdog_alert",
            template_lang="fr",
        )
        self.assertTrue(send_whatsapp_alert(cfg, "test message", title="Watchdog", dry_run=True))

        with patch(
            "pi_guardian.notifier._post_graph_payload",
            side_effect=[(400, "window expired"), (200, '{"messages":[]}')],
        ) as mock_post:
            delivered = send_whatsapp_alert(
                cfg,
                "Line 1\nLine 2",
                title="Watchdog DOWN",
                dry_run=False,
            )
            self.assertTrue(delivered)
            self.assertEqual(mock_post.call_count, 2)
            template_payload = mock_post.call_args_list[1].args[1]
            params = template_payload["template"]["components"][0]["parameters"]
            self.assertEqual(params[0]["text"], "Watchdog DOWN")
            self.assertEqual(params[1]["text"], "Line 1 | Line 2")


    def test_notifier_handles_network_error_without_crashing(self) -> None:
        cfg = WhatsAppConfig(
            token="fake-token",
            phone_number_id="123456",
            recipient="33600000000",
        )
        with patch(
            "pi_guardian.notifier.urllib.request.urlopen",
            side_effect=urllib.error.URLError("DNS lookup failed"),
        ):
            self.assertFalse(send_whatsapp_alert(cfg, "test message", dry_run=False))

    def test_watchdog_cycle_retries_down_alert_after_delivery_failure(self) -> None:
        target = "https://service-a.example.com"
        fail_probe = ProbeResult(target, "http", False, 100, "HTTP 503")
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state" / "watchdog_state.json"
            cfg = WatchdogConfig(
                http_targets=(target,),
                tcp_targets=(),
                failure_threshold=1,
                state_file=state_file,
                dry_run=False,
            )
            wa_cfg = WhatsAppConfig()

            with (
                patch("pi_guardian.watchdog.probe_http", return_value=fail_probe),
                patch("pi_guardian.watchdog.send_whatsapp_alert", return_value=False) as mock_send,
            ):
                _, events_1 = run_watchdog_cycle(cfg, wa_cfg)
                self.assertEqual(len(events_1), 1)
                self.assertEqual(events_1[0].event_type, "DOWN")
                self.assertEqual(mock_send.call_count, 1)
                self.assertEqual(load_state(state_file)[target]["status"], "up")

            with (
                patch("pi_guardian.watchdog.probe_http", return_value=fail_probe),
                patch("pi_guardian.watchdog.send_whatsapp_alert", return_value=True) as mock_send,
            ):
                _, events_2 = run_watchdog_cycle(cfg, wa_cfg)
                self.assertEqual(len(events_2), 1)
                self.assertEqual(events_2[0].event_type, "DOWN")
                self.assertEqual(mock_send.call_count, 1)
                self.assertEqual(load_state(state_file)[target]["status"], "down")


if __name__ == "__main__":
    unittest.main()
