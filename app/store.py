"""SQLite storage for work orders and conversation turns. Both survive a restart."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
SCHEMA = """
CREATE TABLE IF NOT EXISTS work_orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT UNIQUE, session_id TEXT NOT NULL,
  building_id TEXT NOT NULL, issue TEXT NOT NULL, sop_id TEXT, priority TEXT NOT NULL,
  team TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS turns (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, id);
"""


class Store:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.db.executescript(SCHEMA)

    @staticmethod
    def _public(row):
        d = dict(row)
        d.pop("event_key")
        return {"work_order_id": f"WO-{d.pop('id'):04d}", **d}

    def create_work_order(self, event_key, **fields):
        """Returns (order, created). The same event never gets two work orders."""
        fields = {**fields, "event_key": event_key,
                  "created_at": datetime.now(IST).isoformat(timespec="seconds")}
        cols = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM work_orders WHERE event_key = ?",
                                  (event_key,)).fetchone()
            if row:
                return self._public(row), False
            cur = self.db.execute(f"INSERT INTO work_orders ({cols}) VALUES ({marks})",
                                  tuple(fields.values()))
            row = self.db.execute("SELECT * FROM work_orders WHERE id = ?",
                                  (cur.lastrowid,)).fetchone()
            return self._public(row), True

    def work_orders(self):
        with self.lock:
            return [self._public(r) for r in self.db.execute("SELECT * FROM work_orders ORDER BY id")]

    def add_turn(self, session_id, turn):
        with self.lock, self.db:
            self.db.execute("INSERT INTO turns (session_id, body) VALUES (?, ?)",
                            (session_id, json.dumps(turn, ensure_ascii=False)))

    def turns(self, session_id):
        with self.lock:
            rows = self.db.execute("SELECT body FROM turns WHERE session_id = ? ORDER BY id",
                                   (session_id,)).fetchall()
        return [json.loads(r["body"]) for r in rows]
