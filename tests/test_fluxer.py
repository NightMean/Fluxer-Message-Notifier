import hashlib
import unittest
from unittest import mock

from fluxer_notifier import fluxer
from fluxer_notifier.captcha import solve_altcha
from tests.helpers import make_message


class CaptchaSolverTest(unittest.TestCase):
    def test_finds_known_counter(self):
        nonce = bytes.fromhex("0123456789abcdef0123456789abcdef")
        salt = bytes.fromhex("fedcba9876543210fedcba9876543210")
        key = hashlib.pbkdf2_hmac("sha256", nonce + (137).to_bytes(4, "big"), salt, 1000, 32)
        parameters = {
            "nonce": nonce.hex(),
            "salt": salt.hex(),
            "cost": 1000,
            "keyLength": 32,
            "keyPrefix": key.hex(),
        }
        solution = solve_altcha({"parameters": parameters})
        self.assertEqual(solution, {"counter": 137, "derivedKey": key.hex()})


class SearchTest(unittest.TestCase):
    def search(self, pages):
        client = fluxer.FluxerClient("https://api.example/v1", token="t")
        requested = []

        def fake_request(method, path, body):
            requested.append(body)
            return pages[body["page"] - 1]

        with mock.patch.object(client, "request", fake_request), mock.patch("time.sleep"):
            return client.search_messages("1", ["10", "20"], since=0), requested

    def test_collects_messages_and_channel_names_from_every_page(self):
        pages = [
            {
                "messages": [make_message(i) for i in range(50, 25, -1)],
                "channels": [{"id": "2", "name": "general"}],
            },
            {"messages": [make_message(25)], "channels": [{"id": "3", "name": "news"}]},
        ]
        (messages, names), requested = self.search(pages)
        self.assertEqual([m["id"] for m in messages], [str(i) for i in range(50, 24, -1)])
        self.assertEqual(names, {"2": "general", "3": "news"})
        self.assertEqual(requested[0]["author_id"], ["10", "20"])
        self.assertEqual(requested[0]["context_guild_id"], "1")
