"""What the owner is told about failures. Technical details are for the log."""

from __future__ import annotations

import json
import smtplib
import traceback

from .config import ConfigError
from .errors import ApiError, DiscordError, Failure, MessagesRefused, is_transient
from .layout import Section
from .log import log
from .state import StateError

SAFE_FOR = "No messages are lost if this is fixed within 7 days."


def kind_of(failure: Failure) -> str:
    error = failure.error
    if isinstance(error, ConfigError):
        return "config"
    if isinstance(error, StateError):
        return "state"
    if isinstance(error, DiscordError):
        return "discord_outage" if is_transient(error) else "discord"
    if is_transient(error):
        if not isinstance(error, ApiError):
            return "mail"
        return "index" if error.code == "INDEXING" else "outage"
    if isinstance(error, MessagesRefused):
        return "email_refused" if error.channel == "email" else "discord_refused"
    if isinstance(error, smtplib.SMTPException):
        return "delivery"
    if failure.invite:
        return "invite"
    if isinstance(error, ApiError):
        if error.status == 401:
            return "auth"
        if failure.where:
            return "access" if error.status in (403, 404) else "request"
    return "unexpected"


def keys_of(failure: Failure) -> list[str]:
    """What identifies a failure, so that the same one is not emailed again too soon."""
    kind = kind_of(failure)
    if isinstance(failure.error, MessagesRefused):
        return [f"{failure.error.channel} {url}" for url in failure.error.urls]
    # One outage affects many monitors. It is still one thing to report.
    return [kind if is_transient(failure.error) else f"{kind} {failure.where}".strip()]


def log_failure(failure: Failure) -> None:
    error = failure.error
    log(f"{failure.where or 'poll'} failed: {type(error).__name__}: {error}")
    if isinstance(error, ApiError) and error.body:
        log(f"answer: {json.dumps(error.body, ensure_ascii=False)[:1000]}")
    if kind_of(failure) == "unexpected":
        log("".join(traceback.format_exception(error)).rstrip())


def explain(failures: list[Failure], outage_seconds: float = 0) -> list[Section]:
    """One section per kind of failure, the ones that need the owner first."""
    groups: dict[str, list[Failure]] = {}
    for failure in sorted(failures, key=lambda failure: is_transient(failure.error)):
        groups.setdefault(kind_of(failure), []).append(failure)
    return [_section(kind, group, duration(outage_seconds)) for kind, group in groups.items()]


def duration(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} minutes"
    hours = round(seconds / 3600)
    if hours < 48:
        return f"{hours} hour{'s' if hours > 1 else ''}"
    return f"{round(hours / 24)} days"


def _section(kind: str, failures: list[Failure], lasting: str) -> Section:
    error = failures[0].error
    places = [(where, "") for where in dict.fromkeys(f.where for f in failures) if where]
    # Without an HTTP answer, the body says what went wrong.
    answer = getattr(error, "status", None) == 0 and error.body or error
    waiting = f"The notifier keeps trying, so you do not need to do anything. {SAFE_FOR}"
    match kind:
        case "config":
            return Section(
                "All monitors are stopped: monitors.toml has a mistake",
                f"No monitor runs until this is fixed. {SAFE_FOR}",
                [(problem, "") for problem in error.problems or [str(error)]],
                "Correct monitors.toml. It is read again at the next try, or at once when you "
                "restart the container. If your monitors are in docker-compose.yml, run "
                "docker compose up -d --force-recreate after the change.",
            )
        case "state":
            return Section(
                "All monitors are stopped: the state file is damaged",
                "The notifier cannot read its Fluxer login and what it already emailed.",
                [(str(error), "")],
                "Restore the file from a backup. Without one, delete it: the notifier then starts "
                "over with a new Fluxer account, which you must verify in each server.",
            )
        case "auth":
            return Section(
                "All monitors are stopped: Fluxer rejected the login",
                f"The notifier cannot sign in to Fluxer and tries again. {SAFE_FOR}",
                action="\n".join(getattr(error, "__notes__", [])),
            )
        case "access":
            return Section(
                "A monitor cannot read its server",
                "The server ID is wrong, the server was deleted, or the notifier's account is not "
                "a verified member there. Other monitors and servers are not affected.",
                places,
                "Check the ID in monitors.toml. In Fluxer, check that the notifier's account is in "
                "the server and can see its channels.",
            )
        case "request":
            return Section(
                "Fluxer does not accept a monitor's search",
                "This monitor finds nothing until its settings are changed. Other monitors are not "
                "affected.",
                [(f"{failure.where}: {failure.error}", "") for failure in failures],
                "Check the filters of this monitor in monitors.toml. The container log has the "
                "full answer from Fluxer.",
            )
        case "invite":
            return Section(
                "An invite does not work",
                "The notifier could not join a server. The invite is wrong or has expired.",
                [(f"{failure.where}: {failure.error}", "") for failure in failures],
                "Put a new invite in monitors.toml, or remove the old one.",
            )
        case "email_refused" | "discord_refused":
            urls = [url for failure in failures for url in failure.error.urls]
            one = len(urls) == 1
            count = "One message" if one else f"{len(urls)} messages"
            them = "it" if one else "them"
            title = f"{count} could not be emailed"
            text = f"The mail server refuses {them}, often because of a blocked link."
            if kind == "discord_refused":
                title = f"{count} could not be posted to Discord"
                text = f"Discord refuses {them}."
            return Section(
                title,
                f"{text} All other messages are sent as usual.",
                [("Open the message in Fluxer", url) for url in urls],
                details=f"Reason: {error}",
            )
        case "delivery":
            return Section(
                "The mail server refuses the emails of a monitor",
                f"Its new messages stay unsent, and the notifier tries again. {SAFE_FOR}\n\n"
                f"Reason: {error}",
                places,
                "Check email_to in monitors.toml and the limits of your mail account.",
            )
        case "discord":
            return Section(
                "Discord does not accept the webhook of a monitor",
                f"Its messages cannot be posted there. Nothing else is affected. {SAFE_FOR}",
                [(f"{failure.where}: {failure.error}", "") for failure in failures],
                "Check in Discord, in the channel's settings under Integrations, that the webhook "
                "exists. Then copy its address to discord_webhooks in monitors.toml.",
            )
        case "discord_outage":
            title = f"Discord has been unreachable for {lasting}"
            return Section(title, waiting, [*places, (f"Last answer: {answer}", "")])
        case "outage":
            title = f"Fluxer has been unreachable for {lasting}"
            return Section(title, waiting, [*places, (f"Last answer: {answer}", "")])
        case "index":
            title = f"Fluxer's search has been unavailable for {lasting}"
            return Section(title, f"Fluxer is rebuilding its search index. {waiting}", places)
        case "mail":
            title = f"The mail server has been failing for {lasting}"
            return Section(title, waiting, [*places, (f"Last answer: {error}", "")])
    return Section(
        "The notifier ran into an unexpected error",
        f"It tries again. {SAFE_FOR}",
        places,
        "If this email arrives again, something needs to be fixed in the notifier. These details "
        "help:",
        "".join(traceback.format_exception(error))[-4000:].strip(),
    )
