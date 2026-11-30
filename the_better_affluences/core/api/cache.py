"""Persistent, expiring cache for JSON API responses."""

import functools
import hashlib
import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")


class SQLiteCache:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            self.path = str(Path(self.path).expanduser())
        self._connection = sqlite3.connect(self.path)
        self._connection.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, "
            "expires_at REAL NOT NULL, value TEXT NOT NULL)"
        )
        self._connection.commit()

    def get(self, key: str) -> tuple[bool, Any]:
        row = self._connection.execute(
            "SELECT value, expires_at FROM cache WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return False, None
        if row[1] <= time.time():
            self._connection.execute("DELETE FROM cache WHERE key = ?", (key,))
            self._connection.commit()
            return False, None
        return True, json.loads(row[0])

    def set(self, key: str, value: Any, ttl: float) -> None:
        self._connection.execute(
            "INSERT OR REPLACE INTO cache (key, expires_at, value) VALUES (?, ?, ?)",
            (key, time.time() + ttl, json.dumps(value, ensure_ascii=False)),
        )
        self._connection.commit()

    def close(self) -> None:
        self._connection.close()


def cached_result(ttl: float) -> Callable[[Callable[P, T]], Callable[P, T]]:
    """Cache a client's JSON result for ``ttl`` seconds; errors are never cached."""
    if ttl <= 0:
        raise ValueError("ttl must be positive")

    def decorate(function: Callable[P, T]) -> Callable[P, T]:
        @functools.wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            client = args[0]
            # Bind defaults so positional and keyword calls share a cache entry.
            import inspect

            bound = inspect.signature(function).bind(*args, **kwargs)
            bound.apply_defaults()
            parameters = dict(bound.arguments)
            parameters.pop(next(iter(parameters)))
            payload = json.dumps(
                [
                    function.__module__,
                    function.__qualname__,
                    client.cache_scope,
                    parameters,
                ],
                sort_keys=True,
                separators=(",", ":"),
            )
            key = hashlib.sha256(payload.encode()).hexdigest()
            found, value = client.cache.get(key)
            if found:
                return value
            result = function(*args, **kwargs)
            client.cache.set(key, result, ttl)
            return result

        return wrapper

    return decorate
