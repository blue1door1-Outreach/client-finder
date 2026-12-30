import unittest

from finder.cards import ACTIONS, build_card, make_callback, parse_callback
from finder.models import DraftResult, Job, ScoreResult


def job(url: str = "https://jobs.test/1?role=python&x=1", title: str = "Python role",
        company: str | None = "Acme", contact: str | None = None) -> Job:
    return Job(id="a" * 16, source="wwr", title=title, desc="Build things.",
               url=url, fingerprint="fp", company=company, contact_email=contact)


def draft(needs_edit: bool = False) -> DraftResult:
    return DraftResult(proposal="Hello, I can help. What is the first step?",
                       used_fact_ids=["F1"], question="", needs_edit=needs_edit,
                       violations=["word count 10 outside 120-170"] if needs_edit else [])


class CallbackTests(unittest.TestCase):
    def test_make_and_parse_all_actions(self) -> None:
        for prefix, action in ACTIONS.items():
            data = make_callback(prefix, "a" * 16)
            self.assertEqual(parse_callback(data), (action, "a" * 16))
            self.assertLessEqual(len(data.encode("utf-8")), 64)

    def test_too_long_callback_data_raises(self) -> None:
        make_callback("ap", "a" * 61)
        with self.assertRaises(ValueError):
            make_callback("ap", "a" * 62)

    def test_rejects_malformed_callback_data(self) -> None:
        for data in ("", "approve", "xx:job1", "ap:", "ap:bad id", "ap:" + "a" * 41):
            self.assertIsNone(parse_callback(data), data)


class CardTests(unittest.TestCase):
    def test_escapes_user_text_and_links(self) -> None:
        card = build_card(job(title="<b>Python</b>", company="A & B"),
                          ScoreResult(8, ["fast hire"]), draft(), "We Work Remotely", None)
        self.assertIn("&lt;b&gt;Python&lt;/b&gt;", card.html)
        self.assertIn("A &amp; B", card.html)
        self.assertIn('<a href="https://jobs.test/1?role=python&amp;x=1">', card.html)
        self.assertIn("Source: We Work Remotely", card.html)
        self.assertIn("Score: 8/10", card.html)
        self.assertIn("Recipient: none (copy-ready)", card.html)
        self.assertIn("Facts: F1", card.html)
        self.assertIn("fast hire", card.plain)

    def test_unsafe_url_is_not_a_link(self) -> None:
        card = build_card(job(url="javascript:alert(1)"), ScoreResult(5), draft(), "X", None)
        self.assertNotIn("<a href", card.html)
        self.assertIn("javascript:alert(1)", card.html)

    def test_recipient_and_needs_edit_are_shown(self) -> None:
        card = build_card(job(contact="client@example.com"), ScoreResult(7),
                          draft(needs_edit=True), "Remote OK", "client@example.com")
        self.assertIn("Recipient: client@example.com", card.html)
        self.assertIn("NEEDS EDIT: word count 10 outside 120-170", card.html)
        self.assertIn("NEEDS EDIT:", card.plain)

    def test_keyboard_contains_three_actions(self) -> None:
        card = build_card(job(), ScoreResult(7), draft(), "X", None)
        buttons = card.reply_markup["inline_keyboard"][0]
        self.assertEqual([button["text"] for button in buttons],
                         ["Approve", "Reject", "Regenerate"])
        self.assertEqual([parse_callback(button["callback_data"])[0] for button in buttons],
                         ["approve", "reject", "regenerate"])


if __name__ == "__main__":
    unittest.main()
