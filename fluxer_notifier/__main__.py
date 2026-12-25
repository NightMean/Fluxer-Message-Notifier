"""Command line entry point: single poll, poll loop, dry run and health check."""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback

from . import __version__
from .config import Config, ConfigError, load_config, read_env_file
from .fluxer import ApiError
from .log import log
from .mailer import FileMailer, SmtpMailer
from .notifier import Notifier
from .state import load_state, save_state

ERROR_NOTIFY_INTERVAL = 24 * 3600
HEALTH_GRACE_SECONDS = 3600  # allowed on top of the poll interval


def poll_once(config: Config) -> int:
    """Run one poll and email the owner about failures. Returns the exit status."""
    state = load_state(config.state_file)
    mailer = SmtpMailer(config)
    try:
        Notifier(config, state, mailer, lambda: save_state(config.state_file, state)).poll()
        return 0
    except Exception as exc:  # noqa: BLE001 - report and fail the run
        log(f"poll failed: {type(exc).__name__}: {exc}")
        report_failure(config, mailer, exc)
        return 1


def report_failure(config: Config, mailer: SmtpMailer, exc: Exception) -> None:
    kind, subject, text = describe_failure(exc)
    state = load_state(config.state_file)
    reported = state.setdefault("failures_reported", {})
    if time.time() - reported.get(kind, 0) <= ERROR_NOTIFY_INTERVAL:
        return
    try:
        mailer.send(mailer.new_message(subject, text))
    except Exception as mail_exc:  # noqa: BLE001 - the poll already failed; keep its outcome
        log(f"failed to send error email: {mail_exc}")
        return
    reported[kind] = time.time()
    save_state(config.state_file, state)


def describe_failure(exc: Exception) -> tuple[str, str, str]:
    """Kind (for rate limiting), subject and text of the error email."""
    if isinstance(exc, ApiError):
        detail = f"Error: {exc}\n{exc.body}"
        if exc.status == 401:
            return (
                "auth",
                "Fluxer monitor auth failure",
                "Fluxer rejected the session token and no replacement account is available "
                f"yet. The next poll tries again.\n\n{detail}",
            )
        if exc.code in ("UNKNOWN_GUILD", "UNKNOWN_CHANNEL"):
            return (
                "access",
                "Fluxer monitor lost access to community",
                "The notifier can no longer read a watched community. Check in Fluxer that its "
                f"account is still a member and is verified there.\n\n{detail}",
            )
    trace = "".join(traceback.format_exception(exc))[-4000:]
    return "error", "Fluxer monitor error", f"The notifier failed during a poll.\n\n{trace}"


def dry_run(config: Config, directory: str) -> int:
    state = load_state(config.state_file)
    if not (config.token or state.get("token")):
        print("--dry-run needs a session: set FLUXER_TOKEN or poll once first", file=sys.stderr)
        return 2
    state["last_register_at"] = time.time()  # never replace the account in a dry run
    Notifier(config, state, FileMailer(config, directory), lambda: None).poll()
    return 0


def run_loop(config: Config) -> None:
    while True:
        if poll_once(config) == 0:
            write_heartbeat(config.heartbeat_file)
        time.sleep(config.poll_interval)


def write_heartbeat(path: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as fh:
        fh.write(f"{time.time():.3f}\n")
    os.replace(tmp, path)


def healthcheck(config: Config) -> int:
    try:
        with open(config.heartbeat_file, encoding="ascii") as fh:
            age = time.time() - float(fh.read())
    except (OSError, ValueError):
        print("no successful poll yet", file=sys.stderr)
        return 1
    if age > config.poll_interval + HEALTH_GRACE_SECONDS:
        print(f"last successful poll is stale ({age:.0f}s old)", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="fluxer_notifier",
        description="Email new Fluxer messages from selected users. Polls once by default.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--loop", action="store_true", help="poll every POLL_INTERVAL_SECONDS")
    mode.add_argument("--healthcheck", action="store_true", help="check for a recent successful poll")
    mode.add_argument(
        "--dry-run", metavar="DIR", help="write emails to DIR as .eml files; send and save nothing"
    )
    parser.add_argument("--env-file", metavar="FILE", help="read settings from FILE as well")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args()

    try:
        env = read_env_file(args.env_file) if args.env_file else {}
        config = load_config({**env, **os.environ})
    except (OSError, ConfigError) as exc:
        print(exc, file=sys.stderr)
        return 2

    if args.healthcheck:
        return healthcheck(config)
    log(
        f"Fluxer Message Notifier {__version__}: watching {len(config.users)} user(s), "
        f"interval {config.poll_interval}s"
    )
    if args.dry_run:
        return dry_run(config, args.dry_run)
    if args.loop:
        run_loop(config)
    return poll_once(config)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("stopped")
        sys.exit(0)
