"""Avatars and attached images to embed in emails."""

from __future__ import annotations

import os
from collections.abc import Iterable

from .fluxer import FluxerClient, download
from .log import log

# Formats every common email client shows. The proxy converts anything else to JPEG.
SIGNATURES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpeg", b"GIF8": "gif"}
EMBEDDABLE_TYPES = ("image/png", "image/jpeg", "image/gif")
MAX_ORIGINAL_BYTES = 1_000_000
RESIZED_WIDTH = 1200
HIDDEN_FLAGS = 1 << 3 | 1 << 4  # spoiler, explicit media
DEFAULT_AVATAR_DIR = os.path.join(os.path.dirname(__file__), "assets", "default_avatars")


def image_subtype(data: bytes) -> str | None:
    return next((name for magic, name in SIGNATURES.items() if data.startswith(magic)), None)


def load_attachment_image(attachment: dict, max_bytes: int) -> bytes | None:
    """An attached image to embed, or None when it can only be linked.

    Small files keep their original bytes, so GIFs stay animated and transparency
    survives. Larger ones are fetched as a resized JPEG.
    """
    content_type = attachment.get("content_type") or ""
    url = attachment.get("url")
    if (
        not url
        or not content_type.startswith("image/")
        or (attachment.get("flags") or 0) & HIDDEN_FLAGS
    ):
        return None
    size = attachment.get("size") or 0
    if content_type not in EMBEDDABLE_TYPES or not 0 < size <= MAX_ORIGINAL_BYTES:
        width = min(attachment.get("width") or RESIZED_WIDTH, RESIZED_WIDTH)
        url += ("&" if "?" in url else "?") + f"width={width}&format=jpeg&quality=high"
    try:
        data = download(url, max_bytes)
    except Exception as exc:  # noqa: BLE001 - the email links the file instead
        log(f"image download failed ({exc}); linking {attachment.get('filename')}")
        return None
    return data if image_subtype(data) else None


def default_avatar(user_id: str) -> bytes:
    path = os.path.join(DEFAULT_AVATAR_DIR, f"{int(user_id) % 6}.png")
    with open(path, "rb") as fh:
        return fh.read()


class AvatarLoader:
    """Downloads avatars once per run; falls back to Fluxer's default avatar."""

    def __init__(self, client: FluxerClient):
        self.client = client
        self.cache: dict[str, bytes] = {}

    def for_user(self, user: dict, size: int) -> bytes:
        avatar_hash = user.get("avatar")
        path = f"avatars/{user['id']}" if avatar_hash else ""
        return self._load(user["id"], path, avatar_hash, size)

    def for_member(self, guild_id: str, member: dict, size: int) -> bytes:
        """The server-specific avatar when set, else the user's own."""
        if not member.get("avatar"):
            return self.for_user(member["user"], size)
        user_id = member["user"]["id"]
        path = f"guilds/{guild_id}/users/{user_id}/avatars"
        return self._load(user_id, path, member["avatar"], size)

    def _load(self, user_id: str, path: str, avatar_hash: str | None, size: int) -> bytes:
        if not (avatar_hash and self.client.media):
            return default_avatar(user_id)
        # "a_" marks an animated avatar; without it the media proxy serves a still image.
        static_hash = avatar_hash.removeprefix("a_")
        url = f"{self.client.media}/{path}/{static_hash}.png?size={size}"
        if url not in self.cache:
            try:
                self.cache[url] = download(url)
            except Exception as exc:  # noqa: BLE001 - avatar is decoration only
                log(f"avatar download failed ({exc}); using default avatar")
                self.cache[url] = default_avatar(user_id)
        return self.cache[url]


class EmojiLoader:
    """Downloads the emojis that servers made themselves, once per run."""

    def __init__(self, client: FluxerClient):
        self.client = client
        self.cache: dict[str, bytes | None] = {}

    def load(self, emoji_ids: Iterable[str]) -> dict[str, bytes]:
        """Images by emoji id. Without one, the email shows the emoji's name."""
        for emoji_id in emoji_ids:
            if emoji_id not in self.cache and self.client.media:
                self.cache[emoji_id] = self._download(emoji_id)
        return {i: self.cache[i] for i in emoji_ids if self.cache.get(i)}

    def _download(self, emoji_id: str) -> bytes | None:
        try:
            data = download(f"{self.client.media}/emojis/{emoji_id}.png?size=48")
        except Exception as exc:  # noqa: BLE001 - the email shows its name instead
            log(f"emoji download failed ({exc}); using its name")
            return None
        return data if image_subtype(data) else None
