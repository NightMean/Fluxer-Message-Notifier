"""Outgoing email."""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from .config import Config
from .log import log

FROM_NAME = "Fluxer Monitor"
IMPLICIT_TLS_PORT = 465
TIMEOUT = 30
# RFC 5321: the server may check a message this long before it answers. Giving up sooner
# would send an accepted digest again.
DELIVERY_TIMEOUT = 600


class SmtpMailer:
    def __init__(self, config: Config):
        self.config = config

    def new_message(self, subject: str, text: str, to: str = "") -> EmailMessage:
        """An email from the notifier, to the default recipient unless ``to`` is set."""
        msg = EmailMessage()
        msg["Subject"] = " ".join(subject.split())
        msg["From"] = formataddr((FROM_NAME, self.config.smtp_user))
        msg["To"] = to or self.config.email_to
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="fluxer-monitor.local")
        msg.set_content(text)
        return msg

    def send(self, msg: EmailMessage) -> None:
        config = self.config
        context = ssl.create_default_context()
        if config.smtp_port == IMPLICIT_TLS_PORT:
            smtp = smtplib.SMTP_SSL(
                config.smtp_host, config.smtp_port, timeout=TIMEOUT, context=context
            )
        else:
            smtp = smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=TIMEOUT)
        try:
            if config.smtp_port != IMPLICIT_TLS_PORT:
                smtp.starttls(context=context)
            smtp.login(config.smtp_user, config.smtp_password)
            smtp.sock.settimeout(DELIVERY_TIMEOUT)
            refused = smtp.send_message(msg)
            try:
                smtp.sock.settimeout(TIMEOUT)
                smtp.quit()
            except OSError as exc:  # includes every smtplib error
                log(f"the mail server accepted the email but did not say goodbye: {exc}")
        finally:
            smtp.close()
        if refused:
            log(f"the mail server refused {len(refused)} recipient(s) of {msg['Subject']!r}")


class FileMailer(SmtpMailer):
    """Writes .eml files instead of sending, for --dry-run."""

    def __init__(self, config: Config, directory: str):
        super().__init__(config)
        self.directory = directory
        self.count = 0

    def send(self, msg: EmailMessage) -> None:
        self.count += 1
        os.makedirs(self.directory, exist_ok=True)
        path = os.path.join(self.directory, f"{self.count:03d}.eml")
        with open(path, "wb") as fh:
            fh.write(msg.as_bytes())
        log(f"dry run: wrote {path}")
