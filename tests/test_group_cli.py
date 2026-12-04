"""Group search and booking through the installed entry point's argument contract."""

import json
import sys

import httpx
import pytest
from test_hopping import location, seat

from the_better_affluences import cli
from the_better_affluences.tui.service import SearchService


def numbered(resource_id, number, start=720, end=960, *, room=None):
    value = seat(resource_id, start, end, physical_room=room)
    value.resource_name = f"POSTO {number} - Ala E 3"
    return value


@pytest.fixture
def setup_cli(monkeypatch, tmp_path, capsys):
    requests = []
    desks = [
        numbered(401, 44),
        numbered(997, 45),
        numbered(402, 46, end=840),
        numbered(234, 48),
    ]
    durations = [120, 240]
    outcome_codes = []

    def handle(request):
        requests.append(request)
        if request.method == "POST":
            code = outcome_codes.pop(0) if outcome_codes else 201
            return httpx.Response(
                code, json={"success": "reservation_confirm_request_send"}
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": durations})
        return httpx.Response(200, json=[item.model_dump() for item in desks])

    class Service(SearchService):
        def __init__(self, path, *, concurrency):
            super().__init__(
                path, transport=httpx.MockTransport(handle), concurrency=concurrency
            )

        async def load_static(self, progress):
            return [location()]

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

    def search(*args):
        return json.loads(
            invoke(
                "search",
                "--start",
                "2099-12-01T12:00",
                "--duration",
                "240",
                "--format",
                "json",
                *args,
            ).out
        )

    def book_args(report):
        path = tmp_path / "plans.json"
        path.write_text(json.dumps(report))
        return (
            "book",
            "--plan-file",
            str(path),
            "--plan-id",
            report["plans"][0]["plan_id"],
            "--format",
            "json",
        )

    return invoke, search, book_args, requests, desks, durations, outcome_codes


def test_adjacent_search_uses_desk_numbers_not_resource_ids(setup_cli):
    _, search, _, requests, _, _, _ = setup_cli
    report = search("--people", "2", "--adjacent", "--hopping-scope", "off")
    assert report["people"] == 2
    assert [p["hops"] for p in report["plans"]] == [0]
    assert [x["desk_id"] for x in report["plans"][0]["stays"]] == [401, 997]
    assert len(requests) == 2


def test_nonadjacent_allowed_but_group_still_in_same_room_for_full_window(setup_cli):
    _, search, _, _, desks, _, _ = setup_cli
    report = search("--people", "3", "--hopping-scope", "off")
    assert {x["desk_id"] for x in report["plans"][0]["stays"]} == {401, 997, 234}
    assert not search("--people", "3", "--adjacent", "--hopping-scope", "off")["plans"]
    desks[-1].physical_room_id = "B"
    assert not search("--people", "3", "--hopping-scope", "off", "--refresh")["plans"]


def test_hopping_group_books_every_segment_with_one_email_per_person(setup_cli):
    invoke, search, book_args, requests, desks, durations, _ = setup_cli
    durations[:] = [120]
    desks[:] = [
        numbered(401, 44, end=840),
        numbered(997, 45, end=840),
        numbered(234, 48, start=840),
        numbered(556, 49, start=840),
    ]
    report = search("--people", "2", "--adjacent", "--hopping-scope", "library-only")
    plan = report["plans"][0]
    assert plan["hops"] == 1
    assert [s["desk_id"] for s in plan["stays"]] == [401, 997, 234, 556]
    args = book_args(report)
    assert json.loads(invoke(*args).out)["status"] == "preview"
    msg = invoke(*args, "--submit", "--email", "a@example.com", expected=1)
    assert "2" in msg.err
    assert all(r.method != "POST" for r in requests)
    result = invoke(
        *args, "--submit", "--email", "a@example.com", "--email", "b@example.com"
    )
    assert "example.com" not in result.out + result.err
    assert [s["status"] for s in json.loads(result.out)["stays"]] == [
        "confirmation requested"
    ] * 4
    posts = [r for r in requests if r.method == "POST"]
    assert [(r.url.path, json.loads(r.content)["email"]) for r in posts] == [
        ("/api/reserve/401", "a@example.com"),
        ("/api/reserve/997", "b@example.com"),
        ("/api/reserve/234", "a@example.com"),
        ("/api/reserve/556", "b@example.com"),
    ]


def test_missing_group_desk_blocks_all_submissions(setup_cli):
    invoke, search, book_args, requests, desks, _, _ = setup_cli
    args = book_args(search("--people", "2", "--adjacent", "--hopping-scope", "off"))
    desks.pop(1)
    result = invoke(
        *args,
        "--submit",
        "--email",
        "a@example.com",
        "--email",
        "b@example.com",
        expected=3,
    )
    assert [s["status"] for s in json.loads(result.out)["stays"]] == [
        "not submitted",
        "unavailable",
    ]
    assert all(r.method != "POST" for r in requests)


def test_group_booking_accepts_email_file_and_reports_partial_submission(
    setup_cli, tmp_path
):
    invoke, search, book_args, requests, _, _, outcome_codes = setup_cli
    args = book_args(search("--people", "2", "--adjacent", "--hopping-scope", "off"))
    path = tmp_path / "emails"
    path.write_text("a@example.com\nb@example.com\n")
    outcome_codes[:] = [201, 503]
    result = invoke(*args, "--submit", "--emails-file", str(path), expected=3)
    assert "example.com" not in result.out + result.err
    first, second = json.loads(result.out)["stays"]
    assert first["status"] == "confirmation requested"
    assert "unknown outcome" in second["status"]
    assert [r.url.path for r in requests if r.method == "POST"] == [
        "/api/reserve/401",
        "/api/reserve/997",
    ]


def test_repeated_addresses_are_rejected_before_requests(setup_cli):
    invoke, search, book_args, requests, _, _, _ = setup_cli
    args = book_args(search("--people", "2", "--adjacent", "--hopping-scope", "off"))
    previous = len(requests)
    result = invoke(
        *args,
        "--submit",
        "--email",
        "a@example.com",
        "--email",
        "A@example.com",
        expected=1,
    )
    assert "distinct" in result.err
    assert len(requests) == previous


def test_legacy_solo_plan_still_previews(setup_cli):
    invoke, search, book_args, _, _, _, _ = setup_cli
    report = search("--hopping-scope", "off")
    report.pop("people")
    report.pop("adjacent")
    for plan in report["plans"]:
        plan.pop("people")
    assert json.loads(invoke(*book_args(report)).out)["status"] == "preview"
