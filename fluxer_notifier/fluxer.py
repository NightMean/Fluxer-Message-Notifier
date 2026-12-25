"""Fluxer HTTP API client."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from . import USER_AGENT
from .log import log

FLUXER_ORIGIN = "https://fluxer.com"
SEARCH_PAGE_SIZE = 25
MAX_SEARCH_PAGES = 20


class ApiError(Exception):
    def __init__(self, status: int, code: str, body: dict | str = ""):
        super().__init__(f"HTTP {status} {code}")
        self.status = status
        self.code = code
        self.body = body


def parse_timestamp(iso_ts: str) -> float:
    try:
        return datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


def download(url: str, timeout: int = 20) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as resp:
        return resp.read()


class FluxerClient:
    def __init__(self, base: str, media: str = "", token: str = ""):
        self.base = base
        self.media = media
        self.token = token

    @classmethod
    def discover(cls, state: dict) -> FluxerClient:
        """Find the API and media endpoints, falling back to the last known ones."""
        try:
            endpoints = json.loads(download(FLUXER_ORIGIN + "/.well-known/fluxer"))["endpoints"]
            state["api_base"] = endpoints["api_public"].rstrip("/") + "/v1"
            state["media_base"] = (endpoints.get("media") or "").rstrip("/")
        except Exception as exc:  # noqa: BLE001 - discovery is best effort
            if not state.get("api_base"):
                raise
            log(f"discovery failed ({exc}); using cached API base")
        return cls(state["api_base"], state.get("media_base") or "")

    def request(
        self, method: str, path: str, body: dict | None = None, headers: dict | None = None
    ) -> dict | list:
        all_headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            all_headers["Content-Type"] = "application/json"
        if self.token:
            all_headers["Authorization"] = self.token

        for attempt in range(3):
            req = urllib.request.Request(
                self.base + path, data=data, headers=all_headers, method=method
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", "replace")
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    parsed = raw[:400]
                code = parsed.get("code", "") if isinstance(parsed, dict) else ""
                if exc.code == 429 and attempt == 0:
                    retry = float(exc.headers.get("Retry-After") or 2)
                    time.sleep(min(retry, 10))
                    continue
                raise ApiError(exc.code, code, parsed) from None
            except urllib.error.URLError as exc:
                if attempt == 2:
                    raise ApiError(0, "NETWORK", str(exc.reason)) from None
                time.sleep(2 * (attempt + 1))
        raise ApiError(0, "UNREACHABLE", "request retries exhausted")

    def current_user(self) -> dict:
        return self.request("GET", "/users/@me")

    def guilds(self) -> dict[str, str]:
        """Id and name of every community the account has joined."""
        return {guild["id"]: guild["name"] for guild in self.request("GET", "/users/@me/guilds")}

    def invite_guild(self, code: str) -> dict:
        """The community an invite leads to, without joining it."""
        return self._guild_of("GET", code)

    def accept_invite(self, code: str) -> dict:
        return self._guild_of("POST", code)

    def _guild_of(self, method: str, code: str) -> dict:
        invite = self.request(method, f"/invites/{urllib.parse.quote(code, safe='')}")
        guild = invite.get("guild")
        if not guild:
            raise RuntimeError(f"invite {code} does not lead to a community")
        return guild

    def member(self, guild_id: str, user_id: str) -> dict | None:
        return self._get_or_none(f"/guilds/{guild_id}/members/{user_id}")

    def message(self, channel_id: str, message_id: str) -> dict | None:
        return self._get_or_none(f"/channels/{channel_id}/messages/{message_id}")

    def _get_or_none(self, path: str) -> dict | None:
        try:
            return self.request("GET", path)
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise

    def search_messages(
        self, guild_id: str, user_ids: list[str], since: float
    ) -> tuple[list[dict], dict[str, str]] | None:
        """Messages by these users since a Unix time, newest first, with channel names.

        Returns None while Fluxer rebuilds the search index.
        """
        collected: list[dict] = []
        channel_names: dict[str, str] = {}
        body = {
            "scope": "current",
            "context_guild_id": guild_id,
            "author_id": user_ids,
            "sort_by": "timestamp",
            "sort_order": "desc",
            "hits_per_page": SEARCH_PAGE_SIZE,
        }
        for page in range(1, MAX_SEARCH_PAGES + 1):
            result = self.request("POST", "/search/messages", {**body, "page": page})
            if result.get("indexing"):
                return None
            for channel in result.get("channels") or []:
                if channel.get("id") and channel.get("name"):
                    channel_names[channel["id"]] = channel["name"]
            messages = result.get("messages") or []
            collected.extend(messages)
            if (
                len(messages) < SEARCH_PAGE_SIZE
                or parse_timestamp(messages[-1].get("timestamp", "")) < since
            ):
                break
            time.sleep(0.3)
        recent = [m for m in collected if parse_timestamp(m.get("timestamp", "")) >= since]
        recent.sort(key=lambda m: int(m["id"]), reverse=True)
        return recent, channel_names
