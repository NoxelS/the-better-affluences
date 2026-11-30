# Search TUI plan

Status: implemented first version. Textual 8.2.8 is declared in `pyproject.toml`
and locked in `uv.lock`. This document retains the design and acceptance targets;
the notes below distinguish current behavior from further optimization.

## Implementation notes

The second feature adds the search form's right-hand library overview. Its
metrics and performance contract are documented in [search-statistics.md](search-statistics.md).
Desk hopping, scoring, the expanded search form and itinerary results are now
implemented; their current contract and verification are documented in
[search-hopping.md](search-hopping.md). The first-version notes below retain
the earlier single-desk baseline.

- Run `uv run the-better-affluences`; `--data-dir` selects storage and
  `--concurrency` sets the positive request ceiling (default 8).
- The temporary `.ascii.logo` was moved into `tui/banner.py` at the user's request.
  It is a packaged ANSI literal with a standalone preview entry point. No runtime
  eval, executable asset loading, or working-directory dependency is involved.
- Screens live together in `tui/app.py`; styling is packaged in `tui/theme.py`.
  `tui/service.py` owns loading and a three-entry parsed-day cache. Existing
  matching and atomic snapshot code is reused. Pydantic returns already-validated
  model instances without reparsing them during search.
- Async reads share the synchronous client's cache keys and decorator TTL metadata.
  SQLite cache work runs on a dedicated thread per load; JSON/desk parsing and
  snapshot writes run off the UI loop. Progress updates are capped at 10 Hz.
- Help may remain open during work: navigation is deferred until the underlying
  screen resumes. Generation checks discard canceled/obsolete completions.
- Cache-source age and earliest expiry govern in-session freshness. Explicit saved
  snapshot fallback is conservatively marked unknown/stale because the existing
  on-disk snapshot format retains import time, not response freshness metadata.
- A short SQLite write already running when cancellation arrives may finish
  atomically; the canceled operation cannot update the active UI. Network
  cancellation before persistence leaves the old snapshot intact.
- Further performance work: persistent freshness manifests, adaptive reduction of
  the concurrency ceiling on throttling, and cross-machine latency measurements.
  The client currently retries 429/502/503/504 and transport errors at most twice;
  numeric Retry-After up to 30 seconds is honored. All concurrency benchmarks
  should be treated as workload-dependent, not a remote API latency guarantee.
- Baseline pacing tests referenced imports already removed from the synchronous
  client. They now verify the existing unpaced behavior and cache request counts;
  the underlying date/cache/reservation assertions remain covered.

## Goal and scope

A keyboard-first Textual application: startup logo -> date -> availability
loading -> search parameters -> results. Optimize time to a usable result,
keystrokes, and redraw cost. Use a dark, dense, old-school terminal style.

Launch with `uv run the-better-affluences` or
`uv run python -m the_better_affluences`. Preserve `--help` and the existing
fetch/search scripts. The first release searches one person's exact interval;
reservation submission is outside this feature.

## Verification of the first implementation

- 46 tests pass, including keyboard-only navigation, both startup timing gates,
  date boundaries, cancellation and late completions, cache parity/age, retries,
  failure recovery, library filtering and 80x24 primary-action visibility.
- Ruff lint and formatting checks pass. An offline source distribution and wheel
  build succeed; banner/TUI imports and the headless date/search flow were checked
  from the wheel without relying on the repository as the working directory.
- A synthetic 100-room / 10,000-desk snapshot matched a 60-minute interval in
  59.1 ms median, 66.6 ms maximum across 10 runs on the development machine.
  This measures matching only, not UI paint or remote API latency.
- Screen exports were checked at 80x24, 120x40 and after resizing. Tests and
  screenshots use fake responses; no live availability was fetched for verification.

## Existing behavior and implications

- The entry point currently parses arguments but starts no interface.
- Static discovery and persistence are `fetch_records` / `save_records` in
  `core/static_data.py`; `load_rooms` supplies stable ordering.
- `fetch_day` in `core/availability_data.py` atomically saves complete daily
  snapshots. `AvailabilitySnapshot` supplies an offline search provider.
