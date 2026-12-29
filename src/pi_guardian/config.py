"""Lightweight configuration loader for pi-guardian (zero external dependencies)."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


def load_dotenv(env_path: Path | str = ".env") -> None:
    """Load key=value pairs from a .env file without overriding existing env vars."""
    path = Path(env_path)
    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue

        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]

        os.environ.setdefault(key, value)


def _parse_bool(raw: str, default: bool) -> bool:
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _split_csv(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class BackupConfig:
    """Validated settings for local SQLite backup jobs."""

    db_paths: tuple[Path, ...]
    output_dir: Path
    retention_days: int = 7
    min_keep: int = 3
    compress: bool = True

    @classmethod
    def from_env(cls, env_path: Path | str = ".env") -> BackupConfig:
        """Build BackupConfig from environment variables (with optional .env fallback)."""
        load_dotenv(env_path)

        db_paths = tuple(
            Path(item).expanduser()
            for item in _split_csv(os.environ.get("BACKUP_DB_PATHS", ""))
        )
        output_dir = Path(os.environ.get("BACKUP_OUTPUT_DIR", "./backups")).expanduser()
        retention_days = max(0, int(os.environ.get("BACKUP_RETENTION_DAYS", "7")))
        min_keep = max(1, int(os.environ.get("BACKUP_MIN_KEEP", "3")))
        compress = _parse_bool(os.environ.get("BACKUP_COMPRESS", "true"), default=True)

        return cls(
            db_paths=db_paths,
            output_dir=output_dir,
            retention_days=retention_days,
            min_keep=min_keep,
            compress=compress,
        )


@dataclass(frozen=True)
class RemoteBackupConfig:
    """Validated settings for pulling hot SQLite snapshots over SSH."""

    ssh_host: str
    ssh_user: str
    remote_db_paths: tuple[str, ...]
    output_dir: Path
    ssh_port: int = 22
    ssh_key: Path | None = None
    connect_timeout: int = 15
    batch_mode: bool = False
    retention_days: int = 7
    min_keep: int = 3

    @classmethod
    def from_env(cls, env_path: Path | str = ".env") -> RemoteBackupConfig:
        """Build RemoteBackupConfig from environment variables."""
        load_dotenv(env_path)

        raw_key = os.environ.get("REMOTE_SSH_KEY", "").strip()
        ssh_key = Path(raw_key).expanduser() if raw_key else None

        return cls(
            ssh_host=os.environ.get("REMOTE_SSH_HOST", "").strip(),
            ssh_user=os.environ.get("REMOTE_SSH_USER", "").strip(),
            remote_db_paths=_split_csv(os.environ.get("BACKUP_DB_PATHS", "")),
            output_dir=Path(os.environ.get("BACKUP_OUTPUT_DIR", "./backups")).expanduser(),
            ssh_port=int(os.environ.get("REMOTE_SSH_PORT", "22")),
            ssh_key=ssh_key,
            connect_timeout=max(1, int(os.environ.get("REMOTE_SSH_CONNECT_TIMEOUT", "15"))),
            batch_mode=_parse_bool(os.environ.get("REMOTE_SSH_BATCH_MODE", "false"), default=False),
            retention_days=max(0, int(os.environ.get("BACKUP_RETENTION_DAYS", "7"))),
            min_keep=max(1, int(os.environ.get("BACKUP_MIN_KEEP", "3"))),
        )


@dataclass(frozen=True)
class WhatsAppConfig:
    """Meta WhatsApp Cloud API credentials loaded from environment."""

    token: str = ""
    phone_number_id: str = ""
    recipient: str = ""
    graph_api_version: str = "v21.0"
    template_name: str = ""
    template_lang: str = "fr"

    @property
    def is_configured(self) -> bool:
        return bool(self.token and self.phone_number_id and self.recipient)

    @classmethod
    def from_env(cls, env_path: Path | str = ".env") -> WhatsAppConfig:
        load_dotenv(env_path)
        return cls(
            token=os.environ.get("WHATSAPP_TOKEN", "").strip(),
            phone_number_id=os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            recipient=os.environ.get("WHATSAPP_RECIPIENT", "").strip(),
            graph_api_version=os.environ.get("WHATSAPP_GRAPH_API_VERSION", "v21.0").strip() or "v21.0",
            template_name=os.environ.get("WHATSAPP_TEMPLATE_NAME", "").strip(),
            template_lang=os.environ.get("WHATSAPP_TEMPLATE_LANG", "fr").strip() or "fr",
        )


@dataclass(frozen=True)
class WatchdogConfig:
    """Validated settings for external HTTP/TCP watchdog probes."""

    http_targets: tuple[str, ...]
    tcp_targets: tuple[str, ...]
    timeout_seconds: float = 10.0
    failure_threshold: int = 3
    state_file: Path = Path("./state/watchdog_state.json")
    dry_run: bool = False

    @classmethod
    def from_env(cls, env_path: Path | str = ".env") -> WatchdogConfig:
        load_dotenv(env_path)
        return cls(
            http_targets=_split_csv(os.environ.get("WATCHDOG_HTTP_TARGETS", "")),
            tcp_targets=_split_csv(os.environ.get("WATCHDOG_TCP_TARGETS", "")),
            timeout_seconds=max(1.0, float(os.environ.get("WATCHDOG_TIMEOUT_SECONDS", "10"))),
            failure_threshold=max(1, int(os.environ.get("WATCHDOG_FAILURE_THRESHOLD", "3"))),
            state_file=Path(
                os.environ.get("WATCHDOG_STATE_FILE", "./state/watchdog_state.json")
            ).expanduser(),
            dry_run=_parse_bool(os.environ.get("WATCHDOG_DRY_RUN", "false"), default=False),
        )
