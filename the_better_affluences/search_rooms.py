"""Search locally catalogued room types for an available desk."""

import argparse
import logging
import sqlite3
from contextlib import closing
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
            start=args.start, duration=args.duration, people=args.people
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
                client, rooms, parameters, on_checked=lambda: progress.advance(task)
            )
    except (ValueError, NotImplementedError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Search failed: {exc}\n")
    # JSON output stays usable by other tools; progress and logs go to stderr.
    print(result.model_dump_json(indent=2))
    if result.failures:
        parser.exit(2, "Search incomplete; see failures in the output.\n")


if __name__ == "__main__":
    main()
