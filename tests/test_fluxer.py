import hashlib
import http.client
import io
import json
import unittest
import urllib.error
from unittest import mock

from fluxer_notifier import fluxer
from fluxer_notifier.captcha import solve_altcha
from tests.helpers import FIRST_ID, make_message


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


class RequestTest(unittest.TestCase):
    def call(self, *outcomes, **options):
        """Run one request against scripted responses; returns it and the waits."""
        client = fluxer.FluxerClient("https://api.example/v1")
        with (
            mock.patch("urllib.request.urlopen", side_effect=outcomes) as urlopen,
            mock.patch("time.sleep") as sleep,
        ):
            try:
                result = client.request("GET", "/x", **options)
            except fluxer.ApiError as exc:
                result = exc
        return result, urlopen.call_count, [call.args[0] for call in sleep.call_args_list]

    @staticmethod
    def http_error(status, body):
        return urllib.error.HTTPError("u", status, "", {}, io.BytesIO(json.dumps(body).encode()))

    def test_transient_failures_are_retried(self):
        limited = self.http_error(429, {"code": "RATE_LIMITED", "retry_after": 7.5})
        ok = mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"ok": 1}'
        cut_off = self.http_error(502, {})
        cut_off.read = mock.Mock(side_effect=http.client.IncompleteRead(b""))
        result, _calls, waits = self.call(limited, cut_off, TimeoutError("read timed out"), ok)
        self.assertEqual(result, {"ok": 1})
        self.assertEqual(waits[0], 7.5)

    def test_permanent_failures_and_unsafe_calls_are_not_retried(self):
        result, calls, _waits = self.call(self.http_error(404, {"code": "UNKNOWN_GUILD"}))
        self.assertEqual((result.code, calls), ("UNKNOWN_GUILD", 1))
        result, calls, _waits = self.call(TimeoutError(), retry=False)
        self.assertEqual((result.code, calls), ("NETWORK", 1))


class DownloadTest(unittest.TestCase):
    def test_oversized_response_is_refused_without_reading_it_all(self):
        body = io.BytesIO(bytes(1000))
        with mock.patch("urllib.request.urlopen", return_value=body):
            with self.assertRaisesRegex(ValueError, "larger than 10 bytes"):
                fluxer.download("https://cdn.example/x", max_bytes=10)


class SearchTest(unittest.TestCase):
    def search(self, pages):
        client = fluxer.FluxerClient("https://api.example/v1", token="t")
        requested = []

        def fake_request(method, path, body):
            requested.append(body)
            return pages[body["page"] - 1]

        with mock.patch.object(client, "request", fake_request), mock.patch("time.sleep"):
            return client.search("1", {"author_id": ["10", "20"]}, 5), requested

    def test_collects_messages_and_channel_names_from_every_page(self):
        pages = [
            {
                "messages": [make_message(i) for i in range(50, 25, -1)],
                "channels": [{"id": "2", "name": "general"}],
            },
            {"messages": [make_message(25)], "channels": [{"id": "3", "name": "news"}]},
        ]
        (messages, names), requested = self.search(pages)
        self.assertEqual(
            [m["id"] for m in messages], [str(FIRST_ID + i) for i in range(50, 24, -1)]
        )
        self.assertEqual(names, {"2": "general", "3": "news"})
        self.assertEqual(requested[0]["author_id"], ["10", "20"])
        self.assertEqual(requested[0]["context_guild_id"], "1")
        self.assertEqual(requested[0]["min_id"], "5")

    def test_message_repeated_by_shifted_pages_is_returned_once(self):
        first = [make_message(i) for i in range(50, 25, -1)]
        pages = [{"messages": first}, {"messages": [first[-1], make_message(25)]}]
        (messages, _names), _requested = self.search(pages)
        self.assertEqual(len(messages), 26)

    def test_system_notices_are_ignored(self):
        pages = [{"messages": [make_message(1, type=7), make_message(2, type=19)]}]
        (messages, _names), _requested = self.search(pages)
        self.assertEqual([m["type"] for m in messages], [19])

    def test_index_rebuild_is_a_transient_failure(self):
        with self.assertRaises(fluxer.ApiError) as caught:
            self.search([{"indexing": True}])
        self.assertTrue(caught.exception.transient)
