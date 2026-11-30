import sqlite3
from datetime import date

import pytest
from test_search import FakeAPI, parameters, room

from the_better_affluences.core.availability_data import AvailabilitySnapshot, fetch_day
from the_better_affluences.core.search import search_rooms


def test_day_snapshot_and_offline_search(tmp_path):
    path = tmp_path / "availability.db"
    calls = []

    class API(FakeAPI):
        def availability(self, *args):
            calls.append(args)
            return super().availability(*args)

    fetch_day(API(), [room()], date(2099, 12, 1), path)
    assert calls == [(str(room().library.id), 10, "2099-12-01")]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM desks").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM slots").fetchone()[0] == 2
    snapshot = AvailabilitySnapshot(path)
    try:
        result = search_rooms(snapshot, snapshot.rooms("2099-12-01"), parameters())
        assert len(result.matches) == 1
        assert not result.failures
        with pytest.raises(ValueError, match="No snapshot"):
            snapshot.rooms("2099-12-02")
    finally:
        snapshot.close()


def test_refresh_retains_other_days_and_rolls_back_failure(tmp_path):
    path = tmp_path / "availability.db"
    fetch_day(FakeAPI(), [room()], date(2099, 12, 1), path)
    fetch_day(FakeAPI(), [], date(2099, 12, 2), path)

    class Broken(FakeAPI):
        def availability(self, *args):
            raise ValueError("failure")

    with pytest.raises(ValueError):
        fetch_day(Broken(), [room()], date(2099, 12, 1), path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM availability_days").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM desks").fetchone()[0] == 1
    fetch_day(FakeAPI(), [], date(2099, 12, 1), path)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM slots").fetchone()[0] == 0
