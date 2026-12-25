"""Fluxer HTTP API client."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import USER_AGENT
from .log import log

FLUXER_ORIGIN = "https://fluxer.com"
SNOWFLAKE_EPOCH_MS = 1420070400000
SEARCH_PAGE_SIZE = 25
MAX_SEARCH_PAGES = 400  # API limit
SEARCH_DELAY = 0.5  # the rate limit is 20 searches per 10 seconds
REQUEST_ATTEMPTS = 4
MAX_RETRY_WAIT = 60
MAX_DOWNLOAD_BYTES = 5_000_000
FORWARD = 1  # message reference type
USER_MESSAGE_TYPES = (0, 19)  # ordinary messages and replies; the rest are system notices


class ApiError(Exception):
    def __init__(self, status: int, code: str, body: dict | str = ""):
        super().__init__(f"HTTP {status} {code}" if status else code)
        self.status = status
        self.code = code
        self.body = body

    @property
    def transient(self) -> bool:
        """Whether the same request may succeed later. Status 0 means no HTTP answer."""
        return self.status in (0, 429) or self.status >= 500


def snowflake_at(timestamp: float) -> int:
    """The lowest id that can belong to something created at this Unix time."""
    return (int(timestamp * 1000) - SNOWFLAKE_EPOCH_MS) << 22


def http_error(exc: urllib.error.HTTPError) -> ApiError:
    raw = exc.read().decode("utf-8", "replace")
    try:
        body = json.loads(raw)
    except ValueError:
        body = raw[:400]
    return ApiError(exc.code, body.get("code", "") if isinstance(body, dict) else "", body)


def retry_wait(error: ApiError, attempt: int) -> float:
    if error.status == 429 and isinstance(error.body, dict):
        return float(error.body.get("retry_after") or 1)
    return 2.0 * (attempt + 1)


def download(url: str, max_bytes: int = MAX_DOWNLOAD_BYTES) -> bytes:
    """Fetch a small file, refusing bodies larger than ``max_bytes``."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"response is larger than {max_bytes} bytes")
    return data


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
        self,
        method: str,
        path: str,
        body: dict | None = None,
        headers: dict | None = None,
        *,
        retry: bool = True,
    ) -> dict | list:
        """Call the API. Pass ``retry=False`` when repeating the call is not safe."""
        all_headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            all_headers["Content-Type"] = "application/json"
        if self.token:
            all_headers["Authorization"] = self.token

        for attempt in range(REQUEST_ATTEMPTS):
            req = urllib.request.Request(
                self.base + path, data=data, headers=all_headers, method=method
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                error = http_error(exc)
            except (OSError, http.client.HTTPException, ValueError) as exc:
                error = ApiError(0, "NETWORK", f"{type(exc).__name__}: {exc}")
            wait = retry_wait(error, attempt)
            if (
                not (retry and error.transient)
                or attempt == REQUEST_ATTEMPTS - 1
                or wait > MAX_RETRY_WAIT
            ):
                raise error
            time.sleep(wait)
        raise AssertionError("unreachable")

    def current_user(self) -> dict:
        return self.request("GET", "/users/@me")

    def guilds(self) -> dict[str, str]:
        """Id and name of every server the account has joined."""
        return {guild["id"]: guild["name"] for guild in self.request("GET", "/users/@me/guilds")}

    def invite_guild(self, code: str) -> dict:
        """The server an invite leads to, without joining it."""
        return self._guild_of("GET", code)

    def accept_invite(self, code: str) -> dict:
        return self._guild_of("POST", code)

    def _guild_of(self, method: str, code: str) -> dict:
        invite = self.request(method, f"/invites/{urllib.parse.quote(code, safe='')}")
        guild = invite.get("guild")
        if not guild:
            raise RuntimeError(f"invite {code} does not lead to a server")
        return guild

    def member(self, guild_id: str, user_id: str) -> dict | None:
        return self._get_or_none(f"/guilds/{guild_id}/members/{user_id}")

    def message(self, channel_id: str, message_id: str) -> dict | None:
        return self._get_or_none(f"/channels/{channel_id}/messages/{message_id}")

    def _get_or_none(self, path: str) -> dict | None:
        try:
            return self.request("GET", path)
        except ApiError as exc:
            if exc.status in (403, 404):
                return None
            raise

    def search(
        self, guild_id: str, filters: dict, min_id: int
    ) -> tuple[list[dict], dict[str, str]]:
        """Matching messages with a higher id than ``min_id``, and channel names by id."""
        # Keyed by id: a message posted between two page requests shifts the pages,
        # so the next page can repeat a message.
        found: dict[str, dict] = {}
        channel_names: dict[str, str] = {}
        for page in range(1, MAX_SEARCH_PAGES + 1):
            result = self._search_page(guild_id, filters, min_id, page, SEARCH_PAGE_SIZE)
            for channel in result.get("channels") or []:
                if channel.get("id") and channel.get("name"):
                    channel_names[channel["id"]] = channel["name"]
            messages = result.get("messages") or []
            found.update((message["id"], message) for message in messages)
            if len(messages) < SEARCH_PAGE_SIZE:
                break
        else:
            log(f"search in {guild_id} reached the page limit; older messages were not checked")
        return [m for m in found.values() if m.get("type", 0) in USER_MESSAGE_TYPES], channel_names

    def count(self, guild_id: str, filters: dict, min_id: int) -> int:
        """How many messages with a higher id than ``min_id`` match."""
        return self._search_page(guild_id, filters, min_id, 1, 1).get("total") or 0

    def _search_page(
        self, guild_id: str, filters: dict, min_id: int, page: int, page_size: int
    ) -> dict:
        body = {
            **filters,
            "scope": "current",
            "context_guild_id": guild_id,
            "min_id": str(min_id),
            "include_nsfw": True,
            "sort_by": "timestamp",
            "sort_order": "desc",
            "hits_per_page": page_size,
            "page": page,
        }
        result = self.request("POST", "/search/messages", body)
        time.sleep(SEARCH_DELAY)
        if result.get("indexing"):
            raise ApiError(0, "INDEXING", "Fluxer is rebuilding the search index")
        return result
