import httpx
import pytest

from the_better_affluences.core.api import AffluencesClient, SQLiteCache


def test_cache_expiry_and_null(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(
        "the_better_affluences.core.api.cache.time.time", lambda: now[0]
    )
    cache = SQLiteCache(tmp_path / "cache.db")
    cache.set("key", None, 10)
    assert cache.get("key") == (True, None)
    now[0] = 110
    assert cache.get("key") == (False, None)
    cache.close()


def test_requests_are_cached_and_scoped(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"count": len(calls)})

    path = tmp_path / "cache.db"
    with AffluencesClient(path, transport=httpx.MockTransport(handler)) as client:
        assert client.availability("abc", 123, "2026-12-01") == {"count": 1}
        assert client.availability(site_id="abc", type_id=123, date="2026-12-01") == {
            "count": 1
        }
        client.availability("abc", 123, "2026-12-01", "09:00")
        assert calls[-1].url.params["start_hour"] == "09:00"
        client.search_sites({"page": 0, "playlist_id": 152})
        client.search_sites({"playlist_id": 152, "page": 0})
        assert len(calls) == 3
    with AffluencesClient(path, transport=httpx.MockTransport(handler)) as client:
        assert client.availability("abc", 123, "2026-12-01") == {"count": 1}
    with AffluencesClient(
        path, language="en", transport=httpx.MockTransport(handler)
    ) as client:
        client.availability("abc", 123, "2026-12-01")
    assert len(calls) == 4


def test_failures_and_reservations_are_not_cached(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/infos"):
            return httpx.Response(500)
        return httpx.Response(201, json={"token": "secret"})

    with AffluencesClient(
        tmp_path / "cache.db", transport=httpx.MockTransport(handler)
    ) as client:
        for _ in range(2):
            with pytest.raises(httpx.HTTPStatusError):
                client.reservation_info("abc")
        for _ in range(2):
            client.reserve(123, {"email": "example@example.com"})
        assert len(calls) == 4
        assert (
            client.cache._connection.execute("SELECT count(*) FROM cache").fetchone()[0]
            == 0
        )


def test_delay_applies_to_requests_but_not_cache_hits(tmp_path, monkeypatch):
    delays = []
    bounds = []
    monkeypatch.setattr(
        "the_better_affluences.core.api.client.random.uniform",
        lambda lower, upper: bounds.append((lower, upper)) or 0.6,
    )
    monkeypatch.setattr(
        "the_better_affluences.core.api.client.time.sleep", delays.append
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    with AffluencesClient(tmp_path / "cache.db", transport=transport) as client:
        client.playlist(152)
        client.playlist(152)
        client.reserve(1, {})
    assert bounds == [(0.5, 0.7), (0.5, 0.7)]
    assert delays == [0.6, 0.6]


def test_reservation_filters_include_date_in_request_and_cache_key(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "the_better_affluences.core.api.client.time.sleep", lambda _: None
    )
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"durations": [30, 60]})

    with AffluencesClient(
        tmp_path / "cache.db", transport=httpx.MockTransport(handler)
    ) as client:
        client.reservation_filters("site", 470, "2099-12-01")
        client.reservation_filters("site", 470, "2099-12-01")
        client.reservation_filters("site", 470, "2099-12-02")
    assert len(requests) == 2
    assert all("day" not in request.url.params for request in requests)
    assert [request.url.params["date"] for request in requests] == [
        "2099-12-01",
        "2099-12-02",
    ]
