"""Pending booking plans and the durable journal of confirmed ones.

Losing an unconfirmed plan is harmless: the agent searches again. Losing the
confirmed-plan journal is not, because a replayed `/v1/confirm` would submit a
duplicate reservation. So plans live in memory for a few minutes and every
confirmation is written to SQLite before anything is submitted.
"""

import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..core.booking import BookingStay


@dataclass(frozen=True)
class Plan:
    plan_id: str
    email: str
    stay: BookingStay
    summary: str
    expires_at: datetime


def _now():
    return datetime.now(UTC)


class PlanStore:
    """In-memory pending plans plus a single-use journal on disk."""

    def __init__(self, journal_path: Path, ttl: timedelta):
        self.journal_path = Path(journal_path)
        self.ttl = ttl
        self._plans: dict[str, Plan] = {}
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None

    def open(self) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.journal_path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS confirmed_plan ("
            "plan_id TEXT PRIMARY KEY, confirmed_at TEXT NOT NULL)"
        )
        self._db.commit()

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    def put(self, plan: Plan) -> None:
        with self._lock:
            self._expire()
            self._plans[plan.plan_id] = plan

    def get(self, plan_id: str) -> Plan | None:
        with self._lock:
            self._expire()
            return self._plans.get(plan_id)

    def forget(self, plan_id: str) -> None:
        with self._lock:
            self._plans.pop(plan_id, None)

    def claimed(self, plan_id: str) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM confirmed_plan WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        return row is not None

    def claim(self, plan_id: str) -> bool:
        """Reserve `plan_id` for one submission. False means it was used."""
        try:
            self._db.execute(
                "INSERT INTO confirmed_plan VALUES (?, ?)",
                (plan_id, _now().isoformat()),
            )
        except sqlite3.IntegrityError:
            return False
        self._db.commit()
        return True

    def _expire(self) -> None:
        now = _now()
        for plan_id in [
            key for key, plan in self._plans.items() if plan.expires_at <= now
        ]:
            del self._plans[plan_id]


class RefStore:
    """Recent search candidates, so `propose` can resolve the ref it is given.

    Bounded: the oldest entry is dropped once the limit is reached.
    """

    def __init__(self, ttl: timedelta, limit: int = 512):
        self.ttl = ttl
        self.limit = limit
        self._entries: dict[str, tuple[BookingStay, datetime]] = {}
        self._lock = threading.Lock()

    def put(self, ref: str, stay: BookingStay) -> None:
        expires = _now() + self.ttl
        with self._lock:
            self._expire()
            self._entries[ref] = (stay, expires)
            while len(self._entries) > self.limit:
                del self._entries[next(iter(self._entries))]

    def get(self, ref: str) -> BookingStay | None:
        with self._lock:
            self._expire()
            entry = self._entries.get(ref)
            return entry[0] if entry else None

    def _expire(self) -> None:
        now = _now()
        for ref in [
            key for key, (_, expires) in self._entries.items() if expires <= now
        ]:
            del self._entries[ref]
