"""Consumer contract of the headless tool service.

Every test drives the real FastAPI app through httpx's TestClient and mocks only
the Affluences HTTP boundary.
"""

import json
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient
from test_static_data import STUDY_ROOM_IMAGE

from the_better_affluences.core.models import Library, LibraryRecord, ReservationType
from the_better_affluences.core.static_data import save_records
from the_better_affluences.service import create_app

LIBRARY_ID = "11111111-1111-1111-1111-111111111111"
RESOURCE_TYPE = 10
DAY = "2099-12-01"
SECRET = "TOKEN-SECRET-4b71c9"


def catalogue(path):
    """Write a one-library static snapshot, like fetch_static_data does."""
    record = LibraryRecord(
        library=Library.model_validate(
            {
                "id": LIBRARY_ID,
                "slug": "liviano",
                "primary_name": "Biblioteca Liviano",
                "booking_available": True,
                "status": [{"state": "booking_available"}],
            }
        ),
        rooms=[
            ReservationType.model_validate(
                {
                    "resource_type": RESOURCE_TYPE,
                    "image": STUDY_ROOM_IMAGE,
                    "localized_description": "Salone di studio",
                    "min_places": 1,
                }
            )
        ],
        reservation_info={},
    )
    save_records([record], path / "static.sqlite3")


def seat(resource_id, step=30, state="available", **extra):
    """A desk free for the whole opening day, in 30-minute slots."""
    return {
        "resource_id": resource_id,
        "resource_name": f"Seat {resource_id}",
        "resource_type": RESOURCE_TYPE,
        "site_timezone": "Europe/Rome",
        "static_time_slot": False,
        "min_places": 1,
        "hours": [
            {
                "hour": f"{minute // 60:02}:{minute % 60:02}",
                "state": state,
                "granularity": step,
                "places_bookable": 1,
            }
            for minute in range(9 * 60, 22 * 60, step)
        ],
        **extra,
    }


class Affluences:
    """Mock transport answering filters, availability and reserve."""

    def __init__(self, *, desks=None, post=None, reserve_status=201):
        self.calls = []
        self.desks = desks if desks is not None else [seat(1), seat(2)]
        self.post = post
        self.reserve_status = reserve_status

    @property
    def transport(self):
        return httpx.MockTransport(self)

    @property
    def posts(self):
        return [call for call in self.calls if call.method == "POST"]

    def last_post(self):
        return self.posts[-1]

    def __call__(self, request):
        self.calls.append(request)
        if request.method == "POST" and "/api/reserve/" in request.url.path:
            if self.post is not None:
                return self.post(request)
            return httpx.Response(
                self.reserve_status,
                json={"success": "reservation_confirm_request_send"},
            )
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [60, 120]})
        return httpx.Response(200, json=self.desks)

    def confirm_body(self, request):
        return json.loads(request.content)


@pytest.fixture
def service(tmp_path):
    catalogue(tmp_path)
    return tmp_path


def client_for(tmp_path, affluences, **kwargs):
    app = create_app(data_dir=tmp_path, transport=affluences.transport, **kwargs)
    return TestClient(app)


def search(client, **overrides):
    body = {
        "date": DAY,
        "start_time": "12:00",
        "duration_minutes": 120,
        "max_results": 20,
        **overrides,
    }
    return client.post("/v1/search", json=body)


def propose(client, ref, email="person@example.com"):
    return client.post("/v1/propose", json={"ref": ref, "email": email})


def test_health_is_up_before_and_without_a_catalogue(tmp_path):
    app = create_app(data_dir=tmp_path, transport=httpx.MockTransport(lambda r: None))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        # No static snapshot exists, so the catalogue never loaded.
        assert client.get("/readyz").status_code == 503
        assert client.get("/v1/libraries").status_code == 503


