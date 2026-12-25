import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fluxer_notifier.config import load_config
from fluxer_notifier.digest import Digest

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


def make_message(message_id, content="hello", user_id="10", age=60, **extra):
    posted = datetime.fromtimestamp(time.time() - age, timezone.utc)
    return {
        "id": str(message_id),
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

    def current_user(self):
        return {"id": "99"}

    def guilds(self):
        return dict(self.joined)

    def member(self, guild_id, user_id):
        return {"user": USERS[user_id], "nick": None}

    def message(self, channel_id, message_id):
        return None

    def search_messages(self, guild_id, user_ids, since):
        found = [m for m in self.messages if m["author"]["id"] in user_ids]
        return sorted(found, key=lambda m: int(m["id"]), reverse=True), {"2": "general"}
