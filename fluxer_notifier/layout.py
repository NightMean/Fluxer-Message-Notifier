"""The look that all emails share, and notices: emails about the notifier itself."""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from .mailer import SmtpMailer
from .text import format_time, link

DIVIDER = '\n    <div style="border-top:1px solid #ececf2;margin:0 0 16px 0"></div>'
WRAP = "white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere"


@dataclass(frozen=True)
class Section:
    title: str
    text: str
    items: list[tuple[str, str]] = field(default_factory=list)  # text and optional link
    action: str = ""  # what the reader should do
    details: str = ""  # technical, for errors that nothing else explains
    problem: bool = True


def page_html(content: str, tz: ZoneInfo) -> str:
    generated = format_time(datetime.now(timezone.utc).isoformat(), tz)
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f4f4f7">
<div style="width:100%;max-width:640px;box-sizing:border-box;margin:0 auto;padding:20px 16px;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#23222c">
  <div style="width:100%;box-sizing:border-box;background:#ffffff;border:1px solid #e3e2ea;border-radius:10px;padding:20px">
    {content}
  </div>
  <div style="text-align:center;font-size:11px;color:#9a99a8;margin-top:12px">Fluxer Message Notifier &middot; {html.escape(generated)}</div>
</div>
</body></html>"""


def section_html(section: Section) -> str:
    color = "#b3261e" if section.problem else "#3b2fb3"
    parts = [
        f'<div style="font-size:17px;font-weight:700;color:{color};line-height:1.35;margin:0 0 8px 0">{html.escape(section.title)}</div>',
        f'<div style="font-size:15px;line-height:1.55;{WRAP}">{html.escape(section.text)}</div>',
    ]
    if section.items:
        rows = "".join(
            f'<li style="margin:4px 0;{WRAP}">{link(url, text) if url else html.escape(text)}</li>'
            for text, url in section.items
        )
        parts.append(
            f'<ul style="margin:10px 0 0 0;padding-left:18px;font-size:14px;line-height:1.5">{rows}</ul>'
        )
    if section.action:
        parts.append(
            '<div style="background:#f6f5fb;border-left:3px solid #b8b6d9;border-radius:4px;padding:10px 12px;'
            f'margin:14px 0 0 0;font-size:14px;line-height:1.5;{WRAP}">{html.escape(section.action)}</div>'
        )
    if section.details:
        parts.append(
            '<div style="background:#f4f4f7;border-radius:4px;padding:10px 12px;margin:14px 0 0 0;color:#6b6a7a;'
            f'font-family:Consolas,Menlo,monospace;font-size:12px;line-height:1.45;{WRAP}">{html.escape(section.details)}</div>'
        )
    return f'<div style="margin:0 0 16px 0">{"".join(parts)}</div>'


def section_text(section: Section) -> str:
    items = "\n".join(f"- {text}{f': {url}' if url else ''}" for text, url in section.items)
    parts = (section.title, section.text, items, section.action, section.details)
    return "\n\n".join(filter(None, parts))


def compose_notice(
    mailer: SmtpMailer, subject: str, sections: list[Section], tz: ZoneInfo
) -> EmailMessage:
    msg = mailer.new_message(subject, "\n\n---\n\n".join(map(section_text, sections)) + "\n")
    content = DIVIDER.join(map(section_html, sections))
    msg.add_alternative(page_html(content, tz), subtype="html")
    return msg
