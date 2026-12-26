"""The monitors file: which searches to run and where to send their results."""

from __future__ import annotations

import itertools
import math
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from .config import MAX_POLL_INTERVAL, ConfigError, recipients
from .discord import MAX_USERNAME, Webhook, length
from .mailer import FROM_NAME

T = TypeVar("T")

OPTIONS = {"name", "servers", "interval", "email", "email_to", "discord_webhooks", "discord_name"}
FILE_OPTIONS = {
    "invites",
    "account_name",
    "interval",
    "discord_name",
    "start_messages",
    "failure_emails",
    "outage_email_after",
    "failure_email_every",
    "monitor",
}
MAX_SEARCHES = 25  # per monitor and server; the API allows 20 searches per 10 seconds

MAX_ACCOUNT_NAME = 32
MIN_INTERVAL = 5 * 60
UNITS = {"minute": 60, "hour": 3600, "day": 24 * 3600}


def interval(value: object) -> int:
    """Seconds in a text such as "15 minutes" or "1 day"."""
    match = re.fullmatch(r"(\d{1,6})\s*(minute|hour|day)s?", str(value).strip().lower(), re.ASCII)
    if isinstance(value, str) and match:
        seconds = int(match[1]) * UNITS[match[2]]
        if MIN_INTERVAL <= seconds <= MAX_POLL_INTERVAL:
            return seconds
    raise ValueError(f'expected "5 minutes" to "6 days", such as "3 hours", received {value!r}')


def snowflake(value: object) -> str:
    text = str(value).strip()
    if isinstance(value, bool) or not (text.isascii() and text.isdigit()):
        raise ValueError(f"expected a numeric ID, received {value!r}")
    return text


def text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected text, received {value!r}")
    return " ".join(value.split())


def hostname(value: object) -> str:
    host = text(value).lower()
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
        raise ValueError(f"expected a host name such as youtu.be, received {value!r}")
    return host


def extension(value: object) -> str:
    return text(value).lower().removeprefix(".")


def username(value: object) -> str:
    """A name that Discord accepts for the sender of a post."""
    name = text(value)
    if length(name) > MAX_USERNAME or re.search("discord|clyde", name, re.IGNORECASE):
        raise ValueError(
            f'expected at most {MAX_USERNAME} characters without "discord" or "clyde", which '
            f"Discord does not allow, received {value!r}"
        )
    return name


def display_name(value: object) -> str:
    """A name that Fluxer accepts for an account."""
    name = text(value)
    if (
        length(name) > MAX_ACCOUNT_NAME
        or name.lower() in ("everyone", "here")
        or "system message" in name.lower()
    ):
        raise ValueError(
            f"expected at most {MAX_ACCOUNT_NAME} characters and not a name that Fluxer reserves, "
            f"such as everyone, received {value!r}"
        )
    return name


def address(value: object) -> str:
    return recipients(text(value))


def one_of(**choices: str) -> Callable[[object], str]:
    """Accept the names of ``choices`` and convert them to the API's values."""

    def convert(value: object) -> str:
        name = value.strip().lower() if isinstance(value, str) else None
        if name not in choices:
            raise ValueError(f"expected one of {', '.join(choices)}, received {value!r}")
        return choices[name]

    return convert


CONTENT = one_of(
    image="image",
    video="video",
    sound="sound",
    file="file",
    link="link",
    embed="embed",
    sticker="sticker",
    forward="snapshot",
)
AUTHOR = one_of(user="user", bot="bot", webhook="webhook")
EMBED = one_of(article="article", image="image", video="video")


@dataclass(frozen=True)
class Filter:
    api: str  # field of the search request; empty: Fluxer cannot do it, so results are checked here
    convert: Callable[[object], str] | None  # None: a true or false setting
    limit: int = 0
    # The API requires every listed value. Search once per value, so that any is enough.
    split: bool = False


