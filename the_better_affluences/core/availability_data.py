"""Persist complete daily availability snapshots for offline searches."""

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .search import Desk, Filters, Room, SearchAPI

DEFAULT_AVAILABILITY_DATABASE = Path(".data/availability.sqlite3")


def fetch_day(
    client: SearchAPI,
    rooms: list[Room],
    day: date,
    path: str | Path = DEFAULT_AVAILABILITY_DATABASE,
    *,
    on_checked: Callable[[], None] | None = None,
) -> None:
    """Fetch every room without time/duration filters; atomically replace a day."""
    day_string = day.isoformat()
    records = []
    for room in rooms:
        site_id, type_id = str(room.library.id), room.room.resource_type
        filters = client.reservation_filters(site_id, type_id, day_string)
        Filters.model_validate(filters)
        # Omit start_hour so the response contains the whole day's slots.
        desks = client.availability(site_id, type_id, day_string)
        if not isinstance(desks, list):
            raise ValueError("Availability response must contain an array of desks")  # noqa: TRY004
        for raw in desks:
            desk = Desk.model_validate(raw)
            if desk.resource_type != type_id:
                raise ValueError("Unexpected reservation type in response")
        records.append((room, filters, desks))
        if on_checked is not None:
            on_checked()

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS availability_days (
                day TEXT PRIMARY KEY, fetched_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS availability_rooms (
                day TEXT NOT NULL REFERENCES availability_days(day) ON DELETE CASCADE,
                library_id TEXT NOT NULL, resource_type INTEGER NOT NULL,
                room_json TEXT NOT NULL, filters_json TEXT NOT NULL,
                PRIMARY KEY (day, library_id, resource_type)
            );
            CREATE TABLE IF NOT EXISTS desks (
                day TEXT NOT NULL, library_id TEXT NOT NULL,
                resource_type INTEGER NOT NULL, resource_id INTEGER NOT NULL,
                data_json TEXT NOT NULL,
                PRIMARY KEY (day, library_id, resource_type, resource_id),
                FOREIGN KEY (day, library_id, resource_type)
                    REFERENCES availability_rooms(day, library_id, resource_type) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS slots (
                day TEXT NOT NULL, library_id TEXT NOT NULL,
                resource_type INTEGER NOT NULL, resource_id INTEGER NOT NULL,
                position INTEGER NOT NULL, hour TEXT NOT NULL, state TEXT NOT NULL,
                places_bookable INTEGER NOT NULL, data_json TEXT NOT NULL,
                PRIMARY KEY (day, library_id, resource_type, resource_id, position),
                FOREIGN KEY (day, library_id, resource_type, resource_id)
                    REFERENCES desks(day, library_id, resource_type, resource_id) ON DELETE CASCADE
            );
        """)
        db.execute("DELETE FROM availability_days WHERE day = ?", (day_string,))
        db.execute(
            "INSERT INTO availability_days VALUES (?, ?)",
            (day_string, datetime.now(UTC).isoformat()),
        )
        for room, filters, desks in records:
            key = (day_string, str(room.library.id), room.room.resource_type)
            db.execute(
                "INSERT INTO availability_rooms VALUES (?, ?, ?, ?, ?)",
                (*key, room.model_dump_json(), json.dumps(filters)),
            )
            for raw in desks:
                desk_key = (*key, raw["resource_id"])
                db.execute(
                    "INSERT INTO desks VALUES (?, ?, ?, ?, ?)",
                    (*desk_key, json.dumps(raw)),
                )
                for position, slot in enumerate(raw["hours"]):
                    db.execute(
                        "INSERT INTO slots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            *desk_key,
                            position,
                            slot["hour"],
                            slot["state"],
                            slot["places_bookable"],
                            json.dumps(slot),
                        ),
                    )


class AvailabilitySnapshot:
    """Read-only provider used by the search engine; never makes HTTP requests."""

    def __init__(self, path: str | Path = DEFAULT_AVAILABILITY_DATABASE) -> None:
        path = Path(path).resolve()
        if not path.is_file():
            raise FileNotFoundError(
                "Availability database missing; run uv run fetch_availability --date YYYY-MM-DD first"
            )
        self.db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)

    def close(self) -> None:
        self.db.close()

    def rooms(self, day: str) -> list[Room]:
        metadata = self.db.execute(
            "SELECT fetched_at FROM availability_days WHERE day = ?", (day,)
        ).fetchone()
        if metadata is None:
            raise ValueError(
                f"No snapshot for {day}; run uv run fetch_availability --date {day}"
            )
        import logging

        logging.getLogger(__name__).info(
            "Using availability snapshot fetched at %s", metadata[0]
        )
        return [
            Room.model_validate_json(row[0])
            for row in self.db.execute(
                "SELECT room_json FROM availability_rooms WHERE day = ? ORDER BY library_id, resource_type",
                (day,),
            )
        ]

    def reservation_filters(self, site_id: str, type_id: int, date: str) -> Any:
        row = self.db.execute(
            "SELECT filters_json FROM availability_rooms WHERE day = ? AND library_id = ? AND resource_type = ?",
            (date, site_id, type_id),
        ).fetchone()
        if row is None:
            raise ValueError(f"Missing snapshot for {site_id}/{type_id} on {date}")
        return json.loads(row[0])

    def availability(
        self, site_id: str, type_id: int, date: str, start_hour: str | None = None
    ) -> Any:
        self.reservation_filters(site_id, type_id, date)
        return [
            json.loads(row[0])
            for row in self.db.execute(
                "SELECT data_json FROM desks WHERE day = ? AND library_id = ? AND resource_type = ? ORDER BY resource_id",
                (date, site_id, type_id),
            )
        ]
