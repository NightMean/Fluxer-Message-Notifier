import os
import tempfile
import unittest

from fluxer_notifier.config import ConfigError, load_config
from fluxer_notifier.state import StateError, load_state, save_state


class ConfigTest(unittest.TestCase):
    def test_all_problems_are_reported_together(self):
        with self.assertRaises(ConfigError) as caught:
            load_config({"POLL_INTERVAL_SECONDS": "604800", "FLUXER_EMAIL_TO": "a@x.com; b@x.com"})
        for expected in (
            "POLL_INTERVAL_SECONDS: at most",
            "FLUXER_EMAIL_TO: expected email addresses separated by commas",
            "FLUXER_EMAIL_PASSWORD is required",
        ):
            self.assertIn(expected, str(caught.exception))


class StateTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "state.json")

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
