import asyncio
import json

import httpx
from test_hopping import location, search, seat

from the_better_affluences.tui.service import SearchService


def plan():
    return search(
        [(location(), [120], [seat(1, 720, 840), seat(2, 840, 960)])]
    ).itineraries[0]


def test_booking_submits_each_exact_stay_after_fresh_validation(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "success": "reservation_confirm_request_send",
                    "user_validation": True,
                },
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(
            200, json=[seat(1, 720, 840).model_dump(), seat(2, 840, 960).model_dump()]
        )

    service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
    result = asyncio.run(service.book_itinerary(plan(), "test@example.com"))
    posts = [r for r in calls if r.method == "POST"]
    assert [r.url.path for r in posts] == ["/api/reserve/1", "/api/reserve/2"]
    assert [
        (json.loads(r.content)["start_time"], json.loads(r.content)["end_time"])
        for r in posts
    ] == [("12:00", "14:00"), ("14:00", "16:00")]
    assert all(json.loads(r.content)["email"] == "test@example.com" for r in posts)
    assert [x.status for x in result] == [
        "confirmation requested",
        "confirmation requested",
    ]


def test_unavailable_stay_prevents_all_submissions(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"durations": [120]}
            if request.url.path.endswith("/filters")
            else [seat(1, 720, 840).model_dump()],
        )

    service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
    result = asyncio.run(service.book_itinerary(plan(), "test@example.com"))
    assert all(r.method != "POST" for r in calls)
    assert any(x.status == "unavailable" for x in result)


def test_timeout_stops_without_retrying_or_sending_later_stays(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            raise httpx.ReadTimeout("timed out", request=request)
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(
            200, json=[seat(1, 720, 840).model_dump(), seat(2, 840, 960).model_dump()]
        )

    service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
    result = asyncio.run(service.book_itinerary(plan(), "test@example.com"))
    assert len([r for r in calls if r.method == "POST"]) == 1
    assert "unknown outcome" in result[0].status
    assert result[1].status == "not submitted"


def test_partial_failure_preserves_prior_result(tmp_path):
    count = 0

    def handler(request):
        nonlocal count
        if request.method == "POST":
            count += 1
            return (
                httpx.Response(
                    201, json={"success": "reservation_confirm_request_send"}
                )
                if count == 1
                else httpx.Response(400)
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(
            200, json=[seat(1, 720, 840).model_dump(), seat(2, 840, 960).model_dump()]
        )

    result = asyncio.run(
        SearchService(tmp_path, transport=httpx.MockTransport(handler)).book_itinerary(
            plan(), "test@example.com"
        )
    )
    assert [r.status for r in result] == [
        "confirmation requested",
        "rejected (HTTP 400)",
    ]
