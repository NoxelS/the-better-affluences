"""Non-interactive commands sharing the TUI's catalogue, cache and bookings."""

import asyncio
import hashlib
import json
import os
import re
import sys
from dataclasses import asdict
from datetime import date, datetime
from itertools import chain, groupby, pairwise
from pathlib import Path

from pydantic import TypeAdapter

from .core.booking import ROME, BookingStay
from .core.search import SearchParameters, interval, search_rooms
from .core.statistics import summarize_libraries

VERSION = 1
STAYS = TypeAdapter(list[BookingStay])


def add_commands(parser):
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("tui", help="Open the interactive terminal interface (default)")
    libraries = commands.add_parser("libraries", help="List libraries and room types")
    overview = commands.add_parser("overview", help="Summarize availability for a day")
    search = commands.add_parser("search", help="Find ranked plans without booking")
    book = commands.add_parser(
        "book", help="Preview or request a previously shown plan"
    )
    for command in (search, libraries, overview, book):
        command.add_argument("--format", choices=("text", "json"), default="text")
    for command in (search, libraries, overview):
        command.add_argument(
            "--library",
            action="append",
            default=[],
            help="Library UUID or unique name substring; repeat for multiple libraries",
        )
        command.add_argument(
            "--verbose", action="store_true", help="Progress on stderr"
        )
    for command in (search, overview):
        freshness = command.add_mutually_exclusive_group()
        freshness.add_argument(
            "--refresh", action="store_true", help="Bypass availability cache"
        )
        freshness.add_argument(
            "--offline", action="store_true", help="Use a saved day; no HTTP"
        )
        command.add_argument(
            "--room",
            action="append",
            default=[],
            help="Room name substring; repeat for alternatives",
        )
    overview.add_argument("--date", required=True, type=date.fromisoformat)
    search.add_argument(
        "--start", required=True, help="ISO date/time; local times use Europe/Rome"
    )
    search.add_argument("--duration", required=True, type=int, help="Minutes")
    search.add_argument(
        "--people", type=int, default=1, help="Desks per stay (default: 1)"
    )
    search.add_argument(
        "--adjacent",
        action="store_true",
        help="Require consecutive desk numbers in each stay",
    )
    search.add_argument(
        "--hopping-scope",
        choices=("off", "room-only", "library-only", "city-hopping"),
        default="city-hopping",
    )
    for name, default in (
        ("max-hops", 1),
        ("min-stay-duration", None),
        ("max-wait-room", 0),
        ("max-wait-library", 30),
        ("max-wait-city", 30),
        ("max-results", 10),
    ):
        search.add_argument(f"--{name}", type=int, default=default)
    book.add_argument(
        "--plan-file", required=True, help="Search JSON file, or - for stdin"
    )
    book.add_argument(
        "--plan-id", required=True, help="Exact plan ID from search output"
    )
    emails = book.add_mutually_exclusive_group()
    emails.add_argument(
        "--email",
        action="append",
        help="Participant email; repeat once per person in desk order",
    )
    emails.add_argument(
        "--emails-file",
        type=Path,
        help="Read one email per line instead of passing --email",
    )
    book.add_argument(
        "--submit",
        action="store_true",
        help="Request each reviewed stay; default is preview",
    )


def _libraries(rooms):
    libraries = {}
    for item in rooms:
        key = str(item.library.id)
        library = libraries.setdefault(
            key, {"library_id": key, "library": item.library.primary_name, "rooms": []}
        )
        library["rooms"].append(
            {
                "room_type": item.room.resource_type,
                "room": item.room.localized_description,
            }
        )
    return libraries


def _select(rooms, libraries, library_queries, room_queries):
    ids = set()
    for query in library_queries:
        needle = query.strip().casefold()
        exact = [
            key
            for key, entry in libraries.items()
            if needle in (key, entry["library"].casefold())
        ]
        matches = exact or [
            key
            for key, entry in libraries.items()
            if needle and needle in entry["library"].casefold()
        ]
        if len(matches) != 1:
            names = ", ".join(libraries[key]["library"] for key in matches)
            detail = f"ambiguous ({names})" if matches else "not found"
            raise ValueError(
                f"Library {query!r}: {detail}; run libraries to list names and IDs"
            )
        ids.add(matches[0])
    selected = [item for item in rooms if not ids or str(item.library.id) in ids]
    if room_queries:
        names = [name.strip().casefold() for name in room_queries]
        for name in names:
            if not name or not any(
                name in item.room.localized_description.casefold() for item in selected
            ):
                raise ValueError(f"Room {name!r} not found in the selected libraries")
        selected = [
            item
            for item in selected
            if any(name in item.room.localized_description.casefold() for name in names)
        ]
    return selected


