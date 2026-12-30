"""External HTTP/TCP watchdog with stateful anti-flapping and WhatsApp alerts."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import socket
import sys
import time
from typing import Any
import urllib.error
import urllib.request

from pi_guardian.config import WatchdogConfig, WhatsAppConfig
from pi_guardian.notifier import send_whatsapp_alert

LOGGER = logging.getLogger("pi_guardian.watchdog")


@dataclass(frozen=True)
class ProbeResult:
    """Result of a single HTTP or TCP availability probe."""

    target: str
    kind: str
    ok: bool
    latency_ms: int
    detail: str


@dataclass(frozen=True)
class AlertEvent:
    """State transition event that should trigger an external notification."""

    event_type: str  # "DOWN" or "RECOVERY"
    target: str
    kind: str
    detail: str
    consecutive_failures: int


def probe_http(url: str, timeout: float = 10.0) -> ProbeResult:
    """Run an HTTP GET probe (accepts 2xx/3xx status codes)."""
    start = time.monotonic()
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": "pi-guardian-watchdog/0.1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            resp.read(256)
            latency_ms = int((time.monotonic() - start) * 1000)
            ok = 200 <= status < 400
            return ProbeResult(url, "http", ok, latency_ms, f"HTTP {status}")
    except urllib.error.HTTPError as exc:
        latency_ms = int((time.monotonic() - start) * 1000)
        return ProbeResult(url, "http", False, latency_ms, f"HTTP {exc.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        latency_ms = int((time.monotonic() - start) * 1000)
        reason = getattr(exc, "reason", exc)
        return ProbeResult(url, "http", False, latency_ms, f"Network error: {reason}")


def parse_tcp_target(target: str) -> tuple[str, int]:
    """Parse 'host:port' (including bracketed IPv6 '[::1]:22') into (host, port)."""
    raw = target.strip()
    if ":" not in raw:
        raise ValueError(f"TCP target must use 'host:port' format: {target!r}")
    host_part, port_part = raw.rsplit(":", 1)
    host = host_part.strip().strip("[]")
    port = int(port_part.strip())
    if not host or not (1 <= port <= 65535):
        raise ValueError(f"Invalid TCP target: {target!r}")
    return host, port


def probe_tcp(target: str, timeout: float = 10.0) -> ProbeResult:
    """Run a TCP connect probe without requiring root/ICMP privileges."""
    start = time.monotonic()
    try:
        host, port = parse_tcp_target(target)
        with socket.create_connection((host, port), timeout=timeout):
            latency_ms = int((time.monotonic() - start) * 1000)
            return ProbeResult(target, "tcp", True, latency_ms, f"TCP {port} open")
    except (ValueError, TimeoutError, OSError) as exc:
        latency_ms = int((time.monotonic() - start) * 1000)
        return ProbeResult(target, "tcp", False, latency_ms, f"TCP error: {exc}")


def load_state(state_file: Path) -> dict[str, dict[str, Any]]:
    """Load persisted per-target watchdog state from JSON."""
    if not state_file.is_file():
        return {}
    try:
        raw = json.loads(state_file.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (json.JSONDecodeError, OSError) as exc:
        LOGGER.warning("Ignoring unreadable watchdog state file %s: %s", state_file, exc)
        return {}


def save_state(state_file: Path, state: dict[str, dict[str, Any]]) -> None:
    """Atomically persist watchdog state JSON (.tmp + os.replace)."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_file.parent / f".{state_file.name}.tmp"
    tmp_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_file)


def evaluate_probes(
    results: list[ProbeResult],
    previous_state: dict[str, dict[str, Any]],
    *,
    failure_threshold: int = 3,
    now_iso: str | None = None,
) -> tuple[dict[str, dict[str, Any]], list[AlertEvent]]:
    """Update per-target state and emit DOWN/RECOVERY events with anti-flapping."""
    ts = now_iso or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    threshold = max(1, failure_threshold)
    new_state: dict[str, dict[str, Any]] = dict(previous_state)
    events: list[AlertEvent] = []

    for res in results:
        prev = previous_state.get(res.target, {})
        prev_status = str(prev.get("status", "up"))
        prev_failures = int(prev.get("consecutive_failures", 0))

        if res.ok:
            if prev_status == "down":
                events.append(
                    AlertEvent(
                        event_type="RECOVERY",
                        target=res.target,
                        kind=res.kind,
                        detail=f"{res.detail} ({res.latency_ms} ms)",
                        consecutive_failures=0,
                    )
                )
            new_state[res.target] = {
                "kind": res.kind,
                "status": "up",
                "consecutive_failures": 0,
                "last_checked": ts,
                "last_detail": res.detail,
                "last_latency_ms": res.latency_ms,
            }
        else:
            failures = prev_failures + 1
            if failures >= threshold:
                status = "down"
                if prev_status != "down":
                    events.append(
                        AlertEvent(
                            event_type="DOWN",
                            target=res.target,
                            kind=res.kind,
                            detail=res.detail,
                            consecutive_failures=failures,
                        )
                    )
            else:
                status = "degraded"

            new_state[res.target] = {
                "kind": res.kind,
                "status": status,
                "consecutive_failures": failures,
                "last_checked": ts,
                "last_detail": res.detail,
                "last_latency_ms": res.latency_ms,
            }

    return new_state, events


