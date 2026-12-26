"""Settings, read from environment variables and validated at startup."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo


# The search never looks back more than 7 days, so longer intervals would skip messages.
MAX_POLL_INTERVAL = 6 * 24 * 3600
ADDRESS = r"[^\s<>@,;\"]+@[^\s<>@,;\"]+"
RECIPIENT = rf'(?:{ADDRESS}|(?:"[^"]*"|[^<>@,;"]*)\s*<{ADDRESS}>)'
RECIPIENTS_RE = re.compile(rf"{RECIPIENT}(?:\s*,\s*{RECIPIENT})*")


class ConfigError(Exception):
    def __init__(self, message: str, problems: list[str] | None = None):
        super().__init__("\n  - ".join([message, *(problems or [])]))
        self.problems = problems or []


def recipients(value: str) -> str:
    """Check addresses here: Python silently drops the ones it cannot separate."""
    if not RECIPIENTS_RE.fullmatch(value):
        raise ValueError(f"expected email addresses separated by commas, received {value!r}")
    return value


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

    email_to = text("FLUXER_EMAIL_TO", required=True)
    if email_to:
        try:
            recipients(email_to)
        except ValueError as exc:
            problems.append(f"FLUXER_EMAIL_TO: {exc}")
    poll_interval = positive_int("POLL_INTERVAL_SECONDS", 10800)
    if poll_interval > MAX_POLL_INTERVAL:
        problems.append(f"POLL_INTERVAL_SECONDS: at most {MAX_POLL_INTERVAL} (6 days)")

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
        email_to=email_to,
        poll_interval=poll_interval,
        state_file=state_file,
        heartbeat_file=os.path.join(os.path.dirname(state_file), "last_successful_run"),
        timezone=timezone,
    )
    if problems:
        raise ConfigError("invalid configuration:", problems)
    return config
