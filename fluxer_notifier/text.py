"""Conversion of Fluxer message text to email HTML and plain text."""

from __future__ import annotations

import html
import json
import os
import re
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

EMOJI_FILE = os.path.join(os.path.dirname(__file__), "assets", "emoji_map.json")
EMOJI_RE = re.compile(r"(?<![\w<]):([A-Za-z0-9_+\-]{1,50}):(?![\w])")
URL_RE = re.compile(r"(https?://[^\s<>\"']+)")
MENTION_RE = re.compile(r"<@!?(\d+)>")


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

    return EMOJI_RE.sub(substitute, text)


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
    return MENTION_RE.sub(lambda m: "@" + names.get(m.group(1), m.group(0)), text)


def split_url(match: str) -> tuple[str, str]:
    """Separate a matched URL from punctuation that belongs to the sentence."""
    end = len(match)
    while end:
        char = match[end - 1]
        unbalanced = char == ")" and match.count(")", 0, end) > match.count("(", 0, end)
        if not (char in ".,;!?*]" or unbalanced):
            break
        end -= 1
    return match[:end], match[end:]


def link(url: str, label: str | None = None) -> str:
    return f'<a href="{html.escape(url)}" style="color:#5b57e0">{html.escape(label or url)}</a>'


def render_html(text: str, names: dict[str, str]) -> str:
    """Resolve mentions, escape, link URLs and convert emoji shortcodes."""
    rendered = []
    for index, part in enumerate(URL_RE.split(resolve_mentions(text, names))):
        if index % 2:
            url, part = split_url(part)
            rendered.append(link(url))
        rendered.append(html.escape(replace_emojis(part)))
    return "".join(rendered)


def render_plain(text: str, names: dict[str, str]) -> str:
    return replace_emojis(resolve_mentions(text, names))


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