def format_alert_message(events: list[AlertEvent], node_name: str = "pi-guardian") -> str:
    """Format state transition events into a concise WhatsApp alert message."""
    lines = [f"[{node_name}] Watchdog status change:"]
    for ev in events:
        if ev.event_type == "DOWN":
            lines.append(
                f"- DOWN [{ev.kind.upper()}] {ev.target}: {ev.detail} "
                f"({ev.consecutive_failures} consecutive failures)"
            )
        else:
            lines.append(f"- RECOVERY [{ev.kind.upper()}] {ev.target}: {ev.detail}")
    return "\n".join(lines)


def run_watchdog_cycle(
    cfg: WatchdogConfig,
    wa_cfg: WhatsAppConfig,
) -> tuple[list[ProbeResult], list[AlertEvent]]:
    """Run all configured probes, persist state and dispatch any alerts."""
    results: list[ProbeResult] = []
    for url in cfg.http_targets:
        res = probe_http(url, timeout=cfg.timeout_seconds)
        results.append(res)
        LOGGER.info("Probe [HTTP] %s -> %s (%s, %d ms)", res.target, "OK" if res.ok else "FAIL", res.detail, res.latency_ms)

    for tcp_target in cfg.tcp_targets:
        res = probe_tcp(tcp_target, timeout=cfg.timeout_seconds)
        results.append(res)
        LOGGER.info("Probe [TCP]  %s -> %s (%s, %d ms)", res.target, "OK" if res.ok else "FAIL", res.detail, res.latency_ms)

    previous_state = load_state(cfg.state_file)
    new_state, events = evaluate_probes(
        results,
        previous_state,
        failure_threshold=cfg.failure_threshold,
    )

    if events:
        alert_text = format_alert_message(events)
        alert_title = "Watchdog DOWN" if any(e.event_type == "DOWN" for e in events) else "Watchdog RECOVERY"
        delivered = send_whatsapp_alert(wa_cfg, alert_text, title=alert_title, dry_run=cfg.dry_run)
        if not delivered:
            LOGGER.warning("Alert delivery failed; preserving previous status for retry on next cycle.")
            for ev in events:
                prev_entry = previous_state.get(ev.target, {})
                new_state[ev.target]["status"] = str(prev_entry.get("status", "up"))
                if ev.event_type == "RECOVERY":
                    new_state[ev.target]["consecutive_failures"] = int(
                        prev_entry.get("consecutive_failures", cfg.failure_threshold)
                    )

    save_state(cfg.state_file, new_state)

    return results, events


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="External HTTP/TCP watchdog with anti-flapping state and WhatsApp alerts."
    )
    parser.add_argument("--http", action="append", dest="http_targets", help="HTTP/HTTPS URL to probe (repeatable).")
    parser.add_argument("--tcp", action="append", dest="tcp_targets", help="TCP host:port to probe (repeatable).")
    parser.add_argument("--timeout", type=float, help="Probe timeout in seconds.")
    parser.add_argument("--threshold", type=int, help="Consecutive failures required before DOWN alert.")
    parser.add_argument("--state-file", help="Path to JSON state file.")
    parser.add_argument("--dry-run", action="store_true", help="Log alerts locally without calling Meta API.")
    parser.add_argument("--strict-exit", action="store_true", help="Return exit code 2 if any probe fails.")
    parser.add_argument("--env-file", default=".env", help="Path to .env file (default: .env).")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for single-shot execution (ideal for systemd timers)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _build_parser().parse_args(argv)
    base_cfg = WatchdogConfig.from_env(args.env_file)
    wa_cfg = WhatsAppConfig.from_env(args.env_file)

    cfg = WatchdogConfig(
        http_targets=tuple(args.http_targets) if args.http_targets else base_cfg.http_targets,
        tcp_targets=tuple(args.tcp_targets) if args.tcp_targets else base_cfg.tcp_targets,
        timeout_seconds=base_cfg.timeout_seconds if args.timeout is None else max(1.0, args.timeout),
        failure_threshold=base_cfg.failure_threshold if args.threshold is None else max(1, args.threshold),
        state_file=Path(args.state_file).expanduser() if args.state_file else base_cfg.state_file,
        dry_run=True if args.dry_run else base_cfg.dry_run,
    )

    if not cfg.http_targets and not cfg.tcp_targets:
        LOGGER.error("No targets configured. Pass --http/--tcp or set WATCHDOG_*_TARGETS in .env.")
        return 1

    results, _ = run_watchdog_cycle(cfg, wa_cfg)
    if args.strict_exit and any(not r.ok for r in results):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