# Only fields that were seen to work: the API silently ignores ones it does not know.
FILTERS = {
    "users": Filter("author_id", snowflake, 100),
    "exclude_users": Filter("exclude_author_id", snowflake, 100),
    "author_types": Filter("author_type", AUTHOR, 20),
    "exclude_author_types": Filter("exclude_author_type", AUTHOR, 20),
    "channels": Filter("channel_ids", snowflake, 500),
    "exclude_channels": Filter("exclude_channel_id", snowflake, 500),
    "contains": Filter("exact_phrases", text, MAX_SEARCHES, split=True),
    "contains_all": Filter("exact_phrases", text, 9),  # the API allows 10 with "contains"
    "exclude_contains": Filter("", text, 100),
    "has": Filter("has", CONTENT, 20, split=True),
    "has_all": Filter("has", CONTENT, 19),
    "exclude_has": Filter("exclude_has", CONTENT, 20),
    "mentions": Filter("mentions", snowflake, MAX_SEARCHES, split=True),
    "exclude_mentions": Filter("exclude_mentions", snowflake, 100),
    "link_hosts": Filter("link_hostname", hostname, MAX_SEARCHES, split=True),
    "exclude_link_hosts": Filter("exclude_link_hostname", hostname, 100),
    "file_types": Filter("attachment_extension", extension, MAX_SEARCHES, split=True),
    "exclude_file_types": Filter("exclude_attachment_extension", extension, 50),
    "file_names": Filter("attachment_filename", text, MAX_SEARCHES, split=True),
    "exclude_file_names": Filter("exclude_attachment_filename", text, 100),
    "embed_types": Filter("embed_type", EMBED, 20, split=True),
    "exclude_embed_types": Filter("exclude_embed_type", EMBED, 20),
    "embed_providers": Filter("embed_provider", text, MAX_SEARCHES, split=True),
    "exclude_embed_providers": Filter("exclude_embed_provider", text, 50),
    "mention_everyone": Filter("mention_everyone", None),
    "pinned": Filter("pinned", None),
}


@dataclass(frozen=True)
class Monitor:
    name: str  # the email subject
    servers: tuple[str, ...]  # empty: every joined server
    email_to: str  # empty: the default recipient
    filters: dict[str, list[str] | bool]
    interval: int = 0  # seconds between checks; 0: the file's interval
    email: bool = True
    webhooks: tuple[Webhook, ...] = ()
    discord_name: str = ""  # sender of its Discord posts; empty: the file's name

    @property
    def channels(self) -> set[str]:
        """Where every message of this monitor must arrive."""
        return {*(["email"] if self.email else []), *(hook.channel for hook in self.webhooks)}

    def searches(self) -> list[dict]:
        """Search requests whose combined results are what this monitor matches."""
        fixed: dict[str, list[str] | bool] = {}
        choices = []
        for name, value in self.filters.items():
            api = FILTERS[name].api
            if not api:
                continue
            if FILTERS[name].split:
                choices.append([(api, item) for item in value])
            else:
                fixed[api] = value
        bodies = []
        for combination in itertools.product(*choices):
            body = dict(fixed)
            for api, item in combination:
                body[api] = [*body.get(api, []), item]
            bodies.append(body)
        return bodies

    def excludes(self, content: str) -> bool:
        """Whether a found message has a word or phrase that this monitor leaves out."""
        return any(has_phrase(content, phrase) for phrase in self.filters.get("exclude_contains", []))


def has_phrase(content: str, phrase: str) -> bool:
    """Match whole words in upper or lower case, like Fluxer's own phrase search.

    One difference: "build" also matches "build's", which is one word to Fluxer.
    """
    words = r"\s+".join(map(re.escape, phrase.split()))
    return bool(re.search(rf"(?<!\w){words}(?!\w)", content, re.IGNORECASE))


@dataclass(frozen=True)
class MonitorFile:
    monitors: tuple[Monitor, ...]
    invites: tuple[str, ...]
    interval: int = 0  # for monitors without their own; 0: POLL_INTERVAL_SECONDS
    discord_name: str = FROM_NAME  # for monitors without their own
    account_name: str = ""  # for a new Fluxer account; empty: "notifier" and four digits
    start_messages: bool = True  # say by email and in Discord that a monitor has started

    @property
    def names(self) -> set[str]:
        return {monitor.name for monitor in self.monitors}


def read_list(table: dict, name: str, convert: Callable[[object], T]) -> list[T]:
    """A list setting without duplicates. A single value counts as a list of one."""
    value = table.get(name, [])
    items = value if isinstance(value, list) else [value]
    return list(dict.fromkeys(convert(item) for item in items))


def read_interval(
    table: dict, problems: list[str], where: str = "", name: str = "interval", default: int = 0
) -> int:
    """A setting that is a length of time."""
    try:
        return interval(table[name]) if name in table else default
    except ValueError as exc:
        problems.append(f"{where}{name}: {exc}")
        return default


def read_username(table: dict, problems: list[str], where: str = "") -> str:
    """The Discord name of a monitor or of the whole file, empty without one."""
    try:
        return username(table["discord_name"]) if "discord_name" in table else ""
    except ValueError as exc:
        problems.append(f"{where}discord_name: {exc}")
        return ""


