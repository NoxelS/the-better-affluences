import json
import sys

import httpx
import pytest
from test_hopping import seat
from test_search import room

from the_better_affluences import cli
from the_better_affluences.tui.service import SearchService


@pytest.fixture
def run_cli(tmp_path, monkeypatch, capsys):
    calls = []

    def handle(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(
                201, json={"success": "reservation_confirm_request_send"}
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(
            200, json=[seat(1, 720, 840).model_dump(), seat(2, 840, 960).model_dump()]
        )

    class Service(SearchService):
        def __init__(self, path, *, concurrency):
            super().__init__(
                path, transport=httpx.MockTransport(handle), concurrency=concurrency
            )

        async def load_static(self, progress):
            return [room()]

    monkeypatch.setattr("the_better_affluences.tui.service.SearchService", Service)

    def invoke(*args, expected=0):
        monkeypatch.setattr(
            sys, "argv", ["the-better-affluences", "--data-dir", str(tmp_path), *args]
        )
        if expected:
            with pytest.raises(SystemExit) as exc:
                cli.main()
            assert exc.value.code == expected
        else:
            cli.main()
        return capsys.readouterr()

    return invoke, calls


def test_search_returns_exact_ranked_stays_and_reuses_cached_reads(run_cli):
    invoke, calls = run_cli
    argv = (
        "search",
        "--start",
        "2099-12-01T12:00",
        "--duration",
        "240",
        "--library",
        room().library.primary_name,
        "--hopping-scope",
        "library-only",
        "--max-wait-library",
        "0",
        "--format",
        "json",
    )
    report = json.loads(invoke(*argv).out)
    first = report["plans"][0]
    assert [stay["desk_id"] for stay in first["stays"]] == [1, 2]
    assert report["availability"]["source"] == "cache_or_network"
    assert len(calls) == 2
    assert json.loads(invoke(*argv).out)["plans"][0]["plan_id"] == first["plan_id"]
    assert len(calls) == 2


def test_exact_plan_preview_and_submit_use_shared_booking_service(
    run_cli, tmp_path, monkeypatch
):
    invoke, calls = run_cli
    search = invoke(
        "search", "--start", "2099-12-01T12:00", "--duration", "240", "--format", "json"
    )
    report = json.loads(search.out)
    path = tmp_path / "plans.json"
    path.write_text(search.out)
    args = (
        "book",
        "--plan-file",
        str(path),
        "--plan-id",
        report["plans"][0]["plan_id"],
        "--format",
        "json",
    )
    assert json.loads(invoke(*args).out)["status"] == "preview"
    assert not [r for r in calls if r.method == "POST"]

    monkeypatch.setenv("AFFLUENCES_EMAIL", "test@example.com")
    report["plans"][0]["stays"][0]["desk_id"] = 99
    path.write_text(json.dumps(report))
    error = invoke(*args, "--submit", expected=1)
    assert "plan ID" in error.err
    assert not [r for r in calls if r.method == "POST"]

    path.write_text(search.out)
    booking = json.loads(invoke(*args, "--submit").out)
    assert [r["status"] for r in booking["stays"]] == ["confirmation requested"] * 2
    posts = [r for r in calls if r.method == "POST"]
    assert [r.url.path for r in posts] == ["/api/reserve/1", "/api/reserve/2"]
    assert [json.loads(r.content)["start_time"] for r in posts] == ["12:00", "14:00"]


def test_unmatched_library_does_not_fall_back_to_all_libraries(run_cli):
    invoke, calls = run_cli
    result = invoke(
        "search",
        "--start",
        "2099-12-01T12:00",
        "--duration",
        "120",
        "--library",
        "Not a library",
        expected=1,
    )
    assert "Not a library" in result.err
    assert not calls


def test_cli_reports_incomplete_without_substituting_a_desk(
    run_cli, tmp_path, monkeypatch
):
    invoke, calls = run_cli
    search = invoke(
        "search", "--start", "2099-12-01T12:00", "--duration", "240", "--format", "json"
    )
    report = json.loads(search.out)
    path = tmp_path / "plans.json"
    path.write_text(search.out)
    args = (
        "book",
        "--plan-file",
        str(path),
        "--plan-id",
        report["plans"][0]["plan_id"],
        "--format",
        "json",
        "--submit",
    )
    monkeypatch.delenv("AFFLUENCES_EMAIL", raising=False)
    assert "AFFLUENCES_EMAIL" in invoke(*args, expected=1).err
    assert len(calls) == 2

    from datetime import datetime

    from the_better_affluences.core.booking import ROME

    class AfterSearch(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2099, 12, 1, 13, tzinfo=ROME).astimezone(tz)

    monkeypatch.setattr("the_better_affluences.tui.service.datetime", AfterSearch)
    monkeypatch.setenv("AFFLUENCES_EMAIL", "test@example.com")
    booking = json.loads(invoke(*args, expected=3).out)
    assert booking["status"] == "incomplete"
    assert [r["status"] for r in booking["stays"]] == [
        "start time has passed",
        "not submitted",
    ]
    assert len(calls) == 2


def test_catalogue_and_overview_share_the_saved_day(run_cli):
    invoke, calls = run_cli
    catalogue = json.loads(invoke("libraries", "--format", "json").out)
    assert (
        catalogue["libraries"][0]["rooms"][0]["room"]
        == room().room.localized_description
    )
    assert not calls

    overview = json.loads(
        invoke("overview", "--date", "2099-12-01", "--format", "json").out
    )
    assert overview["libraries"][0]["seats"] == 2
    assert len(calls) == 2
    saved = json.loads(
        invoke(
            "search",
            "--start",
            "2099-12-01T12:00",
            "--duration",
            "240",
            "--offline",
            "--format",
            "json",
        ).out
    )
    assert saved["availability"]["source"] == "saved_snapshot"
    assert saved["plans"]
    assert len(calls) == 2
