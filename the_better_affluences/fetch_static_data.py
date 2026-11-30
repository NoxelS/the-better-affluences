"""Fetch a fresh snapshot of Padua playlist libraries and study-room types."""

import argparse
import logging
import sqlite3

import httpx
from pydantic import ValidationError
from rich.console import Console
from rich.logging import RichHandler
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from .core.api import AffluencesClient
from .core.models import Library
from .core.static_data import DEFAULT_DATABASE, fetch_records, save_records

logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", default=str(DEFAULT_DATABASE), help="SQLite snapshot path"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Show debug logs")
    args = parser.parse_args()
    console = Console(stderr=True)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False, markup=False)],
    )
    # HTTP request logging can expose query parameters and is excessively noisy.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logger.info("Discovering libraries in playlist 152")
    try:
        with (
            AffluencesClient() as client,
            Progress(
                SpinnerColumn(),
                TextColumn("{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                console=console,
            ) as progress,
        ):
            task = progress.add_task(
                "Fetching reservation types", total=None, visible=False
            )

            def discovered(total: int) -> None:
                progress.update(task, total=total, visible=total > 0)

            def completed(library: Library) -> None:
                progress.advance(task)

            records = fetch_records(
                client, on_discovered=discovered, on_library=completed
            )
        logger.info("Saving snapshot to %s", args.database)
        save_records(records, args.database)
    except (
        httpx.HTTPError,
        ValidationError,
        ValueError,
        OSError,
        sqlite3.Error,
    ) as exc:
        logger.error("Import failed: %s", exc)
        raise SystemExit(1) from exc
    logger.info(
        "Saved %d libraries and %d study-room types to %s",
        len(records),
        sum(len(record.rooms) for record in records),
        args.database,
    )


if __name__ == "__main__":
    main()
