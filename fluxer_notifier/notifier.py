"""One poll: find new messages from the watched users and email them."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from .config import Config
from .digest import (
    MAX_IMAGE_BYTES,
    Card,
    Digest,
    compose_digest,
    media,
    render_card,
    split_cards,
)
from .fluxer import FORWARD, MAX_DOWNLOAD_BYTES, ApiError, FluxerClient, snowflake_at
from .images import AvatarLoader, load_attachment_image
from .log import log
from .mailer import SmtpMailer
from .session import open_session
from .state import watch_key
from .text import display_name

LOOKBACK_SECONDS = 7 * 24 * 3600
MAX_DIGEST_IMAGE_BYTES = 60_000_000  # held in memory at once; further images are linked


@dataclass(frozen=True)
class Guild:
    id: str
    name: str
    label: str


class Notifier:
    def __init__(
        self, config: Config, state: dict, mailer: SmtpMailer, save: Callable[[], None]
    ):
        self.config = config
        self.state = state
        self.mailer = mailer
        self.save = save
        self.client = FluxerClient.discover(state)
        self.avatars = AvatarLoader(self.client)

    def poll(self) -> None:
        """Email new messages. One failing community does not hold back the others."""
        open_session(self.client, self.state, self.config.token)
        self.save()
        self.announce_replacement_account()

        guilds, errors = self.resolve_guilds()
        self.save()
        found = {}
        for guild in guilds:
            try:
                found[guild] = self.search(guild)
            except ApiError as exc:
                log(f"search in {guild.name} failed: {exc}")
                errors.append(exc)
        self.start_watching(found)

        total = 0
        for guild, messages in found.items():
            notified = set(self.state.get("notified_ids") or [])
            fresh = [m for m in messages if m["id"] not in notified]
            for user_id in self.config.users:
                own = [m for m in fresh if m["author"]["id"] == user_id]
                if own:
                    self.send_digests(guild, user_id, own)
                    total += len(own)
        log(f"done: emailed {total} message(s)" if total else "no new messages")
        if errors:
            # Report what needs the owner's attention before what may pass by itself.
            raise min(errors, key=lambda error: error.transient)

    def announce_replacement_account(self) -> None:
        username = self.state.get("replacement_account")
        if not username:
            return
        self.mailer.send(
            self.mailer.new_message(
                "Fluxer monitor uses a new account",
                "Fluxer rejected the stored session token, so the notifier registered the new "
                f"account {username}.\n\n"
                "Communities can hide channels from new accounts. Verify this account in each "
                "watched community, or set FLUXER_TOKEN to use an account that can already read "
                "them. Until then, messages may be missing.",
            )
        )
        del self.state["replacement_account"]
        self.save()

    def resolve_guilds(self) -> tuple[list[Guild], list[ApiError]]:
        """Configured communities and invite targets, else every joined community."""
        joined = self.client.guilds()
        invited = self.state.setdefault("joined_invites", {})
        errors = []
        for code in self.config.invites:
            if code in invited:
                continue
            try:
                guild = self.client.invite_guild(code)
                if guild["id"] not in joined:
                    self.client.accept_invite(code)
                    joined[guild["id"]] = guild["name"]
                    log(f"joined community {guild['name']}")
                invited[code] = guild["id"]
            except ApiError as exc:
                log(f"invite {code} failed: {exc}")
                errors.append(exc)

        wanted = dict.fromkeys(self.config.guilds)
        wanted.update(dict.fromkeys(invited[c] for c in self.config.invites if c in invited))
        missing = [guild_id for guild_id in wanted if guild_id not in joined]
        if missing:
            errors.append(ApiError(404, "UNKNOWN_GUILD", f"not a member of: {', '.join(missing)}"))
        if not wanted and not self.config.invites:
            wanted = joined
            if not joined:
                raise RuntimeError("the account has not joined any community; set FLUXER_INVITES")
        guilds = [
            Guild(guild_id, joined[guild_id], self.config.guilds.get(guild_id) or joined[guild_id])
            for guild_id in wanted
            if guild_id in joined
        ]
        return guilds, errors

    def search(self, guild: Guild) -> list[dict]:
        since = time.time() - LOOKBACK_SECONDS
        messages, channel_names = self.client.search_messages(
            guild.id, list(self.config.users), since
        )
        self.state.setdefault("channel_names", {}).update(channel_names)
        return messages

    def start_watching(self, found: dict[Guild, list[dict]]) -> None:
        """Mark existing messages of newly configured pairs as seen, and say so once."""
        watching = self.state.get("watching") or []
        seen: list[str] = []
        added: list[str] = []
        lines: list[str] = []
        for guild, messages in found.items():
            for user_id, label in self.config.users.items():
                key = watch_key(guild.id, user_id)
                if key in watching:
                    continue
                own = [m["id"] for m in messages if m["author"]["id"] == user_id]
                member = self.client.member(guild.id, user_id)
                name = label or (display_name(member["user"]) if member else user_id)
                note = "" if member else ", currently not a member"
                lines.append(f"- {name} in {guild.name} ({len(own)} recent messages{note})")
                seen.extend(own)
                added.append(key)
        if not added:
            return
        self.mailer.send(
            self.mailer.new_message(
                "Fluxer monitor active",
                "Now watching:\n" + "\n".join(lines) + "\n\n"
                "Messages posted before now are not emailed. New ones arrive as digest emails.",
            )
        )
        self.state["watching"] = watching + added
        self.mark_notified(seen)
        log(f"started watching {len(added)} user/community pair(s)")

    def send_digests(self, guild: Guild, user_id: str, messages: list[dict]) -> None:
        member = self.client.member(guild.id, user_id) or {"user": messages[0]["author"]}
        user = member["user"]
        digest = Digest(
            guild_id=guild.id,
            guild_name=guild.name,
            guild_label=guild.label,
            author_id=user_id,
            author_name=member.get("nick") or display_name(user),
            author_label=self.config.users[user_id] or display_name(user),
            channel_names=self.state["channel_names"],
            timezone=self.config.timezone,
        )
        avatar = self.avatars.for_member(guild.id, member, 96)
        cards: list[Card] = []
        budget = MAX_DIGEST_IMAGE_BYTES
        for message in messages:
            images = self.load_images(message, min(budget, MAX_IMAGE_BYTES))
            budget -= sum(map(len, images.values()))
            cards.append(render_card(digest, message, self.find_reply(message), images))
        groups = split_cards(cards)
        remaining = [m["id"] for m in messages]
        for part, group in enumerate(groups, start=1):
            reply_avatars = {
                card.reply_author["id"]: self.avatars.for_user(card.reply_author, 32)
                for card in group
                if (card.reply_author or {}).get("id")
            }
            self.mailer.send(
                compose_digest(
                    self.mailer, digest, group, avatar, reply_avatars, part, len(groups)
                )
            )
            self.mark_notified(remaining[: len(group)])
            remaining = remaining[len(group) :]
            log(
                f"emailed {len(group)} message(s) from {digest.author_label} "
                f"in {guild.name}, part {part}/{len(groups)}"
            )

    def find_reply(self, message: dict) -> dict | None:
        if "referenced_message" in message:
            return message["referenced_message"]
        reference = message.get("message_reference") or {}
        if reference.get("type") == FORWARD or not reference.get("message_id"):
            return None
        return self.client.message(message["channel_id"], reference["message_id"])

    def load_images(self, message: dict, budget: int) -> dict[str, bytes]:
        """Images to embed, by attachment id, using at most ``budget`` bytes."""
        images: dict[str, bytes] = {}
        for attachment in media(message, "attachments"):
            if budget <= 0:
                break
            data = load_attachment_image(attachment, min(budget, MAX_DOWNLOAD_BYTES))
            if data:
                images[attachment["id"]] = data
                budget -= len(data)
        return images

    def mark_notified(self, message_ids: list[str]) -> None:
        """Remember reported ids for as long as the search window can return them."""
        oldest = snowflake_at(time.time() - LOOKBACK_SECONDS - 24 * 3600)
        notified = set(self.state.get("notified_ids") or []) | set(message_ids)
        self.state["notified_ids"] = sorted((i for i in notified if int(i) >= oldest), key=int)
        self.save()
