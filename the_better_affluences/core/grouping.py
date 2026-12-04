"""Build exact group windows from independently bookable desks in one room."""

import re
from collections import defaultdict
from functools import cache
from itertools import combinations, islice, product

from .hopping import AvailableDesk

# The number is the desk's visible label, not its API ID or a suffix such as Ala E 3.
DESK_LABEL = re.compile(
    r"^\s*(?:(?:desk|seat|posto|postazione|tavolo)\s+(?:n\.?\s*)?)?"
    r"#?\s*(\d+)(?=\s|[-–—:/]|$)",
    re.IGNORECASE,
)


def _consecutive(indices, numbers, size):
    by_number = defaultdict(list)
    for index in indices:
        if numbers[index] is not None:
            by_number[numbers[index]].append(index)
    for first in sorted(by_number):
        # Limit the test by the number of distinct desks, even for large inputs.
        if size <= len(by_number) and all(
            number in by_number for number in range(first, first + size)
        ):
            yield from product(*(by_number[n] for n in range(first, first + size)))


def group_desks(desks: list[AvailableDesk], size: int, adjacent: bool, limit: int):
    if len(desks) < size:
        return []
    numbers = []
    windows = defaultdict(list)
    for index, desk in enumerate(desks):
        match = DESK_LABEL.match(desk.desk.resource_name)
        numbers.append(int(match[1]) if match else None)
        for start, ends in desk.windows.items():
            for end in ends:
                # The caller supplies one Affluences room type. If routing supplies
                # finer room identities, never mix different rooms or unknown desks.
                windows[
                    (desk.physical_room, desk.desk.site_timezone, start, end)
                ].append(index)

    @cache
    def candidates(indices):
        groups = (
            _consecutive(indices, numbers, size)
            if adjacent
            else combinations(indices, size)
        )
        # All choices for the same room and window have the same route cost.
        # Keep K plus two: an identical group on either neighboring leg may
        # rule out up to two otherwise equivalent choices.
        return tuple(islice(groups, limit + 2))

    paths = defaultdict(lambda: defaultdict(list))
    for (_, _, start, end), indices in windows.items():
        if len(indices) >= size:
            for group in candidates(tuple(indices)):
                paths[group][start].append(end)
    return [
        AvailableDesk(
            room=desks[group[0]].room,
            desk=desks[group[0]].desk,
            key=(
                *desks[group[0]].key[:2],
                tuple(desks[i].desk.resource_id for i in group),
            ),
            physical_room=desks[group[0]].physical_room,
            city=desks[group[0]].city,
            windows={start: tuple(sorted(ends)) for start, ends in options.items()},
            companions=tuple(desks[i].desk for i in group[1:]),
        )
        for group, options in paths.items()
    ]
