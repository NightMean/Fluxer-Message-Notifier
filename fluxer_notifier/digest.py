"""Digest emails: one card per message, grouped by community and author."""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from .fluxer import FLUXER_ORIGIN
from .mailer import SmtpMailer
from .text import (
    display_name,
    format_time,
    human_size,
    link,
    mention_names,
    render_html,
    render_plain,
)

MAX_MESSAGES_PER_EMAIL = 50
MAX_CARDS_BYTES = 95_000  # Gmail cuts off messages whose HTML exceeds about 102 KB
CID_DOMAIN = "fluxer-monitor"
NO_TEXT_HTML = '<span style="color:#8a8998">(no text)</span>'


@dataclass(frozen=True)
class Digest:
    """What all messages of one digest have in common."""

    guild_id: str
    guild_name: str
    guild_label: str  # shown in the subject
    author_id: str
    author_name: str  # shown on every card
    author_label: str  # shown in the subject
    channel_names: dict[str, str]
    timezone: ZoneInfo


@dataclass(frozen=True)
class Card:
    html: str
    text: str
    reply_author: dict | None


def message_link(guild_id: str, channel_id: str, message_id: str) -> str:
    return f"{FLUXER_ORIGIN}/channels/{guild_id}/{channel_id}/{message_id}"


def avatar_img(cid: str, size: int) -> str:
    return (
        f'<img src="cid:{cid}@{CID_DOMAIN}" width="{size}" height="{size}" alt="" '
        f'style="width:{size}px;height:{size}px;border-radius:50%;display:block;object-fit:cover">'
    )


def link_section(title: str, rows: list[str], note: str = "") -> str:
    if not rows:
        return ""
    return (
        '<div style="margin:12px 0 0 0"><div style="font-size:12px;font-weight:600;'
        f'color:#6b6a7a;margin-bottom:4px">{title}</div><ul style="margin:0;padding-left:18px;'
        f'font-size:14px">{"".join(rows)}</ul>{note}</div>'
    )


def message_text(message: dict) -> str:
    """The text of a message, with the text of a forwarded one below a marker."""
    parts = [message.get("content") or ""]
    for snapshot in message.get("message_snapshots") or []:
        parts.append("[Forwarded message]\n" + (snapshot.get("content") or ""))
    return "\n".join(part.strip() for part in parts if part.strip())


def media(message: dict, field: str) -> list[dict]:
    """Attachments, embeds or stickers of a message and of what it forwards."""
    sources = [message, *(message.get("message_snapshots") or [])]
    return [item for source in sources for item in source.get(field) or []]


def media_summary(message: dict) -> str:
    names = [item.get("filename") or "attachment" for item in media(message, "attachments")]
    names += [f"sticker {item.get('name')}" for item in media(message, "stickers")]
    return f"({', '.join(names)})" if names else ""


def render_reply(digest: Digest, message: dict, reply: dict, names: dict) -> tuple[str, str]:
    """Rows above the card, joined to it by an elbow line at the avatar's centre."""
    url = message_link(digest.guild_id, message["channel_id"], reply["id"])
    body = message_text(reply) or media_summary(reply) or "(no text)"
    author = reply.get("author") or {}
    name = display_name(author)
    avatar = avatar_img(f"reply-avatar-{author['id']}", 16) if author.get("id") else ""
    reply_html = f"""
        <tr>
          <td style="width:19px;height:16px;padding:0;font-size:1px;line-height:16px">&nbsp;</td>
          <td style="width:29px;height:16px;padding:0;font-size:1px;line-height:16px">&nbsp;</td>
          <td rowspan="2" style="padding:0 0 6px 0;vertical-align:top;word-wrap:break-word;overflow-wrap:anywhere">
            <div style="background:#f6f5fb;border-left:3px solid #b8b6d9;border-radius:4px;padding:8px 10px">
              <table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%">
                <tr>
                  <td width="16" style="width:16px;padding:0;vertical-align:middle;line-height:16px">{avatar}</td>
                  <td style="padding:0 0 0 3px;vertical-align:middle;line-height:16px">
                    <div style="font-size:12px;color:#7a6fd0;line-height:16px;height:16px;white-space:nowrap;overflow:hidden">@{html.escape(name)} &middot; <a href="{url}" style="color:#5b57e0;text-decoration:none">open</a></div>
                  </td>
                </tr>
              </table>
              <div style="font-size:13px;color:#6b6a7a;line-height:19px;margin-top:2px;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere">{render_html(body, names)}</div>
            </div>
          </td>
        </tr>
        <tr>
          <td style="width:19px;padding:0;font-size:1px;line-height:1px">&nbsp;</td>
          <td style="width:29px;padding:0;border-left:2px solid #c3c1d9;border-top:2px solid #c3c1d9;border-top-left-radius:8px;font-size:1px;line-height:1px">&nbsp;</td>
        </tr>"""
    return reply_html, f"@{name} ({url}):\n{render_plain(body, names)}\n\n"


