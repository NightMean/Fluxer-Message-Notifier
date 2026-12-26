"""Digest emails: one card per message."""

from __future__ import annotations

import html
import zlib
from dataclasses import dataclass
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from .fluxer import FLUXER_ORIGIN
from .images import image_subtype
from .layout import DIVIDER, page_html
from .mailer import SmtpMailer
from .text import (
    CUSTOM_EMOJI_RE,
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
MAX_IMAGE_BYTES = 15_000_000  # mail servers reject messages above about 25 MB once encoded
IMAGE_BOX = (518, 480)  # the card's text column, and a height that keeps tall images readable
CID_DOMAIN = "fluxer-monitor"
NO_TEXT_HTML = '<span style="color:#8a8998">(no text)</span>'


@dataclass(frozen=True)
class Digest:
    """What all messages of one digest have in common."""

    title: str  # the subject, before the message count
    server: str  # shown once at the top; empty when the cards name their own server
    recipient: str  # empty: the default recipient
    channel_names: dict[str, str]
    timezone: ZoneInfo


@dataclass(frozen=True)
class Post:
    """One message to report, with what search results leave out."""

    message: dict
    guild_id: str
    guild_name: str
    author_name: str
    avatar: bytes
    reply: dict | None
    reply_avatar: bytes | None
    images: dict[str, bytes]  # attachment id -> image data to embed
    emojis: dict[str, bytes]  # custom emoji id -> image data


@dataclass(frozen=True)
class Card:
    message_id: str
    url: str
    html: str
    text: str
    icons: dict[str, bytes]  # avatars and emojis by content id, like the images
    images: dict[str, bytes]


def channel_link(guild_id: str, channel_id: str = "") -> str:
    """Open a channel, or the server without one."""
    return f"{FLUXER_ORIGIN}/channels/{guild_id}" + (f"/{channel_id}" if channel_id else "")


def message_link(guild_id: str, channel_id: str, message_id: str) -> str:
    return f"{channel_link(guild_id, channel_id)}/{message_id}"


def open_link(url: str) -> str:
    return (
        f'<a href="{url}" style="color:#5b57e0;font-weight:400;text-decoration:none;'
        'white-space:nowrap">Open in Fluxer</a>'
    )


def avatar_id(kind: str, user_id: str, image: bytes) -> str:
    """Identify an avatar by its image too: it can differ per server and per webhook message.

    Keep ids short. Mail clients can fail to match a Content-ID header that was folded.
    """
    return f"{kind}-{user_id}-{zlib.crc32(image):08x}"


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


def embed_text(embed: dict) -> str:
    """The text of a bot's embed. Other types are previews of links in the message."""
    if embed.get("type") != "rich":
        return ""
    fields = [f"{f.get('name') or ''}\n{f.get('value') or ''}" for f in embed.get("fields") or []]
    parts = [
        (embed.get("author") or {}).get("name"),
        embed.get("description"),
        *fields,
        (embed.get("footer") or {}).get("text"),
    ]
    return "\n".join(part.strip() for part in parts if part and part.strip())


def embed_texts(message: dict) -> list[str]:
    rich = [embed for embed in media(message, "embeds") if embed.get("type") == "rich"]
    return [text for e in rich for text in (e.get("title"), embed_text(e)) if text]


def written_text(message: dict) -> str:
    """What the author, a forwarded author or a bot wrote, without anything added here."""
    sources = [message, *(message.get("message_snapshots") or [])]
    return "\n".join([*(source.get("content") or "" for source in sources), *embed_texts(message)])


def custom_emojis(*messages: dict | None) -> list[str]:
    """Ids of the custom emojis that the given messages show."""
    text = "\n".join(written_text(message) for message in messages if message)
    return list(dict.fromkeys(match[2] for match in CUSTOM_EMOJI_RE.finditer(text)))


def quoted_text(message: dict) -> str:
    """Everything a quoted message contains, as text. Files are named, not linked."""
    parts = [message_text(message), *embed_texts(message), media_summary(message)]
    return "\n".join(filter(None, parts)) or "(no text)"


def media_summary(message: dict) -> str:
    names = [item.get("filename") or "attachment" for item in media(message, "attachments")]
    names += [f"sticker {item.get('name')}" for item in media(message, "stickers")]
    return f"({', '.join(names)})" if names else ""


def render_reply(
    guild_id: str, message: dict, reply: dict, names: dict, emojis: dict, avatar_cid: str
) -> tuple[str, str]:
    """Rows above the card, joined to it by an elbow line at the avatar's centre."""
    url = message_link(guild_id, message["channel_id"], reply["id"])
    body = quoted_text(reply)
    author = reply.get("author") or {}
    name = display_name(author)
    avatar = avatar_img(avatar_cid, 16) if avatar_cid else ""
    reply_html = f"""
        <tr>
          <td style="width:19px;height:16px;padding:0;font-size:1px;line-height:16px">&nbsp;</td>
          <td style="width:29px;height:16px;padding:0;font-size:1px;line-height:16px">&nbsp;</td>
          <td rowspan="2" style="padding:0 0 6px 0;vertical-align:top;word-wrap:break-word;overflow-wrap:anywhere">
            <div style="background:#f6f5fb;border-left:3px solid #b8b6d9;border-radius:4px;padding:8px 10px">
              <table role="presentation" cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%">
                <tr>
                  <td width="16" style="width:16px;padding:0;vertical-align:top;line-height:16px">{avatar}</td>
                  <td style="padding:0 0 0 3px;vertical-align:top;line-height:16px">
                    <div style="font-size:12px;color:#8a8998;line-height:16px">Replying to <b style="color:#6b6a7a">@{html.escape(name)}</b> &middot; {open_link(url)}</div>
                  </td>
                </tr>
              </table>
              <div style="font-size:13px;color:#6b6a7a;line-height:19px;margin-top:2px;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere">{render_html(body, names, emojis)}</div>
            </div>
          </td>
        </tr>
        <tr>
          <td style="width:19px;padding:0;font-size:1px;line-height:1px">&nbsp;</td>
          <td style="width:29px;padding:0;border-left:2px solid #c3c1d9;border-top:2px solid #c3c1d9;border-top-left-radius:8px;font-size:1px;line-height:1px">&nbsp;</td>
        </tr>"""
    return reply_html, f"@{name} ({url}):\n{render_plain(body, names)}\n\n"


def render_images(attachments: list[dict], images: dict[str, bytes], url: str) -> str:
    """Embedded images. Each opens the message, because file links expire."""
    rendered = []
    for attachment in attachments:
        if attachment.get("id") not in images:
            continue
        width, height = attachment.get("width"), attachment.get("height")
        scale = min(1, IMAGE_BOX[0] / width, IMAGE_BOX[1] / height) if width and height else 0
        shown = max(1, round(width * scale)) if scale else IMAGE_BOX[0]
        rendered.append(
            f'<a href="{url}" style="display:block;margin:8px 0 0 0">'
            f'<img src="cid:image-{attachment["id"]}@{CID_DOMAIN}" width="{shown}" '
            f'alt="{html.escape(attachment.get("filename") or "image")}" '
            f'style="width:{shown}px;max-width:100%;height:auto;border-radius:6px;display:block">'
            "</a>"
        )
    return "".join(rendered)


def render_attachments(attachments: list[dict], images: dict[str, bytes]) -> tuple[str, str]:
    """Links to the files. The HTML leaves out images that it shows directly."""
    rows, lines = [], []
    for attachment in attachments:
        name = attachment.get("filename") or "attachment"
        url = attachment.get("url") or attachment.get("proxy_url")
        meta = " · ".join(
            filter(None, (attachment.get("content_type"), human_size(attachment.get("size"))))
        )
        if url:
            lines.append(f"- {name} {meta}\n  {url}")
        else:
            lines.append(f"- {name} (link expired, open the message in Fluxer)")
        if attachment.get("id") in images:
            continue
        if url:
            rows.append(
                f'<li style="margin:4px 0">{link(url, name)}'
                f'<span style="color:#8a8998;font-size:12px"> {html.escape(meta)}</span></li>'
            )
        else:
            rows.append(
                f'<li style="margin:4px 0">{html.escape(name)} '
                '<span style="color:#8a8998">(expired, open in Fluxer)</span></li>'
            )
    note = (
        '<div style="font-size:11px;color:#9a99a8;margin-top:4px">File links expire after '
        "about 24 hours; the message link always works.</div>"
    )
    text = "\n\nAttachments:\n" + "\n".join(lines) if lines else ""
    return link_section("Attachments", rows, note), text


def render_embeds(embeds: list[dict], names: dict, emojis: dict) -> tuple[str, str]:
    rows, lines = [], []
    for embed in embeds:
        url = embed.get("url")
        title = embed.get("title") or ""
        text = embed_text(embed)
        image = (embed.get("image") or {}).get("url") if embed.get("type") == "rich" else None
        if not (url or title or text or image):
            continue
        row = link(url, title or embed.get("type") or "embed") if url else html.escape(title)
        if text:
            row += f'<div style="white-space:pre-wrap">{render_html(text, names, emojis)}</div>'
        if image:
            row += f"<div>{link(image, 'Image')}</div>"
        rows.append(f'<li style="margin:4px 0">{row}</li>')
        text = render_plain(text, names)
        lines.append("- " + "\n  ".join(filter(None, (title, url, text, image))))
    text = "\n\nLinks:\n" + "\n".join(lines) if lines else ""
    return link_section("Links", rows), text


def render_card(digest: Digest, post: Post) -> Card:
    message, reply, images = post.message, post.reply, post.images
    content = message_text(message)
    stickers = "".join(f"\n[Sticker: {s.get('name')}]" for s in media(message, "stickers"))
    content = (content + stickers).strip()
    channel_id = message["channel_id"]
    url = message_link(post.guild_id, channel_id, message["id"])
    channel = f"#{digest.channel_names.get(channel_id) or channel_id}"
    if not digest.server:
        channel = f"{post.guild_name} {channel}"
    avatar_cid = avatar_id("avatar", message["author"]["id"], post.avatar)
    reply_cid = ""
    if reply and post.reply_avatar:
        reply_cid = avatar_id("reply-avatar", reply["author"]["id"], post.reply_avatar)
    posted = format_time(message.get("timestamp", ""), digest.timezone)
    names = mention_names(message, reply)
    names |= {f"#{key}": name for key, name in digest.channel_names.items()}
    emojis = {key: f"cid:emoji-{key}@{CID_DOMAIN}" for key in post.emojis}
    attachments = media(message, "attachments")

    reply_html = reply_text = ""
    if reply:
        reply_html, reply_text = render_reply(
            post.guild_id, message, reply, names, emojis, reply_cid
        )
    attachments_html, attachments_text = render_attachments(attachments, images)
    images_html = render_images(attachments, images, url)
    embeds_html, embeds_text = render_embeds(media(message, "embeds"), names, emojis)

    has_media = attachments_text or embeds_text
    text_html = render_html(content, names, emojis) or ("" if has_media else NO_TEXT_HTML)
    if text_html:
        text_html = f'<div style="font-size:15px;line-height:1.55;white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere">{text_html}</div>'
    text_plain = render_plain(content, names) or ("" if has_media else "(no text)")

    card_html = f"""
    <table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;table-layout:fixed;border-collapse:separate;border-spacing:0;margin:0 0 16px 0">
      {reply_html}
      <tr>
        <td{' colspan="2"' if reply else ""} style="width:48px;padding:0;vertical-align:top">{avatar_img(avatar_cid, 40)}</td>
        <td style="padding:0;vertical-align:top;word-wrap:break-word;overflow-wrap:anywhere">
          <div style="font-size:15px;font-weight:700;color:#3b2fb3;line-height:1.35;margin:0 0 4px 0">{html.escape(post.author_name)} <span style="font-size:12px;font-weight:400;color:#8a8998">&middot; {html.escape(channel)} &middot; {html.escape(posted)} &middot; {open_link(url)}</span></div>
          {text_html}
          {images_html}{attachments_html}{embeds_html}
        </td>
      </tr>
    </table>"""
    card_text = (
        f"{post.author_name} · {channel} · {posted} · Open in Fluxer: {url}\n"
        f"{reply_text}{text_plain}{attachments_text}{embeds_text}"
    )
    icons = {avatar_cid: post.avatar}
    if reply_cid:
        icons[reply_cid] = post.reply_avatar
    # An emoji inside code stays text. Its unused image would look like an attachment.
    icons |= {f"emoji-{key}": post.emojis[key] for key, src in emojis.items() if src in card_html}
    embedded = {f"image-{image_id}": data for image_id, data in images.items()}
    return Card(message["id"], url, card_html, card_text, icons, embedded)


def split_cards(cards: list[Card]) -> list[list[Card]]:
    """Consecutive groups of cards that each fit in one email."""
    groups: list[list[Card]] = []
    size = image_size = 0
    for card in cards:
        card_images = sum(map(len, card.images.values()))
        card_size = len(card.html.encode()) + 100  # divider and line breaks
        if (
            not groups
            or len(groups[-1]) == MAX_MESSAGES_PER_EMAIL
            or size + card_size > MAX_CARDS_BYTES
            or image_size + card_images > MAX_IMAGE_BYTES
        ):
            groups.append([])
            size = image_size = 0
        groups[-1].append(card)
        size += card_size
        image_size += card_images
    return groups


def compose_digest(
    mailer: SmtpMailer,
    digest: Digest,
    cards: list[Card],
    part: int = 1,
    parts: int = 1,
) -> EmailMessage:
    subject = f"{digest.title} ({len(cards)})"
    part_html = part_text = server_html = ""
    if digest.server:
        server_html = (
            '<div style="font-size:12px;letter-spacing:.4px;text-transform:uppercase;'
            f'color:#8a8998;margin-bottom:14px">{html.escape(digest.server)}</div>'
        )
    if parts > 1:
        subject += f" (part {part}/{parts})"
        suffix = "; the remaining messages follow in another email." if part < parts else "."
        part_text = f"Part {part} of {parts}{suffix}\n\n"
        part_html = (
            f'<p style="margin:0 0 16px 0;font-size:13px;color:#8a5a00">{part_text.strip()}</p>'
        )

    content = server_html + part_html + DIVIDER.join(card.html for card in cards)
    body_html = page_html(content, digest.timezone)
    body_text = (
        (f"{digest.server}\n\n" if digest.server else "")
        + part_text
        + "\n\n---\n\n".join(f"[{i}] {card.text}" for i, card in enumerate(cards, start=1))
        + "\n"
    )

    msg = mailer.new_message(subject, body_text, digest.recipient)
    msg.add_alternative(body_html, subtype="html")
    html_part = msg.get_payload()[1]
    images: dict[str, bytes] = {}
    for card in cards:
        images.update(card.icons | card.images)
    for cid, data in images.items():
        subtype = image_subtype(data) or "png"
        html_part.add_related(
            data,
            maintype="image",
            subtype=subtype,
            cid=f"<{cid}@{CID_DOMAIN}>",
            filename=f"{cid}.{subtype}",
            disposition="inline",
        )
    return msg
