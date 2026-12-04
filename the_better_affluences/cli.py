"""Launch the terminal interface or run a non-interactive command."""

import argparse
import asyncio
import logging
import sqlite3
from pathlib import Path

import httpx

from . import headless


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Must be a positive integer")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Search availability and request Affluences bookings."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(".data"),
        help="Local cache and snapshot directory",
    )
    parser.add_argument(
        "--concurrency",
        type=positive_int,
        default=8,
        help="Maximum simultaneous read requests (default: 8)",
    )
    headless.add_commands(parser)
    args = parser.parse_args()
    if args.command not in (None, "tui"):
        from .tui.service import SearchService

        try:
            status = asyncio.run(
                headless.run(
                    args, SearchService(args.data_dir, concurrency=args.concurrency)
                )
            )
        except (httpx.HTTPError, OSError, sqlite3.Error, ValueError, KeyError) as exc:
            parser.exit(1, f"{args.command}: {exc}\n")
        if status:
            parser.exit(status)
        return

    from textual.logging import TextualHandler

    from .tui.app import SearchApp
    from .tui.service import SearchService

    logger = logging.getLogger("the_better_affluences")
    handler = TextualHandler(stderr=False)
    previous_propagation = logger.propagate
    logger.addHandler(handler)
    logger.propagate = False
    try:
        SearchApp(
            service=SearchService(args.data_dir, concurrency=args.concurrency)
        ).run()
    finally:
        logger.removeHandler(handler)
        logger.propagate = previous_propagation