def render_attachments(attachments: list[dict]) -> tuple[str, str]:
    rows, lines = [], []
    for attachment in attachments:
        name = attachment.get("filename") or "attachment"
        url = attachment.get("url") or attachment.get("proxy_url")
        meta = " · ".join(
            filter(None, (attachment.get("content_type"), human_size(attachment.get("size"))))
        )
        if url:
            rows.append(
                f'<li style="margin:4px 0">{link(url, name)}'
                f'<span style="color:#8a8998;font-size:12px"> {html.escape(meta)}</span></li>'
            )
            lines.append(f"- {name} {meta}\n  {url}")
        else:
            rows.append(
                f'<li style="margin:4px 0">{html.escape(name)} '
                '<span style="color:#8a8998">(expired, open in Fluxer)</span></li>'
            )
            lines.append(f"- {name} (link expired, open the message in Fluxer)")
    note = (
        '<div style="font-size:11px;color:#9a99a8;margin-top:4px">File links expire after '
        "about 24 hours; the message link always works.</div>"
    )
    text = "\nAttachments:\n" + "\n".join(lines) if lines else ""
    return link_section("Attachments", rows, note), text


def render_embeds(embeds: list[dict]) -> tuple[str, str]:
    rows, lines = [], []
    for embed in embeds:
        url = embed.get("url")
        title = embed.get("title") or ""
        # Bots put their text in rich embeds; other types are previews of links in the message.
        description = (embed.get("description") or "") if embed.get("type") == "rich" else ""
        if not (url or title or description):
            continue
        heading = link(url, title or embed.get("type") or "embed") if url else html.escape(title)
        rows.append(
            f'<li style="margin:4px 0">{heading}'
            f'<div style="white-space:pre-wrap">{render_html(description, {})}</div></li>'
            if description
            else f'<li style="margin:4px 0">{heading}</li>'
        )
        lines.append("- " + "\n  ".join(filter(None, (title, url, description))))
    text = "\nLinks:\n" + "\n".join(lines) if lines else ""
    return link_section("Links", rows), text


def render_card(digest: Digest, message: dict, reply: dict | None) -> Card:
    content = message_text(message)
    stickers = "".join(f"\n[Sticker: {s.get('name')}]" for s in media(message, "stickers"))
    content = (content + stickers).strip()
    channel_id = message["channel_id"]
    url = message_link(digest.guild_id, channel_id, message["id"])
    channel = f"#{digest.channel_names.get(channel_id) or channel_id}"
    posted = format_time(message.get("timestamp", ""), digest.timezone)
    names = mention_names(message, reply)

    reply_html, reply_text = render_reply(digest, message, reply, names) if reply else ("", "")
    attachments_html, attachments_text = render_attachments(media(message, "attachments"))
    embeds_html, embeds_text = render_embeds(media(message, "embeds"))

    card_html = f"""
    <table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;table-layout:fixed;border-collapse:separate;border-spacing:0;margin:0 0 16px 0">
      {reply_html}
      <tr>
        <td{' colspan="2"' if reply else ""} style="width:48px;padding:0;vertical-align:top">{avatar_img("avatar", 40)}</td>
        <td style="padding:0;vertical-align:top;word-wrap:break-word;overflow-wrap:anywhere">
          <div style="font-size:15px;font-weight:700;color:#3b2fb3;line-height:1.35;margin:0 0 4px 0">{html.escape(digest.author_name)} <span style="font-size:12px;font-weight:400;color:#8a8998">&middot; {html.escape(channel)} &middot; {html.escape(posted)} &middot; <a href="{url}" style="color:#5b57e0;text-decoration:none">open</a></span></div>
          <div style="font-size:15px;line-height:1.55;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere">{render_html(content, names) or NO_TEXT_HTML}</div>
          {attachments_html}{embeds_html}
        </td>
      </tr>
    </table>"""
    card_text = (
        f"{digest.author_name} · {channel} · {posted} · open: {url}\n"
        f"{reply_text}{render_plain(content, names) or '(no text)'}\n"
        f"{attachments_text}{embeds_text}"
    )
    return Card(card_html, card_text, (reply or {}).get("author"))


