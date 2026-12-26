"""Discord webhooks: new messages as embeds."""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TypeVar

from . import __version__
from .digest import (
    Digest,
    Post,
    avatar_id,
    embed_text,
    media,
    message_link,
    message_text,
    quoted_text,
)
from .errors import DiscordError
from .fluxer import http_error, retry_wait
from .images import image_subtype
from .log import log
from .text import display_name, human_size, mention_names, render_plain

API = "https://discord.com/api/v10"
USER_AGENT = f"DiscordBot (fluxer-message-notifier, {__version__})"  # Discord requires this form
WEBHOOK_RE = re.compile(
    r"https://(?:\w+\.)?discord(?:app)?\.com/api(?:/v\d+)?/webhooks/(\d+)/([\w-]+)/?"
    r"(?:\?thread_id=(\d+))?",
    re.ASCII,
)
COLOR = 0x5B57E0
ICON_FILE = os.path.join(os.path.dirname(__file__), "assets", "icon.png")
T = TypeVar("T")
ATTEMPTS = 5
MAX_WAIT = 60
TIMEOUT = 60

# Discord's limits. All but the first three are per post.
MAX_USERNAME = 80
MAX_NAME = 256  # author and title
MAX_DESCRIPTION = 4096
MAX_TEXT = 6000
MAX_EMBEDS = 10
MAX_FILES = 10
MAX_FILE_BYTES = 20_000_000  # the whole request may have 25 MiB

MAX_PLACES = 10  # linked in the first post of a webhook


@dataclass(frozen=True)
class Webhook:
    id: str
    token: str = field(repr=False)  # whoever knows it can post in the channel
    thread_id: str = ""

    @classmethod
    def parse(cls, value: object) -> Webhook:
        match = WEBHOOK_RE.fullmatch(value.strip()) if isinstance(value, str) else None
        if not match:
            # The value can be a mistyped secret, so it is not repeated.
            raise ValueError("expected an address such as https://discord.com/api/webhooks/123/abc")
        return cls(match[1], match[2], match[3] or "")

    @property
    def channel(self) -> str:
        """Identifies in the state where it posts, without the secret."""
        return f"discord:{self.id}" + (f"/{self.thread_id}" if self.thread_id else "")


@dataclass(frozen=True)
class Part:
    """One embed and the files that it shows, by name."""

    embed: dict
    files: dict[str, bytes] = field(default_factory=dict)

    @property
    def length(self) -> int:
        embed = self.embed
        names = [embed.get("author", {}).get("name"), embed.get("footer", {}).get("text")]
        return sum(length(t or "") for t in (embed.get("title"), embed.get("description"), *names))


@dataclass(frozen=True)
class DiscordCard:
    message_id: str
    url: str
    parts: list[Part]


