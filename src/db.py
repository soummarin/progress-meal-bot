from __future__ import annotations
import sqlite3
from datetime import datetime, timezone

from .models import Key, Meal

SCHEMA = """
CREATE TABLE IF NOT EXISTS reservations(
  res_date TEXT NOT NULL, restaurant TEXT NOT NULL, meal TEXT NOT NULL,
  status TEXT NOT NULL, submitted_at TEXT, verified_at TEXT, result TEXT, error TEXT,
  PRIMARY KEY(res_date, restaurant, meal));
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, local_date TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, summary TEXT);
"""
# statuses: SUBMITTING, VERIFIED, UNCERTAIN, REJECTED, SEEN (found in app, not submitted by us)
BLOCKING = ("SUBMITTING", "UNCERTAIN", "VERIFIED")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str = ":memory:"):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)
        self.c.commit()

    def close(self):
        self.c.close()

    @staticmethod
    def _k(key: Key):
        return (key.date.isoformat(), key.restaurant, key.meal.value)

    def get(self, key: Key):
        return self.c.execute(
            "SELECT * FROM reservations WHERE res_date=? AND restaurant=? AND meal=?", self._k(key)
        ).fetchone()

    def begin_submit(self, key: Key):
        """Written BEFORE clicking confirm, so a crash mid-submit is never silently retried."""
        self.c.execute(
            "INSERT INTO reservations(res_date,restaurant,meal,status,submitted_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(res_date,restaurant,meal) DO UPDATE SET status='SUBMITTING', submitted_at=excluded.submitted_at, error=NULL",
            (*self._k(key), "SUBMITTING", _now()))
        self.c.commit()

    def set_status(self, key: Key, status: str, result: str = "", error: str = ""):
        verified = _now() if status == "VERIFIED" else None
        self.c.execute(
            "INSERT INTO reservations(res_date,restaurant,meal,status,verified_at,result,error) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(res_date,restaurant,meal) DO UPDATE SET status=excluded.status, "
            "verified_at=COALESCE(excluded.verified_at, verified_at), result=excluded.result, error=excluded.error",
            (*self._k(key), status, verified, result, error[:500]))
        self.c.commit()

    def clear_uncertain(self) -> int:
        cur = self.c.execute("DELETE FROM reservations WHERE status IN ('UNCERTAIN','SUBMITTING')")
        self.c.commit()
        return cur.rowcount

    def start_run(self, local_date: str, started: str) -> int:
        cur = self.c.execute("INSERT INTO runs(local_date,started_at,status) VALUES(?,?,'RUNNING')", (local_date, started))
        self.c.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, status: str, summary: str):
        self.c.execute("UPDATE runs SET finished_at=?, status=?, summary=? WHERE id=?", (_now(), status, summary, run_id))
        self.c.commit()

    TERMINAL = ("COMPLETED", "COMPLETED_WITH_ISSUES", "DRY_RUN", "LOGIN_FAILED", "HUMAN_REQUIRED")

    def day_settled(self, local_date: str, max_attempts: int) -> bool:
        """True when no further automatic run should start today: a terminal run exists
        (login failures / human challenges are NOT retried automatically, to avoid account
        lock-outs) or the attempt budget (aborted/crashed runs) is used up."""
        st = [r["status"] for r in self.c.execute("SELECT status FROM runs WHERE local_date=?", (local_date,))]
        if any(s in self.TERMINAL for s in st):
            return True
        return sum(1 for s in st if s in ("ABORTED", "RUNNING")) >= max_attempts

    def history(self, limit=30):
        return self.c.execute("SELECT * FROM reservations ORDER BY res_date DESC, meal LIMIT ?", (limit,)).fetchall()
