# The Better Affluences

A Python CLI project for finding and booking rooms on Affluences in Padova.
Includes a keyboard-first terminal interface, a non-interactive CLI, and local
availability search. Booking is implemented: the terminal and the CLI submit a
confirmation request per stay after revalidating availability, and a headless
tool service exposes the same logic over HTTP. See [the CLI guide](docs/cli.md)
and [the tool service guide](docs/tool-service.md).

## Development

Requires Python 3.13 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run the-better-affluences --help
uv run ruff check .
uv run ruff format --check .
```

## Search and book from the command line

```sh
uv run the-better-affluences search --start "${DAY}T09:00" --duration 120 \
  --library "Beato Pellegrino" --format json > plans.json
uv run the-better-affluences book --plan-file plans.json --plan-id "$PLAN_ID"
```

Set `DAY` to a future date and `PLAN_ID` to the chosen result. The second
command previews only. Add `--submit` after reviewing the exact stays.
See the [non-interactive CLI guide](docs/cli.md) for all commands, caching,
exit codes, and the confirmation workflow.

## Terminal interface

```sh
uv run the-better-affluences
# Optional local storage and request-pool settings:
uv run the-better-affluences --data-dir .data --concurrency 8
```

Startup displays the banner for at least one second while loading library data.
Enter an email address and date, then press **Search rooms** to continue. The address is
saved in `.data/settings.sqlite3` (or the selected data directory) until replaced
or the file is deleted, and is prefilled on later launches. If loading is still
in progress, startup waits for it to finish. The email is not used by searches.
The default date is today before 22:00 Europe/Rome and tomorrow thereafter.
Startup loads whole-day availability; then specify start time, duration and optional
libraries. F2 opens date selection to change the date.
Searches, result filtering and sorting use parsed in-memory data without HTTP.

The footer shows the current shortcuts. Arrows or `j`/`k` navigate lists;
`1`–`7` select a date row; `d` opens custom date input. Enter continues or
searches; F5 also searches. F2 changes date, F3 selects libraries, `/` filters
results, `s` changes sort order, and Enter opens desk details. Esc goes back or
cancels loading. Ctrl+R refreshes the selected day, F1 opens help, and Ctrl+Q
quits. Letter shortcuts do not interfere with typing in inputs.

The search form shows a day overview on the right: each library's maximum
bookable desk time, the share of desks with 1h/2h/3h/4h windows, and free seat-time.
F6 focuses the overview and Enter opens exact counts. Metrics cover any start
that day; library selection scopes the totals. See [search statistics](docs/search-statistics.md)
for denominators, slot weighting and unknown-data handling.

The dark layout works at 80x24, with a details sidebar in wide terminals.
Network loads use up to eight pooled read requests, retry transient failures,
and reuse the existing cache. A failed fetch preserves the previous complete
snapshot. The error screen can explicitly load saved data; its freshness is
marked unknown. Ctrl+R bypasses cached responses for the selected date only.
Open a plan and use **Request bookings** followed by **Confirm requests**
to recheck and request the listed stays. Affluences may require confirmation by email.

Preview the packaged banner independently:

```sh
uv run python -m the_better_affluences.tui.banner
```

See [the TUI design and implementation notes](docs/tui-plan.md) for lifecycle,
cache, keyboard and verification details.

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

The batch importers issue sequential requests without artificial delays. The
terminal interface uses bounded asynchronous concurrency. Both paths share
scoped cache keys and TTLs; cache hits make no network request. Separate
processes do not coordinate request limits.

The importer logs discovery and saving and displays progress while fetching
reservation types. Use `uv run fetch_static_data --verbose` for per-page and
per-library debug logs. Logs and progress are written to standard error.

## Fetch availability and search locally

```sh
uv run fetch_availability --date 2026-12-02
uv run search_rooms --start "2026-12-02T09:00" --duration 120
uv run search_rooms --start "2026-12-02T09:00" --duration 480 --max-hops 1 --min-stay-duration 90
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
rules remain unsupported. Desk hopping is enabled by default, with one hop,
a 60-minute minimum stay (shorter for short requests), and gap limits of
0 minutes within a verified room and 30 minutes within a library or city.
Search includes both single-desk and hopping plans, with zero-hop plans always
ranked first. Hopping alternatives fill the remaining result slots.
Use `--hopping-scope off` to require one desk, or select `room-only`,
`library-only`, or `city-hopping`. Gaps reduce seated time within the fixed
window. All limits are editable in the TUI, with scored routes and booking
timelines. Strict room hops need verified room mappings; city walks are
estimated unless overridden. See [desk-hopping search](docs/search-hopping.md)
for parameters, local mappings, scoring and database performance checks.

Output is JSON with scored `itineraries`, legacy single-desk `matches`,
`limited`, and `failures`; logs and
progress go to stderr. Exit status 2 means incomplete matching, 1 means an error.

The fetcher accepts `--static-database PATH` and `--database PATH`; the search
accepts `--database PATH` for the availability database. Snapshots persist until
explicitly refreshed, and their fetch time is logged during search. Matches are
candidates; availability and eligibility must be rechecked before booking.
