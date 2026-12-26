"""Command line entry point: single poll, poll loop, dry run and health check."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from dataclasses import replace
from typing import NamedTuple

from . import __version__
from .config import Config, ConfigError, load_config, read_env_file
from .discord import FilePoster
from .errors import ApiError, Failure, PollFailed, is_transient
from .failures import explain, keys_of, log_failure
from .layout import compose_notice
from .log import log
from .mailer import FileMailer, SmtpMailer
from .monitors import load_monitors, wants_failure_emails
from .notifier import Notifier
from .state import StateError, load_state, save_state

ERROR_NOTIFY_INTERVAL = 24 * 3600
TRANSIENT_ALERT_AFTER = 3 * 3600  # outages that end sooner are only logged
FIRST_RETRY_SECONDS = 300
HEALTH_GRACE_SECONDS = 3600  # allowed on top of the poll interval


class FailureReporter:
    """Emails the owner about failed polls, at most once a day about the same one.

    ``failure_emails = false`` in the monitors file turns this off. The log has every failure.
    """

    def __init__(self, config: Config, mailer: SmtpMailer):
        self.config = config
        self.mailer = mailer
        self.record: dict = {}  # also kept in memory, for when the state file is unusable

    def report(self, exc: Exception) -> None:
        failures = exc.failures if isinstance(exc, PollFailed) else [Failure(exc)]
        now = time.time()
        try:
            state = load_state(self.config.state_file)
        except StateError:
            state = None
        record = {**self.record, **((state or {}).get("failures") or {})}
        self.record = record
        since = None
        if any(is_transient(failure.error) for failure in failures):
            since = record.setdefault("since", now)
        else:
            record.pop("since", None)
        if since is None or now - since < TRANSIENT_ALERT_AFTER:
            failures = [failure for failure in failures if not is_transient(failure.error)]

        keys = [key for failure in failures for key in keys_of(failure)]
        unsent = any(now - record.get(key, 0) > ERROR_NOTIFY_INTERVAL for key in keys)
        if unsent and wants_failure_emails(self.config.monitors_file):
            sections = explain(failures, now - since if since else 0)
            subject = sections[0].title
            if len(sections) > 1:
                subject += f" (and {len(sections) - 1} more)"
            try:
                self.mailer.send(
                    compose_notice(self.mailer, subject, sections, self.config.timezone)
                )
                for key in [k for k, sent in record.items() if now - sent > ERROR_NOTIFY_INTERVAL]:
                    if key != "since":
                        del record[key]
                record.update(dict.fromkeys(keys, now))
            except Exception as mail_exc:  # noqa: BLE001 - keep the poll's own outcome
                log(f"failed to send error email: {mail_exc}")
        if state is not None:
            try:
                save_state(self.config.state_file, {**state, "failures": record})
            except OSError as save_exc:
                log(f"failed to save the failure record: {save_exc}")

    def clear(self, state: dict) -> None:
        """End the current outage, keeping when each kind was last emailed."""
        self.record.pop("since", None)
        if (state.get("failures") or {}).pop("since", None):
            save_state(self.config.state_file, state)


class Outcome(NamedTuple):
    ok: bool
    next_check: float | None  # when a monitor that did not fail is due; None: unknown


def poll_once(
    config: Config, mailer: SmtpMailer, reporter: FailureReporter, *, only_due: bool = False
) -> Outcome:
    """Run one poll and report a failure."""
    notifier = None
    try:
        # Read again for every poll, so that edits need no restart.
        watched = load_monitors(config.monitors_file)
        state = load_state(config.state_file)
        save = lambda: save_state(config.state_file, state)  # noqa: E731
        notifier = Notifier(config, watched, state, mailer, save)
        notifier.poll(only_due=only_due)
        reporter.clear(state)
        return Outcome(True, notifier.next_check())
    except Exception as exc:  # noqa: BLE001 - report and fail the run
        if not isinstance(exc, PollFailed):  # its failures were logged when they happened
            log_failure(Failure(exc))
        reporter.report(exc)
        synced = notifier is not None and notifier.synced
        return Outcome(False, notifier.next_check() if synced else None)


def dry_run(config: Config, directory: str) -> int:
    watched = load_monitors(config.monitors_file)
    state = load_state(config.state_file)
    if not (config.token or state.get("token")):
        print("--dry-run needs a session: set FLUXER_TOKEN or poll once first", file=sys.stderr)
        return 2
    state["last_register_at"] = time.time()  # never replace the account in a dry run
    if watched.invites:
        log("dry run: invites are not used, so servers that are not joined yet fail")
        watched = replace(watched, invites=())
    mailer, poster = FileMailer(config, directory), FilePoster(directory)
    Notifier(config, watched, state, mailer, lambda: None, poster).poll()
    return 0


def next_delay(failures: int, interval: int, next_check: float | None) -> float:
    """Seconds until the next poll: when a monitor is due, or sooner after failures.

    Never longer than the default interval, so that edits of the monitors file are noticed.
    """
    delays = [interval]
    if failures:
        delays.append(FIRST_RETRY_SECONDS * 2 ** min(failures - 1, 16))
    if next_check is not None:
        delays.append(max(0, next_check - time.time()))
    return min(delays)


def run_loop(config: Config, mailer: SmtpMailer, reporter: FailureReporter) -> None:
    failures = 0
    while True:
        ok, next_check = poll_once(config, mailer, reporter, only_due=True)
        if ok:
            write_heartbeat(config.heartbeat_file)
            failures = 0
        else:
            failures += 1
        delay = next_delay(failures, config.poll_interval, next_check)
        log(f"{'retrying' if failures else 'next check'} in {delay:.0f}s")
        time.sleep(delay)


def stop(signum: int, _frame: object) -> None:
    # As PID 1 in a container, Python would otherwise ignore SIGTERM until it is killed.
    raise KeyboardInterrupt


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
        description="Monitor Fluxer servers for new messages that match your searches and send them "
        "by email or to Discord. "
        "Polls once by default.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--loop", action="store_true", help="keep running and check each monitor at its interval"
    )
    mode.add_argument("--healthcheck", action="store_true", help="check for a recent successful poll")
    mode.add_argument(
        "--dry-run", metavar="DIR", help="write emails and Discord posts to DIR; send and save nothing"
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
    log(f"Fluxer Message Notifier {__version__}: monitors from {config.monitors_file}")
    if args.dry_run:
        try:
            return dry_run(config, args.dry_run)
        except (ConfigError, StateError, ApiError, PollFailed) as exc:
            print(exc, *getattr(exc, "__notes__", []), sep="\n", file=sys.stderr)
            return 1
    mailer = SmtpMailer(config)
    reporter = FailureReporter(config, mailer)
    if args.loop:
        run_loop(config, mailer, reporter)
    return 0 if poll_once(config, mailer, reporter).ok else 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("stopped")
        sys.exit(0)