def split_cards(cards: list[Card]) -> list[list[Card]]:
    """Consecutive groups of cards that each fit in one email."""
    groups: list[list[Card]] = []
    size = 0
    for card in cards:
        card_size = len(card.html.encode()) + 100  # divider and line breaks
        if (
            not groups
            or len(groups[-1]) == MAX_MESSAGES_PER_EMAIL
            or size + card_size > MAX_CARDS_BYTES
        ):
            groups.append([])
            size = 0
        groups[-1].append(card)
        size += card_size
    return groups


def compose_digest(
    mailer: SmtpMailer,
    digest: Digest,
    cards: list[Card],
    avatar: bytes,
    reply_avatars: dict[str, bytes],
    part: int = 1,
    parts: int = 1,
) -> EmailMessage:
    subject = f"{digest.guild_label} | New messages from {digest.author_label} ({len(cards)})"
    part_html = part_text = ""
    if parts > 1:
        subject += f" (part {part}/{parts})"
        suffix = "; the remaining messages follow in another email." if part < parts else "."
        part_text = f"Part {part} of {parts}{suffix}\n\n"
        part_html = (
            f'<p style="margin:0 0 16px 0;font-size:13px;color:#8a5a00">{part_text.strip()}</p>'
        )

    divider = '\n    <div style="border-top:1px solid #ececf2;margin:0 0 16px 0"></div>'
    generated = format_time(datetime.now(timezone.utc).isoformat(), digest.timezone)
    body_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f4f4f7">
<div style="width:100%;max-width:640px;box-sizing:border-box;margin:0 auto;padding:20px 16px;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#23222c">
  <div style="width:100%;box-sizing:border-box;background:#ffffff;border:1px solid #e3e2ea;border-radius:10px;padding:20px">
    <div style="font-size:12px;letter-spacing:.4px;text-transform:uppercase;color:#8a8998;margin-bottom:14px">{html.escape(digest.guild_name)}</div>
    {part_html}{divider.join(card.html for card in cards)}
  </div>
  <div style="text-align:center;font-size:11px;color:#9a99a8;margin-top:12px">Fluxer Message Notifier &middot; {html.escape(generated)}</div>
</div>
</body></html>"""
    body_text = (
        f"{digest.guild_name}\n\n{part_text}"
        + "\n\n---\n\n".join(f"[{i}] {card.text}" for i, card in enumerate(cards, start=1))
        + "\n"
    )

    msg = mailer.new_message(subject, body_text)
    msg.add_alternative(body_html, subtype="html")
    html_part = msg.get_payload()[1]
    reply_ids = {card.reply_author["id"] for card in cards if (card.reply_author or {}).get("id")}
    images = {"avatar": avatar}
    images.update({f"reply-avatar-{uid}": reply_avatars[uid] for uid in sorted(reply_ids)})
    for cid, data in images.items():
        html_part.add_related(
            data,
            maintype="image",
            subtype="png",
            cid=f"<{cid}@{CID_DOMAIN}>",
            filename=f"{cid}.png",
            disposition="inline",
        )
    return msg
