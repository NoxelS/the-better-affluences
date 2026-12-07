# Tool service

A headless HTTP service over the same booking code the terminal interface uses.
It exists so an agent can drive searches and reservations without a screen. The
request and response shapes are fixed by [agent-tool-contract.md](agent-tool-contract.md);
this page describes how to run it and why the safety rules are the way they are.

## Layout

| Module | Role |
| --- | --- |
| `core/booking.py` | Revalidate and submit reservations. No HTTP server, no UI. |
| `service/app.py` | FastAPI application: the six endpoints of the contract. |
| `service/plans.py` | Pending plans in memory, confirmed plans journaled in SQLite. |
| `tui/service.py` | The terminal interface and the CLI service layer. It delegates booking to `core/booking.py`. |

`core/booking.py` used to live inside `SearchService.book_itinerary`. It was
extracted so that the tool service, the terminal and the non-interactive CLI
share one implementation: a rule learned in one place cannot be forgotten in
the other. Every caller books `BookingStay` values, one per desk, so a group
plan and a single-desk plan travel the same path. The terminal and the CLI pass
the current time, which reports a stay that has already started instead of
submitting it; the service never does, because its contract has no such status.

## Running it locally

```sh
uv sync
.venv/bin/python -m the_better_affluences.service      # listens on 0.0.0.0:8080
```

or, after `uv sync`, the `affluences-tools` console script.

Environment:

| Variable | Default | Meaning |
| --- | --- | --- |
| `AFFLUENCES_DATA_DIR` | `.data` | Where `static.sqlite3`, `cache.sqlite3` and `confirmed.sqlite3` live. |
| `AFFLUENCES_PLAN_TTL_SECONDS` | `900` | How long a proposed plan and its ref stay usable. |
| `HOST`, `PORT` | `0.0.0.0`, `8080` | Listen address. |

`GET /v1/libraries` and `GET /readyz` need the static catalogue, which
`fetch_static_data` writes. Without it those endpoints answer 503 and `/readyz`
stays red; `/healthz` still answers 200 because the process itself is up.

## Container

```sh
docker build -t affluences-tools:local -f Containerfile .
docker run -p 8080:8080 -v "$PWD/.data:/data" affluences-tools:local
```

The image pins the base digest, runs as `1000:1000` and exposes 8080. No Python
package is installed in the runtime stage: dependencies are installed in a
builder stage and copied in as a prefix, and the base image's pip is removed.
A pinned digest still lags Debian's security updates, so the runtime stage
upgrades Debian point releases in place before that copy. `/data` is a volume so
the confirmed-plan journal survives a restart.

## Safety rules

These are the rules that make a mistake expensive rather than merely annoying.

**Nothing is submitted unless every stay passed a live preflight.** Before any
POST, each stay's `/filters` and `/available` are fetched again. A desk that is
gone, a duration the room no longer offers, or a room carrying any truthy
`*_required` field stops the whole plan. All-or-nothing: one bad stay means zero
submissions, because a half-booked itinerary is worse than none.

**A submission is never retried.** An HTTP 5xx, a transport error, or an
unparseable answer from `/api/reserve` produces `unknown` and stops. The
reservation may already exist; sending the request again is how you get two
reservations. `unknown` is terminal for that plan.

**`plan_id` is single-use, and the journal is on disk.** `POST /v1/confirm`
writes the plan id into `confirmed.sqlite3` *before* it submits. A second confirm
for the same id answers 409 and submits nothing — even if the first attempt ended
`unknown`, and even after a restart, because SQLite outlives the process. Losing
an unconfirmed plan only costs the agent a re-search; losing the journal would
allow a duplicate reservation, so the two are stored with different durability.

**Reservation tokens never leave the service.** The `/api/reserve` answer
contains authentication and cancellation tokens. `core/booking.py` reads only its
`success` flag; the body is not returned, not logged, and not quoted in an
exception message. Response models are explicit field lists, so a `Desk` slot
array cannot be serialised to a client by accident.

**The email address is validated as an address and never logged.** An invalid
address is rejected with 422 that does not echo the input. The address is stored
only for the lifetime of the plan and appears in the propose response, as the
contract requires.

**Error bodies are `{"error": "..."}` and never quote a request body.** FastAPI's
default 422 payload includes the submitted values, so both the validation and
JSON-decoding handlers are replaced. The catch-all handler reports an exception
*type*, not its message, because an upstream message could carry a token.

**Search output is bounded.** `max_results` caps candidates and sets `truncated`.
`hopping_scope` defaults to `off` and `max_hops` to `0`: a multi-stay itinerary is
several irreversible submissions behind one confirmation, so v1 does not offer it.

## Status codes on `POST /v1/confirm`

| HTTP | Status | Meaning |
| --- | --- | --- |
| 200 | `confirmation_requested` | Submitted; Affluences sent a confirmation email. |
| 409 | `unavailable` | Live revalidation failed. Nothing submitted. |
| 409 | `requires_additional_information` | Room has a `*_required` field. Use the website. |
| 502 | `rejected` | Affluences answered non-2xx. Nothing further submitted. |
| 502 | `unknown` | 5xx, transport error, or unexpected body. Never retry. |
| 404 | — | Unknown or expired `plan_id`. |
| 409 | — | This `plan_id` was already confirmed. |

## Known limits

- `POST /v1/propose` takes only `ref` and `email`, so the interval behind a ref
  is remembered from the search that produced it. A ref older than
  `AFFLUENCES_PLAN_TTL_SECONDS`, or one from a previous process, answers 404 and
  the agent must search again.
- Availability reads use the shared SQLite cache (30-minute TTL for filters and
  availability). Preflight before a submission always bypasses the cache and
  reads live.
- The service is unauthenticated and must stay inside the cluster.