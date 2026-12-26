"""One poll: run every monitor's search and send what is new."""

from __future__ import annotations

import copy
import smtplib
import time
from collections.abc import Callable

from .config import Config
from .digest import (
    MAX_IMAGE_BYTES,
    Card,
    Digest,
    Post,
    channel_link,
    compose_digest,
    custom_emojis,
    media,
    render_card,
    split_cards,
    written_text,
)
from .discord import (
    DiscordCard,
    DiscordPoster,
    Webhook,
    compose_greeting,
    compose_posts,
    render_discord,
    split_discord,
)
from .errors import ApiError, DiscordError, Failure, MessagesRefused, PollFailed, is_transient
from .failures import log_failure
from .fluxer import FORWARD, MAX_DOWNLOAD_BYTES, FluxerClient, snowflake_at
from .images import AvatarLoader, EmojiLoader, load_attachment_image
from .layout import Section, compose_notice
from .log import log
from .mailer import SmtpMailer
from .monitors import Monitor, MonitorFile
from .session import open_session
from .text import display_name

LOOKBACK_SECONDS = 7 * 24 * 3600
# Fluxer can index a message late, so checks search the whole window. Frequent checks do that
# only this often, and in between search from shortly before the last check.
FULL_SEARCH_INTERVAL = 3 * 3600
RECENT_SECONDS = 3600
DUE_SLACK = 60  # check monitors together that are due almost at the same time
MAX_DIGEST_IMAGE_BYTES = 60_000_000  # held in memory at once; further images are linked
MAX_REFUSALS = 15  # per digest; more means the server refuses everything


def same_filters(one: dict, other: dict) -> bool:
    """Compare filters. The order of listed values has no meaning."""
    return _ordered(one) == _ordered(other)


def _ordered(filters: dict) -> dict:
    return {k: sorted(v) if isinstance(v, list) else v for k, v in filters.items()}


def webhook_name(monitor: Monitor, webhook: Webhook) -> str:
    """Name a webhook in reports. Its address starts with this id."""
    return f"{monitor.name}, webhook {webhook.id}"


