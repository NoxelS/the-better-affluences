"""Replay saved availability, validate every returned booking, and time searches.

Run with: uv run python scripts/benchmark_search.py --repeat 3
Historical dates are deliberately replayed; production start-time validation
is unchanged. This script reads SQLite in read-only mode and makes no requests.
"""

import argparse
import json
import sqlite3
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter
from zoneinfo import ZoneInfo

from the_better_affluences.core.availability_data import AvailabilitySnapshot
from the_better_affluences.core.search import (
    Desk,
    Filters,
    SearchParameters,
    desk_matches,
)
from the_better_affluences.core.search_config import RoutingRules
from the_better_affluences.tui.service import DayData

ROME = ZoneInfo("Europe/Rome")
TIERS = {"off": 0, "room-only": 1, "library-only": 2, "city-hopping": 3}


def physical_room(stay, routing):
    desk = stay.desks[0]
    area = f"{stay.library.id}/{stay.room.resource_type}"
    return routing.rooms.get(
        f"{area}/{desk.resource_id}",
        routing.rooms.get(
            area,
            (desk.model_extra or {}).get("physical_room_id")
            or (stay.room.model_extra or {}).get("physical_room_id"),
        ),
    )


def validate(result, parameters, day):
    """Use the original slot-walking matcher, independently of the routing index."""
    assert not result.failures, result.failures
    assert len(result.itineraries) <= parameters.max_results
    scores = [plan.score for plan in result.itineraries]
    assert scores == sorted(scores, reverse=True)
    direct = sum(len(match.desks) for match in result.matches)
    if direct:
        count = min(parameters.max_results, direct)
        assert all(plan.hops == 0 for plan in result.itineraries[:count])
        assert all(plan.hops > 0 for plan in result.itineraries[count:])
    for plan in result.itineraries:
        assert plan.start == parameters.start
        assert plan.end == parameters.start + timedelta(minutes=parameters.duration)
        assert plan.hops == len(plan.stays) - 1 <= parameters.max_hops
        assert len(plan.transfers) == plan.hops
        gaps = seated = widest = 0
        for index, stay in enumerate(plan.stays):
            key = str(stay.library.id), stay.room.resource_type
            filters, desks = day.records[key]
            source = next(
                desk for desk in desks if desk.resource_id == stay.desks[0].resource_id
            )
            duration = int((stay.end - stay.start).total_seconds() // 60)
            assert duration >= parameters.min_stay_duration
            assert duration in filters.durations
            assert desk_matches(source, stay.start, stay.end)
            seated += duration
            if not index:
                continue
            prior = plan.stays[index - 1]
            transfer = plan.transfers[index - 1]
            gap = int((stay.start - prior.end).total_seconds() // 60)
            assert transfer.start == prior.end and transfer.end == stay.start
            assert gap == transfer.gap_minutes >= transfer.travel_minutes
            if prior.library.id == stay.library.id:
                assert prior.desks[0].resource_id != source.resource_id
                room = physical_room(stay, day.routing)
                tier = (
                    1
                    if room is not None and room == physical_room(prior, day.routing)
                    else 2
                )
            else:
                before = prior.library.model_extra["location"]["address"]
                after = stay.library.model_extra["location"]["address"]
                assert (
                    before["city"].strip().casefold()
                    == after["city"].strip().casefold()
                )
                tier = 3
            assert transfer.scope == list(TIERS)[tier]
            assert (
                gap
                <= (
                    0,
                    parameters.max_wait_room,
                    parameters.max_wait_library,
                    parameters.max_wait_city,
                )[tier]
            )
            gaps += gap
            widest = max(widest, tier)
        assert widest == TIERS[plan.scope] <= TIERS[parameters.hopping_scope]
        assert gaps == plan.gap_minutes
        assert seated == plan.seated_minutes == parameters.duration - gaps


def selected_resources(day, selections):
    """Select unchanged source resources to exercise routes hidden by top-100 ties."""
    records, rooms = {}, []
    for room, desk in selections:
        key = str(room.library.id), room.room.resource_type
        if key not in records:
            rooms.append(room)
            records[key] = (day.records[key][0], [])
        records[key][1].append(desk)
    return DayData(day.day, rooms, records, day.fetched_at, 0, day.routing)


def replay_parameters(day, duration, **kwargs):
    p = SearchParameters(
        start=(datetime.now(ROME) + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        ),
        duration=duration,
        **kwargs,
    )
    return p.model_copy(
        update={
            "start": datetime.combine(day, datetime.min.time(), ROME)
            + timedelta(hours=10)
        }
    )


def exercise_special_routes(day, repeat):
    # One unchanged resource per library prevents within-library alternatives.
    prefixes, suffixes = {}, {}
    p = replay_parameters(day.day, 360)
    for room in day.rooms:
        key = str(room.library.id), room.room.resource_type
        filters, desks = day.records[key]
        if 360 in filters.durations:
            continue
        for desk in desks:
            if 180 in filters.durations and desk_matches(
                desk, p.start, p.start + timedelta(minutes=180)
            ):
                prefixes.setdefault(key[0], (room, desk))
            if 150 in filters.durations and desk_matches(
                desk, p.start + timedelta(minutes=210), p.start + timedelta(minutes=360)
            ):
                suffixes.setdefault(key[0], (room, desk))
    for origin, first in prefixes.items():
        for destination, second in suffixes.items():
            if origin == destination:
                continue
            sample = selected_resources(day, [first, second])
            result = sample.search(p, set())
            if not any(plan.scope == "city-hopping" for plan in result.itineraries):
                continue
            validate(result, p, sample)
            print(
                json.dumps(
                    {
                        "date": day.day.isoformat(),
                        "scenario": "cross-library source resources",
                        "plans": len(result.itineraries),
                        "libraries": [
                            first[0].library.primary_name,
                            second[0].library.primary_name,
                        ],
                        "best_gap": result.itineraries[0].gap_minutes,
                        "walk_minutes": result.itineraries[0]
                        .transfers[0]
                        .travel_minutes,
                    }
                ),
                flush=True,
            )
            break
        else:
            continue
        break
    else:
        raise AssertionError(
            "No source-resource city route found for the validation date"
        )

    # Nine hours cannot fit in two <=4-hour bookings. Revisit a desk only
    # after a genuine stay elsewhere; this exercises the multi-hop solver.
    p = replay_parameters(day.day, 540, max_hops=2)
    for room in day.rooms:
        key = str(room.library.id), room.room.resource_type
        filters, desks = day.records[key]
        if not filters.durations or max(filters.durations) > 240:
            continue
        eligible = [
            desk
            for desk in desks
            if desk_matches(desk, p.start, p.start + timedelta(minutes=540))
        ]
        if len(eligible) < 2:
            continue
        sample = selected_resources(day, [(room, desk) for desk in eligible[:2]])
        assert (
            sample.search(p.model_copy(update={"max_hops": 1}), set()).itineraries == []
        )
        timings = []
        for _ in range(repeat):
            started = perf_counter()
            result = sample.search(p, set())
            timings.append(1000 * (perf_counter() - started))
            validate(result, p, sample)
        assert result.itineraries and result.itineraries[0].hops == 2
        print(
            json.dumps(
                {
                    "date": day.day.isoformat(),
                    "scenario": "multi-hop source resources",
                    "duration": 540,
                    "library": room.library.primary_name,
                    "plans": len(result.itineraries),
                    "median_ms": round(median(timings), 2),
                    "max_ms": round(max(timings), 2),
                }
            ),
            flush=True,
        )
        return
    raise AssertionError(
        "No source-resource multi-hop route found for the validation date"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", type=Path, default=Path(".data/availability.sqlite3")
    )
    parser.add_argument(
        "--date", action="append", help="Saved date; defaults to all saved dates"
    )
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument(
        "--exercise-date",
        help="Also exercise selected-resource city and multi-hop routes on this saved date",
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    with sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        days = args.date or [
            row[0]
            for row in db.execute("SELECT day FROM availability_days ORDER BY day")
        ]
    routing = RoutingRules.load(args.database.parent / "search-routing.json")
    snapshot = AvailabilitySnapshot(args.database)
    try:
        for day_string in days:
            loaded = perf_counter()
            rooms = snapshot.rooms(day_string)
            records = {}
            for room in rooms:
                key = str(room.library.id), room.room.resource_type
                records[key] = (
                    Filters.model_validate(
                        snapshot.reservation_filters(*key, day_string)
                    ),
                    [
                        Desk.model_validate(raw)
                        for raw in snapshot.availability(*key, day_string)
                    ],
                )
            day = DayData(
                date.fromisoformat(day_string),
                rooms,
                records,
                datetime.now(UTC),
                0,
                routing,
            )
            print(
                json.dumps(
                    {
                        "date": day_string,
                        "load_ms": round(1000 * (perf_counter() - loaded), 2),
                        "rooms": len(rooms),
                        "desks": sum(len(desks) for _, desks in records.values()),
                    }
                )
            )
            cases = [
                (scope, hops, duration)
                for scope, hops in [
                    ("off", 0),
                    ("room-only", 1),
                    ("library-only", 1),
                    ("city-hopping", 1),
                ]
                for duration in [120, 240, 360, 480]
            ]
            cases += [("city-hopping", hops, 480) for hops in [2, 3]]
            for scope, hops, duration in cases:
                p = replay_parameters(
                    day.day, duration, hopping_scope=scope, max_hops=hops
                )
                timings = []
                for _ in range(args.repeat):
                    started = perf_counter()
                    result = day.search(p, set())
                    timings.append(1000 * (perf_counter() - started))
                    validate(result, p, day)
                print(
                    json.dumps(
                        {
                            "date": day_string,
                            "duration": duration,
                            "scope": scope,
                            "max_hops": hops,
                            "median_ms": round(median(timings), 2),
                            "max_ms": round(max(timings), 2),
                            "plans": len(result.itineraries),
                            "tiers": dict(
                                Counter(plan.scope for plan in result.itineraries)
                            ),
                            "best_score": round(result.itineraries[0].score, 2)
                            if result.itineraries
                            else None,
                        }
                    ),
                    flush=True,
                )
            if day_string == args.exercise_date:
                exercise_special_routes(day, args.repeat)
    finally:
        snapshot.close()


if __name__ == "__main__":
    main()