def _plan_id(stays):
    return hashlib.sha256(STAYS.dump_json(stays)).hexdigest()[:24]


def _plan(itinerary):
    stays = [
        BookingStay.from_match(stay, desk)
        for stay in itinerary.stays
        for desk in stay.desks
    ]
    return {
        "plan_id": _plan_id(stays),
        "hops": itinerary.hops,
        "people": len(itinerary.stays[0].desks),
        "scope": itinerary.scope,
        "gap_minutes": itinerary.gap_minutes,
        "seated_minutes": itinerary.seated_minutes,
        "score": itinerary.score,
        "stays": STAYS.dump_python(stays, mode="json"),
        "transfers": [
            transfer.model_dump(mode="json") for transfer in itinerary.transfers
        ],
    }


def _read_plan(source, plan_id):
    report = (
        json.load(sys.stdin)
        if source == "-"
        else json.loads(Path(source).read_text(encoding="utf-8"))
    )
    if (
        not isinstance(report, dict)
        or report.get("schema_version") != VERSION
        or not isinstance(report.get("plans"), list)
    ):
        raise ValueError("Use JSON output from the search command")
    candidates = [
        plan
        for plan in report["plans"]
        if isinstance(plan, dict) and plan.get("plan_id") == plan_id
    ]
    if len(candidates) != 1:
        raise ValueError("Expected exactly one matching plan ID in the search JSON")
    stays = STAYS.validate_python(candidates[0].get("stays"))
    if not stays or _plan_id(stays) != plan_id:
        raise ValueError("The plan ID does not match these exact stays")
    segments = [
        list(group)
        for _, group in groupby(stays, key=lambda stay: (stay.start, stay.end))
    ]
    if any(a[0].end > b[0].start for a, b in pairwise(segments)):
        raise ValueError("Booking segments must be ordered and non-overlapping")
    if len({stay.start.date() for stay in stays}) != 1:
        raise ValueError("All stays must be on the same day")
    size = len(segments[0])
    if candidates[0].get("people", 1) != size or any(
        len(segment) != size
        or len({stay.desk_id for stay in segment}) != size
        or len({(stay.library_id, stay.room_type) for stay in segment}) != 1
        for segment in segments
    ):
        raise ValueError(
            "Each segment needs the same number of distinct desks in one room"
        )
    return segments


def _show(args, report, lines):
    if args.format == "json":
        print(json.dumps({"schema_version": VERSION, **report}, ensure_ascii=False))
    else:
        print("\n".join(lines))


def _stay_line(stay):
    return (
        f"{stay['start'][:10]} {stay['start'][11:16]}–{stay['end'][11:16]} "
        f"{stay['library']} / {stay['room']} / {stay['desk']} (ID {stay['desk_id']})"
    )


async def _emails(args, service, count):
    if args.emails_file is not None:
        emails = args.emails_file.read_text(encoding="utf-8").splitlines()
    elif args.email is not None:
        emails = args.email
    elif count == 1:
        emails = [os.environ.get("AFFLUENCES_EMAIL") or await service.load_email()]
    else:
        emails = []
    if len(emails) != count:
        raise ValueError(
            f"Provide exactly {count} emails using --email or --emails-file"
        )
    emails = [email.strip() for email in emails]
    if len({email.casefold() for email in emails}) != count:
        raise ValueError("Provide a distinct email address for each person")
    if not all(
        re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", email) for email in emails
    ):
        if count == 1 and args.email is None and args.emails_file is None:
            raise ValueError(
                "Set AFFLUENCES_EMAIL or save a valid email address in the TUI"
            )
        raise ValueError("Every participant needs a valid email address")
    return emails


