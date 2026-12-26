"""Which failures may pass without the owner doing anything."""

from __future__ import annotations

import errno
import smtplib
import socket
import urllib.error
from dataclasses import dataclass

UNREACHABLE = (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN)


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


class DiscordError(ApiError):
    """Discord did not accept a post."""


class MessagesRefused(Exception):
    """The mail server or Discord does not accept these messages, whatever is sent with them."""

    def __init__(self, channel: str, urls: list[str], reason: str):
        super().__init__(reason)
        self.channel = channel
        self.urls = urls


@dataclass(frozen=True)
class Failure:
    error: Exception
    where: str = ""  # the monitor and server, or the invite; empty: the whole poll
    invite: bool = False


class PollFailed(Exception):
    """Parts of a poll failed. The others were completed."""

    def __init__(self, failures: list[Failure]):
        super().__init__("; ".join(f"{failure.where}: {failure.error}" for failure in failures))
        self.failures = failures


def is_transient(exc: BaseException) -> bool:
    """Whether Fluxer or the mail server may work again later without a change here."""
    if isinstance(exc, ApiError):
        return exc.transient
    if isinstance(exc, smtplib.SMTPResponseException):
        return exc.smtp_code < 500
    if isinstance(exc, smtplib.SMTPServerDisconnected | ConnectionError | TimeoutError):
        return True
    if isinstance(exc, socket.gaierror | urllib.error.URLError):
        return True
    return isinstance(exc, OSError) and exc.errno in UNREACHABLE
