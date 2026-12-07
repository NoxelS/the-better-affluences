"""Consumer contract of the UI-free booking module in core.booking."""

import asyncio
import json
from datetime import datetime

import httpx
import pytest
from test_hopping import location, search, seat

from the_better_affluences.core.booking import (
    CONFIRMATION_REQUESTED,
    NOT_SUBMITTED,
    REJECTED,
    REQUIRES_ADDITIONAL_INFORMATION,
    ROME,
    UNAVAILABLE,
    UNKNOWN,
    BookingStay,
    book_itinerary,
    stays_from_plan,
)

LIBRARY = "11111111-1111-1111-1111-111111111111"
DAY = "2099-12-01"


def itinerary():
    """Two exact 120-minute stays: 12:00-14:00 and 14:00-16:00."""
    return search(
        [(location(), [120], [seat(1, 720, 840), seat(2, 840, 960)])]
    ).itineraries[0]


def stay(resource_id, start, end):
    """One exact stay on `DAY`, written in Padova local time."""
    return BookingStay(
        library_id=LIBRARY,
        library="Library 1",
        room="Study",
        room_type=10,
        desk_id=resource_id,
        desk=f"Seat {resource_id}",
        start=datetime.fromisoformat(f"{DAY}T{start}").replace(tzinfo=ROME),
        end=datetime.fromisoformat(f"{DAY}T{end}").replace(tzinfo=ROME),
    )


def both_seats():
    return [seat(1, 720, 840).model_dump(), seat(2, 840, 960).model_dump()]


def open_transport(calls, *, post=None):
    """Serve live filters/availability and hand POSTs to `post`."""

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return post(request, len([c for c in calls if c.method == "POST"]))
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(200, json=both_seats())

    return httpx.MockTransport(handler)


def sent():
    def post(request, index):
        return httpx.Response(201, json={"success": "reservation_confirm_request_send"})

    return post


def run(stays, calls, **kwargs):
    return asyncio.run(
        book_itinerary(
            stays,
            email="test@example.com",
            transport=open_transport(calls, **kwargs),
        )
    )


def test_booking_submits_each_exact_stay_after_fresh_validation():
    calls = []
    result = run(stays_from_plan(itinerary()), calls, post=sent())
    posts = [request for request in calls if request.method == "POST"]
    assert [request.url.path for request in posts] == [
        "/api/reserve/1",
        "/api/reserve/2",
    ]
    assert [
        (
            json.loads(request.content)["start_time"],
            json.loads(request.content)["end_time"],
        )
        for request in posts
    ] == [("12:00", "14:00"), ("14:00", "16:00")]
    assert all(
        json.loads(request.content)["email"] == "test@example.com" for request in posts
    )
    assert [outcome.status for outcome in result] == [
        CONFIRMATION_REQUESTED,
        CONFIRMATION_REQUESTED,
    ]


def test_unavailable_stay_prevents_all_submissions():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={"durations": [120]}
            if request.url.path.endswith("/filters")
            else [seat(1, 720, 840).model_dump()],
        )

    result = asyncio.run(
        book_itinerary(
            stays_from_plan(itinerary()),
            transport=httpx.MockTransport(handler),
        )
    )
    assert all(request.method != "POST" for request in calls)
    # The first stay passed preflight but is still unsubmitted: nothing at all
    # goes out once any stay is known to be unavailable.
    assert [outcome.status for outcome in result] == [
        NOT_SUBMITTED,
        UNAVAILABLE,
    ]


def test_timeout_stops_without_retrying_or_sending_later_stays():
    calls = []

    def post(request, index):
        raise httpx.ReadTimeout("timed out", request=request)

    result = run(
        [stay(1, "12:00", "14:00"), stay(2, "14:00", "16:00")], calls, post=post
    )
    assert len([request for request in calls if request.method == "POST"]) == 1
    assert result[0].status == UNKNOWN
    assert result[1].status == NOT_SUBMITTED


def test_partial_failure_preserves_prior_result():
    def post(request, index):
        return (
            httpx.Response(201, json={"success": "reservation_confirm_request_send"})
            if index == 1
            else httpx.Response(400)
        )

    result = run([stay(1, "12:00", "14:00"), stay(2, "14:00", "16:00")], [], post=post)
    assert [outcome.status for outcome in result] == [
        CONFIRMATION_REQUESTED,
        REJECTED,
    ]
    assert result[1].status_code == 400


def test_a_room_requiring_more_information_blocks_every_submission():
    calls = []
    required = dict(both_seats()[0], classroom_required=True)

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(
                201, json={"success": "reservation_confirm_request_send"}
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(200, json=[required, seat(2, 840, 960).model_dump()])

    result = asyncio.run(
        book_itinerary(
            [stay(1, "12:00", "14:00"), stay(2, "14:00", "16:00")],
            transport=httpx.MockTransport(handler),
        )
    )
    assert [outcome.status for outcome in result] == [
        REQUIRES_ADDITIONAL_INFORMATION,
        NOT_SUBMITTED,
    ]
    assert all(request.method != "POST" for request in calls)


def test_a_falsy_required_field_does_not_block_the_booking():
    calls = []
    optional = dict(both_seats()[0], classroom_required=None)

    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(
                201, json={"success": "reservation_confirm_request_send"}
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [120]})
        return httpx.Response(200, json=[optional, seat(2, 840, 960).model_dump()])

    result = asyncio.run(
        book_itinerary(
            [stay(1, "12:00", "14:00")], transport=httpx.MockTransport(handler)
        )
    )
    assert result[0].status == CONFIRMATION_REQUESTED


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, json={}),
        httpx.Response(201, json={"success": "something_else"}),
        httpx.Response(201, text="not json"),
    ],
    ids=["server-error", "unexpected-body", "unparseable-body"],
)
def test_an_unreadable_response_is_unknown_and_is_never_retried(response):
    calls = []

    def post(request, index):
        return response

    result = run(
        [stay(1, "12:00", "14:00"), stay(2, "14:00", "16:00")], calls, post=post
    )
    assert result[0].status == UNKNOWN
    assert result[1].status == NOT_SUBMITTED
    assert len([request for request in calls if request.method == "POST"]) == 1


def test_reservation_tokens_never_reach_the_outcome():
    secret = "SUPER-SECRET-TOKEN-9f3a"

    def post(request, index):
        return httpx.Response(
            201,
            json={
                "success": "reservation_confirm_request_send",
                "auth_token": secret,
                "cancel_token": secret,
            },
        )

    result = run([stay(1, "12:00", "14:00")], [], post=post)
    assert result[0].status == CONFIRMATION_REQUESTED
    assert secret not in repr(result)


def test_a_preflight_network_failure_is_reported_without_submitting():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ConnectError("down", request=request)

    result = asyncio.run(
        book_itinerary(
            [stay(1, "12:00", "14:00")], transport=httpx.MockTransport(handler)
        )
    )
    assert result[0].status == UNAVAILABLE
    assert result[0].phase == "preflight"
    assert result[0].error_type == "ConnectError"
    assert all(request.method != "POST" for request in calls)
