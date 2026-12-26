import unittest
from unittest import mock

from fluxer_notifier.digest import (
    CID_DOMAIN,
    MAX_CARDS_BYTES,
    avatar_id,
    compose_digest,
    render_card,
    split_cards,
)
from fluxer_notifier.images import default_avatar, load_attachment_image
from fluxer_notifier.mailer import SmtpMailer
from fluxer_notifier.text import human_size, render_html, render_plain, replace_emojis
from tests.helpers import FIRST_ID, bodies, make_config, make_digest, make_message, make_post

REPLY = {"id": "9", "content": "quoted\nsecond line", "author": {"id": "7", "username": "bine"}}


IMAGE = {
    "id": "77",
    "filename": "shot.png",
    "content_type": "image/png",
    "size": 5_000_000,
    "width": 2000,
    "height": 1000,
    "url": "https://cdn.example/shot.png?ex=1",
}


def compose(*items, part=1, parts=1):
    digest = make_digest()
    cards = [render_card(digest, make_post(message, reply)) for message, reply in items]
    return compose_digest(SmtpMailer(make_config()), digest, cards, part, parts)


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
        self.assertEqual(len(embedded), 2)  # one author and one replied-to author
        longest = avatar_id("reply-avatar", "9" * 19, b"")
        self.assertLessEqual(len(f"Content-ID: <{longest}@{CID_DOMAIN}>"), 78)
        for cid in embedded:
            self.assertIn(f"cid:{cid[1:-1]}", html)

    def test_custom_emojis_are_pictures_except_in_code_or_when_missing(self):
        text = "<:wave:5> & <a:dance:6> :smile: `<:code:7>` <:gone:8>"
        reply = {**REPLY, "content": "quoted <:wave:5>"}
        images = dict.fromkeys(("5", "6", "7"), default_avatar("1"))
        card = render_card(make_digest(), make_post(make_message(10, text), reply, emojis=images))
        self.assertEqual(card.html.count("cid:emoji-5@"), 2)
        self.assertRegex(card.html, r'<img[^>]*> &amp; <img[^>]*alt=":dance:"[^>]*> 😄 `&lt;:code:7&gt;` :gone:')
        self.assertEqual({c for c in card.icons if "emoji" in c}, {"emoji-5", "emoji-6"})
        self.assertIn(":wave: & :dance: 😄", card.text)

    def test_full_reply_is_quoted_above_the_author(self):
        plain, html = bodies(compose((make_message(10), REPLY)))
        self.assertIn(REPLY["content"], plain)
        self.assertLess(html.index(REPLY["content"]), html.index("ada (nick)"))
        self.assertIn("https://fluxer.com/channels/1/2/9", html)

    def test_bot_embeds_and_quoted_files_are_not_lost(self):
        embed = {
            "type": "rich",
            "author": {"name": "Status bot"},
            "fields": [{"name": "API", "value": "down for <@42>"}],
            "image": {"url": "https://cdn.example/graph.png"},
            "footer": {"text": "checked just now"},
        }
        mentions = [{"id": "42", "username": "eve"}]
        reply = {**REPLY, "embeds": [embed], "attachments": [{"filename": "plan.pdf"}]}
        for message, quoted, expected in (
            (make_message(10, "", embeds=[embed], mentions=mentions), None, "graph.png"),
            (make_message(10, mentions=mentions), reply, "second line"),
            (make_message(10), reply, "plan.pdf"),
        ):
            for body in bodies(compose((message, quoted))):
                for text in ("Status bot", "API", "checked just now", expected):
                    self.assertIn(text, body)
                self.assertNotIn("(no text)", body)
                self.assertIn("@eve" if message.get("mentions") else "42", body)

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

    def test_image_only_message_shows_the_embedded_image_and_no_placeholder(self):
        message = make_message(10, content="", attachments=[IMAGE])
        card = render_card(make_digest(), make_post(message, images={"77": default_avatar("1")}))
        self.assertIn("cid:image-77@fluxer-monitor", card.html)
        self.assertNotIn("https://cdn.example", card.html)
        linked = render_card(make_digest(), make_post(message))
        self.assertIn(IMAGE["url"], linked.html)
        for body in (card.html, card.text, linked.html, linked.text):
            self.assertNotIn("(no text)", body)
        empty = render_card(make_digest(), make_post(make_message(10, content="")))
        self.assertIn("(no text)", empty.html)

    def test_digest_is_split_before_images_exceed_the_mail_size_limit(self):
        image = b"\x89PNG\r\n\x1a\n" + bytes(6_000_000)
        cards = [
            render_card(make_digest(), make_post(message, images={"77": image}))
            for message in (make_message(i, attachments=[IMAGE]) for i in range(3))
        ]
        self.assertEqual([len(group) for group in split_cards(cards)], [2, 1])

    def test_large_digest_is_split_below_the_gmail_clipping_size(self):
        digest = make_digest()
        cards = [render_card(digest, make_post(make_message(i, "ü" * 2000))) for i in range(60)]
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


