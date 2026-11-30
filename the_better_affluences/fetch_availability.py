"""Fetch all desks and slots for a day, independently of search duration."""

import argparse
import logging
import sqlite3
from datetime import date

import httpx
from rich.console import Console
from rich.logging import RichHandler
from rich.progress import Progress

from .core.api import AffluencesClient
from .core.availability_data import DEFAULT_AVAILABILITY_DATABASE, fetch_day
from .core.search import load_rooms
from .core.static_data import DEFAULT_DATABASE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--static-database", default=str(DEFAULT_DATABASE))
    parser.add_argument("--database", default=str(DEFAULT_AVAILABILITY_DATABASE))
    args = parser.parse_args()
    console = Console(stderr=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False, markup=False)],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        rooms = load_rooms(args.static_database)
        with AffluencesClient() as client, Progress(console=console) as progress:
            task = progress.add_task("Fetching daily availability", total=len(rooms))
            fetch_day(
                client,
                rooms,
                args.date,
                args.database,
                on_checked=lambda: progress.advance(task),
            )
    except (ValueError, OSError, sqlite3.Error, httpx.HTTPError) as exc:
        parser.exit(1, f"Fetch failed; previous snapshot retained: {exc}\n")
    console.print(f"Saved {len(rooms)} room types for {args.date} to {args.database}")


if __name__ == "__main__":
    main()
