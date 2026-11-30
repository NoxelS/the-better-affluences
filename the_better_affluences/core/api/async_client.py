"""Pooled read-only requests sharing the batch CLI's cache keys and TTLs."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from urllib.parse import quote

import httpx

from .cache import SQLiteCache, cache_key
from .client import API, RESERVATION_API, AffluencesClient


class AsyncAffluencesClient:
    """Own SQLite on one store thread; never block Textual with HTTP or SQL."""

    def __init__(
        self,
        cache_path,
        *,
        transport=None,
        concurrency=8,
        force=False,
        language="it",
        timeout=10.0,
        sleep=asyncio.sleep,
    ):
        if concurrency < 1:
            raise ValueError("Concurrency must be positive")
        self.path = cache_path
        self.force = force
        self.sleep = sleep
        self.scope = {"language": language, "api": API, "reservation": RESERVATION_API}
        self.http = httpx.AsyncClient(
            headers={
                "x-service-name": "website",
                "User-Agent": "website-ssr",
                "Accept-Language": language,
            },
            timeout=timeout,
            transport=transport,
            limits=httpx.Limits(
                max_connections=concurrency, max_keepalive_connections=concurrency
            ),
        )
        self.semaphore = asyncio.Semaphore(concurrency)
        self.store = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="affluences-cache"
        )
        self.pending = {}
        self.tasks = {}
        self.expires_at = float("inf")
        self.source_at = time.time()

    @property
    def fetched_at(self):
        return datetime.fromtimestamp(self.source_at, UTC)

    async def _sql(self, function, *args):
        return await asyncio.get_running_loop().run_in_executor(
            self.store, partial(function, *args)
        )

    async def __aenter__(self):
        try:

            def open_store():
                self.cache = SQLiteCache(self.path)

            await self._sql(open_store)
        except BaseException:

            async def close_failed_store():
                await self.http.aclose()
                await self._sql(
                    lambda: self.cache.close() if hasattr(self, "cache") else None
                )
                self.store.shutdown(wait=False)

            await asyncio.shield(close_failed_store())
            raise
        return self

    async def __aexit__(self, *exc):
        async def close():
            try:
                for task in self.tasks.values():
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*self.tasks.values(), return_exceptions=True)
                await self.http.aclose()
                if exc[0] is None:
                    await self._sql(self.cache.set_entries, self.pending)
            finally:
                await self._sql(self.cache.close)
                self.store.shutdown(wait=False)

        await asyncio.shield(close())

    async def _cached(self, name, args, method, url, **kwargs):
        cached_method = getattr(AffluencesClient, name)
        ttl = cached_method.cache_ttl
        function = cached_method.__wrapped__
        key = cache_key(function, self.scope, *args)
        if key not in self.tasks:
            self.tasks[key] = asyncio.create_task(
                self._read(key, ttl, method, url, **kwargs)
            )
        return await self.tasks[key]

    async def _read(self, key, ttl, method, url, **kwargs):
        entry = None if self.force else await self._sql(self.cache.get_entry, key)
        if entry is None:
            for attempt in range(3):
                try:
                    async with self.semaphore:
                        response = await self.http.request(method, url, **kwargs)
                    response.raise_for_status()
                    value = await asyncio.to_thread(response.json)
                    break
                except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                    status = (
                        exc.response.status_code
                        if isinstance(exc, httpx.HTTPStatusError)
                        else None
                    )
                    if attempt == 2 or (
                        status is not None and status not in {429, 502, 503, 504}
                    ):
                        raise
                    delay = 0.25 * 2**attempt
                    if status == 429:
                        retry_after = exc.response.headers.get("Retry-After", "")
                        try:
                            delay = max(delay, float(retry_after))
                        except ValueError:
                            pass
                    if delay > 30:
                        raise
                    await self.sleep(delay)
            expires = time.time() + ttl
            self.pending[key] = (value, expires)
        else:
            value, expires = entry
        self.expires_at = min(self.expires_at, expires)
        self.source_at = min(self.source_at, expires - ttl)
        return value

    async def search_sites(self, filters=None):
        return await self._cached(
            "search_sites",
            (filters,),
            "POST",
            f"{API}/app/v3/sites",
            json=filters or {},
        )

    async def reservation_info(self, site_id):
        return await self._cached(
            "reservation_info",
            (site_id,),
            "GET",
            f"{RESERVATION_API}/api/sites/{quote(site_id, safe='')}/infos",
        )

    async def reservation_filters(self, site_id, type_id, date):
        return await self._cached(
            "reservation_filters",
            (site_id, type_id, date),
            "GET",
            f"{RESERVATION_API}/api/sites/{quote(site_id, safe='')}/types/{type_id}/filters",
            params={"date": date},
        )

    async def availability(self, site_id, type_id, date, start_hour=None):
        params = {"date": date, "type": type_id}
        if start_hour is not None:
            params["start_hour"] = start_hour
        return await self._cached(
            "availability",
            (site_id, type_id, date, start_hour),
            "GET",
            f"{RESERVATION_API}/api/resources/{quote(site_id, safe='')}/available",
            params=params,
        )
