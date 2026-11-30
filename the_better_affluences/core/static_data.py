"""Discover and persist bookable library reservation types."""

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

from .models import Library, LibraryRecord, ReservationInfo, SiteSearchResponse

logger = logging.getLogger(__name__)

PLAYLIST_ID = 152
STUDY_ROOM_IMAGE = "https://static.affluences.media/reservation/types/carrel.png"
DEFAULT_DATABASE = Path(".data/static.sqlite3")


class StaticAPI(Protocol):
    def search_sites(self, filters: dict[str, Any] | None = None) -> Any: ...
    def reservation_info(self, site_id: str) -> Any: ...


def discover_libraries(client: StaticAPI) -> Iterator[Library]:
    page = 0
    seen: set[str] = set()
    while True:
        logger.debug("Fetching library search page %d", page)
        result = SiteSearchResponse.model_validate(
            client.search_sites({"playlist_id": PLAYLIST_ID, "page": page})
        ).data
        # Detect a server ignoring pagination instead of looping forever.
        ids = {str(site.id) for site in result.results}
        if ids and ids <= seen:
            raise ValueError(f"Search returned no new sites on page {page}")
        seen.update(ids)
        for site in result.results:
            if any(status.state == "booking_available" for status in site.status):
                yield site
        if len(result.results) < result.max_size:
            break
        page += 1


def fetch_records(
    client: StaticAPI,
    *,
    on_discovered: Callable[[int], None] | None = None,
    on_library: Callable[[Library], None] | None = None,
) -> list[LibraryRecord]:
    libraries = list(discover_libraries(client))
    logger.info("Found %d libraries with booking available", len(libraries))
    if on_discovered is not None:
        on_discovered(len(libraries))
    records = []
    for library in libraries:
        logger.debug(
            "Fetching reservation types for %s (%s)", library.primary_name, library.id
        )
        try:
            raw_info = client.reservation_info(str(library.id))
            info = ReservationInfo.model_validate(raw_info)
        except Exception:
            logger.error(
                "Failed to fetch or validate reservation types for %s (%s)",
                library.primary_name,
                library.id,
            )
            raise
        records.append(
            LibraryRecord(
                library=library,
                rooms=[room for room in info.types if room.image == STUDY_ROOM_IMAGE],
                reservation_info=raw_info,
            )
        )
        if on_library is not None:
            on_library(library)
    return records


def save_records(
    records: list[LibraryRecord], path: str | Path = DEFAULT_DATABASE
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS libraries (
                id TEXT PRIMARY KEY,
                slug TEXT NOT NULL,
                primary_name TEXT NOT NULL,
                secondary_name TEXT,
                booking_available INTEGER NOT NULL,
                data_json TEXT NOT NULL,
                reservation_info_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rooms (
                library_id TEXT NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
                resource_type INTEGER NOT NULL,
                description TEXT NOT NULL,
                subdescription TEXT,
                image TEXT NOT NULL,
                data_json TEXT NOT NULL,
                PRIMARY KEY (library_id, resource_type)
            );
        """)
        # Replace the snapshot only after the entire remote fetch succeeds.
        db.execute("DELETE FROM libraries")
        for record in records:
            library = record.library
            library_id = str(library.id)
            db.execute(
                "INSERT INTO libraries VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    library_id,
                    library.slug,
                    library.primary_name,
                    library.secondary_name,
                    library.booking_available,
                    library.model_dump_json(),
                    json.dumps(record.reservation_info, ensure_ascii=False),
                ),
            )
            for room in record.rooms:
                db.execute(
                    "INSERT INTO rooms VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        library_id,
                        room.resource_type,
                        room.localized_description,
                        room.localized_subdescription,
                        room.image,
                        room.model_dump_json(),
                    ),
                )
