#!/usr/bin/env python3
"""Tag-all Telegram bot.

Learns group members automatically from messages, joins and leaves.
No opt-in needed. /all mentions everyone known, in small batches.
Standard library only.
"""
import html
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"
BATCH = 10
BATCH_DELAY = 3.5
MAX_TAG = 500
COOLDOWN = 180
MAX_RETRY_WAIT = 60


class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS members(
              chat_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              first_name TEXT NOT NULL DEFAULT '',
              username TEXT,
              opted_out INTEGER NOT NULL DEFAULT 0,
              present INTEGER NOT NULL DEFAULT 1,
              PRIMARY KEY(chat_id, user_id));
            CREATE TABLE IF NOT EXISTS settings(
              chat_id INTEGER PRIMARY KEY,
              admins_only INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT);
            """
        )
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(members)")]
        if "present" not in cols:
            self.conn.execute("ALTER TABLE members ADD COLUMN present INTEGER NOT NULL DEFAULT 1")
        self.conn.commit()

    def learn(self, chat_id, user):
        if not user or user.get("is_bot"):
            return
        with self.lock:
            self._learn(chat_id, user)

    def _learn(self, chat_id, user):
        self.conn.execute(
            """INSERT INTO members(chat_id,user_id,first_name,username)
               VALUES(?,?,?,?)
               ON CONFLICT(chat_id,user_id) DO UPDATE SET
                 first_name=excluded.first_name, username=excluded.username, present=1""",
            (chat_id, user["id"], user.get("first_name", ""), user.get("username")),
        )
        self.conn.commit()

    def forget(self, chat_id, user_id):
        # Keep the row (and its opt-out flag); just mark absent.
        with self.lock:
            self.conn.execute("UPDATE members SET present=0 WHERE chat_id=? AND user_id=?", (chat_id, user_id))
            self.conn.commit()

    def set_opt_out(self, chat_id, user, out):
        self.learn(chat_id, user)
        with self.lock:
            self._set_opt_out(chat_id, user, out)

    def _set_opt_out(self, chat_id, user, out):
        self.conn.execute(
            "UPDATE members SET opted_out=? WHERE chat_id=? AND user_id=?",
            (1 if out else 0, chat_id, user["id"]),
        )
        self.conn.commit()

    def members(self, chat_id, include_opted_out=False):
        q = "SELECT user_id, first_name, username FROM members WHERE chat_id=? AND present=1"
        if not include_opted_out:
            q += " AND opted_out=0"
        return self.conn.execute(q + " ORDER BY first_name", (chat_id,)).fetchall()

    def is_opted_out(self, chat_id, user_id):
        row = self.conn.execute("SELECT opted_out FROM members WHERE chat_id=? AND user_id=?", (chat_id, user_id)).fetchone()
        return bool(row and row[0])

    def admins_only(self, chat_id):
        row = self.conn.execute("SELECT admins_only FROM settings WHERE chat_id=?", (chat_id,)).fetchone()
        return True if row is None else bool(row[0])

    def set_admins_only(self, chat_id, value):
        self.conn.execute(
            "INSERT INTO settings(chat_id,admins_only) VALUES(?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET admins_only=excluded.admins_only",
            (chat_id, 1 if value else 0),
        )
        self.conn.commit()

    def get_offset(self):
        row = self.conn.execute("SELECT value FROM state WHERE key='offset'").fetchone()
        return int(row[0]) if row else 0

    def set_offset(self, value):
        self.conn.execute(
            "INSERT INTO state(key,value) VALUES('offset',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(value),),
        )
        self.conn.commit()


def mention(user_id, first_name, username):
    if username:
        return "@" + username
    name = html.escape(first_name or "משתמש")
    return f'<a href="tg://user?id={user_id}">{name}</a>'


def batches(items, size=BATCH):
    for i in range(0, len(items), size):
        yield items[i:i + size]


class _RetryAfter(Exception):
    def __init__(self, wait):
        self.wait = wait


class Bot:
    def __init__(self, token, db):
        self.token = token
        self.db = db
        self.me = self.call("getMe")
        self.last_tag = {}
        self.seeded = set()

    def call(self, method, **params):
        for attempt in range(3):
            try:
                return self._call_once(method, **params)
            except _RetryAfter as e:
                if attempt == 2:
                    raise RuntimeError(f"{method}: rate limited")
                time.sleep(min(e.wait, MAX_RETRY_WAIT) + 1)

    def _call_once(self, method, **params):
        req = urllib.request.Request(
            API.format(token=self.token, method=method),
            data=json.dumps(params).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=65) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            data = json.load(e)
            if e.code == 429:
                raise _RetryAfter(data.get("parameters", {}).get("retry_after", 5))
            raise RuntimeError(f"{method}: {data.get('description')}")
        if not data.get("ok"):
            raise RuntimeError(f"{method}: {data.get('description')}")
        return data["result"]

    def send(self, chat_id, text, reply_to=None):
        p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
             "disable_web_page_preview": True}
        if reply_to:
            p["reply_to_message_id"] = reply_to
        return self.call("sendMessage", **p)

    def is_admin(self, chat_id, user_id):
        try:
            m = self.call("getChatMember", chat_id=chat_id, user_id=user_id)
            return m["status"] in ("creator", "administrator")
        except RuntimeError:
            return False

    def seed_admins(self, chat_id):
        if chat_id in self.seeded:
            return
        self.seeded.add(chat_id)
        try:
            for m in self.call("getChatAdministrators", chat_id=chat_id):
                self.db.learn(chat_id, m.get("user"))
        except Exception:
            pass

    def handle_message(self, msg):
        chat = msg["chat"]
        if chat["type"] not in ("group", "supergroup"):
            if msg.get("text", "").startswith("/start"):
                self.send(chat["id"], "הוסיפו אותי לקבוצה, הפכו אותי למנהל בלי הרשאות מיוחדות, "
                                      "ואז <code>/all</code> יתייג את כולם. אני לומד חברים אוטומטית מהודעות והצטרפויות.")
            return
        chat_id = chat["id"]
        sender = msg.get("from")
        self.db.learn(chat_id, sender)
        reply = msg.get("reply_to_message") or {}
        self.db.learn(chat_id, reply.get("from"))
        for ent in (msg.get("entities") or []) + (msg.get("caption_entities") or []):
            if ent.get("type") == "text_mention":
                self.db.learn(chat_id, ent.get("user"))
        self.seed_admins(chat_id)
        for u in msg.get("new_chat_members", []):
            self.db.learn(chat_id, u)
        if msg.get("left_chat_member"):
            self.db.forget(chat_id, msg["left_chat_member"]["id"])
        text = (msg.get("text") or "").strip()
        if not text:
            return
        first = text.split()[0]
        cmd = first.split("@")[0].lower()
        arg = text[len(first):].strip()
        if cmd in ("/all", "/everyone") or first.lower() in ("@all", "@everyone"):
            if not sender:
                return
            self.tag_all(chat_id, sender, arg, msg["message_id"])
        elif cmd == "/out" and sender:
            self.db.set_opt_out(chat_id, sender, True)
            self.send(chat_id, "בסדר, לא תתויג יותר. לחזרה: <code>/in</code>", msg["message_id"])
        elif cmd == "/in" and sender:
            self.db.set_opt_out(chat_id, sender, False)
            self.send(chat_id, "חזרת לרשימת התיוגים.", msg["message_id"])
        elif cmd == "/list":
            rows = self.db.members(chat_id, include_opted_out=True)
            names = [html.escape(r[1] or str(r[0])) for r in rows] or ["עוד אין חברים מוכרים"]
            chunks, cur = [], f"מוכרים לי {len(rows)} חברים:\n"
            for n in names:
                if len(cur) + len(n) + 2 > 3900:
                    chunks.append(cur.rstrip(", "))
                    cur = ""
                cur += n + ", "
            chunks.append(cur.rstrip(", "))
            for i, c in enumerate(chunks):
                self.send(chat_id, c, msg["message_id"] if i == 0 else None)
        elif cmd == "/stats":
            rows = self.db.members(chat_id)
            known = len(self.db.members(chat_id, include_opted_out=True))
            try:
                total = self.call("getChatMemberCount", chat_id=chat_id)
                self.send(chat_id, f"יודע על {known} מתוך {total} חברים; יתיוגו כרגע {len(rows)}.", msg["message_id"])
            except Exception:
                self.send(chat_id, f"יתיוגו כרגע {len(rows)} חברים.", msg["message_id"])
        elif cmd == "/onlyadmins" and sender and self.is_admin(chat_id, sender["id"]):
            self.db.set_admins_only(chat_id, True)
            self.send(chat_id, "מעכשיו רק מנהלים יכולים לתייג את כולם.", msg["message_id"])
        elif cmd == "/noonlyadmins" and sender and self.is_admin(chat_id, sender["id"]):
            self.db.set_admins_only(chat_id, False)
            self.send(chat_id, "מעכשיו כל חבר יכול לתייג את כולם.", msg["message_id"])
        elif cmd in ("/start", "/help"):
            self.send(chat_id, "<code>/all טקסט</code> — תיוג כולם\n<code>/out</code> — יציאה מהתיוגים\n"
                               "<code>/in</code> — חזרה\n<code>/list</code> — מי מוכר לי\n"
                               "<code>/onlyadmins</code> / <code>/noonlyadmins</code> — מי רשאי לתייג",
                      msg["message_id"])

    def tag_all(self, chat_id, sender, arg, reply_to):
        if not sender:
            return
        if self.db.admins_only(chat_id) and not self.is_admin(chat_id, sender["id"]):
            self.send(chat_id, "רק מנהלים יכולים לתייג את כולם בקבוצה הזאת.", reply_to)
            return
        now = time.time()
        wait = COOLDOWN - (now - self.last_tag.get(chat_id, 0))
        if wait > 0:
            self.send(chat_id, f"רגע, תיוג נוסף בעוד {int(wait) + 1} שניות.", reply_to)
            return
        rows = [r for r in self.db.members(chat_id) if r[0] != sender["id"]][:MAX_TAG]
        if not rows:
            self.send(chat_id, "עוד לא מוכרים לי חברים. תנו לי קצת זמן ללמוד מהודעות והצטרפויות.", reply_to)
            return
        self.last_tag[chat_id] = now
        threading.Thread(target=self._send_tags, args=(chat_id, rows, arg, reply_to), daemon=True).start()

    def _send_tags(self, chat_id, rows, arg, reply_to):
        first = True
        for batch in batches(rows):
            live = [r for r in batch if not self.db.is_opted_out(chat_id, r[0])]
            if live:
                tags = " ".join(mention(*r) for r in live)
                text = (html.escape(arg) + "\n" + tags) if arg and first else tags
                try:
                    self.send(chat_id, text, reply_to if first else None)
                except Exception as e:
                    print("tag error:", e, file=sys.stderr, flush=True)
                    return
                first = False
            time.sleep(BATCH_DELAY)

    def handle_chat_member(self, upd):
        chat_id = upd["chat"]["id"]
        new = upd["new_chat_member"]
        if new["status"] in ("member", "administrator", "creator") or (
                new["status"] == "restricted" and new.get("is_member")):
            self.db.learn(chat_id, new["user"])
        elif new["status"] in ("left", "kicked") or (new["status"] == "restricted" and not new.get("is_member")):
            self.db.forget(chat_id, new["user"]["id"])

    def set_commands(self):
        cmds = [
            {"command": "all", "description": "תיוג כל החברים"},
            {"command": "everyone", "description": "תיוג כל החברים"},
            {"command": "out", "description": "יציאה מרשימת התיוגים"},
            {"command": "in", "description": "חזרה לרשימת התיוגים"},
            {"command": "list", "description": "מי מוכר לבוט"},
            {"command": "stats", "description": "כמה חברים יתויגו"},
            {"command": "onlyadmins", "description": "רק מנהלים יכולים לתייג"},
            {"command": "noonlyadmins", "description": "כל חבר יכול לתייג"},
            {"command": "help", "description": "עזרה"},
        ]
        try:
            self.call("setMyCommands", commands=cmds)
        except Exception as e:
            print("setMyCommands error:", e, file=sys.stderr, flush=True)

    def run(self):
        self.set_commands()
        offset = self.db.get_offset()
        print(f"@{self.me['username']} running", flush=True)
        while True:
            try:
                updates = self.call("getUpdates", offset=offset, timeout=50,
                                    allowed_updates=["message", "chat_member"])
            except Exception as e:
                print("poll error:", e, file=sys.stderr, flush=True)
                time.sleep(5)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                self.db.set_offset(offset)
                try:
                    if "message" in u:
                        self.handle_message(u["message"])
                    elif "chat_member" in u:
                        self.handle_chat_member(u["chat_member"])
                except Exception as e:
                    print("handle error:", e, file=sys.stderr, flush=True)


def main():
    token = os.environ.get("BOT_TOKEN")
    if not token:
        sys.exit("Set BOT_TOKEN environment variable")
    db_path = os.environ.get("DB_PATH", "tag-all.db")
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    Bot(token, DB(db_path)).run()


if __name__ == "__main__":
    main()
