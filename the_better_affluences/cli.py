"""Launch the terminal interface."""

import argparse
import logging
from pathlib import Path


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Must be a positive integer")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Search Affluences rooms in the terminal."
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
    args = parser.parse_args()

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
