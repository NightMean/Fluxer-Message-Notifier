"""Which failures may pass without the owner doing anything."""

from __future__ import annotations

import errno
import smtplib
import socket
import urllib.error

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
