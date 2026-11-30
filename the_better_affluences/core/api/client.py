"""Client for the public endpoints observed in API-REPORT.md.

The API is undocumented; response shapes and endpoint behavior may change.
"""

from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

import httpx

from .cache import SQLiteCache, cached_result

API = "https://api.affluences.com"
RESERVATION_API = "https://reservation.affluences.com"


class AffluencesClient:
    def __init__(
        self,
        cache_path: str | Path = ".data/cache.sqlite3",
        *,
        language: str = "it",
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.cache = SQLiteCache(cache_path)
        self.cache_scope = {
            "language": language,
            "api": API,
            "reservation": RESERVATION_API,
        }
        self.http = httpx.Client(
            headers={
                "x-service-name": "website",
                "User-Agent": "website-ssr",
                "Accept-Language": language,
            },
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self.http.close()
        self.cache.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        # Bound request rate independently of the response time. Cache hits do
        # not reach this method and therefore do not incur a delay.
        # time.sleep(random.uniform(0.5, 0.7))
        response = self.http.request(method, url, **kwargs)
        response.raise_for_status()
        return response.json()

    @cached_result(ttl=86400)
    def playlist(self, playlist_id: int) -> Any:
        return self._request("GET", f"{API}/app/v3/sites/playlists/{playlist_id}")

    @cached_result(ttl=3600)
    def search_sites(self, filters: dict[str, Any] | None = None) -> Any:
        """Search with the website's JSON fields; request pages are zero-based."""
        return self._request("POST", f"{API}/app/v3/sites", json=filters or {})

    @cached_result(ttl=86400)
    def search_filters(self) -> Any:
        return self._request("POST", f"{API}/app/v3/sites/filters", json={})

    @cached_result(ttl=3600)
    def search_suggestions(self, query: str) -> Any:
        return self._request("GET", f"{API}/app/v3/sites/search", params={"q": query})

    @cached_result(ttl=3600)
    def map_sites(self, filters: dict[str, Any] | None = None) -> Any:
        return self._request("POST", f"{API}/app/v3/sites/map", json=filters or {})

    @cached_result(ttl=86400)
    def site_v3(self, slug: str) -> Any:
        return self._request("GET", f"{API}/app/v3/sites/{quote(slug, safe='')}")

    def _site_v4(self, slug: str, suffix: str = "", **kwargs: Any) -> Any:
        return self._request(
            "GET", f"{API}/app/v4/sites/{quote(slug, safe='')}{suffix}", **kwargs
        )

    @cached_result(ttl=86400)
    def site(self, slug: str) -> Any:
        return self._site_v4(slug)

    @cached_result(ttl=86400)
    def site_details(self, slug: str) -> Any:
        return self._site_v4(slug, "/details")

    @cached_result(ttl=60)
    def site_live_data(self, slug: str) -> Any:
        return self._site_v4(slug, "/live-data")

    @cached_result(ttl=3600)
    def site_timetables(self, slug: str, week_offset: int = 0) -> Any:
        return self._site_v4(slug, "/timetables", params={"weekOffset": week_offset})

    @cached_result(ttl=3600)
    def site_events(self, slug: str) -> Any:
        return self._site_v4(slug, "/events")

    @cached_result(ttl=86400)
    def site_children(self, slug: str) -> Any:
        return self._site_v4(slug, "/children")

    @cached_result(ttl=86400)
    def site_similar(self, slug: str) -> Any:
        return self._site_v4(slug, "/similar")

    @cached_result(ttl=3600)
    def reservation_info(self, site_id: str) -> Any:
        return self._request(
            "GET", f"{RESERVATION_API}/api/sites/{quote(site_id, safe='')}/infos"
        )

    @cached_result(ttl=1800)
    def reservation_filters(self, site_id: str, type_id: int, date: str) -> Any:
        return self._request(
            "GET",
            f"{RESERVATION_API}/api/sites/{quote(site_id, safe='')}/types/{type_id}/filters",
            params={"date": date},
        )

    @cached_result(ttl=1800)
    def availability(
        self, site_id: str, type_id: int, date: str, start_hour: str | None = None
    ) -> Any:
        params: dict[str, Any] = {"date": date, "type": type_id}
        if start_hour is not None:
            params["start_hour"] = start_hour
        return self._request(
            "GET",
            f"{RESERVATION_API}/api/resources/{quote(site_id, safe='')}/available",
            params=params,
        )

    def reserve(self, resource_id: int, payload: dict[str, Any]) -> Any:
        """Submit a confirmation request. This changes state and is never cached.

        The response can contain secret tokens; callers must protect them.
        """
        return self._request(
            "POST", f"{RESERVATION_API}/api/reserve/{resource_id}", json=payload
        )
