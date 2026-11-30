import json
import sys
from datetime import date

from test_hopping import Snapshot, location, seat

from the_better_affluences.core.availability_data import fetch_day
from the_better_affluences.search_rooms import main


def test_cli_exposes_hopping_limits_and_returns_scored_itineraries(
    tmp_path, monkeypatch, capsys
):
    value = location()
    records = [(value, [120], [seat(120, 720, 840), seat(140, 840, 960)])]
    database = tmp_path / "availability.sqlite3"

    class RawSnapshot(Snapshot):
        def availability(self, *args):
            return [desk.model_dump() for desk in super().availability(*args)]

    fetch_day(RawSnapshot(records), [value], date(2099, 12, 1), database)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "search_rooms",
            "--start",
            "2099-12-01T12:00",
            "--duration",
            "240",
            "--database",
            str(database),
            "--hopping-scope",
            "room-only",
            "--max-hops",
            "1",
            "--min-stay-duration",
            "90",
            "--max-wait-room",
            "0",
            "--max-wait-library",
            "30",
            "--max-wait-city",
            "30",
            "--max-results",
            "5",
        ],
    )
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["matches"] == []
    assert len(result["itineraries"]) == 1
    assert result["itineraries"][0]["hops"] == 1
    assert result["itineraries"][0]["score"] > 75