- `core/search.py` already validates requests and separates failed checks from
  no matches. Reuse its interval and desk-matching rules.
- The current local snapshot has 29 libraries and 97 reservation types. A cold
  date fetch needs up to 194 filters/availability calls. Sequential network
  latency is the main loading bottleneck.
- HTTPX and SQLite access are synchronous. SQLite connections belong to their
  creating thread. Moving an already-created client into a worker is invalid.
- API caching uses one-hour static search/reservation-info TTLs and 30-minute
  availability/filter TTLs. Saved snapshots themselves never expire today.
- README describes 500–700 ms request pacing, but the sleep in the client is
  commented out. Reconcile this documentation during implementation; do not
  silently introduce or remove pacing as part of the interface.
- The original temporary logo was 18 rows by 115 columns, encoded as Python
  print statements containing ANSI colors. It now lives in `tui/banner.py`.

## Screen flow and state

```text
BOOT (logo + static fetch; at least 1 s)
  -> DATE (seven choices + custom input)
  -> LOAD AVAILABILITY (selected date)
  -> SEARCH (start, duration, optional library scope)
  -> RESULTS (matching room types + desk details)

RESULTS --Esc--> SEARCH --Esc--> DATE
LOAD AVAILABILITY --Esc--> DATE
SEARCH / RESULTS --F2--> DATE
```

Keep selected date, form draft, last submitted parameters, result cursor,
scroll position, and accepted snapshots at app level. Back navigation preserves
state and makes no network requests. Returning to the date screen preserves
its selection; calculate the default only on initial entry. Rebuild the date
list if the Rome calendar day changes, retaining any valid selected date.

A date-specific load has a generation ID. Canceling, retrying, or changing the
date invalidates its generation. Late completions cannot navigate or replace
active state. Do not retain loading screens on the back stack.

## 1. Startup

- Render the logo immediately, then fetch static data in the background using
  the existing cache and atomic snapshot behavior.
- Start a monotonic one-second timer after the first logo paint. Transition
  when BOTH the timer and static fetch/validation succeed. A 200 ms fetch takes
  about 1 s overall; a 3 s fetch takes about 3 s, not 4 s.
- Show a compact status line: discovery, libraries fetched N/M, saving. Use an
  indeterminate indicator only while the total is unknown. No fake percentage.
- On error, retain the previous snapshot and show Retry / Use saved data if
  valid / Quit. Saved-data fallback is explicit and labeled with its age;
  errors can be shown immediately without waiting for the timer.
- Convert only the literal print-string payloads into a packaged ANSI text
  asset during development; never execute the logo file at runtime. Render
  with Rich ANSI parsing and load via package resources, independent of cwd.
- Use the full logo when width >= 115 and height leaves room for status/footer;
  otherwise show a compact wordmark. Never wrap or crop the artwork.

## 2. Date selection

- Exactly seven dated rows: today through today + 6, plus a custom-date field.
  Each row shows number, weekday, ISO date, and Today/Tomorrow where applicable.
- Use Europe/Rome, matching existing search behavior, regardless of terminal
  timezone. Before 22:00 select today; at 22:00 and later select tomorrow.
  The cutoff changes the default only; today remains selectable until midnight.
- Focus the selected row. Up/Down or j/k navigate; 1–7 select a row; Enter
  confirms. Number keys do not trigger requests until Enter.
- `d` or Tab focuses the custom input. Accept strict `YYYY-MM-DD`; reject
  invalid calendar dates and past dates inline. Custom dates can be beyond
  seven days; server booking horizons are reported after fetching.
- Enter on a valid custom date confirms directly; errors retain focus and the
  entered value. Recheck that the date is not past when confirming.
- Do not prefetch on cursor movement: selection is cheap, Enter commits.

## 3. Availability loading

- Paint the loading screen before starting work. Fetch the entire selected day
  once, independently of time/duration. Show date, completed room types / total,
  elapsed time, and Cancel. No minimum duration or transition animation.
