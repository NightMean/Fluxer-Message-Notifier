import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fluxer_notifier.config import load_config
from fluxer_notifier.digest import Digest
from fluxer_notifier.fluxer import ApiError, snowflake_at

BASE_ENV = {
    "FLUXER_USER_IDS": "10:Ada,20",
    "FLUXER_GUILD_IDS": "1:Workshop",
    "FLUXER_EMAIL_ADDRESS": "sender@example.com",
    "FLUXER_EMAIL_PASSWORD": "test",
    "FLUXER_EMAIL_TO": "owner@example.com",
}
USERS = {
    "10": {"id": "10", "username": "ada", "discriminator": "0001"},
    "20": {"id": "20", "username": "bob", "discriminator": "0002"},
}


def make_config(**overrides):
    return load_config({**BASE_ENV, **overrides})


def make_digest(**overrides):
    values = {
        "guild_id": "1",
        "guild_name": "Ada's Workshop",
        "guild_label": "Workshop",
        "author_id": "10",
        "author_name": "ada (nick)",
        "author_label": "Ada",
        "channel_names": {"2": "general", "3": "✨・news"},
        "timezone": ZoneInfo("UTC"),
    }
    return Digest(**{**values, **overrides})


FIRST_ID = snowflake_at(time.time() - 3600)


def make_message(number, content="hello", user_id="10", **extra):
    """A message posted an hour ago; a higher number means a newer id."""
    posted = datetime.fromtimestamp(time.time() - 3600, timezone.utc)
    return {
        "id": str(FIRST_ID + number),
        "channel_id": "2",
        "type": 0,
        "content": content,
        "timestamp": posted.isoformat(),
        "author": USERS[user_id],
        "attachments": [],
        "embeds": [],
        **extra,
    }


def bodies(email):
    return (
        email.get_body(("plain",)).get_content(),
        email.get_body(("html",)).get_content(),
    )


class FakeMailer:
    """Builds real messages and records them instead of sending."""

    def __init__(self, config):
        from fluxer_notifier.mailer import SmtpMailer

        self._real = SmtpMailer(config)
        self.sent = []

    def new_message(self, subject, text):
        return self._real.new_message(subject, text)

    def send(self, msg):
        self.sent.append(msg)

    @property
    def subjects(self):
        return [msg["Subject"] for msg in self.sent]


class FakeClient:
    """In-memory Fluxer with one community; ``messages`` is what search returns."""

    media = ""

    def __init__(self, messages=()):
        self.token = ""
        self.joined = {"1": "Ada's Workshop"}
        self.messages = list(messages)
        self.failing_guilds = {}

    def current_user(self):
        if self.token == "rejected":
            raise ApiError(401, "UNAUTHORIZED")
        return {"id": "99"}

    def guilds(self):
        return dict(self.joined)

    def member(self, guild_id, user_id):
        return {"user": USERS[user_id], "nick": None}

    def message(self, channel_id, message_id):
        return None

    def search_messages(self, guild_id, user_ids, since):
        if guild_id in self.failing_guilds:
            raise self.failing_guilds[guild_id]
        found = [m for m in self.messages if m["author"]["id"] in user_ids]
        return sorted(found, key=lambda m: int(m["id"]), reverse=True), {"2": "general"}
