import unittest

from fluxer_notifier.avatars import default_avatar
from fluxer_notifier.digest import MAX_CARDS_BYTES, compose_digest, render_card, split_cards
from fluxer_notifier.mailer import SmtpMailer
from fluxer_notifier.text import human_size, render_html, replace_emojis
from tests.helpers import FIRST_ID, bodies, make_config, make_digest, make_message

REPLY = {"id": "9", "content": "quoted\nsecond line", "author": {"id": "7", "username": "bine"}}


def compose(*items, part=1, parts=1):
    digest = make_digest()
    cards = [render_card(digest, message, reply) for message, reply in items]
    return compose_digest(
        SmtpMailer(make_config()), digest, cards, default_avatar("10"),
        {"7": default_avatar("7")}, part, parts,
    )


class DigestTest(unittest.TestCase):
    def test_cards_show_identity_channel_and_links(self):
        email = compose((make_message(10), None), (make_message(11, channel_id="3"), None))
        plain, html = bodies(email)
        self.assertEqual(email["Subject"], "Workshop | New messages from Ada (2)")
        self.assertIn("Fluxer Monitor <", email["From"])
        self.assertEqual(html.count("ada (nick)"), 2)
        self.assertIn("#✨・news", html)
        self.assertIn(f"https://fluxer.com/channels/1/3/{FIRST_ID + 11}", html)
        self.assertIn("· #general ·", plain)

    def test_every_referenced_image_is_embedded(self):
        email = compose((make_message(10), REPLY), (make_message(11), REPLY))
        _plain, html = bodies(email)
        embedded = [part["Content-ID"] for part in email.walk() if part["Content-ID"]]
        self.assertEqual(
            embedded, ["<avatar@fluxer-monitor>", "<reply-avatar-7@fluxer-monitor>"]
        )
        for cid in embedded:
            self.assertIn(f"cid:{cid[1:-1]}", html)

    def test_full_reply_is_quoted_above_the_author(self):
        plain, html = bodies(compose((make_message(10), REPLY)))
        self.assertIn(REPLY["content"], plain)
        self.assertLess(html.index(REPLY["content"]), html.index("ada (nick)"))
        self.assertIn("https://fluxer.com/channels/1/2/9", html)

    def test_forwarded_message_shows_its_text_and_files(self):
        snapshot = {
            "content": "original text",
            "attachments": [{"filename": "map.png", "url": "https://cdn.example/map.png"}],
        }
        plain, html = bodies(
            compose((make_message(10, content="", message_snapshots=[snapshot]), None))
        )
        for body in (plain, html):
            self.assertIn("original text", body)
            self.assertIn("https://cdn.example/map.png", body)
            self.assertNotIn("(no text)", body)

    def test_large_digest_is_split_below_the_gmail_clipping_size(self):
        digest = make_digest()
        cards = [render_card(digest, make_message(i, "ü" * 2000), None) for i in range(60)]
        groups = split_cards(cards)
        self.assertEqual([card for group in groups for card in group], cards)
        for group in groups:
            self.assertLessEqual(sum(len(c.html.encode()) for c in group), MAX_CARDS_BYTES)

    def test_parts_are_numbered(self):
        middle = compose((make_message(10), None), part=2, parts=3)
        last = compose((make_message(10), None), part=3, parts=3)
        self.assertEqual(middle["Subject"], "Workshop | New messages from Ada (1) (part 2/3)")
        self.assertIn("remaining messages follow", bodies(middle)[1])
        self.assertNotIn("remaining messages follow", bodies(last)[1])


class TextTest(unittest.TestCase):
    def test_emoji_shortcodes_are_converted_outside_urls(self):
        self.assertEqual(replace_emojis("ok :thinking: :nope_xyz:"), "ok 🤔 :nope_xyz:")
        out = render_html("https://example.com/:thinking: :joy:", {})
        self.assertIn("https://example.com/:thinking:", out)
        self.assertIn("😂", out)

    def test_markup_is_escaped_and_urls_linked(self):
        out = render_html("see https://example.com/a?b=1&c=2 <b>", {})
        self.assertIn('<a href="https://example.com/a?b=1&amp;c=2"', out)
        self.assertIn("&lt;b&gt;", out)

    def test_sentence_punctuation_is_not_part_of_a_link(self):
        for text, url in (
            ("(see https://example.com/a).", "https://example.com/a"),
            ("[docs](https://example.com/b)", "https://example.com/b"),
            ("https://example.com/c_(d)", "https://example.com/c_(d)"),
        ):
            self.assertIn(f'href="{url}"', render_html(text, {}))

    def test_mentions_resolve_to_names(self):
        self.assertEqual(render_html("hi <@42>", {"42": "A & B"}), "hi @A &amp; B")

    def test_human_size(self):
        self.assertEqual(human_size(10249067), "9.8 MB")