class Notifier:
    def __init__(
        self,
        config: Config,
        watched: MonitorFile,
        state: dict,
        mailer: SmtpMailer,
        save: Callable[[], None],
        poster: DiscordPoster | None = None,
    ):
        self.config = config
        self.watched = watched
        self.state = state
        self.mailer = mailer
        self.save = save
        self.poster = poster or DiscordPoster()
        self.client = FluxerClient.discover(state)
        self.avatars = AvatarLoader(self.client)
        self.emojis = EmojiLoader(self.client)
        self.members: dict[tuple[str, str], dict | None] = {}
        self.guild_names: dict[str, str] = {}  # every joined server
        self.failures: list[Failure] = []
        self.sent: set[tuple[str, str]] = set()  # monitor and message id
        self.synced = False  # whether the state matches the monitors file

    def poll(self, *, only_due: bool = False) -> None:
        """Send new messages. A failing monitor or server does not hold back the others."""
        self.save()  # fail before registering an account that could not be stored
        try:
            open_session(self.client, self.state, self.config.token, self.watched.account_name)
        finally:
            self.save()
        self.announce_replacement_account()

        self.guild_names = self.client.guilds()
        self.accept_invites()
        self.sync_monitors()
        self.save()
        self.announce_monitors()
        self.greet_webhooks()

        monitors = [m for m in self.watched.monitors if not only_due or self.is_due(m)]
        for monitor in monitors:
            try:
                self.run(monitor)
            except Exception as exc:  # noqa: BLE001 - raised below, after the other monitors
                self.failed(exc, monitor.name)
        result = f"sent {len(self.sent)} message(s)" if self.sent else "no new messages"
        log(f"checked {len(monitors)} of {len(self.watched.monitors)} monitor(s): {result}")
        if self.failures:
            raise PollFailed(self.failures)

    def failed(self, exc: Exception, where: str, *, invite: bool = False) -> None:
        self.failures.append(Failure(exc, where, invite))
        log_failure(self.failures[-1])

    def send_notice(self, subject: str, section: Section) -> None:
        self.mailer.send(compose_notice(self.mailer, subject, [section], self.config.timezone))

    def announce_replacement_account(self) -> None:
        username = self.state.get("replacement_account")
        if not username:
            return
        title = "The notifier uses a new Fluxer account"
        self.send_notice(
            title,
            Section(
                title,
                f"Fluxer kept rejecting the old login, so the notifier registered {username}. "
                "Servers can hide channels from new accounts, so messages may be missing.",
                action="Verify this account in each server, or set FLUXER_TOKEN to use an account "
                "that can already read them.",
            ),
        )
        del self.state["replacement_account"]
        self.save()

    def accept_invites(self) -> None:
        accepted = self.state.setdefault("joined_invites", {})
        for code in self.watched.invites:
            if code in accepted:
                continue
            try:
                guild = self.client.invite_guild(code)
                if guild["id"] not in self.guild_names:
                    self.client.accept_invite(code)
                    self.guild_names[guild["id"]] = guild["name"]
                    log(f"joined server {guild['name']}")
                accepted[code] = guild["id"]
            except (ApiError, RuntimeError) as exc:
                self.failed(exc, f"Invite {code}", invite=True)

    def servers(self, monitor: Monitor) -> list[str]:
        """The joined servers that a monitor covers."""
        return [gid for gid in monitor.servers or self.guild_names if gid in self.guild_names]

    def sync_monitors(self) -> None:
        """Bring the stored progress in line with the monitors file.

        A new monitor or server starts with the messages posted from now on. When filters
        change, what they newly match counts from the last check, so nothing is skipped and
        no old messages arrive.
        """
        stored = self.state.get("monitors") or {}
        # Entries that belong to a monitor which did not change.
        taken = {
            monitor.name
            for monitor in self.watched.monitors
            if monitor.name in stored and self.likeness(monitor, stored[monitor.name]) == 1
        }
        now = time.time()
        synced = {}
        for monitor in self.watched.monitors:
            entry = self.stored_entry(monitor, stored, taken)
            servers = entry["servers"]
            if not same_filters(entry["filters"], monitor.filters):
                for progress in servers.values():
                    progress["start"] = str(snowflake_at(progress["checked"]))
                entry["filters"] = monitor.filters
                entry["announce"] = True
            for guild_id in self.servers(monitor):
                if guild_id not in servers:
                    servers[guild_id] = {"start": str(snowflake_at(now)), "checked": now}
                    entry["announce"] = True
            if monitor.servers:
                for guild_id in servers.keys() - set(monitor.servers):
                    del servers[guild_id]
            synced[monitor.name] = entry
        self.state["monitors"] = synced
        self.synced = True

    def likeness(self, monitor: Monitor, entry: dict) -> float:
        """1 when an entry was made for the same search, 0 when it does not fit at all."""
        if not same_filters(entry["filters"], monitor.filters):
            return 0
        servers, known = set(self.servers(monitor)), entry["servers"].keys()
        return len(known & servers) / (len(known | servers) or 1)

    def stored_entry(self, monitor: Monitor, stored: dict, taken: set[str]) -> dict:
        """The progress to continue from, else an empty entry.

        Names can be changed or swapped, so an entry for the same search wins over the entry
        with the same name.
        """
        own = stored.get(monitor.name)
        if own and self.likeness(monitor, own) == 1:
            return copy.deepcopy(own)
        fits = {name: self.likeness(monitor, stored[name]) for name in stored if name not in taken}
        if own:
            fits = {name: fit for name, fit in fits.items() if fit == 1}
        else:
            # A close match counts as renamed when its old name is gone.
            fits = {n: fit for n, fit in fits.items() if fit == 1 or n not in self.watched.names}
        best = max(fits, key=fits.get, default=None)
        if best is not None and fits[best]:
            taken.add(best)
            return copy.deepcopy(stored[best])
        return copy.deepcopy(own) or {"filters": monitor.filters, "servers": {}, "notified_ids": []}

    def due_at(self, monitor: Monitor) -> float:
        """When the next check of a monitor is due. A failed check stays due."""
        progress = self.state["monitors"][monitor.name]["servers"]
        checked = min(
            (
                progress[guild_id]["checked"] if guild_id in progress else 0
                for guild_id in monitor.servers or self.servers(monitor)
            ),
            default=0,
        )
        if checked > time.time():  # the clock was set back
            return 0
        return checked + (monitor.interval or self.watched.interval or self.config.poll_interval)

    def is_due(self, monitor: Monitor) -> bool:
        return self.due_at(monitor) <= time.time() + DUE_SLACK

    def next_check(self) -> float | None:
        """When the next monitor becomes due, not counting ones that are due already."""
        waiting = [self.due_at(m) for m in self.watched.monitors if not self.is_due(m)]
        return min(waiting, default=None)

    def announce_monitors(self) -> None:
        """Confirm new and changed monitors once, with what they would have matched."""
        entries = self.state["monitors"]
        since = snowflake_at(time.time() - LOOKBACK_SECONDS)
        items = []
        for monitor in self.watched.monitors:
            # A monitor without emails says in Discord that it has started.
            wanted = monitor.email and self.watched.start_messages
            if not (wanted and entries[monitor.name].get("announce")):
                continue
            searches = monitor.searches()
            for guild_id in self.servers(monitor):
                where = f"{monitor.name} in {self.guild_names[guild_id]}"
                try:
                    count = sum(self.client.count(guild_id, body, since) for body in searches)
                except ApiError as exc:
                    # The monitor's own check reports it again if it lasts.
                    items.append((f"{where}: search failed ({exc})", ""))
                    continue
                # Combined searches can find a message twice, and exclusions are not applied yet.
                inexact = len(searches) > 1 or "exclude_contains" in monitor.filters
                amount = f"up to {count}" if inexact else count
                items.append((f"{where}: {amount} in the last 7 days", ""))
        if items:
            self.send_notice(
                "Fluxer Monitor is running",
                Section(
                    "The notifier is running",
                    "New messages of these monitors arrive from now on. To check your filters, see "
                    "how many earlier messages match. Those are not sent.",
                    items,
                    problem=False,
                ),
            )
        for entry in entries.values():
            entry.pop("announce", None)
        self.save()

    def greet_webhooks(self) -> None:
        """Prepare each new webhook, and post once to show that it works."""
        for monitor in self.watched.monitors:
            entry = self.state["monitors"][monitor.name]
            greeted = [c for c in entry.get("greeted", []) if c in monitor.channels]
            for webhook in monitor.webhooks:
                if webhook.channel in greeted:
                    continue
                try:
                    self.poster.add_icon(webhook)
                except (DiscordError, ValueError) as exc:
                    log(f"no icon for {webhook.channel}: {exc}")  # posts work without it
                try:
                    if self.watched.start_messages:
                        self.post(monitor, webhook, self.greeting(monitor), {})
                    greeted.append(webhook.channel)
                except DiscordError as exc:
                    self.failed(exc, webhook_name(monitor, webhook))
            if greeted != entry.get("greeted", []):
                entry["greeted"] = greeted
                self.save()

    def post(
        self, monitor: Monitor, webhook: Webhook, payload: dict, files: dict[str, bytes]
    ) -> None:
        sender = monitor.discord_name or self.watched.discord_name
        self.poster.post(webhook, {"username": sender, **payload}, files)

    def greeting(self, monitor: Monitor) -> dict:
        guild_ids = self.servers(monitor)
        names = self.state.get("channel_names", {})
        channels = {
            channel_link(guild_id, channel_id): f"#{names.get(channel_id) or channel_id}"
            for guild_id in guild_ids
            for channel_id in monitor.filters.get("channels", [])  # only with a single server
        }
        servers = {channel_link(guild_id): self.guild_names[guild_id] for guild_id in guild_ids}
        return compose_greeting(monitor.name, servers, channels)

    def run(self, monitor: Monitor) -> None:
        """Search a monitor's servers and send new messages."""
        if not (monitor.servers or self.guild_names):
            raise ApiError(404, "NO_SERVER", "The account has not joined any server.")
        entry = self.state["monitors"][monitor.name]
        notified = set(entry["notified_ids"])
        checked = time.time()
        searched = {}
        fresh: list[tuple[str, dict]] = []
        for guild_id in monitor.servers or self.guild_names:
            progress = entry["servers"].get(guild_id, {})
            full = checked - progress.get("full_search", 0) >= FULL_SEARCH_INTERVAL - DUE_SLACK
            try:
                messages = self.search(monitor, guild_id, entry, full)
            except ApiError as exc:
                name = self.guild_names.get(guild_id, f"server {guild_id}")
                self.failed(exc, f"{monitor.name} in {name}")
                continue
            searched[guild_id] = full
            fresh += [(guild_id, m) for m in messages if m["id"] not in notified]
        if fresh:
            fresh.sort(key=lambda item: int(item[1]["id"]), reverse=True)
            if not self.deliver(monitor, fresh):
                return  # the monitor stays due
        for guild_id, full in searched.items():
            entry["servers"][guild_id]["checked"] = checked
            if full:
                entry["servers"][guild_id]["full_search"] = checked
        self.save()

    def search(self, monitor: Monitor, guild_id: str, entry: dict, full: bool) -> list[dict]:
        if guild_id not in self.guild_names:
            raise ApiError(404, "UNKNOWN_GUILD", "The account has not joined this server.")
        progress = entry["servers"][guild_id]
        since = max(int(progress["start"]), snowflake_at(time.time() - LOOKBACK_SECONDS))
        if not full:
            since = max(since, snowflake_at(progress["checked"] - RECENT_SECONDS))
        found: dict[str, dict] = {}
        for body in monitor.searches():
            messages, channel_names = self.client.search(guild_id, body, since)
            found.update((message["id"], message) for message in messages)
            self.state.setdefault("channel_names", {}).update(channel_names)
        return [m for m in found.values() if not monitor.excludes(written_text(m))]

    def deliver(self, monitor: Monitor, messages: list[tuple[str, dict]]) -> bool:
        """Send messages, given with their server's id, to each channel that lacks them.

        A failing channel does not hold back the others. Returns whether all succeeded.
        """
        servers = self.servers(monitor)
        digest = Digest(
            title=monitor.name,
            server=self.guild_names[servers[0]] if len(servers) == 1 else "",
            recipient=monitor.email_to,
            channel_names=self.state["channel_names"],
            timezone=self.config.timezone,
        )
        posts = []
        budget = MAX_DIGEST_IMAGE_BYTES
        for guild_id, message in messages:
            images = self.load_images(message, min(budget, MAX_IMAGE_BYTES))
            budget -= sum(map(len, images.values()))
            posts.append(self.build_post(guild_id, message, images))

        entry = self.state["monitors"][monitor.name]
        partly_sent = entry.setdefault("partly_sent", {})

        def missing(channel: str) -> list[Post]:
            return [p for p in posts if channel not in partly_sent.get(p.message["id"], [])]

        succeeded = True
        if monitor.email:
            try:
                self.send_digests(monitor, digest, missing("email"))
            except Exception as exc:  # noqa: BLE001 - reported after the poll
                self.failed(exc, monitor.name)
                succeeded = False
        for webhook in monitor.webhooks:
            if webhook.channel not in entry.get("greeted", []):
                succeeded = False  # the webhook does not work, which is already reported
                continue
            try:
                self.send_to_discord(monitor, webhook, digest, missing(webhook.channel))
            except Exception as exc:  # noqa: BLE001 - reported after the poll
                self.failed(exc, webhook_name(monitor, webhook))
                succeeded = False
        self.mark_sent(monitor, "", [])  # a channel may have been removed since the last check
        return succeeded

    def send_digests(self, monitor: Monitor, digest: Digest, posts: list[Post]) -> None:
        """Email messages in as few emails as fit."""

        def send(cards: list[Card], part: int, parts: int) -> None:
            self.mailer.send(compose_digest(self.mailer, digest, cards, part, parts))

        def refusal(exc: Exception) -> str:
            if not isinstance(exc, smtplib.SMTPDataError | smtplib.SMTPSenderRefused):
                return ""
            answer = exc.smtp_error
            answer = answer.decode("utf-8", "replace") if isinstance(answer, bytes) else answer
            return f"{exc.smtp_code} {answer}"

        groups = split_cards([render_card(digest, post) for post in posts])
        self.send_groups(monitor, "email", groups, send, refusal)

    def send_to_discord(
        self, monitor: Monitor, webhook: Webhook, digest: Digest, posts: list[Post]
    ) -> None:
        """Post messages, oldest first as in any chat, with as many in one post as fit."""

        def send(cards: list[DiscordCard], _part: int, _parts: int) -> None:
            for payload, files in compose_posts(digest.title, cards):
                self.post(monitor, webhook, payload, files)

        def refusal(exc: Exception) -> str:
            refused = isinstance(exc, DiscordError) and exc.status in (400, 413)
            return str(exc) if refused else ""

        groups = split_discord([render_discord(digest, post) for post in reversed(posts)])
        self.send_groups(monitor, webhook.channel, groups, send, refusal)

    def send_groups(
        self,
        monitor: Monitor,
        channel: str,
        groups: list[list[Card]] | list[list[DiscordCard]],
        send: Callable[[list, int, int], None],
        refusal: Callable[[Exception], str],
    ) -> None:
        """Send each group. ``refusal`` gives the reason if an error is about the content."""
        pending = list(enumerate(groups, start=1))
        refusals = 0
        refused = []
        while pending:
            part, group = pending.pop(0)
            try:
                send(group, part, len(groups))
            except Exception as exc:
                answer = refusal(exc)
                refusals += 1
                if not answer or is_transient(exc) or refusals == MAX_REFUSALS:
                    raise
                reason = answer
                # Halve the group until only the message that is objected to is left.
                log(f"{channel} refused {len(group)} message(s) for {monitor.name!r}: {exc}")
                if len(group) == 1:
                    refused.append(group[0].url)
                half = len(group) // 2
                pending[:0] = [(part, cards) for cards in (group[:half], group[half:]) if half]
                continue
            self.mark_sent(monitor, channel, [card.message_id for card in group])
            log(
                f"sent {len(group)} message(s) for {monitor.name!r} to {channel}, "
                f"part {part}/{len(groups)}"
            )
        if refused:
            raise MessagesRefused(channel, refused, reason)

    def build_post(self, guild_id: str, message: dict, images: dict[str, bytes]) -> Post:
        author = message["author"]
        key = (guild_id, author["id"])
        if key not in self.members:
            try:
                self.members[key] = self.client.member(*key)
            except ApiError as exc:
                log(f"no server profile for user {author['id']} ({exc}); using the account's name")
                self.members[key] = None
        member = self.members[key] or {"user": author}
        reply = self.find_reply(message)
        reply_author = (reply or {}).get("author") or {}
        return Post(
            message=message,
            guild_id=guild_id,
            guild_name=self.guild_names[guild_id],
            author_name=member.get("nick") or display_name(member["user"]),
            avatar=self.avatars.for_member(guild_id, member, 96),
            reply=reply,
            reply_avatar=self.avatars.for_user(reply_author, 32) if reply_author.get("id") else None,
            images=images,
            emojis=self.emojis.load(custom_emojis(message, reply)),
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

    def mark_sent(self, monitor: Monitor, channel: str, message_ids: list[str]) -> None:
        """Remember what a channel got, for as long as the search window can return it.

        A message is done when every channel of the monitor has it.
        """
        entry = self.state["monitors"][monitor.name]
        self.sent |= {(monitor.name, message_id) for message_id in message_ids}
        sent = {key: set(channels) for key, channels in entry["partly_sent"].items()}
        for message_id in message_ids:
            sent.setdefault(message_id, set()).add(channel)
        done = {key for key, channels in sent.items() if channels >= monitor.channels}
        oldest = snowflake_at(time.time() - LOOKBACK_SECONDS - 24 * 3600)
        entry["partly_sent"] = {
            key: sorted(channels)
            for key, channels in sent.items()
            if key not in done and int(key) >= oldest
        }
        notified = done | set(entry["notified_ids"])
        entry["notified_ids"] = sorted((i for i in notified if int(i) >= oldest), key=int)
        self.save()
