import os
import tempfile
import unittest

from fluxer_notifier.config import ConfigError, load_config
from fluxer_notifier.state import StateError, load_state, save_state
from tests.helpers import make_config


class ConfigTest(unittest.TestCase):
    def test_ids_accept_optional_labels(self):
        config = make_config(FLUXER_USER_IDS=" 10:Ada Lovelace , 20 ", FLUXER_INVITES="abc, def")
        self.assertEqual(config.users, {"10": "Ada Lovelace", "20": ""})
        self.assertEqual(config.invites, ("abc", "def"))

    def test_all_problems_are_reported_together(self):
        with self.assertRaises(ConfigError) as caught:
            load_config({"FLUXER_USER_IDS": "ada#0001", "POLL_INTERVAL_SECONDS": "0"})
        message = str(caught.exception)
        for expected in ("'ada#0001'", "POLL_INTERVAL_SECONDS", "FLUXER_EMAIL_TO is required"):
            self.assertIn(expected, message)


class StateTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "state.json")

    def test_single_user_state_keeps_session_and_history(self):
        save_state(
            self.path,
            {
                "token": "t",
                "guild_id": "1",
                "author_id": "10",
                "baseline_done": True,
                "notified_ids": ["5"],
            },
        )
        self.assertEqual(
            load_state(self.path), {"token": "t", "watching": ["1:10"], "notified_ids": ["5"]}
        )

    def test_damaged_state_is_not_mistaken_for_a_first_run(self):
        self.assertEqual(load_state(self.path), {})
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write('{"token": "t"')
        with self.assertRaises(StateError):
            load_state(self.path)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_state_file_is_owner_only(self):
        save_state(self.path, {"token": "test"})
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
