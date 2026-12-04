# Non-interactive Affluences CLI

Use the CLI when an assistant or script needs availability and booking without
driving the terminal UI. `the-better-affluences` with no subcommand still opens the TUI.
Put shared flags such as `--data-dir` and `--concurrency` before the subcommand.

## Find a plan

List catalogue entries or inspect a day's availability:

```sh
uv run the-better-affluences libraries --library "Beato Pellegrino"
uv run the-better-affluences overview --date "$DAY" --library "Beato Pellegrino"
```

Search uses the same ranked itinerary solver, static catalogue, routing file,
and SQLite HTTP cache as the TUI. A library selector can be an exact name,
UUID, or unique case-insensitive substring. Repeat `--library` to search
several libraries. Use `--room` for a hard room-name filter; for a soft
preference, search the full set of acceptable rooms and compare plans.
This example finds a six-hour window with at most one hop inside a library:

```sh
uv run the-better-affluences search --start "${DAY}T09:00" --duration 360 \
  --library "Beato Pellegrino" --library Liviano --hopping-scope library-only \
  --max-hops 1 --max-wait-library 0 --max-results 5 --format json > plans.json
```

Start times without an offset use Europe/Rome. Durations and gap limits use
minutes. Filtered searches fetch only matching room types and leave the
TUI's full-day snapshot intact. `--refresh` bypasses cached availability for
the selected rooms and date. `--offline` opts into a previously saved snapshot
instead and may be stale. Neither option changes booking's live recheck.
`--help` on each subcommand lists its options. Read progress (with `--verbose`)
and errors from stderr, and the result from stdout.

JSON includes a schema version, snapshot source and timestamp, rank-ordered
plans, transfers, and search failures. A plan includes the library, room,
desk ID, and start and end times for every stay. Plans contain no email,
reservation token, or full desk schedule. A plan ID identifies those exact
stays; it is not proof of approval or a reservation.

## Study together

Add `--people N` to find N individually bookable desks in the same room for
each segment of a plan. All N desks must be available for the whole segment.
Hops move the group together and follow the same scope, wait and duration
limits as a solo search. Use `--hopping-scope off` to stay put. Group search is
available only in the non-interactive CLI.

Add `--adjacent` to require consecutive **displayed desk numbers** in every
segment, such as Posto 44 and Posto 45. It does not use backend resource IDs,
infer numbers from unrelated labels, or guarantee a physical floor layout.
Room types are never mixed within a segment, and known physical-room mappings
are respected if a type spans several rooms.

```sh
uv run the-better-affluences search --start "${DAY}T09:00" --duration 120 \
  --library "Beato Pellegrino" --people 2 --adjacent --format json > plans.json
```

Search returns `people` on the report and each plan. In `stays`, desks
in a segment share the same start and end and appear in booking order.
Solo output remains compatible with existing plan files.

## Review and request separately

Keep the original search JSON and show the exact stays before asking for
approval. Pass the approved plan ID, not its position in a list. The first
command previews the selected plan and makes no requests. The second requires
explicit approval and submits booking requests for only that plan:

```sh
uv run the-better-affluences book --plan-file plans.json --plan-id "$PLAN_ID"
uv run the-better-affluences book --plan-file plans.json --plan-id "$PLAN_ID" \
  --submit --format json
```

For a solo plan, the submit command uses `AFFLUENCES_EMAIL` if set, otherwise
the address saved through the TUI in the same data directory. You can also
specify it with `--email`. For a group, provide exactly one distinct address
per person, in the preview's desk order. For example:

```sh
uv run the-better-affluences book --plan-file plans.json --plan-id "$PLAN_ID" \
  --email "$FIRST_EMAIL" --email "$SECOND_EMAIL" --submit --format json
```

To keep addresses out of the command line, use `--emails-file PATH` instead,
with one address per line. The first email goes with the first desk in each
segment, the second with the second desk, and so on. The CLI does not echo
addresses or store them in the plan. The service revalidates every desk against Affluences before
requesting any. It does not replace unavailable seats, run a different search,
or retry a submission. If a submission fails after a prior stay succeeded,
the output shows each desk's outcome, including unsent requests. Requests
are not atomic: already accepted requests are not cancelled automatically.
Do not retry an unknown outcome without checking first. **Confirmation requested** is not a confirmed booking.
Confirmation and cancellation still use Affluences' email flow.

| Exit code | Meaning |
| --- | --- |
| 0 | Search or preview succeeded (zero results is valid), or all requests were accepted for confirmation |
| 1 | Invalid data, input, or service error |
| 2 | Command-line usage error, or incomplete search with per-room failures in the result |
| 3 | Not all booking requests succeeded; inspect each stay's status |
