"""Avatar images to embed in emails."""

from __future__ import annotations

import os

from .fluxer import FluxerClient, download
from .log import log

DEFAULT_AVATAR_DIR = os.path.join(os.path.dirname(__file__), "assets", "default_avatars")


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
        """The community-specific avatar when set, else the user's own."""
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