def parse_monitor(table: dict, problems: list[str], where: str) -> Monitor:
    def attempt(name: str, convert: Callable[[object], T]) -> list[T]:
        if table.get(name) == []:
            # Dropping an emptied setting would match far more than was asked for.
            problems.append(f"{where}: {name}: is empty; add a value or remove the setting")
            return []
        try:
            return read_list(table, name, convert)
        except ValueError as exc:
            problems.append(f"{where}: {name}: {exc}")
            return []

    for key in table.keys() - FILTERS.keys() - OPTIONS:
        problems.append(f"{where}: unknown setting {key!r}")

    filters: dict[str, list[str] | bool] = {}
    for name, spec in FILTERS.items():
        if name not in table:
            continue
        if spec.convert is None:
            if isinstance(table[name], bool):
                filters[name] = table[name]
            else:
                problems.append(f"{where}: {name}: expected true or false")
            continue
        values = attempt(name, spec.convert)
        if len(values) > spec.limit:
            problems.append(f"{where}: {name}: at most {spec.limit} values")
        elif values:
            filters[name] = values

    email = table.get("email", True)
    if not isinstance(email, bool):
        problems.append(f"{where}: email: expected true or false")
    elif not email and "discord_webhooks" not in table:
        problems.append(f"{where}: email = false needs discord_webhooks")
    elif not email and "email_to" in table:
        problems.append(f"{where}: email_to has no effect with email = false")
    monitor = Monitor(
        email=email,
        webhooks=tuple(attempt("discord_webhooks", Webhook.parse)),
        discord_name=read_username(table, problems, f"{where}: "),
        interval=read_interval(table, problems, f"{where}: "),
        name=" ".join(attempt("name", text)),
        servers=tuple(attempt("servers", snowflake)),
        email_to=", ".join(attempt("email_to", address)),
        filters=filters,
    )
    if "name" not in table:
        problems.append(f"{where}: name is required")
    if "channels" in filters and len(monitor.servers) != 1:
        problems.append(f"{where}: channels needs exactly one entry in servers")
    searches = math.prod(len(filters[name]) for name in filters if FILTERS[name].split)
    if searches > MAX_SEARCHES:
        problems.append(
            f"{where}: needs {searches} searches per server, one for each "
            f"combination of listed values; at most {MAX_SEARCHES} are allowed"
        )
    return monitor


def read_toml(path: str) -> dict:
    with open(path, encoding="utf-8-sig") as fh:  # Windows editors may add a BOM
        return tomllib.loads(fh.read())


@dataclass(frozen=True)
class FailureEmails:
    wanted: bool = True
    outage_after: int = 3 * 3600  # outages that end sooner are only logged
    every: int = 24 * 3600  # for the same failure


def read_failure_emails(data: dict, problems: list[str]) -> FailureEmails:
    if not isinstance(data.get("failure_emails", True), bool):
        problems.append("failure_emails: expected true or false")
    default = FailureEmails()
    return FailureEmails(
        data.get("failure_emails") is not False,
        read_interval(data, problems, name="outage_email_after", default=default.outage_after),
        read_interval(data, problems, name="failure_email_every", default=default.every),
    )


def load_failure_emails(path: str) -> FailureEmails:
    """When to email failures. Also works for a file whose settings have mistakes."""
    try:
        return read_failure_emails(read_toml(path), [])
    except (OSError, ValueError):
        return FailureEmails()


def load_monitors(path: str) -> MonitorFile:
    """Read the monitors file, reporting every problem in one error."""
    try:
        data = read_toml(path)
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read the monitors file {path}: {exc}") from exc

    problems = [f"unknown setting {key!r}" for key in data.keys() - FILE_OPTIONS]
    tables = data.get("monitor", [])
    if not isinstance(tables, list) or not all(isinstance(table, dict) for table in tables):
        problems.append("write each monitor below its own [[monitor]] line")
        tables = []
    elif not tables:
        problems.append("add at least one [[monitor]]")
    monitors = [
        parse_monitor(table, problems, f"monitor {table.get('name') or number!r}")
        for number, table in enumerate(tables, start=1)
    ]
    names = [monitor.name for monitor in monitors if monitor.name]
    problems += [f"two monitors are named {n!r}" for n in dict.fromkeys(names) if names.count(n) > 1]
    try:
        invites = read_list(data, "invites", text)
    except ValueError as exc:
        problems.append(f"invites: {exc}")
        invites = []
    account_name = ""
    try:
        if "account_name" in data:
            account_name = display_name(data["account_name"])
    except ValueError as exc:
        problems.append(f"account_name: {exc}")
    start_messages = data.get("start_messages", True)
    if not isinstance(start_messages, bool):
        problems.append("start_messages: expected true or false")
    read_failure_emails(data, problems)
    default_interval = read_interval(data, problems)
    discord_name = read_username(data, problems) or FROM_NAME
    if problems:
        raise ConfigError(f"invalid monitors file {path}:", problems)
    return MonitorFile(
        tuple(monitors),
        tuple(invites),
        default_interval,
        discord_name,
        account_name,
        start_messages,
    )
