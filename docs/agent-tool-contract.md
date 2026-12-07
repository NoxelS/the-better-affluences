# Agent tool service contract

The contract between the headless tool service (Python, this repository) and the
`padova-desk-booking` agent (TypeScript, `cloud-colony`). Both sides implement
against this file; neither reimplements the other's half.

The service is internal to the cluster. It is unauthenticated at the network
layer and relies on the ClusterIP boundary, matching how other in-cluster
services here are exposed. It must never be reachable from outside the cluster.

## Conventions

- All request and response bodies are JSON.
- Times are `Europe/Rome`. Dates are `YYYY-MM-DD`, clock times are `HH:MM`.
- Durations are whole minutes.
- Errors return a non-2xx status with `{"error": "<message>"}`. The message is
  safe to show a user and must never contain credentials or reservation tokens.
- Reads are idempotent and may be replayed. `POST /v1/confirm` is not.

## Health

`GET /healthz` and `GET /readyz` return 200 when the process is up. `/readyz`
additionally requires the static library catalogue to be loaded. Neither calls
the Affluences API.

## `GET /v1/libraries`

The bookable catalogue.

```json
{
  "libraries": [
    {
      "id": "5afe2d2a-8e6a-4b46-88f9-5597ab2b904a",
      "name": "Biblioteca Liviano",
      "rooms": [
        { "resource_type": 470, "name": "Salone di studio", "min_places": 1 }
      ]
    }
  ]
}
```

## `GET /v1/day-overview?date=2026-12-08`

Per-library availability summary for one date, from
`core.statistics.summarize_libraries`.

```json
{
  "date": "2026-12-08",
  "fetched_at": "2026-12-06T09:00:00+01:00",
  "libraries": [
    { "id": "...", "name": "...", "max_bookable_minutes": 480, "free_seat_minutes": 1200 }
  ]
}
```

## `POST /v1/search`

Find desks covering an exact interval.

Request:

```json
{
  "date": "2026-12-08",
  "start_time": "09:00",
  "duration_minutes": 120,
  "libraries": ["5afe2d2a-8e6a-4b46-88f9-5597ab2b904a"],
  "hopping_scope": "off",
  "max_hops": 0,
  "max_results": 20
}
```

`libraries` is optional; absent or empty means every bookable library.
`hopping_scope` defaults to `off` and `max_hops` to `0` for v1, because a
multi-stay itinerary means several irreversible submissions behind one
confirmation.

Response. Candidates are ranked best first and bounded by `max_results`.

```json
{
  "fetched_at": "2026-12-06T09:00:00+01:00",
  "candidates": [
    {
      "ref": "5afe2d2a-8e6a-4b46-88f9-5597ab2b904a/470/109270",
      "library_id": "5afe2d2a-8e6a-4b46-88f9-5597ab2b904a",
      "library_name": "Biblioteca Liviano",
      "room_type": 470,
      "room_name": "Salone di studio",
      "resource_id": 109270,
      "desk_name": "Seat 12",
      "start": "2026-12-08T09:00",
      "end": "2026-12-08T11:00"
    }
  ],
  "failures": [{ "library_id": "...", "resource_type": 1, "message": "..." }],
  "truncated": false
}
```

`ref` is the opaque handle later steps pass back. It encodes
`library_id/resource_type/resource_id` and nothing else. The agent never parses
it; it only echoes it.

## `POST /v1/propose`

Revalidate a candidate against live availability and hold a plan for a short
time. **Submits nothing.**

Request:

```json
{ "ref": "5afe2d2a-8e6a-4b46-88f9-5597ab2b904a/470/109270", "email": "user@example.com" }
```

Response:

```json
{
  "plan_id": "3f9c1e2a",
  "email": "user@example.com",
  "summary": "Biblioteca Liviano, Salone di studio, seat 12, 2026-12-08 09:00-11:00",
  "library_name": "Biblioteca Liviano",
  "room_name": "Salone di studio",
  "desk_name": "Seat 12",
  "start": "2026-12-08T09:00",
  "end": "2026-12-08T11:00",
  "expires_at": "2026-12-06T09:15:00+01:00"
}
```

If the desk is no longer free, or the room requires extra information, respond
409 with `{"error": "..."}` and create no plan. The email address is validated
as an address and stored only for the lifetime of the plan.

## `POST /v1/confirm`

Submit the reservation. This is the only endpoint that writes.

Request: `{ "plan_id": "3f9c1e2a" }`

Response:

```json
{
  "status": "confirmation_requested",
  "summary": "Biblioteca Liviano, Salone di studio, seat 12, 2026-12-08 09:00-11:00",
  "detail": "Affluences sent a confirmation email. The reservation is not effective until that email is confirmed."
}
```

Statuses, which mirror `book_itinerary` exactly:

| Status | Meaning |
| --- | --- |
| `confirmation_requested` | Submitted; HTTP 201 with `reservation_confirm_request_send` |
| `unavailable` | Live revalidation failed; nothing was submitted |
| `requires_additional_information` | Room has a `*_required` field; nothing submitted, use the website |
| `rejected` | Non-2xx other than 5xx; nothing further submitted |
| `unknown` | 5xx, transport error, or unexpected body. **Must never be retried.** The user must check email before trying again |

Rules that are not negotiable:

1. A confirmed `plan_id` is single-use. A second `confirm` for the same
   `plan_id` returns 409 and submits nothing, even if the first attempt ended
   `unknown`. This is what stops a duplicated reservation.
2. Nothing is ever retried automatically. `unknown` is terminal for that plan.
3. The Affluences reserve response contains authentication and cancellation
   tokens. They must be dropped at the service boundary and never appear in a
   response, a log line, or an error message.

## What the agent owns

The agent parses the request, picks candidates, narrates, and enforces that a
human confirmed before `confirm` is called. The agent must not reconstruct any
Affluences URL, payload, or validation rule.