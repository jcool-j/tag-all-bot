import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bot import DB, batches, mention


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
        self.assertEqual([len(b) for b in batches(list(range(12)))], [5, 5, 2])


if __name__ == "__main__":
    unittest.main()
