import json
import threading
import unittest
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from fluxer_notifier import discord
from fluxer_notifier.discord import DiscordPoster, Webhook, compose_posts, render_discord
from fluxer_notifier.errors import DiscordError
from tests.helpers import make_digest, make_message, make_post

PNG = b"\x89PNG\r\n\x1a\n"


def posts_for(*posts):
    """The Discord posts that report these messages."""
    cards = [render_discord(make_digest(), post) for post in posts]
    return [p for group in discord.split_discord(cards) for p in compose_posts("News", group)]


class EmbedTest(unittest.TestCase):
    def test_embed_has_the_reply_text_files_and_bot_content(self):
        reply = make_message(1, "line one\nline two")
        message = make_message(
            2,
            "**bold** :smile: <#3>",
            attachments=[
                {"id": "5", "filename": "a.png"},
                {"id": "6", "filename": "my_file (1).pdf", "url": "https://x/f_(1)", "size": 2048},
            ],
            embeds=[{"type": "rich", "title": "Build", "url": "https://x/b", "description": "ok"}],
        )
        [(payload, files)] = posts_for(make_post(message, reply, images={"5": PNG}))
        [embed] = payload["embeds"]
        self.assertEqual(
            embed["description"].split("\n\n"),
            [
                f"> Replying to **[@ada](https://fluxer.com/channels/1/2/{reply['id']})**\n"
                "> line one\n> line two",
                "**bold** 😄 #✨・news",
                "[Build](https://x/b)\nok",
                r"📎 [my\_file \(1\).pdf](https://x/f_%281%29) · 2.0 KB",
            ],
        )
        self.assertEqual(embed["image"]["url"], "attachment://image-5.png")
        self.assertEqual(embed["footer"]["text"], "#general • Ada's Workshop")
        shown = {embed["image"]["url"], embed["author"]["icon_url"]}
        self.assertEqual({f"attachment://{name}" for name in files}, shown)
        self.assertEqual(payload["allowed_mentions"], {"parse": []})

    def test_posts_stay_within_the_limits_and_lose_nothing(self):
        long = " ".join(f"word{n}😀" for n in range(1200))
        images = {str(n): PNG for n in range(12)}
        messages = [make_post(make_message(n, f"text {n}")) for n in range(25)]
        messages += [
            make_post(make_message(30, long), make_message(29, long), author_name="😀" * 300),
            make_post(make_message(31, "pictures"), images=images),
        ]
        posts = posts_for(*messages)
        texts, shown = "", 0
        for payload, files in posts:
            embeds = payload["embeds"]
            self.assertLessEqual(len(embeds), 10)
            self.assertLessEqual(len(files), 10)
            total = 0
            for embed in embeds:
                text = embed.get("description", "")
                self.assertLessEqual(discord.length(text), 4096)
                self.assertTrue(text.strip() or "image" in embed)
                self.assertLessEqual(discord.length(embed.get("author", {}).get("name", "")), 256)
                total += discord.Part(embed).length
                texts += text + "\n"
                shown += "image" in embed
            self.assertLessEqual(total, 6000)
        self.assertEqual(texts.count("word1199😀"), 2)
        self.assertEqual(texts.count("word"), 2400)
        self.assertEqual(shown, 12)
        self.assertEqual(posts[0][0]["content"], "**News** (10)")


class PosterTest(unittest.TestCase):
    def setUp(self):
        self.answers = []
        self.requests = requests = []
        answers = self.answers

        class Discord(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - the name is given
                body = self.rfile.read(int(self.headers["Content-Length"] or 0))
                requests.append((self.path, self.headers, body))
                status, answer = answers.pop(0)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(answer).encode())

            do_GET = do_PATCH = do_POST  # noqa: N815

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Discord)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for name, value in (("API", f"http://127.0.0.1:{server.server_port}"),):
            patcher = mock.patch.object(discord, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self):
        webhook = Webhook.parse("https://discord.com/api/webhooks/1/abc?thread_id=3")
        DiscordPoster().post(webhook, {"content": "é"}, {"a.png": PNG + b"\r\n--"})

    def test_rate_limit_is_waited_for_and_files_arrive_intact(self):
        self.answers += [(429, {"retry_after": 1.5}), (200, {})]
        with mock.patch.object(discord.time, "sleep") as sleep:
            self.post()
        sleep.assert_called_once_with(1.5)
        path, headers, body = self.requests[1]
        self.assertEqual(path, "/webhooks/1/abc?wait=true&thread_id=3")
        self.assertTrue(headers["User-Agent"].startswith("DiscordBot ("))
        form = message_from_bytes(f"Content-Type: {headers['Content-Type']}\r\n\r\n".encode() + body)
        payload, file = form.get_payload()
        self.assertEqual(json.loads(payload.get_payload(decode=True)), {"content": "é"})
        self.assertEqual(file.get_param("name", header="Content-Disposition"), "files[0]")
        self.assertEqual(file.get_payload(decode=True), PNG + b"\r\n--")

    def test_icon_is_added_only_when_the_owner_did_not_choose_one(self):
        webhook = Webhook.parse("https://discord.com/api/webhooks/1/abc")
        self.answers += [(200, {"avatar": "chosen"}), (200, {"avatar": None}), (200, {})]
        DiscordPoster().add_icon(webhook)
        self.assertEqual(len(self.requests), 1)
        DiscordPoster().add_icon(webhook)
        self.assertEqual([key for key in json.loads(self.requests[2][2])], ["avatar"])

    def test_other_errors_are_not_repeated_because_the_post_may_have_arrived(self):
        self.answers += [(500, {}), (404, {"message": "Unknown Webhook", "code": 10015})]
        with self.assertRaisesRegex(DiscordError, "HTTP 500") as caught:
            self.post()
        self.assertTrue(caught.exception.transient)
        with self.assertRaisesRegex(DiscordError, "HTTP 404 Unknown Webhook") as caught:
            self.post()
        self.assertFalse(caught.exception.transient)
        self.assertNotIn("abc", str(caught.exception))