class AttachmentImageTest(unittest.TestCase):
    def load(self, response=b"\xff\xd8\xff", **overrides):
        with mock.patch("fluxer_notifier.images.download", side_effect=[response]) as download:
            data = load_attachment_image({**IMAGE, **overrides}, 1000)
        return data, [call.args[0] for call in download.call_args_list]

    def test_large_images_are_resized_and_small_ones_kept(self):
        _data, urls = self.load()
        self.assertEqual(urls, [IMAGE["url"] + "&width=1200&format=jpeg&quality=high"])
        _data, urls = self.load(size=1000)
        self.assertEqual(urls, [IMAGE["url"]])

    def test_images_that_cannot_be_embedded_are_left_as_links(self):
        self.assertEqual(self.load(flags=1 << 3), (None, []))
        self.assertEqual(self.load(content_type="video/mp4"), (None, []))
        self.assertIsNone(self.load(response=TimeoutError())[0])
        self.assertIsNone(self.load(response=b"<html>")[0])


class TextTest(unittest.TestCase):
    def test_emoji_shortcodes_are_converted_outside_urls(self):
        self.assertEqual(replace_emojis("ok :thinking: :nope_xyz:"), "ok 🤔 :nope_xyz:")
        for render in (render_html, render_plain):
            out = render("https://example.com/:thinking:/a :joy:", {})
            self.assertIn("https://example.com/:thinking:/a", out)
            self.assertIn("😂", out)

    def test_markup_is_escaped_and_urls_linked(self):
        out = render_html("see https://example.com/a?b=1&c=2 <b>", {})
        self.assertIn('<a href="https://example.com/a?b=1&amp;c=2"', out)
        self.assertIn("&lt;b&gt;", out)

    def test_code_stays_as_typed(self):
        text = "`a::key::b` :key: ```\n<@42> :key: `x` ``` <@42>"
        self.assertEqual(
            render_plain(text, {"42": "eve"}), "`a::key::b` 🔑 ```\n<@42> :key: `x` ``` @eve"
        )

    def test_sentence_punctuation_is_not_part_of_a_link(self):
        for text, url in (
            ("(see https://example.com/a).", "https://example.com/a"),
            ("[docs](https://example.com/b)", "https://example.com/b"),
            ("https://example.com/c_(d)", "https://example.com/c_(d)"),
            ("||https://example.com/e||", "https://example.com/e"),
            ("https://example.com/Moore's_law: read", "https://example.com/Moore&#x27;s_law"),
        ):
            self.assertIn(f'href="{url}"', render_html(text, {}))

    def test_mentions_resolve_to_names(self):
        self.assertEqual(render_html("hi <@42>", {"42": "A & B"}), "hi @A &amp; B")
        card = render_card(make_digest(), make_post(make_message(1, "<:wave:12> in <#2>, <@5>")))
        self.assertIn("\n:wave: in #general, <@5>", card.text)

    def test_human_size(self):
        self.assertEqual(human_size(10249067), "9.8 MB")
