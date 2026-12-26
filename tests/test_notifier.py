import os
import smtplib
import tempfile
import unittest
from unittest import mock

from fluxer_notifier import __main__ as cli
from fluxer_notifier import notifier, session
from fluxer_notifier.errors import DiscordError, Failure, MessagesRefused, PollFailed
from fluxer_notifier.fluxer import ApiError, FluxerClient, snowflake_at
from fluxer_notifier.notifier import Notifier
from fluxer_notifier.state import save_state
from tests.helpers import (
    FakeClient,
    FakeMailer,
    FakePoster,
    bodies,
    make_config,
    make_message,
    make_monitors,
)


ADA = """
[[monitor]]
name = "Workshop | New messages from Ada"
users = ["10"]
servers = ["1"]
"""
BOB = """
[[monitor]]
name = "Bob"
users = ["20"]
email_to = "bob-fan@example.com"
"""
WEBHOOKS = "https://discord.com/api/webhooks/"
DISCORD = "discord_webhooks = [{}]\n"


def new_message(number, content="hello", user_id="10", **extra):
    """A message that is newer than the start of the test."""
    return make_message(number, content, user_id, age=-60, **extra)


class PollTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient([make_message(100), make_message(101, user_id="20")])
        patcher = mock.patch.object(FluxerClient, "discover", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = {"token": "t"}
        self.poster = FakePoster()

    def poll(self, monitors=ADA, *, fails_with=None):
        config = make_config()
        mailer = FakeMailer(config)
        notifier = Notifier(config, make_monitors(monitors), self.state, mailer, lambda: None, self.poster)
        if fails_with:
            with self.assertRaisesRegex(Exception, fails_with):
                notifier.poll()
        else:
            notifier.poll()
        return mailer

    def test_first_poll_announces_and_later_polls_email_each_message_once(self):
        first = self.poll()
        self.assertEqual(first.subjects, ["Fluxer Monitor is running"])
        self.assertIn("in Ada's Workshop: 1 in the last 7 days", bodies(first.sent[0])[0])

        self.client.messages += [
            new_message(1, "first"),
            new_message(3, "third"),
            new_message(4, "from bob", user_id="20"),
        ]
        second = self.poll()
        self.assertEqual(second.subjects, ["Workshop | New messages from Ada (2)"])
        plain, _html = bodies(second.sent[0])
        self.assertLess(plain.index("third"), plain.index("first"))
        self.client.messages.append(new_message(2, "indexed late"))
        self.assertEqual(self.poll().subjects, ["Workshop | New messages from Ada (1)"])
        self.assertEqual(self.poll().subjects, [])

    def test_start_messages_follow_the_monitor_and_can_be_turned_off(self):
        discord_only = ADA + "email = false\n" + DISCORD.format(f'"{WEBHOOKS}1/a"')
        self.assertEqual(self.poll(discord_only).subjects, [])
        self.assertIn("arrive here from now on", self.poster.take()[0][1][0])

        self.state = {"token": "t"}
        both = "start_messages = false\n" + ADA + DISCORD.format(f'"{WEBHOOKS}1/a"')
        self.assertEqual(self.poll(both).subjects, [])
        self.client.messages.append(new_message(1))
        self.assertEqual(self.poll(both).subjects, ["Workshop | New messages from Ada (1)"])
        self.assertEqual(self.poster.take(), [("1", ["hello"])])
        self.assertEqual(self.poll(ADA).subjects, [])

    def test_monitors_are_independent(self):
        both = ADA + BOB + '[[monitor]]\nname = "Everyone"\ncontains = ["hello", "hell"]\n'
        self.poll(both)
        self.client.messages += [new_message(1), new_message(2, user_id="20")]
        mailer = self.poll(both)
        self.assertEqual(
            [(msg["Subject"], msg["To"]) for msg in mailer.sent],
            [
                ("Workshop | New messages from Ada (1)", "owner@example.com"),
                ("Bob (1)", "bob-fan@example.com"),
                ("Everyone (2)", "owner@example.com"),
            ],
        )

    def test_one_email_covers_several_servers_and_names_them(self):
        self.client.joined["7"] = "Other"
        self.poll(BOB)
        self.client.messages += [
            new_message(1, user_id="20"),
            new_message(2, user_id="20", guild="7"),
        ]
        mailer = self.poll(BOB)
        self.assertEqual(mailer.subjects, ["Bob (2)"])
        plain, _html = bodies(mailer.sent[0])
        self.assertIn("Other #general", plain)
        self.assertIn("Ada's Workshop #general", plain)

    def test_edited_monitor_continues_from_its_last_check(self):
        self.poll()
        self.client.messages += [new_message(1), new_message(2, user_id="20")]
        edited = ADA.replace('["10"]', '["10", "20"]')
        self.assertEqual(
            self.poll(edited).subjects,
            ["Fluxer Monitor is running", "Workshop | New messages from Ada (2)"],
        )

    def test_renamed_monitor_keeps_its_progress(self):
        self.poll()
        self.client.messages.append(new_message(1))
        self.poll()
        self.client.messages.append(new_message(2))
        renamed = ADA.replace("Workshop |", "W |")
        self.assertEqual(self.poll(renamed).subjects, ["W | New messages from Ada (1)"])

    def test_excluded_words_are_left_out(self):
        monitor = ADA + 'exclude_contains = ["fake news", "c++"]\n'
        self.poll(monitor)
        forward = {"message_snapshots": [{"content": "FAKE  news"}]}
        embed = {"embeds": [{"type": "rich", "fields": [{"name": "C++", "value": "x"}]}]}
        self.client.messages += [
            new_message(1, "Fake\nNews!"),
            new_message(2, "", **forward),
            new_message(3, "", **embed),
            new_message(4, "fake newspaper"),
            new_message(5, "", message_snapshots=[{"content": "message"}]),
        ]
        plain, _html = bodies(self.poll(monitor).sent[0])
        self.assertEqual(plain.count("· Open in Fluxer:"), 2)
        self.assertIn("fake newspaper", plain)

    def test_monitors_keep_their_own_progress_when_names_change_or_swap(self):
        self.client.joined["7"] = "Other"
        block = '[[monitor]]\nname = "{}"\nusers = ["{}"]\nservers = ["{}"]\n'
        for user in ("10", "20"):  # the second monitor has the same or another filter
            for names in (("B2", "A2"), ("A", "B"), ("A", "C"), ("C", "B")):
                with self.subTest(user=user, names=names):
                    self.state = {"token": "t"}
                    self.client.messages = [new_message(1), new_message(2, user_id=user, guild="7")]
                    self.poll(block.format("B", "10", "1") + block.format("A", user, "7"))
                    self.client.messages += [
                        new_message(3),
                        new_message(4, user_id=user, guild="7"),
                    ]
                    self.state["monitors"] = dict(sorted(self.state["monitors"].items()))  # as on disk
                    mailer = self.poll(
                        block.format(names[0], "10", "1") + block.format(names[1], user, "7")
                    )
                    self.assertEqual(mailer.subjects, [f"{name} (1)" for name in names])

    def test_images_beyond_the_memory_budget_are_linked(self):
        self.poll()
        self.client.messages += [
            new_message(n, attachments=[{"id": str(n), "filename": "a.png", "url": "https://x/a"}])
            for n in range(3)
        ]
        loaded = mock.patch.object(notifier, "load_attachment_image", return_value=bytes(60))
        with loaded, mock.patch.object(notifier, "MAX_DIGEST_IMAGE_BYTES", 100):
            _plain, html = bodies(self.poll().sent[0])
        self.assertEqual((html.count("cid:image-"), html.count('href="https://x/a"')), (2, 1))

    def test_lost_membership_fails_instead_of_reporting_nothing(self):
        self.client.joined = {"7": "Other"}
        self.poll(fails_with="UNKNOWN_GUILD")

    def test_failing_server_does_not_hold_back_the_others(self):
        both = ADA.replace('["1"]', '["7", "1"]')
        self.client.joined["7"] = "Other"
        self.client.failing_guilds["7"] = ApiError(0, "INDEXING")
        self.poll(both, fails_with="INDEXING")
        self.client.messages += [new_message(1), new_message(2, guild="7")]
        self.assertEqual(
            self.poll(both, fails_with="INDEXING").subjects,
            ["Workshop | New messages from Ada (1)"],
        )
        self.client.failing_guilds.clear()
        self.assertEqual(self.poll(both).subjects, ["Workshop | New messages from Ada (1)"])

    def test_owner_is_told_when_a_rejected_account_is_replaced(self):
        self.poll()
        self.state["token"] = "rejected"
        account = {"token": "new", "user_id": "98", "user": {"username": "notifier1"}}
        with mock.patch.object(session, "register_account", return_value=account):
            self.poll(fails_with="401")
            self.assertEqual(self.state["token"], "rejected")
            self.state["token_rejected_at"] -= session.REJECTION_GRACE
            mailer = self.poll()
        self.assertEqual(mailer.subjects, ["The notifier uses a new Fluxer account"])
        self.assertIn("notifier1", bodies(mailer.sent[0])[0])
        self.assertEqual(self.state["previous_accounts"][0]["token"], "rejected")
        self.assertEqual(self.poll().subjects, [])

    def test_another_account_uses_the_invites_again(self):
        self.state |= {"user_id": "99", "joined_invites": {"abc": "1"}}
        self.poll()
        self.assertEqual(self.state["joined_invites"], {"abc": "1"})
        with mock.patch.object(self.client, "current_user", return_value={"id": "50"}):
            self.poll()
        self.assertEqual(self.state["joined_invites"], {})

    def test_refused_message_does_not_hold_back_the_others(self):
        self.poll()
        self.client.messages += [new_message(n, f"text {n}") for n in range(5)]
        self.client.messages.append(new_message(9, "forbidden"))

        def send(mailer, msg):
            if "forbidden" in bodies(msg)[0]:
                raise smtplib.SMTPDataError(552, b"blocked content")
            mailer.sent.append(msg)

        with mock.patch.object(FakeMailer, "send", send):
            self.poll(fails_with="blocked content")
            self.client.messages.append(new_message(10, "later"))
            self.poll(fails_with="blocked content")
        self.assertEqual(self.poll().subjects, ["Workshop | New messages from Ada (1)"])

    def test_every_webhook_and_the_email_get_each_message_once(self):
        monitor = ADA + DISCORD.format('"{0}1/a", "{0}2/b"'.format(WEBHOOKS))
        self.poll()
        self.client.messages.append(new_message(1, "before Discord"))
        self.poll()
        self.poll(monitor)
        greeting = [
            "New messages of **Workshop \\| New messages from Ada** in "
            "[Ada's Workshop](https://fluxer.com/channels/1) arrive here from now on."
        ]
        self.assertEqual(self.poster.take(), [("1", greeting), ("2", greeting)])

        self.client.messages += [new_message(2, "first"), new_message(3, "second")]
        self.poster.failing["1"] = DiscordError(500, "")
        self.assertEqual(len(self.poll(monitor, fails_with="webhook 1").sent), 1)
        self.assertEqual(self.poster.take(), [("2", ["first", "second"])])
        self.assertEqual(self.poll(monitor, fails_with="webhook 1").sent, [])
        self.poster.failing.clear()
        self.assertEqual(self.poll(monitor).sent, [])
        self.assertEqual(self.poster.take(), [("1", ["first", "second"])])
        self.poll(monitor)
        self.assertEqual(self.poster.take(), [])

    def test_monitors_share_a_webhook_under_their_own_names(self):
        webhook = DISCORD.format(f'"{WEBHOOKS}1/a"')
        bob = BOB + webhook + 'discord_name = "Bob\'s news"\n'
        monitors = 'discord_name = "News"\n' + ADA + webhook + bob
        self.poll(monitors)
        self.poster.take()
        self.client.messages += [new_message(1, "ada"), new_message(2, "bob", user_id="20")]
        self.poll(monitors)
        posts = [(p["username"], p["embeds"][0]["description"]) for _, p in self.poster.posts]
        self.assertEqual(posts, [("News", "ada"), ("Bob's news", "bob")])

    def test_failed_email_does_not_repeat_discord_posts(self):
        monitor = ADA + DISCORD.format(f'"{WEBHOOKS}1/a"')
        self.poll(monitor)
        self.poster.take()
        self.client.messages.append(new_message(1))
        broken = mock.patch.object(FakeMailer, "send", side_effect=ConnectionError("mail is down"))
        with broken:
            self.poll(monitor, fails_with="mail is down")
        self.assertEqual(self.poster.take(), [("1", ["hello"])])
        # Without the email, the message is complete.
        only_discord = monitor + "email = false\n"
        self.poll(only_discord)
        self.client.messages.append(new_message(2, "next"))
        self.assertEqual(self.poll(only_discord).sent, [])
        self.assertEqual(self.poster.take(), [("1", ["next"])])
        self.assertEqual(self.poll(monitor).sent, [])

    def test_webhook_that_never_worked_gets_the_messages_once_it_does(self):
        monitor = ADA + DISCORD.format(f'"{WEBHOOKS}1/a"')
        self.poster.failing["1"] = DiscordError(404, "Unknown Webhook")
        self.poll(monitor, fails_with="Unknown Webhook")
        self.client.messages.append(new_message(1))
        self.assertEqual(len(self.poll(monitor, fails_with="Unknown Webhook").sent), 1)
        self.poster.failing.clear()
        self.assertEqual(self.poll(monitor).sent, [])
        self.assertEqual(self.poster.take()[1:], [("1", ["hello"])])


class FailureReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "state.json")
        self.monitors = os.path.join(directory.name, "monitors.toml")
        self.write_monitors(ADA)
        self.config = make_config(FLUXER_STATE_FILE=self.path, FLUXER_MONITORS_FILE=self.monitors)
        self.mailer = FakeMailer(self.config)
        self.reporter = cli.FailureReporter(self.config, self.mailer)

    def write_monitors(self, toml):
        with open(self.monitors, "w", encoding="utf-8") as fh:
            fh.write(toml)

    def fail_with(self, error, at=0):
        with (
            mock.patch.object(FluxerClient, "discover", side_effect=error),
            mock.patch.object(cli.time, "time", return_value=1_800_000_000 + at),
        ):
            self.assertFalse(cli.poll_once(self.config, self.mailer, self.reporter).ok)

    def test_same_failure_emails_once_per_day_but_new_kinds_still_report(self):
        ada = Failure(ApiError(404, "UNKNOWN_GUILD"), "Ada in 1")
        bob = Failure(ApiError(404, "UNKNOWN_GUILD"), "Bob in 7")
        self.fail_with(PollFailed([ada]))
        self.fail_with(PollFailed([ada]), at=300)
        self.fail_with(PollFailed([ada, bob]), at=600)
        self.fail_with(ApiError(401, "SESSION_LOST"), at=900)
        no_access = "A monitor cannot read its server"
        no_login = "All monitors are stopped: Fluxer rejected the login"
        self.assertEqual(self.mailer.subjects, [no_access, no_access, no_login])
        self.assertIn("Bob in 7", bodies(self.mailer.sent[1])[0])

    def test_failure_that_needs_the_owner_comes_before_an_outage(self):
        failures = [
            Failure(ApiError(500, ""), "Down"),
            Failure(MessagesRefused("email", ["https://example.com/1"], "552 <blocked>"), "Refused"),
        ]
        self.fail_with(PollFailed(failures))
        self.fail_with(PollFailed(failures), at=3 * 3600)
        self.assertEqual(
            self.mailer.subjects,
            ["One message could not be emailed", "One message could not be emailed (and 1 more)"],
        )
        plain, html = bodies(self.mailer.sent[1])
        self.assertIn("Fluxer has been unreachable for 3 hours", plain)
        self.assertIn('href="https://example.com/1"', html)
        self.assertIn("552 &lt;blocked&gt;", html)
        self.assertNotIn("Traceback", plain)

    def test_unexpected_error_includes_technical_details(self):
        self.fail_with(KeyError("surprise"))
        self.assertRegex(bodies(self.mailer.sent[0])[0], "(?s)Traceback.*KeyError: 'surprise'")

    def test_short_outage_is_not_emailed_but_a_long_one_is(self):
        outage = ApiError(502, "")
        self.fail_with(outage)
        self.fail_with(outage, at=3600)
        self.assertEqual(self.mailer.subjects, [])
        self.fail_with(outage, at=3 * 3600)
        self.assertEqual(self.mailer.subjects, ["Fluxer has been unreachable for 3 hours"])

    def test_times_of_failure_emails_can_be_set(self):
        self.write_monitors('outage_email_after = "30 minutes"\nfailure_email_every = "2 hours"\n' + ADA)
        for minutes in (0, 20, 30, 100, 151):
            self.fail_with(ApiError(502, ""), at=minutes * 60)
        self.assertEqual(
            self.mailer.subjects,
            ["Fluxer has been unreachable for 30 minutes", "Fluxer has been unreachable for 3 hours"],
        )

    def test_damaged_state_is_reported_once_and_left_in_place(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        self.fail_with(AssertionError("must not connect"))
        self.fail_with(AssertionError("must not connect"), at=300)
        subject = "All monitors are stopped: the state file is damaged"
        self.assertEqual(self.mailer.subjects, [subject])
        self.assertIn("cannot read state file", bodies(self.mailer.sent[0])[0])
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{broken")

    def test_broken_monitors_file_is_reported_without_touching_the_state(self):
        self.write_monitors(ADA + "typo = 1")
        self.fail_with(AssertionError("must not connect"))
        subject = "All monitors are stopped: monitors.toml has a mistake"
        self.assertEqual(self.mailer.subjects, [subject])
        self.assertIn("unknown setting 'typo'", bodies(self.mailer.sent[0])[0])

    def test_failure_emails_can_be_turned_off_even_when_the_file_has_a_mistake(self):
        self.write_monitors("failure_emails = false\n" + ADA)
        self.fail_with(KeyError("surprise"))
        self.write_monitors("failure_emails = false\n" + ADA + "typo = 1")
        self.fail_with(AssertionError("must not connect"))
        self.assertEqual(self.mailer.subjects, [])
        self.write_monitors(ADA + "typo = 1")
        self.fail_with(AssertionError("must not connect"))
        self.assertEqual(len(self.mailer.subjects), 1)

    def test_failed_polls_retry_sooner_up_to_the_interval(self):
        delays = [cli.next_delay(failures, 10800, None) for failures in range(8)]
        self.assertEqual(delays, [10800, 300, 600, 1200, 2400, 4800, 9600, 10800])


class ScheduleTest(unittest.TestCase):
    """Runs the real loop against a clock that only moves while the loop sleeps."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        monitors = os.path.join(directory.name, "monitors.toml")
        with open(monitors, "w", encoding="utf-8") as fh:
            fh.write('interval = "3 hours"\n' + ADA + 'interval = "15 minutes"\n' + BOB)
        self.config = make_config(
            FLUXER_STATE_FILE=os.path.join(directory.name, "state.json"),
            FLUXER_MONITORS_FILE=monitors,
            POLL_INTERVAL_SECONDS="7200",  # only for files without an interval
        )
        save_state(self.config.state_file, {"token": "t"})
        self.now = self.start = 1_800_000_000
        self.client = FakeClient()
        self.searches = {"10": [], "20": []}  # by user: minutes since the start, days looked back
        search = self.client.search

        def record(guild_id, filters, min_id):
            back = (snowflake_at(self.now) - min_id) / (snowflake_at(86400) - snowflake_at(0))
            minutes = round((self.now - self.start) / 60)
            self.searches[filters["author_id"][0]].append((minutes, round(back, 2)))
            return search(guild_id, filters, min_id)

        self.client.search = record
        self.client.count = lambda *_args: 0

    def run_for(self, hours):
        end = self.now + hours * 3600

        def sleep(seconds):
            self.now += seconds
            if self.now > end:
                raise KeyboardInterrupt

        mailer = FakeMailer(self.config)
        with (
            mock.patch.object(FluxerClient, "discover", return_value=self.client),
            mock.patch("time.time", side_effect=lambda: self.now),
            mock.patch("time.sleep", side_effect=sleep),
            self.assertRaises(KeyboardInterrupt),
        ):
            cli.run_loop(self.config, mailer, cli.FailureReporter(self.config, mailer))

    def minutes(self, user):
        return [minute for minute, _back in self.searches[user]]

    def test_each_monitor_keeps_its_interval_also_after_a_restart(self):
        self.run_for(hours=4)
        self.assertEqual(self.minutes("10"), list(range(15, 241, 15)))
        self.assertEqual(self.minutes("20"), [180])
        self.now = self.start + 250 * 60
        self.run_for(hours=2)
        self.assertEqual(self.minutes("10")[16:18], [255, 270])
        self.assertEqual(self.minutes("20"), [180, 360])

    def test_frequent_checks_search_everything_only_every_three_hours(self):
        self.run_for(hours=12)
        later = [(minute, back) for minute, back in self.searches["10"] if minute > 75]
        full = [minute for minute, back in later if back == round(minute / 1440, 2)]
        self.assertEqual(full, [195, 375, 555])
        recent = {back for minute, back in later if minute not in full}
        self.assertEqual(recent, {0.05})  # 75 minutes

    def test_failing_monitor_is_retried_without_delaying_the_others(self):
        search = self.client.search

        def fail_for_bob(guild_id, filters, min_id):
            found = search(guild_id, filters, min_id)
            if filters["author_id"] == ["20"] and self.now < self.start + 200 * 60:
                raise ApiError(502, "")
            return found

        self.client.search = fail_for_bob
        self.run_for(hours=5)
        self.assertEqual(self.minutes("20"), [180, 185, 195, 210])
        ada = self.minutes("10")
        self.assertLessEqual(max(b - a for a, b in zip(ada, ada[1:])), 15)