async def _book(args, service):
    segments = _read_plan(args.plan_file, args.plan_id)
    stays = list(chain.from_iterable(segments))
    statuses = ["not submitted"] * len(stays)
    state = "preview"
    if args.submit:
        emails = await _emails(args, service, len(segments[0]))
        statuses = await service.request_stays(stays, emails * len(segments))
        state = (
            "confirmation requested"
            if all(status == "confirmation requested" for status in statuses)
            else "incomplete"
        )
    outcomes = [
        {**stay, "status": status}
        for stay, status in zip(
            STAYS.dump_python(stays, mode="json"), statuses, strict=True
        )
    ]
    _show(
        args,
        {
            "plan_id": args.plan_id,
            "status": state,
            "people": len(segments[0]),
            "stays": outcomes,
        },
        [f"{args.plan_id}: {state}"]
        + [f"  {_stay_line(stay)}: {stay['status']}" for stay in outcomes],
    )
    return 3 if state == "incomplete" else 0


async def run(args, service):
    if args.command == "book":
        return await _book(args, service)

    def progress(step):
        if args.verbose:
            print(step, file=sys.stderr)

    parameters = None
    if args.command == "search":
        if args.people < 1:
            raise ValueError("--people must be at least one")
        parameters = SearchParameters(
            start=datetime.fromisoformat(args.start),
            duration=args.duration,
            hopping_scope=args.hopping_scope,
            max_hops=args.max_hops,
            min_stay_duration=args.min_stay_duration,
            max_wait_room=args.max_wait_room,
            max_wait_library=args.max_wait_library,
            max_wait_city=args.max_wait_city,
            max_results=args.max_results,
        )
        start, _ = interval(parameters, "Europe/Rome")
        day = start.date()
    else:
        day = getattr(args, "date", None)

    offline = getattr(args, "offline", False)
    data = await service.saved_day(day) if offline else None
    rooms = data.rooms if data else await service.load_static(progress)
    selected = _select(
        rooms, _libraries(rooms), args.library, getattr(args, "room", [])
    )
    if args.command == "libraries":
        libraries = list(_libraries(selected).values())
        _show(
            args,
            {"libraries": libraries},
            [
                line
                for item in libraries
                for line in [
                    f"{item['library']} ({item['library_id']})",
                    *(
                        f"  {room['room']} (type {room['room_type']})"
                        for room in item["rooms"]
                    ),
                ]
            ]
            or ["No libraries found."],
        )
        return 0
    if not selected:
        raise ValueError("No room types in the selected catalogue")
    if not offline:
        data = await service.load_day(
            selected,
            day,
            progress,
            force=args.refresh,
            save_snapshot=len(selected) == len(rooms),
        )
    availability = {
        "source": "saved_snapshot"
        if offline
        else "refreshed"
        if args.refresh
        else "cache_or_network",
        "fetched_at": data.fetched_at.isoformat(),
    }
    source_note = (
        f"Availability: {availability['source']} ({availability['fetched_at']})."
    )
    if args.command == "overview":
        stats = await asyncio.to_thread(
            summarize_libraries, selected, data.records, day=day
        )
        _show(
            args,
            {"date": day.isoformat(), "availability": availability, **asdict(stats)},
            [
                source_note,
                *[
                    f"{item.name}: {item.available_minutes} available seat-minutes; "
                    f"{item.analyzed_seats}/{item.seats} desks analysed; max {item.max_minutes} min at one desk"
                    for item in stats.libraries
                ],
            ],
        )
        return 0

    result = await asyncio.to_thread(
        search_rooms,
        data,
        selected,
        parameters,
        routing=data.routing,
        group_size=args.people,
        adjacent=args.adjacent,
    )
    plans = [_plan(item) for item in result.itineraries]
    failures = [item.model_dump(mode="json") for item in result.failures]
    lines = [source_note]
    for index, plan in enumerate(plans, 1):
        lines.append(
            f"{index}. {plan['plan_id']} ({plan['people']} "
            f"{'person' if plan['people'] == 1 else 'people'}, "
            f"{plan['hops']} hops, {plan['gap_minutes']} min gap)"
        )
        lines.extend(f"   {_stay_line(stay)}" for stay in plan["stays"])
    if not plans:
        lines.append("No matching plans in the available data.")
    if result.limited:
        lines.append("Results were limited.")
    if failures:
        lines.append(
            f"Search incomplete: {len(failures)} room types could not be checked."
        )
    _show(
        args,
        {
            "start": parameters.start.astimezone(ROME).isoformat(),
            "duration_minutes": parameters.duration,
            "people": args.people,
            "adjacent": args.adjacent,
            "availability": availability,
            "plans": plans,
            "limited": result.limited,
            "failures": failures,
        },
        lines,
    )
    return 2 if failures else 0
