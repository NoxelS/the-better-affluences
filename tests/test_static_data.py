import json
import sqlite3

import pytest
from pydantic import ValidationError

from the_better_affluences.core.static_data import (
    STUDY_ROOM_IMAGE,
    fetch_records,
    save_records,
)


def site(id, enabled=True):
    return {
        "id": id,
        "slug": "a-library",
        "primary_name": "Library",
        "booking_available": enabled,
        "status": [{"state": "booking_available"}] if enabled else [],
        "location": {"city": "Padova"},
    }


class FakeAPI:
    def __init__(self):
        self.calls = []

    def search_sites(self, filters=None):
        self.calls.append(filters)
        sites = [
            site("11111111-1111-1111-1111-111111111111"),
            site("22222222-2222-2222-2222-222222222222", False),
        ]
        page = filters["page"]
        return {
            "data": {
                "page": page + 1,
                "max_size": 2,
                "results": sites if page == 0 else [],
            }
        }

    def reservation_info(self, site_id):
        self.calls.append(site_id)
        return {
            "types": [
                {
                    "resource_type": 1,
                    "image": STUDY_ROOM_IMAGE,
                    "localized_description": "Study",
                    "extra": "retained",
                },
                {"resource_type": 2, "image": None, "localized_description": "Other"},
            ],
            "contact_email": None,
        }


def test_fetch_and_persist_snapshot(tmp_path):
    client = FakeAPI()
    records = fetch_records(client)
    assert client.calls == [
        {"playlist_id": 152, "page": 0},
        {"playlist_id": 152, "page": 1},
        "11111111-1111-1111-1111-111111111111",
    ]
    path = tmp_path / "static.sqlite3"
    save_records(records, path)
    with sqlite3.connect(path) as db:
        library = db.execute("SELECT id, data_json FROM libraries").fetchone()
        room = db.execute(
            "SELECT library_id, resource_type, data_json FROM rooms"
        ).fetchone()
        assert json.loads(library[1])["location"]["city"] == "Padova"
        assert room[:2] == (library[0], 1)
        assert json.loads(room[2])["extra"] == "retained"
    save_records([], path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM rooms").fetchone()[0] == 0


def test_failed_import_does_not_replace_snapshot(tmp_path):
    path = tmp_path / "static.sqlite3"
    save_records(fetch_records(FakeAPI()), path)

    class BrokenAPI(FakeAPI):
        def reservation_info(self, site_id):
            return {"types": [{"image": STUDY_ROOM_IMAGE}]}

    with pytest.raises(ValidationError):
        save_records(fetch_records(BrokenAPI()), path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM libraries").fetchone()[0] == 1


def test_repeated_page_is_rejected():
    class RepeatedAPI(FakeAPI):
        def search_sites(self, filters=None):
            return {
                "data": {
                    "page": 1,
                    "max_size": 1,
                    "results": [site("11111111-1111-1111-1111-111111111111")],
                }
            }

    with pytest.raises(ValueError, match="no new sites"):
        fetch_records(RepeatedAPI())


def test_progress_reports_discovery_and_completed_libraries():
    events = []
    records = fetch_records(
        FakeAPI(),
        on_discovered=lambda total: events.append(("total", total)),
        on_library=lambda library: events.append(("completed", str(library.id))),
    )
    assert len(records) == 1
    assert events == [
        ("total", 1),
        ("completed", "11111111-1111-1111-1111-111111111111"),
    ]


def test_progress_does_not_advance_after_failure():
    events = []

    class BrokenAPI(FakeAPI):
        def reservation_info(self, site_id):
            raise ValueError("unavailable")

    with pytest.raises(ValueError):
        fetch_records(
            BrokenAPI(),
            on_discovered=lambda total: events.append(total),
            on_library=lambda library: events.append("completed"),
        )
    assert events == [1]
