import os
import tempfile
import unittest
from unittest import mock

from fluxer_notifier import __main__ as cli
from fluxer_notifier import notifier, session
from fluxer_notifier.fluxer import ApiError, FluxerClient
from fluxer_notifier.notifier import Notifier
from tests.helpers import FakeClient, FakeMailer, bodies, make_config, make_message


class PollTest(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient([make_message(100), make_message(101, user_id="20")])
        patcher = mock.patch.object(FluxerClient, "discover", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = {"token": "t"}

    def poll(self, *, fails_with=None, **env):
        config = make_config(**env)
        mailer = FakeMailer(config)
        if fails_with:
            with self.assertRaisesRegex(ApiError, fails_with):
                Notifier(config, self.state, mailer, lambda: None).poll()
            return mailer
        Notifier(config, self.state, mailer, lambda: None).poll()
        return mailer

    def test_first_poll_announces_and_later_polls_email_each_message_once(self):
        first = self.poll()
        self.assertEqual(first.subjects, ["Fluxer monitor active"])
        self.assertIn("Ada in Ada's Workshop (1 recent messages)", first.sent[0].get_content())

        self.client.messages += [
            make_message(102, "first"),
            make_message(103, "second"),
            make_message(104, "from bob", user_id="20"),
        ]
        second = self.poll()
        self.assertEqual(
            second.subjects,
            ["Workshop | New messages from Ada (2)", "Workshop | New messages from bob (1)"],
        )
        plain, _html = bodies(second.sent[0])
        self.assertLess(plain.index("second"), plain.index("first"))
        self.assertEqual(self.poll().subjects, [])

    def test_late_indexed_message_is_still_emailed(self):
        self.poll()
        self.client.messages.append(make_message(50, "indexed late"))
        self.assertEqual(self.poll().subjects, ["Workshop | New messages from Ada (1)"])

    def test_added_user_does_not_backfill_or_delay_others(self):
        self.poll(FLUXER_USER_IDS="10:Ada")
        self.client.messages.append(make_message(102))
        mailer = self.poll(FLUXER_USER_IDS="10:Ada,20:Bob")
        self.assertEqual(
            mailer.subjects, ["Fluxer monitor active", "Workshop | New messages from Ada (1)"]
        )
        self.assertNotIn("Ada in", mailer.sent[0].get_content())

    def test_images_beyond_the_memory_budget_are_linked(self):
        self.poll()
        self.client.messages += [
            make_message(n, attachments=[{"id": str(n), "filename": "a.png", "url": "https://x/a"}])
            for n in range(102, 105)
        ]
        loaded = mock.patch.object(notifier, "load_attachment_image", return_value=bytes(60))
        with loaded, mock.patch.object(notifier, "MAX_DIGEST_IMAGE_BYTES", 100):
            _plain, html = bodies(self.poll().sent[0])
        self.assertEqual((html.count("cid:image-"), html.count('href="https://x/a"')), (2, 1))

    def test_lost_membership_fails_instead_of_reporting_nothing(self):
        self.client.joined = {"7": "Other"}
        self.assertEqual(self.poll(fails_with="UNKNOWN_GUILD").subjects, [])

    def test_failing_community_does_not_hold_back_the_others(self):
        both = {"FLUXER_GUILD_IDS": "7:Other,1:Workshop"}
        self.client.joined["7"] = "Other"
        self.client.failing_guilds["7"] = ApiError(0, "INDEXING")
        self.poll(fails_with="INDEXING", **both)
        self.client.messages.append(make_message(102))
        mailer = self.poll(fails_with="INDEXING", **both)
        self.assertEqual(mailer.subjects, ["Workshop | New messages from Ada (1)"])
        self.assertEqual(self.state["watching"], ["1:10", "1:20"])

    def test_owner_is_told_when_a_rejected_account_is_replaced(self):
        self.poll()
        self.state["token"] = "rejected"
        account = {"token": "new", "user_id": "98", "user": {"username": "notifier1"}}
        with mock.patch.object(session, "register_account", return_value=account):
            mailer = self.poll()
        self.assertEqual(mailer.subjects, ["Fluxer monitor uses a new account"])
        self.assertIn("notifier1", mailer.sent[0].get_content())
        self.assertEqual(self.poll().subjects, [])


class FailureReportTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "state.json")
        self.config = make_config(FLUXER_STATE_FILE=self.path)
        self.mailer = FakeMailer(self.config)
        self.reporter = cli.FailureReporter(self.config, self.mailer)

    def fail_with(self, error, at=0):
        with (
            mock.patch.object(FluxerClient, "discover", side_effect=error),
            mock.patch.object(cli.time, "time", return_value=1_800_000_000 + at),
        ):
            self.assertFalse(cli.poll_once(self.config, self.mailer, self.reporter))

    def test_same_failure_emails_once_per_day_but_new_kinds_still_report(self):
        self.fail_with(ApiError(404, "UNKNOWN_GUILD"))
        self.fail_with(ApiError(404, "UNKNOWN_GUILD"), at=300)
        self.fail_with(ApiError(401, "SESSION_LOST"), at=600)
        self.assertEqual(
            self.mailer.subjects,
            ["Fluxer monitor lost access to community", "Fluxer monitor auth failure"],
        )

    def test_short_outage_is_not_emailed_but_a_long_one_is(self):
        outage = ApiError(502, "")
        self.fail_with(outage)
        self.fail_with(outage, at=3600)
        self.assertEqual(self.mailer.subjects, [])
        self.fail_with(outage, at=cli.TRANSIENT_ALERT_AFTER)
        self.assertEqual(self.mailer.subjects, ["Fluxer monitor error"])

    def test_damaged_state_is_reported_once_and_left_in_place(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        self.fail_with(AssertionError("must not connect"))
        self.fail_with(AssertionError("must not connect"), at=300)
        self.assertEqual(self.mailer.subjects, ["Fluxer monitor error"])
        self.assertIn("cannot read state file", self.mailer.sent[0].get_content())
        with open(self.path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{broken")

    def test_failed_polls_retry_sooner_up_to_the_interval(self):
        delays = [cli.retry_delay(failures, 10800) for failures in range(8)]
        self.assertEqual(delays, [10800, 300, 600, 1200, 2400, 4800, 9600, 10800])
