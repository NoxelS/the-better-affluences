# Desk-hopping search

Search includes both single desks covering the entire requested window and
hopping alternatives. Zero-hop plans always rank first; hopping alternatives
fill the remaining result slots. If zero-hop plans already fill the result
limit, lower-scoring hopping options cannot enter that result set. Raise the
result limit to explore more alternatives.

Search returns scored itineraries for one person over an exact elapsed window.
For example, 12:00–14:00 on one desk, a 30-minute transfer, and 14:30–16:00 on
another desk covers a four-hour window with 210 seated minutes. The end stays
16:00. Every stay must independently satisfy its reservation type's booking
durations, capacity, availability and exact slot boundaries.

## Parameters

All durations are integer minutes. Both the TUI and `search_rooms` expose:

| Parameter / CLI flag | Default | Meaning |
| --- | --- | --- |
| `--hopping-scope` | `city-hopping` | Ceiling: `off`, `room-only`, `library-only`, `city-hopping` |
| `--max-hops` | 1 | At most this many actual desk changes; zero disables hopping |
| `--min-stay-duration` | min(60, requested duration) | Minimum for every stay, including the final stay |
| `--max-wait-room` | 0 | Maximum gap per move within a verified physical room |
| `--max-wait-library` | 30 | Maximum gap per other move within one library |
| `--max-wait-city` | 30 | Maximum gap per move between libraries in the same city |
| `--max-results` | 100 | Best scored itineraries, between 1 and 1000 |

An explicitly supplied minimum larger than the requested window is invalid.
Negative hop/gap limits and nonpositive stays/windows are invalid. Hopping can
still find a long window when its total duration is not an allowed individual
booking duration. The TUI therefore offers elapsed windows separately from the
snapshot's individual booking durations.

The first stay starts exactly at the requested start. The last stay ends exactly
at the requested end. Gaps are allowed only between stays, include walking, and
reduce seated time. Limits apply to each transition's actual scope: a same-room
transition inside a city itinerary still uses the room gap limit. Adjacent stays
cannot use the same physical resource to bypass a booking duration limit.
Returning after a genuine stay on another desk is permitted and counts again.

## Location and travel

Room identity is scoped to its library. A reservation type is not automatically
a physical room: some Affluences types cover multiple rooms. A desk or type may
provide `physical_room_id`, or an explicit local mapping may supply it. Unknown
room identities use the library tier, even when the reservation type is the
same. Room-only mode still includes valid single-desk bookings.

Cross-library transitions require matching normalized country, region and city
metadata. The discovery playlist contains libraries in Padova, Vicenza, Legnaro
and Treviso; sharing that playlist never permits a cross-city itinerary.

Without an override, walking is estimated offline from library coordinates:
great-circle distance multiplied by 1.4, divided by 60 metres/minute, rounded up,
plus five minutes. This is a distance estimate, not a verified street route or
an accessibility guarantee. Missing/invalid coordinates exclude that transition.
The estimate must fit inside the gap; the full gap must fit the user limit.
Within-library movement has no measured travel minimum; the configured gap
budget still applies. Nearby desk changes are modeled as instantaneous.

Optional `.data/search-routing.json` supplies verified rooms and directional
travel durations. The TUI loads it from its selected data directory at startup;
the CLI defaults to the database's directory and accepts `--routing PATH`.

```json
{
  "rooms": {
    "11111111-1111-1111-1111-111111111111/10": "reading-room-A",
    "11111111-1111-1111-1111-111111111111/11/140": "reading-room-B"
  },
  "travel_minutes": {
    "11111111-1111-1111-1111-111111111111/22222222-2222-2222-2222-222222222222": 15,
    "22222222-2222-2222-2222-222222222222/11111111-1111-1111-1111-111111111111": null
  }
}
```

Room keys are `library UUID/type[/desk]`. Desk mappings override type mappings;
local mappings override snapshot IDs. Only map a whole type when every desk is
known to be in the same room. Travel keys are origin/destination library UUIDs;
`null` explicitly forbids that direction. Configured values replace estimates
and are identified separately in results. Overrides do not change the snapshot.
Do not commit local mapping files or databases.

