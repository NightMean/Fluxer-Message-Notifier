"""Settings, read from environment variables and validated at startup."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo

MAX_USERS = 100  # the search API accepts at most 100 author ids


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    users: dict[str, str]  # user id -> label, "" to use the Fluxer username
    guilds: dict[str, str]  # community id -> label, "" to use the community name
    invites: tuple[str, ...]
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


def parse_labeled_ids(value: str) -> dict[str, str]:
    """Parse ``id[:Label],id[:Label]`` into an id to label mapping."""
    result = {}
    for entry in filter(None, (part.strip() for part in value.split(","))):
        item_id, _, label = entry.partition(":")
        item_id = item_id.strip()
        if not (item_id.isascii() and item_id.isdigit()):
            raise ValueError(f"expected a numeric ID or ID:Label, received {entry!r}")
        result[item_id] = " ".join(label.split())
    return result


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

    def labeled_ids(name: str, *, required: bool = False) -> dict[str, str]:
        try:
            return parse_labeled_ids(text(name, required=required))
        except ValueError as exc:
            problems.append(f"{name}: {exc}")
            return {}

    users = labeled_ids("FLUXER_USER_IDS", required=True)
    if len(users) > MAX_USERS:
        problems.append(f"FLUXER_USER_IDS: at most {MAX_USERS} users, received {len(users)}")

    tz_name = text("TZ", "UTC")
    try:
        timezone = ZoneInfo(tz_name)
    except (KeyError, ValueError, OSError):
        problems.append(f"TZ: unknown time zone {tz_name!r}")
        timezone = None

    state_file = text("FLUXER_STATE_FILE", os.path.join("data", "state.json"))
    config = Config(
        users=users,
        guilds=labeled_ids("FLUXER_GUILD_IDS"),
        invites=tuple(filter(None, (code.strip() for code in text("FLUXER_INVITES").split(",")))),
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
