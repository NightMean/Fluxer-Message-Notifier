"""Conversion of Fluxer message text to email HTML and plain text."""

from __future__ import annotations

import html
import json
import os
import re
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

EMOJI_FILE = os.path.join(os.path.dirname(__file__), "assets", "emoji_map.json")
EMOJI_RE = re.compile(r"(?<![\w<]):([\w+\-]{1,64}):(?![\w])")
URL_RE = re.compile(r"(https?://[^\s<>\"|`“”]+)")
CUSTOM_EMOJI_RE = re.compile(r"<a?(:\w+:)(\d+)>")  # made by a server
MENTION_RE = re.compile(r"<(@!?|#)(\d+)>")
CODE_RE = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", re.DOTALL)


@lru_cache(maxsize=1)
def emoji_map() -> dict[str, str]:
    with open(EMOJI_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def replace_emojis(text: str) -> str:
    """Turn :shortcode: into the Unicode emoji Fluxer shows in the app."""
    mapping = emoji_map()

    def substitute(match: re.Match) -> str:
        code = match.group(1)
        return mapping.get(code) or mapping.get(code.lower()) or match.group(0)

    return CUSTOM_EMOJI_RE.sub(r"\1", EMOJI_RE.sub(substitute, text))


def display_name(user: dict) -> str:
    return user.get("global_name") or user.get("username") or user.get("id") or "unknown"


def mention_names(*messages: dict | None) -> dict[str, str]:
    """User id to display name for every mention in the given messages."""
    return {
        user["id"]: display_name(user)
        for message in messages
        if message
        for user in (message.get("mentions") or []) + (message.get("users") or [])
        if user.get("id")
    }


def resolve_mentions(text: str, names: dict[str, str]) -> str:
    """Replace mentions by names. ``names`` has user ids, and channel ids after a "#"."""

    def substitute(match: re.Match) -> str:
        sign = match.group(1)[0]
        name = names.get(match.group(2) if sign == "@" else "#" + match.group(2))
        return sign + name if name else match.group(0)

    return MENTION_RE.sub(substitute, text)


def split_url(match: str) -> tuple[str, str]:
    """Separate a matched URL from punctuation that belongs to the sentence."""
    end = len(match)
    while end:
        char = match[end - 1]
        unbalanced = char == ")" and match.count(")", 0, end) > match.count("(", 0, end)
        if not (char in ".,:;!?*~]'’…" or unbalanced):
            break
        end -= 1
    return match[:end], match[end:]


def link(url: str, label: str | None = None) -> str:
    return f'<a href="{html.escape(url)}" style="color:#5b57e0">{html.escape(label or url)}</a>'


def convert(
    text: str,
    names: dict[str, str],
    prose_text: Callable[[str], str],
    code_text: Callable[[str], str],
) -> Iterator[tuple[str, str]]:
    """Resolve mentions, and convert text and code. Yields each text with the URL before it."""
    position = 0
    for code in [*CODE_RE.finditer(text), None]:
        prose = text[position : code.start() if code else None]
        yield from _split_urls(resolve_mentions(prose, names), prose_text)
        if code:
            yield from _split_urls(code.group(), code_text)
            position = code.end()


def _split_urls(text: str, convert_text: Callable[[str], str]) -> Iterator[tuple[str, str]]:
    first, *rest = URL_RE.split(text)
    yield "", convert_text(first)
    for match, following in zip(rest[::2], rest[1::2], strict=True):
        url, tail = split_url(match)
        yield url, convert_text(tail + following)


def render_html(text: str, names: dict[str, str], emojis: Mapping[str, str] = {}) -> str:
    """Convert, escape and link URLs. ``emojis`` has image addresses by custom emoji id."""

    def prose(part: str) -> str:
        converted, position = "", 0
        for match in CUSTOM_EMOJI_RE.finditer(part):
            if match[2] in emojis:
                converted += html.escape(replace_emojis(part[position : match.start()]))
                converted += emoji_img(emojis[match[2]], match[1])
                position = match.end()
        return converted + html.escape(replace_emojis(part[position:]))

    parts = convert(text, names, prose, html.escape)
    return "".join((link(url) if url else "") + part for url, part in parts)


def emoji_img(src: str, name: str) -> str:
    # Outlook uses the attributes. Elsewhere the emoji grows with the text around it.
    return (
        f'<img src="{src}" width="20" height="20" alt="{name}" title="{name}" '
        'style="width:1.4em;height:1.4em;vertical-align:-0.3em">'
    )


def render_plain(text: str, names: dict[str, str]) -> str:
    return "".join(url + part for url, part in convert(text, names, replace_emojis, str))


def format_time(iso_ts: str, tz: ZoneInfo) -> str:
    try:
        parsed = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return parsed.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")
    except ValueError:
        return iso_ts


def human_size(size: int | None) -> str:
    if not size:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""
