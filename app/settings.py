from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int, minimum: int | None = None) -> int:
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default
    try:
        value = int(raw_value)
    except ValueError:
        return default
    if minimum is not None:
        return max(minimum, value)
    return value


def _float_env(name: str, default: float, minimum: float | None = None) -> float:
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default
    try:
        value = float(raw_value)
    except ValueError:
        return default
    if minimum is not None:
        return max(minimum, value)
    return value


def _clean_host(value: str | None) -> str | None:
    if not value:
        return None
    host = value.strip()
    if not host:
        return None
    if host.startswith("http://"):
        host = host[7:]
    elif host.startswith("https://"):
        host = host[8:]
    host = host.split("/", 1)[0].strip()
    return host or None


def save_local_env(host: str, secret: str, enable_control: bool | None = None) -> None:
    current = get_settings()
    clean_host = _clean_host(host)
    if not clean_host:
        raise ValueError("WISER_HOST is required")
    if not secret.strip():
        raise ValueError("WISER_SECRET is required")

    control_value = current.enable_control if enable_control is None else enable_control
    values = {
        "WISER_HOST": clean_host,
        "WISER_SECRET": secret.strip(),
        "WISER_POLL_INTERVAL_SECONDS": str(current.poll_interval_seconds),
        "WISER_ENABLE_CONTROL": "true" if control_value else "false",
        "APP_HOST": current.app_host,
        "APP_PORT": str(current.app_port),
    }
    lines = [f"{key}={value}" for key, value in values.items()]
    (PROJECT_ROOT / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for key, value in values.items():
        os.environ[key] = value
    get_settings.cache_clear()


@dataclass(frozen=True)
class Settings:
    wiser_host: str | None
    wiser_secret: str | None
    poll_interval_seconds: int
    enable_control: bool
    request_timeout_seconds: float
    app_host: str
    app_port: int

    @property
    def configured(self) -> bool:
        return bool(self.wiser_host and self.wiser_secret)


@lru_cache
def get_settings() -> Settings:
    return Settings(
        wiser_host=_clean_host(os.getenv("WISER_HOST")),
        wiser_secret=(os.getenv("WISER_SECRET") or "").strip() or None,
        poll_interval_seconds=_int_env("WISER_POLL_INTERVAL_SECONDS", 60, minimum=15),
        enable_control=_bool_env("WISER_ENABLE_CONTROL", False),
        request_timeout_seconds=_float_env("WISER_REQUEST_TIMEOUT_SECONDS", 8.0, minimum=1.0),
        app_host=os.getenv("APP_HOST", "127.0.0.1").strip() or "127.0.0.1",
        app_port=_int_env("APP_PORT", 8000, minimum=1),
    )
