"""Persistent state: session, and per monitor its progress and reported messages."""

from __future__ import annotations

import json
import os


class StateError(Exception):
    pass


def load_state(path: str) -> dict:
    """Read the state. Only a missing file means a first run.

    Treating a damaged file as empty would silently replace the Fluxer account.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise StateError(f"cannot read state file {path}: {exc}") from exc
    if not isinstance(state, dict):
        raise StateError(f"cannot read state file {path}: expected a JSON object")
    return state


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
