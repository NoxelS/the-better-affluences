# The Better Affluences

A Python CLI project for finding and booking rooms on Affluences in Padova.
Room search and booking are not implemented yet.

## Development

Requires Python 3.13 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run the-better-affluences --help
uv run ruff check .
uv run ruff format --check .
```

## API client

The synchronous client uses HTTPX and Python's built-in SQLite support. It
implements the endpoints observed in [API-REPORT.md](API-REPORT.md); these are
undocumented and may change. Responses are returned as decoded JSON, and HTTP
errors raise `httpx.HTTPStatusError`.

```python
from the_better_affluences.core.api import AffluencesClient

with AffluencesClient() as client:
    playlist = client.playlist(152)
    sites = client.search_sites({"playlist_id": 152, "page": 0})
    availability = client.availability("site-uuid", 1059, "2026-12-01")
```

Read requests and read-only search POSTs are cached in SQLite, by default at
`.data/cache.sqlite3`. Each method's `cached_result`
decorator sets its TTL in seconds; reservation filters and availability are cached for 30 minutes and
can change in the meantime. Pass `cache_path` to choose another database.
Reservation submissions are never cached: they create confirmation requests
and may return secret tokens. Email confirmation and cancellation are not
implemented. The client does not automatically paginate site searches.

Run tests with `uv run pytest`.

## Fetch static data

Run `uv run fetch_static_data` to fetch every page of playlist 152, then the
reservation types for each site whose status contains `booking_available`.
The snapshot is saved to `.data/static.sqlite3`; `--database PATH` changes the
snapshot location. The existing snapshot is replaced only after all responses
have been fetched and validated. Cached API responses can be reused until their
TTLs expire. Delete `.data/cache.sqlite3` to force fresh requests.

`libraries` contains the complete search result JSON and reservation info;
`rooms` contains types whose image is `carrel.png`, linked by library ID. These
are potentially bookable reservation types, not confirmed individual rooms or
current availability. Playlist 152 includes locations outside Padova. Both
databases in `.data/` are local and ignored by Git.

Every outbound API request waits for a uniformly random 500–700 ms first.
Cache hits make no request and incur no delay. Requests are sequential within
the importer; this is a conservative pacing choice, not a measured model of
human browsing, and separate processes are not coordinated.

The importer logs discovery and saving and displays progress while fetching
reservation types. Use `uv run fetch_static_data --verbose` for per-page and
per-library debug logs. Logs and progress are written to standard error.

## Fetch availability and search locally

```sh
uv run fetch_availability --date 2026-12-02
uv run search_rooms --start "2026-12-02T09:00" --duration 120
```

Run `fetch_static_data` first. The availability fetcher requests each stored room
type for the whole date, without start-time or duration filters. It saves every
returned desk and slot, including full/unavailable slots, to
`.data/availability.sqlite3`. Tables include `availability_days` (fetch time),
`availability_rooms` (room metadata and booking filters), `desks`, and `slots`.
Raw JSON is retained alongside indexed fields. A successful fetch replaces only
that day's snapshot; failed fetches preserve the previous snapshot. Other days
remain stored. Fetching uses the existing 30-minute API cache.

Both scripts display progress. `search_rooms` reads only the availability
snapshot and makes no network requests. Start times without an offset use
Europe/Rome; duration is in minutes, and `--people` defaults to 1. Groups larger
than 1, cross-midnight intervals, daylight-saving transitions, and static-slot
rules remain unsupported. Output is JSON with `matches` and `failures`; logs and
progress go to stderr. Exit status 2 means incomplete matching, 1 means an error.

The fetcher accepts `--static-database PATH` and `--database PATH`; the search
accepts `--database PATH` for the availability database. Snapshots persist until
explicitly refreshed, and their fetch time is logged during search. Matches are
candidates; availability and eligibility must be rechecked before booking.
