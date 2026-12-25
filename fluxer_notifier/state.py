"""Persistent state: session, watched pairs and the ids of reported messages."""

from __future__ import annotations

import json
import os

LEGACY_KEYS = (
    "author_id",
    "author_profile",
    "auth_failure_notified",
    "baseline_done",
    "channel_id",
    "channel_name",
    "fresh_account",
    "guild_id",
    "guild_name",
    "last_error_notified_at",
    "last_seen_id",
    "user",
)


class StateError(Exception):
    pass


def watch_key(guild_id: str, user_id: str) -> str:
    return f"{guild_id}:{user_id}"


def migrate(state: dict) -> dict:
    """Convert the single-user layout, so its history is not reported again."""
    if state.get("baseline_done") and state.get("guild_id") and state.get("author_id"):
        state.setdefault("watching", [watch_key(state["guild_id"], state["author_id"])])
    for key in LEGACY_KEYS:
        state.pop(key, None)
    return state


def load_state(path: str) -> dict:
    """Read the state. Only a missing file means a first run.

    Treating a damaged file as empty would silently replace the Fluxer account.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            return migrate(json.load(fh))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as exc:
        raise StateError(f"cannot read state file {path}: {exc}") from exc


def save_state(path: str, state: dict) -> None:
    """Replace the state file atomically. It holds the session token: owner-only."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