- Reuse a complete, unexpired accepted snapshot. On an in-session cache hit,
  proceed as soon as ready; do not add a delay to make loading visible.
- On failure, preserve the previous complete snapshot. Offer Retry, Back, and
  Use saved data only when that date has a valid prior snapshot, labeled stale
  if expired. Never treat a partial fetch as a complete day.
- Distinguish zero configured room types, a successful day with no available
  desks, and a failed fetch. All three need different messages.
- Esc cancels pending requests, prevents publication, and returns to dates.
  Finish or roll back any already-running short database transaction safely.

## 4. Search form

Focus Start first. Use a compact form with persistent date and freshness labels.

- Start: editable `HH:MM` in Europe/Rome, minute precision. For today, default
  to the next strictly future quarter hour; future dates default to 09:00.
  If rounding would reach tomorrow, leave the field requiring input and offer
  Change date rather than silently changing the selected day.
- Duration: searchable list of the union of durations advertised by the loaded
  room types, expressed in minutes with readable hour labels. Prefer 120 min
  when supported, otherwise the smallest supported duration. Different rooms
  may support different values; let the matcher exclude unsupported ones.
- Libraries: default All; optional searchable multi-select with Space toggles.
  An empty selection means All, avoiding an accidental zero-library search.
- People: display `1 person` as a fixed summary, matching current limitations.
- Show the calculated end time while editing. Validate on submit with existing
  `SearchParameters` and interval rules: future start, positive duration,
  no cross-midnight or unsupported daylight-saving interval. Put errors beside
  the relevant field and focus the first invalid input.
- Enter submits from ordinary fields; in an open picker it accepts its current
  choice first. F5 submits from anywhere. No dedicated submit-button tab stop
  is necessary, but retain a clickable Search action for mouse users.
- Search uses only the accepted in-memory daily data. If computation is slow,
  show an inline busy status while preserving the form; no artificial wait.
- Revalidate against the current clock on every submit, including after a long
  loading operation. Preserve valid drafts when changing dates.

## 5. Results

```text
 THE BETTER AFFLUENCES / RESULTS             2026-12-01  Europe/Rome
 09:00-11:00 | 1 person | 12 room types | 38 desks | data 2 min old
 +---------------------------+------------------+-------+
 | Library                   | Room type        | Desks |
 | > Example Library         | Study carrels    |     4 |
 |   Another Library         | Quiet room       |     2 |
 +---------------------------+------------------+-------+
 [ Selected room: desk names, interval, restrictions, snapshot age ]
 Enter Details  / Filter  s Sort  e Edit  F2 Date  Ctrl+R Refresh
```

- One table row per matching library/reservation type, with matching desk count.
  Reuse one DataTable; use stable identity keys and batch row updates.
- Default order: library name, room description, IDs as stable tie breakers.
  `s` cycles Library / Available desk count, retaining selection where possible.
- Up/Down and j/k move; PageUp/PageDown and Home/End jump. Enter opens details
  for the selected room type, listing matching desk names and useful metadata.
- `/` focuses a local case-insensitive library/room filter. Filtering, sorting,
  selection, and details require zero HTTP or repeated snapshot SQL reads.
- `e` or Esc returns to the preserved form. F2 changes date. Ctrl+R forces a
  new fetch for this date and reruns the last submitted search, after validation.
- Show no matches as an ordinary result with Edit / Change date / Refresh.
  A result with failures instead shows `Incomplete: N room types could not be
  checked` and exposes failure details. Do not imply exhaustive no availability.
- Mark all results as candidates requiring recheck before reservation. Include
  freshness in the status row; opening details never submits a reservation.

## Keyboard and appearance

Global bindings: F1 Help; Ctrl+Q Quit. Esc closes an open picker/help/details
before acting on the underlying screen. Ctrl+R refresh is available only in
Search/Results; F2 changes date there; F5 submits only in Search.

Dock a context-sensitive shortcut footer to the bottom. Show only actions that
work now. The help overlay lists every binding. Single-letter commands apply
only outside text inputs; typing j, k, d, e, s, q, or / into an input must work
normally. Tab / Shift+Tab traverse interactive controls. Preserve terminal text
editing keys; avoid Ctrl+S/Ctrl+Z/Ctrl+C bindings and multi-key command sequences.

