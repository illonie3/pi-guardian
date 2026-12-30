"""Zero-dependency Meta WhatsApp Cloud API notifier."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
import urllib.error
import urllib.request

from pi_guardian.config import WhatsAppConfig

LOGGER = logging.getLogger("pi_guardian.notifier")
MAX_WHATSAPP_CHARS = 4000


def sanitize_template_param(text: str, max_len: int = 880) -> str:
    """Strip newlines, tabs and consecutive spaces forbidden in Meta template variables."""
    lines = [line.strip() for line in text.replace("\r", "\n").splitlines() if line.strip()]
    clean = " | ".join(lines).replace("\t", " ")
    clean = re.sub(r"\s{2,}", " ", clean).strip()
    if len(clean) > max_len:
        clean = clean[: max_len - 3].rstrip() + "..."
    return clean or "Alert details unavailable."


def _post_graph_payload(cfg: WhatsAppConfig, payload: dict[str, Any], timeout: float) -> tuple[int, str]:
    url = f"https://graph.facebook.com/{cfg.graph_api_version}/{cfg.phone_number_id}/messages"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {cfg.token}",
            "Content-Type": "application/json",
            "User-Agent": "pi-guardian/0.1",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        return int(exc.code), err_body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, f"Network error: {exc}"


def send_whatsapp_alert(
    cfg: WhatsAppConfig,
    message: str,
    *,
    title: str = "pi-guardian alert",
    dry_run: bool = False,
    timeout: float = 15.0,
) -> bool:
    """Send a WhatsApp alert (with 2-parameter Meta template fallback if configured)."""
    clean_message = message.strip()[:MAX_WHATSAPP_CHARS]
    if dry_run:
        LOGGER.info("[DRY-RUN] WhatsApp alert suppressed (%s):\n%s", title, clean_message)
        return True

    if not cfg.is_configured:
        LOGGER.warning("WhatsApp credentials not configured; alert logged locally only:\n%s", clean_message)
        return False

    text_payload: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "to": cfg.recipient,
        "type": "text",
        "text": {"body": clean_message},
    }
    status, resp_text = _post_graph_payload(cfg, text_payload, timeout=timeout)
    if 200 <= status < 300:
        LOGGER.info("WhatsApp text alert delivered (HTTP %d).", status)
        return True

    LOGGER.warning("WhatsApp text alert failed (HTTP %d): %s", status, resp_text[:200])
    if not cfg.template_name:
        return False

    template_payload: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "to": cfg.recipient,
        "type": "template",
        "template": {
            "name": cfg.template_name,
            "language": {"code": cfg.template_lang},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": sanitize_template_param(title, max_len=60)},
                        {"type": "text", "text": sanitize_template_param(clean_message, max_len=880)},
                    ],
                }
            ],
        },
    }
    t_status, t_resp = _post_graph_payload(cfg, template_payload, timeout=timeout)
    if 200 <= t_status < 300:
        LOGGER.info("WhatsApp template fallback '%s' delivered (HTTP %d).", cfg.template_name, t_status)
        return True

    LOGGER.error("WhatsApp template fallback failed (HTTP %d): %s", t_status, t_resp[:200])
    return False
