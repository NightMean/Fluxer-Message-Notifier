"""Settings, read from environment variables and validated at startup."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    monitors_file: str
    token: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    email_to: str
    poll_interval: int
    state_file: str
    heartbeat_file: str
    timezone: ZoneInfo


def read_env_file(path: str) -> dict[str, str]:
    values = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw or raw.startswith("#") or "=" not in raw:
                continue
            key, value = raw.split("=", 1)
            values[key.strip()] = value.strip().strip("'\"")
    return values


def load_config(env: Mapping[str, str]) -> Config:
    """Build the configuration, reporting every problem in one error."""
    problems: list[str] = []

    def text(name: str, default: str = "", *, required: bool = False) -> str:
        value = (env.get(name) or "").strip() or default
        if required and not value:
            problems.append(f"{name} is required")
        return value

    def positive_int(name: str, default: int) -> int:
        value = text(name, str(default))
        if value.isascii() and value.isdigit() and int(value) > 0:
            return int(value)
        problems.append(f"{name}: expected a positive whole number, received {value!r}")
        return default

    tz_name = text("TZ", "UTC")
    try:
        timezone = ZoneInfo(tz_name)
    except (KeyError, ValueError, OSError):
        problems.append(f"TZ: unknown time zone {tz_name!r}")
        timezone = None

    state_file = text("FLUXER_STATE_FILE", os.path.join("data", "state.json"))
    config = Config(
        monitors_file=text("FLUXER_MONITORS_FILE", "monitors.toml"),
        token=text("FLUXER_TOKEN"),
        smtp_host=text("FLUXER_SMTP_HOST", "smtp.gmail.com"),
        smtp_port=positive_int("FLUXER_SMTP_PORT", 587),
        smtp_user=text("FLUXER_EMAIL_ADDRESS", required=True),
        smtp_password=text("FLUXER_EMAIL_PASSWORD", required=True),
        email_to=text("FLUXER_EMAIL_TO", required=True),
        poll_interval=positive_int("POLL_INTERVAL_SECONDS", 10800),
        state_file=state_file,
        heartbeat_file=os.path.join(os.path.dirname(state_file), "last_successful_run"),
        timezone=timezone,
    )
    if problems:
        raise ConfigError("invalid configuration:\n  - " + "\n  - ".join(problems))
    return config
