"""One poll: find new messages from the watched users and email them."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from .avatars import AvatarLoader
from .config import Config
from .digest import Digest, compose_digest, render_card, split_cards
from .fluxer import ApiError, FluxerClient, parse_timestamp
from .log import log
from .mailer import SmtpMailer
from .session import open_session
from .state import watch_key
from .text import display_name

LOOKBACK_SECONDS = 7 * 24 * 3600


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
        open_session(self.client, self.state, self.config.token)
        self.save()
        guilds = self.resolve_guilds()
        self.save()

        found = {guild: self.search(guild) for guild in guilds}
        if None in found.values():
            log("search index is being rebuilt; skipping this run")
            return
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

    def resolve_guilds(self) -> list[Guild]:
        """Configured communities and invite targets, else every joined community."""
        joined = self.client.guilds()
        invited = self.state.setdefault("joined_invites", {})
        for code in self.config.invites:
            if code in invited:
                continue
            guild = self.client.invite_guild(code)
            if guild["id"] not in joined:
                self.client.accept_invite(code)
                joined[guild["id"]] = guild["name"]
                log(f"joined community {guild['name']}")
            invited[code] = guild["id"]

        wanted = dict.fromkeys(self.config.guilds)
        wanted.update(dict.fromkeys(invited[code] for code in self.config.invites))
        missing = [guild_id for guild_id in wanted if guild_id not in joined]
        if missing:
            raise ApiError(404, "UNKNOWN_GUILD", f"not a member of: {', '.join(missing)}")
        if not joined:
            raise RuntimeError("the account has not joined any community; set FLUXER_INVITES")
        return [
            Guild(guild_id, joined[guild_id], self.config.guilds.get(guild_id) or joined[guild_id])
            for guild_id in wanted or joined
        ]

    def search(self, guild: Guild) -> list[dict] | None:
        since = time.time() - LOOKBACK_SECONDS
        result = self.client.search_messages(guild.id, list(self.config.users), since)
        if result is None:
            return None
        messages, channel_names = result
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
        cards = [render_card(digest, m, self.find_reply(m)) for m in messages]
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
        if not reference.get("message_id"):
            return None
        return self.client.message(message["channel_id"], reference["message_id"])

    def mark_notified(self, message_ids: list[str]) -> None:
        notified = set(self.state.get("notified_ids") or []) | set(message_ids)
        self.state["notified_ids"] = sorted(notified, key=int)[-1000:]
        self.save()
