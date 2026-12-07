import asyncio
import time
from datetime import date

import httpx
import pytest
from test_search import desk, parameters, room

from the_better_affluences.core.api.async_client import AsyncAffluencesClient
from the_better_affluences.core.api.client import AffluencesClient
from the_better_affluences.core.availability_data import AvailabilitySnapshot
from the_better_affluences.core.search import search_rooms
from the_better_affluences.tui.service import SearchService


def test_async_cache_reuses_sync_keys_and_force_refreshes_only_requested_date(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json=[desk().model_dump()])

    path = tmp_path / "cache.db"
    transport = httpx.MockTransport(handler)
    with AffluencesClient(path, transport=transport) as client:
        client.availability("site", 10, "2099-12-01")
        client.availability("site", 10, "2099-12-02")

    async def scenario():
        async with AsyncAffluencesClient(path, transport=transport) as client:
            assert await client.availability("site", 10, "2099-12-01")
            assert client.expires_at > time.time()
        assert len(calls) == 2
        async with AsyncAffluencesClient(
            path, transport=transport, force=True
        ) as client:
            await client.availability("site", 10, "2099-12-01")
        assert len(calls) == 3
        async with AsyncAffluencesClient(path, transport=transport) as client:
            await client.availability("site", 10, "2099-12-02")
        assert len(calls) == 3

    asyncio.run(scenario())


def test_concurrency_is_bounded_and_duplicate_requests_are_coalesced(tmp_path):
    async def scenario():
        gate = asyncio.Event()
        ready = asyncio.Event()
        active = 0
        peak = 0
        count = 0

        async def handler(request):
            nonlocal active, peak, count
            active += 1
            count += 1
            peak = max(peak, active)
            if active == 3:
                ready.set()
            await gate.wait()
            active -= 1
            return httpx.Response(200, json={"durations": [60]})

        async with AsyncAffluencesClient(
            tmp_path / "cache.db", transport=httpx.MockTransport(handler), concurrency=3
        ) as client:
            tasks = [
                asyncio.create_task(client.reservation_filters("site", i, "2099-12-01"))
                for i in [1, 1, 2, 3, 4]
            ]
            await asyncio.wait_for(ready.wait(), 2)
            assert active == peak == 3
            gate.set()
            await asyncio.gather(*tasks)
        assert count == 4
        assert peak == 3

    asyncio.run(scenario())


def test_load_day_is_complete_persisted_and_searched_without_network(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [60, 120]})
        return httpx.Response(200, json=[desk().model_dump()])

    async def scenario():
        service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
        progress = []
        day = await service.load_day([room()], date(2099, 12, 1), progress.append)
        assert len(calls) == 2
        assert day.durations == [60, 120]
        result = day.search(parameters(), set())
        assert len(result.matches) == 1
        assert day.search(parameters(), {"not-this-library"}).matches == []
        snapshot = AvailabilitySnapshot(tmp_path / "availability.sqlite3")
        try:
            expected = search_rooms(
                snapshot, snapshot.rooms("2099-12-01"), parameters()
            )
            assert result == expected
        finally:
            snapshot.close()
        assert (
            await service.load_day([room()], date(2099, 12, 1), progress.append) is day
        )
        assert len(calls) == 2
        assert progress

    asyncio.run(scenario())


def test_failed_refresh_preserves_snapshot_and_saved_data_is_explicitly_stale(tmp_path):
    broken = False

    def handler(request):
        if request.url.path.endswith("/filters"):
            return httpx.Response(200, json={"durations": [60]})
        return httpx.Response(200, json={} if broken else [desk().model_dump()])

    async def scenario():
        nonlocal broken
        service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
        original = await service.load_day([room()], date(2099, 12, 1), lambda _: None)
        broken = True
        with pytest.raises(ValueError):
            await service.load_day(
                [room()], date(2099, 12, 1), lambda _: None, force=True
            )
        saved = await service.saved_day(date(2099, 12, 1))
        assert saved.search(parameters(), set()) == original.search(parameters(), set())
        assert saved.stale

    asyncio.run(scenario())


def test_canceled_fetch_does_not_replace_day(tmp_path):
    async def scenario():
        entered = asyncio.Event()
        gate = asyncio.Event()

        async def handler(request):
            entered.set()
            await gate.wait()
            return httpx.Response(200, json={"durations": [60]})

        service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
        task = asyncio.create_task(
            service.load_day([room()], date(2099, 12, 1), lambda _: None)
        )
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not (tmp_path / "availability.sqlite3").exists()

    asyncio.run(scenario())


