"""Command-line interface."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Find and book rooms on Affluences in Padova."
    )
    parser.parse_args()