## Algorithm and ranking

`core/hopping.py` normalizes free runs while preserving all booking boundaries.
Each legal stay has a permitted start, a supported booking duration, contiguous
available slots and a permitted end. Equivalent availability patterns share
their calculated windows within a room check. Slot sizes are read from the
data; neither 30-minute rounding nor clipping an illegal duration is allowed.

The conceptual graph consists of legal stays connected by permitted transfers.
Every stay has positive duration, so paths move strictly forward through time.
This resembles [resource-constrained shortest paths](https://www.boost.org/doc/libs/1_89_0/libs/graph/doc/r_c_shortest_paths.html),
with a hop budget and scope constraints. Bounded hop rounds borrow an idea from
[RAPTOR transit routing](https://www.microsoft.com/en-us/research/publication/round-based-public-transit-routing/).
The implementation needs no graph/optimization dependency.

Zero-hop matches are checked across all selected libraries first. Hopping is
then searched even when single desks exist, unless they already fill the result
limit. For one hop, join legal prefixes beginning at
the requested start with legal suffixes ending at the requested end. Index by
handoff time and physical room, library or city; examine gaps in increasing
order within each scope. Connections are generated on demand.

For larger budgets, dynamic programming tracks the last desk, end, hop count,
widest scope and accumulated gaps. At identical states, retain at most K best
prefixes for a K-result query. Their feasible futures are identical. States at
different times are not interchangeable: an earlier end can violate a maximum
gap even when a later end connects. Complete results provide bounds that avoid
expanding paths which cannot improve the best K scores. Exact score ties may be
omitted at the result boundary; output remains deterministic for the same data.

Preference is strict: same desk, same room, same library, same city. Score bands
cannot overlap:

| Actual widest scope | Points |
| --- | --- |
| Same desk (`off`) | 100 |
| Same physical room | 75–99 |
| Same library | 50–74 |
| Same city | 25–49 |

For hopping plans, `burden = 10 * hops + gap_minutes` and
`score = band_base + 24 / (1 + burden / 60)`, with bases 75, 50 and 25.
Thus a hop costs the equivalent of ten gap minutes within its scope band.
Selection uses full precision; the TUI displays one decimal place. This score
is a preference measure, not a probability that reservations will succeed.

`SearchResult.itineraries` contains ordered stays, explicit transfers, the
actual scope, score, hop count, seated minutes and gap minutes. Each current
itinerary stay assigns one desk. `matches` retains the previous grouped
single-desk matches for compatibility; it is not the hopping result list.
`limited` means the result ceiling was reached or additional alternatives were
pruned at that ceiling. Source failures remain separate from no availability.

## TUI

The search form groups the session and hopping settings in a bordered panel,
alongside the whole-day library overview. Hop budgets and minimum stays remain
visible at 80 columns. Expand **Gap budgets & results** for the three per-hop
gap limits and result ceiling. Numeric fields and selected scope survive edits,
date changes and refreshes; Enter in a numeric field or F5 searches. F3 selects
libraries; F6 switches between form and overview. Fields scroll on small screens
while the search action stays visible. Disabling hopping preserves its draft
limits for later reuse.

Results show score, route/desk sequence, hop count and gaps. Scope colors use
mint, cyan, amber and violet. A timeline preview sits beside the table on wide
screens and below it on smaller screens. Enter opens full booking details;
`/` filters all route libraries, rooms and desk names. `s` changes tie ordering
while retaining score precedence. Gaps and estimated city walks are explicit.
The status shows separate counts for single-desk and hopping plans. New searches
and refreshes select the first ranked result, so a previously selected hopping
plan cannot hide a preferred zero-hop plan in the preview. Filtering and sorting
within an existing result set preserve its selection.

## Verification and performance

Focused deterministic tests were run in their failing state before introducing
the search behavior and TUI controls. Coverage includes opt-out, scope ceilings,
exact gap limits, minimum/final stays, mixed slot sizes, illegal booking lengths,
city boundaries, missing geography, configuration overrides, multiple hops and
score ordering. An independent exhaustive occupancy oracle checks the best
seven scores across 35 small schedules. TUI tests exercise keyboard navigation,
validation, preserved drafts and responsive layouts at 60x20, 80x24 and 120x40.
Exported screens were visually inspected against the saved database.

Reproduce the read-only database benchmark:

```sh
uv run python scripts/benchmark_search.py --repeat 3 --exercise-date 2026-12-01
```

The script deliberately replays historical dates without changing production
future-start validation. Every returned booking is independently checked with
the original slot-walking matcher, along with policies, totals, scope and gaps.
No requests or reservations are made. JSON reports go to stdout; keep saved
reports outside the repository.

On the development machine, the current database has four saved days, each with
97 reservation types and 2,511 desks. The matrix covers four scopes at 2/4/6/8
hours, plus 2/3-hop eight-hour searches: 72 scenarios, three runs each. Median
of scenario medians was 21.10 ms; the largest scenario median was 101.85 ms and
the largest individual sample was 129.63 ms. These measurements include search
normalization and itinerary construction, but exclude SQLite loading, validation
and UI painting. Parsed-day loading ranged from approximately 63 to 396 ms.

For the 2026-12-01 snapshot, starting at 10:00 with default hopping:

| Window | Results within the 100-result ceiling | Median |
| --- | --- | --- |
| 2 hours | 100 same-desk plans | 78.23 ms |
| 4 hours | 100 same-desk plans | 70.93 ms |
| 6 hours | 56 same-desk + 44 hopping plans | 52.70 ms |
| 8 hours | 100 hopping plans; no single booking covers the window | 56.45 ms |

Selected unchanged source resources also exercise routes that could otherwise
be hidden behind the top 100 ties: Scienze politiche to Storia yielded 12 city
plans (best gap 30 minutes, estimated walk 22 minutes). Two DTG desks supported
a nine-hour window with two hops, where one hop produced no plan; median search
time was 37.98 ms. These are replay checks of saved availability, not evidence
that the same reservations remain available live. Timings depend on workload,
machine and result limit; they are not a worst-case bound for arbitrary budgets.

The current snapshots contain no verified physical-room IDs. Their zero-hop,
library and city routes are testable directly; strict room-hop behavior is
verified with explicit mappings in deterministic fixtures. No room identity
was invented to improve the benchmark.

## Later group search

Groups larger than one remain explicitly unsupported. Extend stay assignments
to two distinct desks that satisfy the requested same-room or same-library
constraint throughout each stay. Search the joint assignment; independently
combining two best single-person routes can collide or separate the group.
Synchronized moves are the smaller first extension. Independent moves require
per-person hop budgets and minimum-stay clocks. The existing legal-stay,
transfer and location rules can be reused.

## Requesting bookings

Open an itinerary and choose **Request bookings**. The confirmation shows the
startup email and each desk's exact time. After confirmation, the app fetches
current availability and durations for every stay. If a stay is unavailable or
requires additional information, it submits none. Otherwise it sends one request
per stay, in order, and stops on the first failure. Results identify requests
sent, rejected, or not submitted. A confirmation request requires the email
step; it is not a confirmed booking.

A timeout, server error, or unexpected response can leave the outcome unknown.
The app does not retry these requests: check your email before taking further
action. Earlier requests may still need confirmation or cancellation by email.
Availability can change after the check. The upstream API is undocumented;
additional authentication and cancellation are not supported by this flow.

## Saved TUI settings

The TUI saves the hopping scope, hop and gap limits, minimum stay, result limit,
and selected library IDs to `settings.sqlite3` in the selected data directory.
Changes are saved as they are made; library selection is saved when applied.
An empty selection means all libraries. Selected IDs remain saved even when a
library is unavailable on the current day. Start time, date, and window duration
are not saved. Missing or invalid settings fall back to their defaults.
