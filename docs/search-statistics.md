# Search-day overview

The search form shows a library overview on the right at widths of at least
80 columns. At smaller widths it stacks below the form. F6 switches focus
between the start field and the overview. Arrows, j/k, Page Up/Down and Home/End
navigate libraries; Enter opens a library's exact counts and any excluded data.

The overview uses the selected day's complete loaded snapshot. It covers **any
start time during that day**, independently of the start/duration being edited.
Selecting libraries scopes both the displayed libraries and the overall total.
Changing form inputs and inspecting statistics make no network or SQL requests.
The existing freshness label applies to the overview as well as search results.

## Metrics

A seat is one distinct resource ID within a library, matching the application's
single-person desk search. Identical duplicate resources count once. This does
not infer physical capacity from `max_places`, which is a reservation constraint.

For each library:

- **Max** is the longest continuous interval bookable on any analyzed desk at
  a returned start time, using one of that room type's allowed durations.
- **1h / 2h / 3h / 4h** are the percentages of analyzed desks with at least one
  continuous window of exactly that duration. Count a desk once per duration,
  however many starts it has. The duration must be in the room's booking filters,
  every covered block must be available with positive capacity, and the interval
  must end exactly on a slot boundary. Single-person eligibility, midnight and
  daylight-saving restrictions follow the existing matching rules.
- **Free** is available seat-time divided by total reported seat-time. A block
  is free when its state is `available`, its capacity is positive, and the desk
  permits one-person reservations. Closed, full and other states count as
  unavailable. Duration filters affect the duration metrics, rather than the
  raw free-time percentage: isolated free blocks can exist without a valid
  one-hour booking.

For example, four desks whose longest allowed windows are 4h, 2h, 1h and 0h
produce 75%, 50%, 25% and 25% for 1–4h. A desk with two separated one-hour
windows qualifies for 1h but does not qualify for 2h.

## Hourly booking windows

The table has a column for each start from 08:00 through 18:00 inclusive.
Each cell represents the percentage of desks that can be booked continuously
for the selected duration at that start; a 4h window starting at 18:00 ends at
22:00. With the overview focused, keys 1–4 select 1h–4h (initially 4h), and
left/right scroll the columns. This selection is independent of the search form.
The selected duration persists when returning to the form or changing dates.

A black square means 0%, red means above 0%, and a red-to-green gradient ends
at green for 100%. A question mark means no desk has known coverage for the
whole window. Each cell divides bookable desks by desks with complete reported
coverage for that window; desks with missing blocks are excluded for that
cell. An interval whose coverage is known but does not align with slot
boundaries is not bookable. Missing room types and malformed desks still cause
the existing partial-data warning.

The snapshot precomputes all 44 start/duration combinations, and changing the
selection or library scope uses cached results without additional requests.

## Overall percentage and missing data

The panel totals available minutes and reported minutes across the visible
libraries before dividing. It does not average library percentages. For
example, 60/60 free minutes at library A and 0/180 at B gives 60/240 = 25%.

The block count is expressed in 30-minute equivalents. A one-hour returned slot
contributes two blocks; a 15-minute slot contributes half a block. Thus the
percentage remains accurate when libraries have different slot lengths.

Use the returned intervals as the denominator, including explicitly returned
closed blocks. Missing hours are unknown, not invented as closed midnight-to-
midnight coverage. Gaps interrupt continuity. No returned minutes yields `n/a`;
a fully closed returned schedule yields 0%.

Unsupported static-slot rules, invalid/overlapping times and contradictory
resource duplicates are excluded from both denominators. Missing room records
also mark the overview partial. The summary explicitly shows **Partial data**;
Enter reveals the issue and the analyzed/total desk count. An unmeasurable desk
is not silently counted as a closed one.

## Performance and verification

`core/statistics.py` computes immutable per-library summaries. `DayData.overview`
caches the result on the accepted snapshot, and the loading worker computes it
on a background thread before showing the form. Refreshing creates a new
snapshot and therefore new statistics; a failed refresh retains the old data.
Scope changes aggregate cached summaries without re-reading slots. Bounded
clock/timezone caches avoid repeating parsing and DST checks for every desk.

Focused tests cover duration policies, slot alignment, gaps, mixed granularities,
zero capacity, overall weighting, deduplication, unknown/closed/empty states,
midnight/DST boundaries, right-hand layouts, keyboard details and library-scope
updates without refetching.

Verification on the development machine: the full suite has 67 passing tests,
Ruff lint/format checks pass, and the wheel's overview/F6 flow works from outside
the repository. A synthetic 10,000-desk / 480,000-slot overview took 139.2 ms
median and 154.4 ms maximum across three runs. This is the one-time calculation,
not network latency or UI paint time. Screens were visually checked at 80x24
and 120x40 with synthetic data; no live availability was fetched for verification.
