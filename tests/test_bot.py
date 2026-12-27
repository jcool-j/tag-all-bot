import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bot import DB, Bot, batches, mention


class TestDB(unittest.TestCase):
    def setUp(self):
        self.db = DB(tempfile.mktemp(suffix=".db"))

    def test_learn_from_message_and_join(self):
        self.db.learn(-1, {"id": 1, "first_name": "אבי", "username": "avi"})
        self.db.learn(-1, {"id": 2, "first_name": "בני"})
        self.assertEqual(len(self.db.members(-1)), 2)

    def test_bots_ignored(self):
        self.db.learn(-1, {"id": 9, "first_name": "Bot", "is_bot": True})
        self.assertEqual(self.db.members(-1), [])

    def test_opt_out_and_in(self):
        u = {"id": 1, "first_name": "אבי"}
        self.db.set_opt_out(-1, u, True)
        self.assertEqual(self.db.members(-1), [])
        self.db.set_opt_out(-1, u, False)
        self.assertEqual(len(self.db.members(-1)), 1)

    def test_forget_on_leave(self):
        self.db.learn(-1, {"id": 1, "first_name": "אבי"})
        self.db.forget(-1, 1)
        self.assertEqual(self.db.members(-1), [])

    def test_name_update(self):
        self.db.learn(-1, {"id": 1, "first_name": "ישן"})
        self.db.learn(-1, {"id": 1, "first_name": "חדש", "username": "new"})
        self.assertEqual(self.db.members(-1)[0][1], "חדש")

    def test_admins_only_default(self):
        self.assertTrue(self.db.admins_only(-1))
        self.db.set_admins_only(-1, False)
        self.assertFalse(self.db.admins_only(-1))


class TestHelpers(unittest.TestCase):
    def test_mention_username(self):
        self.assertEqual(mention(1, "אבי", "avi"), "@avi")

    def test_mention_by_id_escapes(self):
        self.assertIn("&lt;b&gt;", mention(1, "<b>", None))

    def test_batches(self):
        self.assertEqual([len(b) for b in batches(list(range(12)))], [10, 2])


class FakeBot(Bot):
    def __init__(self, db, admin=True):
        self.db = db; self.sent = []; self.me = {"username": "demo"}
        self.last_tag = {}; self.seeded = set(); self.admin = admin
    def call(self, method, **params):
        if method == "getChatMember":
            return {"status": "administrator" if self.admin else "member"}
        if method == "getChatAdministrators":
            return []
        if method == "getChatMemberCount":
            return 10
        return {}
    def send(self, chat_id, text, reply_to=None):
        self.sent.append(text)


class TestRouting(unittest.TestCase):
    def setUp(self):
        self.db = DB(tempfile.mktemp(suffix=".db"))
        self.bot = FakeBot(self.db)
        self.bot._send_tags = lambda c, r, a, rp: self.bot.sent.append("TAGGED:" + ",".join(str(x[0]) for x in r))
    def msg(self, text, sender={"id": 1, "first_name": "אבי"}):
        m = {"chat": {"id": -1, "type": "supergroup"}, "text": text, "message_id": 1}
        if sender: m["from"] = sender
        return m
    def test_alligator_does_not_tag(self):
        self.db.learn(-1, {"id": 2, "first_name": "בני"})
        self.bot.handle_message(self.msg("@alligator היי"))
        self.assertEqual(self.bot.sent, [])
    def test_channel_message_no_sender(self):
        self.bot.handle_message(self.msg("/all", sender=None))
        self.assertEqual(self.bot.sent, [])
    def test_non_admin_blocked(self):
        self.bot.admin = False
        self.db.learn(-1, {"id": 2, "first_name": "בני"})
        self.bot.handle_message(self.msg("/all"))
        self.assertIn("רק מנהלים", self.bot.sent[0])
    def test_opt_out_survives_leave_and_return(self):
        u = {"id": 2, "first_name": "בני"}
        self.db.set_opt_out(-1, u, True)
        self.db.forget(-1, 2)
        self.db.learn(-1, u)
        self.assertEqual(self.db.members(-1), [])
    def test_learns_text_mention(self):
        m = self.msg("היי")
        m["entities"] = [{"type": "text_mention", "offset": 0, "length": 3,
                          "user": {"id": 5, "first_name": "הילה"}}]
        self.bot.handle_message(m)
        ids = [r[0] for r in self.db.members(-1, include_opted_out=True)]
        self.assertIn(5, ids)
    def test_list_splits(self):
        for i in range(400):
            self.db.learn(-1, {"id": i + 10, "first_name": "חברמספר" + str(i)})
        self.bot.handle_message(self.msg("/list"))
        self.assertGreater(len(self.bot.sent), 1)
        self.assertTrue(all(len(t) <= 4096 for t in self.bot.sent))


if __name__ == "__main__":
    unittest.main()