Use a near-black navy background (#0B0F14), dark panels (#111923), cool white
text (#D7E0EA), muted secondary text (#8493A5), blue accents (#5B8CFF), cyan
focus (#56D4DD), amber warnings (#E5B567), and red errors (#F07178). Borders are
square and thin; focused rows use inverse/high-contrast selection plus a text
marker. No rounded cards, gradients, shadows, blinking, sound, or fades.

Keep a one-line header with screen, date and timezone. Design for 80x24; at
120+ columns show results and details side by side, otherwise details open as
an overlay. Under 80 columns, collapse optional columns while keeping primary
controls usable and footer compact. Very small terminals show a resize hint
with working quit/back controls. Test 16-color and monochrome legibility;
status must not rely on color alone.

## Execution and performance design

The problem is network latency plus repeated parsing, rather than terminal
animation. With 97 room types, 194 sequential cold requests accumulate latency.
Load independent requests concurrently, then search a parsed local snapshot.

1. Keep Textual handlers limited to state updates and dispatch. Use its Worker
   API for load/search work. Async HTTP stays asynchronous; SQLite batches and
   CPU-heavy parsing/matching run off the UI event loop. Workers report typed
   progress/results; UI mutation happens on the app thread.
2. Add an async read-only client/service using one pooled `httpx.AsyncClient`.
   Share request construction, cache-key rules, TTLs and response validation
   with the synchronous client; preserve existing CLI contracts. Start with a
   configurable global ceiling of 8 in-flight requests, shared across endpoint
   hosts. Fetch room types independently after static discovery. Do not launch
   194 unrestricted requests or preload seven dates.
3. Cache lookup is batched before requests. Coalesce identical in-flight keys.
   Send misses through the pool; honor timeouts, Retry-After and cancellation.
   Retry transient read failures at most twice with bounded exponential delay;
   never retry validation errors as transport failures. Reduce concurrency on
   throttling. Retry state remains visible; Quit/Cancel stay responsive.
4. Open, use and close SQLite connections inside each owning background batch.
   Serialize writes through one store worker. Batch cache updates rather than
   committing every response separately; serialize only complete, validated
   day/static data into an atomic snapshot transaction. Canceled generations
   cannot publish snapshots. Do not set check_same_thread=False as a shortcut.
5. Track actual source fetch/expiry metadata. The current snapshot fetched_at
   measures import time even when every response came from cache; it cannot
   honestly determine freshness. A snapshot expires no later than its oldest
   contributing response. Record whether freshness is unknown for old databases
   and request refresh; do not present them as fresh. Show source age separately
   from import time. Static manifests also account for their contributing TTLs.
6. Ctrl+R bypasses cache reads for this date's filters/availability, updates cache
   on success, and retains the prior snapshot on failure. Do not delete the whole
   cache database to refresh one date. Age updates need only a minute timer.
7. Parse each accepted day's rooms, filters and desks once into a provider that
   satisfies the existing search interface. Extract a shared typed matching path
   so repeated searches do not serialize/revalidate JSON. Preserve validation at
   the ingestion boundary and identical matching/failure semantics in the CLI.
8. Reuse views, update changed text/rows, and throttle progress rendering to at
   most 10 updates/s while always publishing the final state. A spinner needs
   only 8–10 frames/s; idle screens need no continuous animation. Precompute
   casefolded names for result filtering. Bound the parsed-day cache to three
   days (LRU); SQLite remains the durable store.

Performance targets are acceptance budgets, not measured promises: key feedback
p95 <= 50 ms; local search/filter/sort to paint p95 <= 100 ms on a fixed fixture
with 100 room types / 10,000 desks; warm post-fetch screen transitions <= 100 ms
apart from the required startup hold. If matching exceeds its budget, profile
and index desk intervals before considering process workers or custom rendering.
Measure cold fetch wall time at concurrency 1/4/8 with controlled transports and
optionally a limited live read-only run; report elapsed time, request count,
cache-hit rate, CPU and peak memory. Choose the fastest ceiling without increased
errors/throttling. Remote latency is not an achievable fixed UI SLA.

## Proposed file boundaries

- `the_better_affluences/tui/app.py`: app state, navigation, bindings, entry point.
- `tui/screens/`: boot, date, availability, search, results, shared help/details.
- `tui/widgets.py` and `tui/theme.tcss`: shared header/footer and compact styling.
- `tui/banner.py`: packaged display asset and standalone banner preview.
- `tui/service.py`: worker orchestration, cancellation, freshness, memory cache.
- `core/api/`: shared request/cache helpers plus async read-only adapter.
- `core/availability_data.py` and `core/static_data.py`: metadata and atomic stores.
- `core/search.py`: shared typed matcher and in-memory provider contract.
- `tests/test_tui_*.py`: date policy, workers, navigation and focused UI contracts.

Keep UI imports out of the existing batch commands. Package the logo and TCSS
explicitly and verify their availability from an installed wheel outside the repo.

## Delivery sequence and verification

Use test-driven development for each behavior: write the focused contract test,
confirm its expected failure, implement the smallest change, and rerun related
checks. Use existing pytest conventions; Textual run_test/Pilot can be driven
with asyncio.run without adding an async pytest plugin just for this feature.

1. App shell, asset packaging, theme, date policy, context-aware bindings.
2. Startup hold and worker lifecycle, with fake clock/service and cancellation.
3. Atomic background availability loads, pooled HTTP, cache freshness and refresh.
4. Parsed local search, persistent form, grouped results, details and filtering.
5. Resize/keyboard QA, performance measurements, README and domain documentation.

Required cases:

- Default date at 21:59:59 / exactly 22:00 / 23:59 / midnight, Rome vs host
  timezone, month/year rollover, leap day, and invalid/past custom dates.
- Fast and slow startup: both completion gates, responsive input, failure,
  retry, missing logo fallback and narrow-terminal wordmark. Use controlled
  completion events and a fake clock; no one-second sleeps in tests.
- Availability: cache hit, miss, expiry, explicit stale fallback, selected-day
  refresh only, malformed responses, timeout/429, empty day, retained snapshot
  on failure, cancellation before commit, and late completion after date change.
- Search: valid result, unsupported duration, future-time revalidation after a
  wait, midnight/DST rejection, no match vs incomplete result, and identical
  CLI/TUI results from the same fixture. Inputs must accept shortcut letters.
- Keyboard-only default path: Enter date -> enter parameters -> Enter results;
  back preserves draft/cursor and repeated local actions make zero HTTP calls.
- Pilot checks at 80x24 and 120x40 plus resize during loading and results.
  Check footer visibility, selection contrast, no artwork wrapping, focus order,
  empty/error layouts, and package resources from outside the working directory.
- Deterministic service/performance checks use fake transports and temporary
  databases, assert the concurrency ceiling and cancellation, and record timings
  separately from correctness tests to avoid flaky wall-time CI assertions.

Run the focused tests, existing suite, Ruff lint/format and wheel resource smoke
check. Keep credentials, generated screenshots/reports and `.data/` out of commits.

## Textual references

- Workers, async work and thread safety: https://textual.textualize.io/guide/workers/
- Screen lifecycle and navigation: https://textual.textualize.io/guide/screens/
- DataTable and batch row insertion: https://textual.textualize.io/widgets/data_table/
- Headless testing with run_test/Pilot: https://textual.textualize.io/guide/testing/

## Startup email

Startup loads a saved email from `settings.sqlite3` in the selected data directory,
separate from refreshable snapshots and the request cache. The user must submit a
valid address with Search rooms; it is saved before continuing. Static loading and
the minimum banner delay must also finish, in either order. Loading failures retain
the retry and saved-snapshot options. The address is not used by room searches.

Startup also accepts the date as `YYYY-MM-DD` using the existing Europe/Rome
validation and default-date policy. Search rooms loads availability for that date
after static data and the banner delay finish. F2 still changes the date later.