def length(text: str) -> int:
    """Count like JavaScript does, which is never less than the number of characters."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def shorten(text: str, limit: int) -> str:
    if length(text) <= limit:
        return text
    while length(text) > limit - 1:
        text = text[:-1]
    return text.rstrip() + "…"


def split_text(text: str) -> list[str]:
    """Pieces that each fit in one embed, preferably whole lines."""
    pieces = []
    while length(text) > MAX_DESCRIPTION:
        end = MAX_DESCRIPTION
        while length(text[:end]) > MAX_DESCRIPTION:
            end -= (length(text[:end]) - MAX_DESCRIPTION + 1) // 2
        end = max(text.rfind("\n", 1, end), 0) or max(text.rfind(" ", 1, end), 0) or end
        pieces.append(text[:end])
        text = text[end:].lstrip()  # Discord refuses an embed with only spaces
    return [*pieces, text]


def escape(text: str) -> str:
    """Show a name as it is, not as Markdown."""
    return re.sub(r"([\\*_~`|\[\]()<>#])", r"\\\1", text)


def masked_link(label: str, url: str) -> str:
    # Discord shows a backslash in the text of a link, so brackets that could end it are replaced.
    label = label.replace("[", "(").replace("]", ")")
    return f"[{label}]({url.replace('(', '%28').replace(')', '%29')})"


def describe(post: Post, names: dict[str, str]) -> str:
    """The quoted reply, text, bot content and linked files. Fluxer and Discord share Markdown."""
    message, reply = post.message, post.reply
    blocks = []
    if reply:
        url = message_link(post.guild_id, message["channel_id"], reply["id"])
        author = masked_link(f"@{display_name(reply.get('author') or {})}", url)
        quote = f"Replying to **{author}**\n{render_plain(quoted_text(reply), names)}"
        blocks.append("\n".join(f"> {line}" for line in quote.splitlines()))
    blocks.append(render_plain(message_text(message), names))
    blocks += [f"[Sticker: {escape(s.get('name') or '')}]" for s in media(message, "stickers")]
    for embed in media(message, "embeds"):
        if embed.get("type") != "rich":
            continue  # a preview of a link in the text
        title, url = embed.get("title") or "", embed.get("url")
        image = (embed.get("image") or {}).get("url")
        head = masked_link(title or "Link", url) if url else title and f"**{escape(title)}**"
        text = render_plain(embed_text(embed), names)
        blocks.append("\n".join(filter(None, (head, text, image and masked_link("Image", image)))))
    files = []
    for attachment in media(message, "attachments"):
        if attachment.get("id") in post.images:
            continue
        name = attachment.get("filename") or "attachment"
        url = attachment.get("url") or attachment.get("proxy_url")
        size = human_size(attachment.get("size"))
        label = masked_link(name, url) if url else f"{escape(name)} (open the message to see it)"
        files.append(" · ".join(filter(None, (f"📎 {label}", size))))
    blocks.append("\n".join(files))
    return "\n\n".join(filter(None, (block.strip() for block in blocks)))


def render_discord(digest: Digest, post: Post) -> DiscordCard:
    message = post.message
    channel_id = message["channel_id"]
    url = message_link(post.guild_id, channel_id, message["id"])
    names = mention_names(message, post.reply)
    names |= {f"#{key}": name for key, name in digest.channel_names.items()}

    def file_name(name: str, data: bytes) -> str:
        return f"{name}.{image_subtype(data) or 'png'}"

    text = describe(post, names) or ("" if post.images else "(no text)")
    texts = split_text(text)
    avatar = file_name(avatar_id("avatar", message["author"]["id"], post.avatar), post.avatar)
    images = {file_name(f"image-{key}", data): data for key, data in post.images.items()}
    parts = [Part({"color": COLOR, "description": text} if text else {"color": COLOR}) for text in texts]
    parts[0].embed["author"] = {
        "name": shorten(post.author_name, MAX_NAME),
        "url": url,
        "icon_url": f"attachment://{avatar}",
    }
    parts[0].files[avatar] = post.avatar
    for number, (name, data) in enumerate(images.items()):
        if number:  # an embed shows one image
            parts.append(Part({"color": COLOR}))
        parts[-1].embed["image"] = {"url": f"attachment://{name}"}
        parts[-1].files[name] = data
    channel = f"#{digest.channel_names.get(channel_id) or channel_id}"
    parts[-1].embed["footer"] = {"text": shorten(f"{channel} • {post.guild_name}", MAX_NAME)}
    if message.get("timestamp"):
        parts[-1].embed["timestamp"] = message["timestamp"]  # Discord adds it to the footer
    return DiscordCard(message["id"], url, parts)


def fits(parts: Iterable[Part]) -> bool:
    parts = list(parts)
    files = {name: data for part in parts for name, data in part.files.items()}
    return (
        len(parts) <= MAX_EMBEDS
        and sum(part.length for part in parts) <= MAX_TEXT
        and len(files) <= MAX_FILES
        and sum(map(len, files.values())) <= MAX_FILE_BYTES
    )


def pack(items: Iterable[T], parts_of: Callable[[T], list[Part]]) -> list[list[T]]:
    """Consecutive groups that each fit in one post. An item that never fits is on its own."""
    groups: list[list[T]] = []
    for item in items:
        if groups and fits(part for member in [*groups[-1], item] for part in parts_of(member)):
            groups[-1].append(item)
        else:
            groups.append([item])
    return groups


def split_discord(cards: list[DiscordCard]) -> list[list[DiscordCard]]:
    return pack(cards, lambda card: card.parts)


def compose_posts(title: str, cards: list[DiscordCard]) -> list[tuple[dict, dict[str, bytes]]]:
    """The posts for one group of messages: one, or more for a single very long message."""
    posts = []
    for parts in pack([part for card in cards for part in card.parts], lambda part: [part]):
        files = {name: data for part in parts for name, data in part.files.items()}
        payload = {
            "embeds": [part.embed for part in parts],
            "attachments": [{"id": n, "filename": name} for n, name in enumerate(files)],
            "allowed_mentions": {"parse": []},
        }
        if not posts:
            payload["content"] = f"**{escape(shorten(title, MAX_NAME))}** ({len(cards)})"
        posts.append((payload, files))
    return posts


def compose_greeting(title: str, servers: dict[str, str], channels: dict[str, str]) -> dict:
    """The first post of a webhook. ``servers`` and ``channels`` have labels by link."""

    def links(places: dict[str, str]) -> str:
        shown = [masked_link(label, url) for url, label in list(places.items())[:MAX_PLACES]]
        more = len(places) - len(shown)
        return ", ".join(shown) + (f" and {more} more" if more else "")

    where = " on ".join(links(places) for places in (channels, servers) if places)
    source = f" in {where}" if where else ""
    text = f"New messages of **{escape(title)}**{source} arrive here from now on."
    embed = {"color": COLOR, "description": text}
    return {"embeds": [embed], "allowed_mentions": {"parse": []}}


def encode_form(payload: dict, files: dict[str, bytes]) -> tuple[bytes, str]:
    boundary = secrets.token_hex(16)
    fields = [('name="payload_json"', "application/json", json.dumps(payload).encode())]
    for number, (name, data) in enumerate(files.items()):
        fields.append(
            (f'name="files[{number}]"; filename="{name}"', f"image/{image_subtype(data) or 'png'}", data)
        )
    body = b"".join(
        f"--{boundary}\r\nContent-Disposition: form-data; {head}\r\nContent-Type: {kind}\r\n\r\n".encode()
        + data
        + b"\r\n"
        for head, kind, data in fields
    )
    return body + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


class DiscordPoster:
    def post(self, webhook: Webhook, payload: dict, files: dict[str, bytes]) -> None:
        body, content_type = encode_form(payload, files)
        # Without "wait", Discord does not report a message that it could not save.
        query = "?wait=true" + (f"&thread_id={webhook.thread_id}" if webhook.thread_id else "")
        self._request("POST", webhook, query, body, content_type)

    def add_icon(self, webhook: Webhook) -> None:
        """Give a webhook the notifier's icon, unless its owner chose one."""
        if json.loads(self._request("GET", webhook)).get("avatar"):
            return
        with open(ICON_FILE, "rb") as fh:
            icon = base64.b64encode(fh.read()).decode()
        body = json.dumps({"avatar": f"data:image/png;base64,{icon}"}).encode()
        self._request("PATCH", webhook, "", body, "application/json")

    def _request(
        self, method: str, webhook: Webhook, query: str = "", body: bytes | None = None, kind: str = ""
    ) -> bytes:
        url = f"{API}/webhooks/{webhook.id}/{webhook.token}{query}"
        headers = {"User-Agent": USER_AGENT} | ({"Content-Type": kind} if kind else {})
        for attempt in range(ATTEMPTS):
            request = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                answer = http_error(exc)
                message = answer.body.get("message") if isinstance(answer.body, dict) else ""
                error = DiscordError(answer.status, message or "", answer.body)
            except (OSError, http.client.HTTPException) as exc:
                error = DiscordError(0, "NETWORK", f"{type(exc).__name__}: {exc}")
            # After other errors the message may have been posted, so only this is repeated here.
            wait = retry_wait(error, attempt)
            if error.status != 429 or attempt == ATTEMPTS - 1 or wait > MAX_WAIT:
                raise error
            time.sleep(wait)


class FilePoster(DiscordPoster):
    """Writes posts as .json files instead of sending, for --dry-run."""

    def __init__(self, directory: str):
        self.directory = directory
        self.count = 0

    def add_icon(self, webhook: Webhook) -> None:
        pass  # a dry run changes nothing

    def post(self, webhook: Webhook, payload: dict, files: dict[str, bytes]) -> None:
        self.count += 1
        os.makedirs(self.directory, exist_ok=True)
        path = os.path.join(self.directory, f"discord-{self.count:03d}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1, ensure_ascii=False)
        log(f"dry run: wrote {path}")