def test_static_discovery_paginates_and_saves_bookable_types(tmp_path):
    from the_better_affluences.core.static_data import STUDY_ROOM_IMAGE

    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/infos"):
            return httpx.Response(
                200,
                json={
                    "types": [{**room().room.model_dump(), "image": STUDY_ROOM_IMAGE}]
                },
            )
        import json

        page = json.loads(request.content)["page"]
        library = room().library.model_dump(mode="json")
        library["status"] = [{"state": "booking_available"}]
        return httpx.Response(
            200,
            json={
                "data": {
                    "page": page,
                    "max_size": 1,
                    "results": [library] if page == 0 else [],
                }
            },
        )

    async def scenario():
        service = SearchService(tmp_path, transport=httpx.MockTransport(handler))
        rooms = await service.load_static(lambda _: None)
        assert len(rooms) == 1
        assert len(calls) == 3
        assert await service.saved_static() == rooms
        assert await service.load_static(lambda _: None) == rooms
        assert len(calls) == 3

    asyncio.run(scenario())


def test_transient_reads_retry_with_backoff_and_honor_retry_after(tmp_path):
    async def scenario():
        statuses = iter([429, 503, 200])
        delays = []
        calls = []

        async def pause(delay):
            delays.append(delay)

        def handler(request):
            calls.append(request)
            status = next(statuses)
            return httpx.Response(
                status, json={"durations": [60]}, headers={"Retry-After": "1"}
            )

        async with AsyncAffluencesClient(
            tmp_path / "cache.db", transport=httpx.MockTransport(handler), sleep=pause
        ) as client:
            assert await client.reservation_filters("site", 10, "2099-12-01") == {
                "durations": [60]
            }
        assert len(calls) == 3
        assert delays == [1, 0.5]

    asyncio.run(scenario())


def test_cache_reuse_preserves_original_response_age(tmp_path, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 100.0)

    async def scenario():
        path = tmp_path / "cache.db"
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=[]))
        async with AsyncAffluencesClient(path, transport=transport) as client:
            await client.availability("site", 10, "2099-12-01")
            assert client.expires_at == 1900
        monkeypatch.setattr("time.time", lambda: 200.0)
        async with AsyncAffluencesClient(path, transport=transport) as client:
            await client.availability("site", 10, "2099-12-01")
            assert client.expires_at == 1900
            assert client.fetched_at.timestamp() == 100

    asyncio.run(scenario())


def test_search_settings_round_trip_without_affecting_email(tmp_path):
    async def scenario():
        service = SearchService(data_dir=tmp_path)
        await service.save_email("person@example.org")
        settings = {
            "scope": "room-only",
            "draft": {"max-hops": "2", "min-stay": ""},
            "libraries": ["library-a", "library-b"],
        }
        await service.save_search_settings(settings)
        assert await SearchService(data_dir=tmp_path).load_search_settings() == settings
        assert await service.load_email() == "person@example.org"

    asyncio.run(scenario())


def stay_outcome(status, **kwargs):
    from the_better_affluences.core.booking import StayOutcome

    return StayOutcome(status=status, **kwargs)


def test_booking_dialog_keeps_its_own_wording_for_each_contract_status(tmp_path):
    """core.booking reports contract statuses; the dialog renders prose."""
    from the_better_affluences.core.booking import (
        REJECTED,
        REQUIRES_ADDITIONAL_INFORMATION,
        UNAVAILABLE,
        UNKNOWN,
    )
    from the_better_affluences.tui.service import describe

    assert (
        describe(
            stay_outcome(UNAVAILABLE, phase="preflight", error_type="ConnectError")
        )
        == "preflight failed: ConnectError"
    )
    assert describe(stay_outcome(UNAVAILABLE)) == "unavailable"
    assert describe(stay_outcome(REQUIRES_ADDITIONAL_INFORMATION)) == (
        "requires additional information; use the website"
    )
    assert describe(stay_outcome(REJECTED, status_code=400)) == "rejected (HTTP 400)"
    assert describe(stay_outcome(UNKNOWN, status_code=503)) == (
        "unknown outcome; check your email before retrying"
    )
    assert describe(stay_outcome(UNKNOWN)) == (
        "unknown response; check your email before retrying"
    )


def test_a_requested_or_already_started_stay_keeps_its_dialog_wording():
    """Success and a passed start time are prose, never the contract id."""
    from the_better_affluences.core.booking import (
        CONFIRMATION_REQUESTED,
        NOT_SUBMITTED,
        START_PASSED,
    )
    from the_better_affluences.tui.service import describe

    assert describe(stay_outcome(CONFIRMATION_REQUESTED)) == "confirmation requested"
    assert describe(stay_outcome(NOT_SUBMITTED)) == "not submitted"
    assert describe(stay_outcome(START_PASSED)) == "start time has passed"
