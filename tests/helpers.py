import os
import tempfile
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fluxer_notifier.config import load_config
from fluxer_notifier.digest import Digest, Post
from fluxer_notifier.fluxer import ApiError, snowflake_at
from fluxer_notifier.images import default_avatar
from fluxer_notifier.monitors import load_monitors

BASE_ENV = {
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


def make_monitors(toml):
    """Load a monitors file with this content."""
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "monitors.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(toml)
        return load_monitors(path)


def make_digest(**overrides):
    values = {
        "title": "Workshop | New messages from Ada",
        "server": "Ada's Workshop",
        "recipient": "",
        "channel_names": {"2": "general", "3": "✨・news"},
        "timezone": ZoneInfo("UTC"),
    }
    return Digest(**{**values, **overrides})


def make_post(message, reply=None, **overrides):
    values = {
        "message": message,
        "guild_id": "1",
        "guild_name": "Ada's Workshop",
        "author_name": "ada (nick)",
        "avatar": default_avatar("10"),
        "reply": reply,
        "reply_avatar": default_avatar("7") if reply else None,
        "images": {},
        "emojis": {},
    }
    return Post(**{**values, **overrides})


STARTED = time.time()
FIRST_ID = snowflake_at(STARTED - 3600)


def make_message(number, content="hello", user_id="10", age=3600, **extra):
    """A message posted ``age`` seconds ago; a higher number means a newer id."""
    return {
        "id": str(snowflake_at(STARTED - age) + number),
        "channel_id": "2",
        "type": 0,
        "content": content,
        "timestamp": datetime.fromtimestamp(STARTED - age, timezone.utc).isoformat(),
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

    def new_message(self, subject, text, to=""):
        return self._real.new_message(subject, text, to)

    def send(self, msg):
        self.sent.append(msg)

    @property
    def subjects(self):
        return [msg["Subject"] for msg in self.sent]


class FakePoster:
    """Records Discord posts. ``failing`` has errors by webhook id."""

    def __init__(self):
        self.posts = []
        self.failing = {}

    def post(self, webhook, payload, files):
        if webhook.id in self.failing:
            raise self.failing[webhook.id]
        self.posts.append((webhook.id, payload))

    def add_icon(self, webhook):
        pass

    def take(self):
        """Webhook id and embed texts of each post since the last call."""
        posts, self.posts = self.posts, []
        return [(key, [e.get("description") for e in p["embeds"]]) for key, p in posts]


class FakeClient:
    """In-memory Fluxer. ``messages`` are in server 1 unless they have a ``guild``."""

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

    def search(self, guild_id, filters, min_id):
        if guild_id in self.failing_guilds:
            raise self.failing_guilds[guild_id]
        found = [
            m
            for m in self.messages
            if m.get("guild", "1") == guild_id
            and int(m["id"]) > min_id
            and m["author"]["id"] in filters.get("author_id", USERS)
            and all(phrase in m["content"] for phrase in filters.get("exact_phrases", []))
        ]
        return found, {"2": "general"}

    def count(self, guild_id, filters, min_id):
        return len(self.search(guild_id, filters, min_id)[0])
