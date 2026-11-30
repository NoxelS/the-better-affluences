"""Search locally catalogued room types for an available desk."""

import argparse
import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from zoneinfo import ZoneInfo

from rich.console import Console
from rich.logging import RichHandler
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TextColumn,
    TimeElapsedColumn,
)

from .core.availability_data import DEFAULT_AVAILABILITY_DATABASE, AvailabilitySnapshot
from .core.search import SearchParameters, search_rooms
from .core.search_config import RoutingRules

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--start", required=True, help="ISO date/time; defaults to Europe/Rome timezone"
    )
    parser.add_argument(
        "--duration", required=True, type=int, help="Duration in minutes"
    )
    parser.add_argument("--people", type=int, default=1)
    parser.add_argument(
        "--hopping-scope",
        choices=["off", "room-only", "library-only", "city-hopping"],
        default="city-hopping",
        help="Maximum movement scope; single-desk plans always rank first",
    )
    parser.add_argument("--max-hops", type=int, default=1)
    parser.add_argument(
        "--min-stay-duration",
        type=int,
        help="Minimum minutes per desk; defaults to min(60, duration)",
    )
    parser.add_argument("--max-wait-room", type=int, default=0)
    parser.add_argument("--max-wait-library", type=int, default=30)
    parser.add_argument("--max-wait-city", type=int, default=30)
    parser.add_argument("--max-results", type=int, default=100)
    parser.add_argument(
        "--routing",
        help="Room mapping / travel JSON; defaults to search-routing.json beside the database",
    )
    parser.add_argument("--database", default=str(DEFAULT_AVAILABILITY_DATABASE))
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    console = Console(stderr=True)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False, markup=False)],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        parameters = SearchParameters(
            start=args.start,
            duration=args.duration,
            people=args.people,
            hopping_scope=args.hopping_scope,
            max_hops=args.max_hops,
            min_stay_duration=args.min_stay_duration,
            max_wait_room=args.max_wait_room,
            max_wait_library=args.max_wait_library,
            max_wait_city=args.max_wait_city,
            max_results=args.max_results,
        )
        with (
            closing(AvailabilitySnapshot(args.database)) as client,
            Progress(
                TextColumn("Searching rooms"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                console=console,
            ) as progress,
        ):
            rooms = client.rooms(
                parameters.start.astimezone(ZoneInfo("Europe/Rome")).date().isoformat()
            )
            logger.info("Checking %d room types locally", len(rooms))
            task = progress.add_task("Search", total=len(rooms))
            result = search_rooms(
                client,
                rooms,
                parameters,
                on_checked=lambda: progress.advance(task),
                routing=RoutingRules.load(
                    args.routing or Path(args.database).parent / "search-routing.json"
                ),
            )
    except (ValueError, NotImplementedError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Search failed: {exc}\n")
    # JSON output stays usable by other tools; progress and logs go to stderr.
    print(result.model_dump_json(indent=2))
    if result.failures:
        parser.exit(2, "Search incomplete; see failures in the output.\n")


if __name__ == "__main__":
    main()