def test_libraries_lists_the_bookable_catalogue(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        assert client.get("/readyz").status_code == 200
        body = client.get("/v1/libraries").json()
    assert body == {
        "libraries": [
            {
                "id": LIBRARY_ID,
                "name": "Biblioteca Liviano",
                "rooms": [
                    {
                        "resource_type": RESOURCE_TYPE,
                        "name": "Salone di studio",
                        "min_places": 1,
                    }
                ],
            }
        ]
    }


def test_search_returns_bounded_candidates_without_slot_arrays(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        response = search(client)
    assert response.status_code == 200
    body = response.json()
    assert body["truncated"] is False
    assert [candidate["ref"] for candidate in body["candidates"]] == [
        f"{LIBRARY_ID}/{RESOURCE_TYPE}/1",
        f"{LIBRARY_ID}/{RESOURCE_TYPE}/2",
    ]
    assert body["candidates"][0] == {
        "ref": f"{LIBRARY_ID}/{RESOURCE_TYPE}/1",
        "library_id": LIBRARY_ID,
        "library_name": "Biblioteca Liviano",
        "room_type": RESOURCE_TYPE,
        "room_name": "Salone di studio",
        "resource_id": 1,
        "desk_name": "Seat 1",
        "start": f"{DAY}T12:00",
        "end": f"{DAY}T14:00",
    }
    assert body["failures"] == []
    # Slot arrays must never reach the client.
    assert "hours" not in response.text
    assert "granularity" not in response.text


def test_search_is_bounded_by_max_results(service):
    affluences = Affluences(desks=[seat(number) for number in range(1, 6)])
    with client_for(service, affluences) as client:
        body = search(client, max_results=2).json()
    assert len(body["candidates"]) == 2
    assert body["truncated"] is True


def test_a_search_larger_than_the_ref_store_still_leaves_its_refs_proposable(
    service,
):
    # The ref store is bounded; a search matching more desks than it can hold
    # must not evict the very refs it returns to the client.
    affluences = Affluences(desks=[seat(number) for number in range(1, 601)])
    with client_for(service, affluences) as client:
        body = search(client, max_results=3).json()
        assert body["truncated"] is True
        planned = [
            propose(client, candidate["ref"]) for candidate in body["candidates"]
        ]
    assert [response.status_code for response in planned] == [200, 200, 200]


def test_search_defaults_to_no_hopping(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        body = search(client, start_time="12:00", duration_minutes=180).json()
    # 180 is not an offered duration, and hopping is off, so nothing matches.
    assert body["candidates"] == []


def test_day_overview_summarises_each_library(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        response = client.get("/v1/day-overview", params={"date": DAY})
    assert response.status_code == 200
    body = response.json()
    assert body["date"] == DAY
    assert body["libraries"] == [
        {
            "id": LIBRARY_ID,
            "name": "Biblioteca Liviano",
            "max_bookable_minutes": 120,
            "free_seat_minutes": 2 * 13 * 60,  # two desks, 09:00-22:00 each
        }
    ]


def test_day_overview_rejects_a_malformed_date(service):
    with client_for(service, Affluences()) as client:
        response = client.get("/v1/day-overview", params={"date": "tomorrow"})
    assert response.status_code == 422
    assert set(response.json()) == {"error"}


def test_propose_holds_a_plan_and_confirm_submits_once(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        planned = propose(client, ref)
        assert planned.status_code == 200
        plan = planned.json()
        assert plan["email"] == "person@example.com"
        assert plan["start"] == f"{DAY}T12:00"
        assert plan["end"] == f"{DAY}T14:00"
        assert plan["summary"].startswith("Biblioteca Liviano, Salone di studio")

        confirmed = client.post("/v1/confirm", json={"plan_id": plan["plan_id"]})
        assert confirmed.status_code == 200
        assert confirmed.json() == {
            "status": "confirmation_requested",
            "summary": plan["summary"],
            "detail": (
                "Affluences sent a confirmation email. The reservation is not "
                "effective until that email is confirmed."
            ),
        }
        assert len(affluences.posts) == 1
        assert affluences.confirm_body(affluences.last_post())["email"] == (
            "person@example.com"
        )


def test_a_second_confirm_is_rejected_and_submits_nothing(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        plan_id = propose(client, ref).json()["plan_id"]
        first = client.post("/v1/confirm", json={"plan_id": plan_id})
        second = client.post("/v1/confirm", json={"plan_id": plan_id})
    assert first.status_code == 200
    assert second.status_code == 409
    assert set(second.json()) == {"error"}
    assert len(affluences.posts) == 1


def test_the_single_use_journal_survives_a_restart(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        plan_id = propose(client, ref).json()["plan_id"]
        assert client.post("/v1/confirm", json={"plan_id": plan_id}).status_code == 200

    # A fresh process with the same data directory: the plan is gone from
    # memory, but the journal still forbids a second submission.
    with client_for(service, affluences) as client:
        replay = client.post("/v1/confirm", json={"plan_id": plan_id})
    assert replay.status_code == 409
    assert len(affluences.posts) == 1


def test_an_unknown_plan_id_is_not_found(service):
    with client_for(service, Affluences()) as client:
        response = client.post("/v1/confirm", json={"plan_id": "deadbeef"})
    assert response.status_code == 404
    assert set(response.json()) == {"error"}


def test_confirm_is_unknown_and_never_retried_when_the_answer_is_unreadable(service):
    affluences = Affluences(post=lambda request: httpx.Response(503, json={}))
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        plan_id = propose(client, ref).json()["plan_id"]
        first = client.post("/v1/confirm", json={"plan_id": plan_id})
        second = client.post("/v1/confirm", json={"plan_id": plan_id})
    assert first.status_code == 502
    assert first.json()["status"] == "unknown"
    assert second.status_code == 409
    assert len(affluences.posts) == 1


def test_a_taken_desk_cannot_be_proposed(service):
    affluences = Affluences()
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        # Somebody booked seat 1 while the agent was reading the results.
        affluences.desks = [seat(2)]
        response = propose(client, ref)
    assert response.status_code == 409
    assert set(response.json()) == {"error"}


def test_a_room_requiring_more_information_cannot_be_proposed(service):
    affluences = Affluences(desks=[seat(1, classroom_required=True), seat(2)])
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        response = propose(client, ref)
    assert response.status_code == 409
    assert "website" in response.json()["error"]


def test_propose_rejects_an_unknown_ref(service):
    with client_for(service, Affluences()) as client:
        response = propose(client, f"{LIBRARY_ID}/{RESOURCE_TYPE}/999")
    assert response.status_code == 404


def test_propose_rejects_a_ref_it_does_not_understand(service):
    with client_for(service, Affluences()) as client:
        response = propose(client, "../../etc/passwd")
    assert response.status_code == 422
    assert set(response.json()) == {"error"}


@pytest.mark.parametrize(
    "email",
    ["not-an-address", "person@", "@example.com", "a b@example.com", "person@nodot"],
)
def test_propose_validates_the_email_as_an_address(service, email):
    with client_for(service, Affluences()) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        response = propose(client, ref, email=email)
    assert response.status_code == 422
    assert set(response.json()) == {"error"}
    # The address is never echoed back in an error message.
    assert email not in response.text


def test_reservation_tokens_never_leave_the_service(service, caplog):
    secret = SECRET

    def post(request):
        return httpx.Response(
            201,
            json={
                "success": "reservation_confirm_request_send",
                "auth_token": secret,
                "cancel_token": secret,
                "url": f"https://reservation.affluences.com/cancel/{secret}",
            },
        )

    affluences = Affluences(post=post)
    caplog.set_level(1)
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        plan_id = propose(client, ref).json()["plan_id"]
        response = client.post("/v1/confirm", json={"plan_id": plan_id})
    assert response.status_code == 200
    assert response.json()["status"] == "confirmation_requested"
    assert secret not in response.text
    assert secret not in caplog.text
    assert secret not in repr(response.json())


def test_an_email_is_never_logged(service, caplog):
    caplog.set_level(1)
    affluences = Affluences()
    with client_for(service, affluences) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        propose(client, ref, email="hidden@example.com")
        client.post("/v1/confirm", json={"plan_id": "x"})
    assert "hidden@example.com" not in caplog.text


def test_validation_errors_use_the_contract_error_shape(service):
    with client_for(service, Affluences()) as client:
        response = client.post("/v1/search", json={"date": DAY})
    assert response.status_code == 422
    assert set(response.json()) == {"error"}
    assert "duration_minutes" in response.json()["error"]


def test_an_unparseable_request_body_does_not_leak_it(service):
    with client_for(service, Affluences()) as client:
        response = client.post(
            "/v1/search",
            content=b"{not json",
            headers={"content-type": "application/json"},
        )
    assert response.status_code == 422
    assert set(response.json()) == {"error"}


def test_the_journal_is_sqlite_under_the_data_dir(service):
    with client_for(service, Affluences()) as client:
        ref = search(client).json()["candidates"][0]["ref"]
        plan_id = propose(client, ref).json()["plan_id"]
        client.post("/v1/confirm", json={"plan_id": plan_id})
    with sqlite3.connect(service / "confirmed.sqlite3") as db:
        rows = db.execute("SELECT plan_id FROM confirmed_plan").fetchall()
    assert rows == [(plan_id,)]
