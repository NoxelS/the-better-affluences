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

The submit command uses `AFFLUENCES_EMAIL` if set, otherwise the address
saved through the TUI in the same data directory. It does not echo the
address. The service revalidates every stay against Affluences before
requesting any. It does not replace unavailable seats, run a different search,
or retry a submission. If a submission fails after a prior stay succeeded,
the output shows each stay's outcome; do not retry an unknown outcome without
checking first. **Confirmation requested** is not a confirmed booking.
Confirmation and cancellation still use Affluences' email flow.

| Exit code | Meaning |
| --- | --- |
| 0 | Search or preview succeeded (zero results is valid), or all requests were accepted for confirmation |
| 1 | Invalid data, input, or service error |
| 2 | Command-line usage error, or incomplete search with per-room failures in the result |
| 3 | Not all booking requests succeeded; inspect each stay's status |
