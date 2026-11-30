"""Consumer contracts for exact-window desk itineraries."""

from uuid import UUID

import pytest
from test_search import desk, room

from the_better_affluences.core.search import SearchParameters, search_rooms


def location(number=1, type_id=10, *, city="Padova", physical_room="A"):
    value = room().model_copy(deep=True)
    value.library.id = UUID(int=number)
    value.library.primary_name = f"Library {number}"
    value.library.location = {
        "address": {"city": city, "country_code": "IT"},
        "coordinates": {"latitude": 45.4, "longitude": 11.87 + number / 10000},
    }
    value.room.resource_type = type_id
    value.room.physical_room_id = physical_room
    return value


def seat(number, start, end, *, type_id=10, step=30, physical_room=None):
    value = desk(
        hours=[
            {
                "hour": f"{minute // 60:02}:{minute % 60:02}",
                "state": "available",
                "granularity": step,
                "places_bookable": 1,
            }
            for minute in range(start, end, step)
        ]
    ).model_copy(update={"resource_id": number, "resource_type": type_id})
    if physical_room is not None:
        value.physical_room_id = physical_room
    return value


class Snapshot:
    def __init__(self, records):
        self.records = {
            (str(r.library.id), r.room.resource_type): (durations, desks)
            for r, durations, desks in records
        }

    def reservation_filters(self, site_id, type_id, date):
        return {"durations": self.records[(site_id, type_id)][0]}

    def availability(self, site_id, type_id, date):
        return self.records[(site_id, type_id)][1]


def search(records, **kwargs):
    parameters = SearchParameters(start="2099-12-01T12:00", duration=240, **kwargs)
    return search_rooms(Snapshot(records), [r for r, _, _ in records], parameters)


def ids(plan):
    return [stay.desks[0].resource_id for stay in plan.stays]


def test_default_hopping_joins_two_bookings_even_if_total_duration_is_not_allowed():
    records = [(location(), [120], [seat(120, 720, 840), seat(140, 840, 960)])]
    result = search(records)
    assert result.matches == []
    assert ids(result.itineraries[0]) == [120, 140]
    assert result.itineraries[0].hops == 1
    assert result.itineraries[0].seated_minutes == 240
    assert result.itineraries[0].gap_minutes == 0
    assert result.itineraries[0].scope == "room-only"
    assert search(records, hopping_scope="off").itineraries == []
    assert search(records, max_hops=0).itineraries == []


@pytest.mark.parametrize("max_results", [2, 100])
def test_available_single_desks_rank_first_without_excluding_hopping_alternatives(
    max_results,
):
    records = [
        (
            location(),
            [120, 240],
            [
                seat(1, 720, 960),
                seat(4, 720, 960),
                seat(2, 720, 840),
                seat(3, 840, 960),
            ],
        )
    ]
    result = search(records, max_results=max_results)
    assert [ids(plan) for plan in result.itineraries[:2]] == [[1], [4]]
    assert all(plan.hops == 0 and plan.score == 100 for plan in result.itineraries[:2])
    if max_results == 2:
        assert len(result.itineraries) == 2 and result.limited
    else:
        assert any(ids(plan) == [2, 3] for plan in result.itineraries[2:])
        assert all(
            plan.hops > 0 and plan.score < 100 for plan in result.itineraries[2:]
        )
        assert not result.limited


def test_zero_hops_rank_before_hopping_options_in_other_selected_libraries():
    records = [
        (location(), [120], [seat(1, 720, 840), seat(2, 840, 960)]),
        (location(number=2), [240], [seat(99, 720, 960)]),
    ]
    result = search(records)
    assert ids(result.itineraries[0]) == [99]
    assert any(ids(plan) == [1, 2] for plan in result.itineraries[1:])


def test_minimum_stay_requires_switching_before_the_first_desk_runs_out():
    records = [
        (location(), [60, 90, 120, 150, 180], [seat(1, 720, 900), seat(2, 840, 960)])
    ]
    plan = search(records, min_stay_duration=90).itineraries[0]
    assert ids(plan) == [1, 2]
    assert plan.stays[0].end.strftime("%H:%M") == "14:00"
    assert search(records, min_stay_duration=150).itineraries == []


def test_gap_is_bounded_per_move_and_reduces_seated_time_without_extending_end():
    first, second = location(), location(type_id=11, physical_room="B")
    records = [
        (first, [120], [seat(1, 720, 840)]),
        (second, [90], [seat(2, 870, 960, type_id=11)]),
    ]
    plan = search(records).itineraries[0]
    assert plan.scope == "library-only"
    assert plan.end.strftime("%H:%M") == "16:00"
    assert plan.gap_minutes == 30
    assert plan.seated_minutes == 210
    assert plan.transfers[0].gap_minutes == 30
    assert search(records, max_wait_library=29).itineraries == []
    assert search(records, hopping_scope="room-only").itineraries == []


def test_same_room_defaults_to_no_gap_and_accepts_explicit_override():
    records = [(location(), [90, 120], [seat(1, 720, 840), seat(2, 870, 960)])]
    assert search(records).itineraries == []
    assert search(records, max_wait_room=30).itineraries[0].gap_minutes == 30


def test_city_moves_need_same_city_and_enough_time_to_walk():
    first, second = location(), location(number=2)
    records = [(first, [120], [seat(1, 720, 840)]), (second, [90], [seat(2, 870, 960)])]
    plan = search(records).itineraries[0]
    assert plan.scope == "city-hopping"
    assert 0 < plan.transfers[0].travel_minutes <= 30
    assert search(records, hopping_scope="library-only").itineraries == []
    second.library.location["address"]["city"] = "Vicenza"
    assert search(records).itineraries == []
    second.library.location["address"]["city"] = "Padova"
    second.library.location["coordinates"]["latitude"] = 46.0
    assert search(records).itineraries == []


def test_unknown_physical_rooms_are_not_claimed_to_be_the_same_room():
    value = location()
    value.room.physical_room_id = None
    records = [(value, [120], [seat(1, 720, 840), seat(2, 840, 960)])]
    assert search(records, hopping_scope="room-only").itineraries == []
    assert search(records).itineraries[0].scope == "library-only"


def test_hop_budget_supports_multiple_moves_and_minimum_applies_to_last_stay():
    records = [
        (
            location(),
            [60, 90],
            [seat(1, 720, 810), seat(2, 810, 900), seat(3, 900, 960)],
        )
    ]
    assert search(records).itineraries == []
    plan = search(records, max_hops=2).itineraries[0]
    assert ids(plan) == [1, 2, 3]
    assert plan.hops == 2
    assert search(records, max_hops=2, min_stay_duration=90).itineraries == []


def test_score_bands_preserve_scope_order_and_penalize_waiting():
    records = [
        (
            location(),
            [90, 120],
            [
                seat(1, 720, 960),
                seat(2, 720, 840),
                seat(3, 840, 960),
                seat(4, 870, 960),
            ],
        ),
        (
            location(type_id=11, physical_room="B"),
            [90, 120],
            [seat(5, 840, 960, type_id=11), seat(6, 870, 960, type_id=11)],
        ),
        (location(number=2), [90], [seat(7, 870, 960)]),
    ]
    plans = search(records).itineraries
    assert plans[0].scope == "room-only"
    scores = [plan.score for plan in plans]
    assert scores == sorted(scores, reverse=True)
    for plan in plans:
        low, high = {
            "off": (100, 100),
            "room-only": (75, 99),
            "library-only": (50, 74),
            "city-hopping": (25, 49),
        }[plan.scope]
        assert low <= plan.score <= high
    best = lambda pair: max(plan.score for plan in plans if tuple(ids(plan)) == pair)
    assert best((2, 5)) > best((2, 6))


def test_mixed_slot_granularities_and_illegal_duration_are_not_rounded():
    records = [(location(), [90, 150], [seat(1, 720, 870), seat(2, 870, 960, step=15)])]
    assert ids(search(records).itineraries[0]) == [1, 2]
    assert search([(location(), [120], records[0][2])]).itineraries == []


@pytest.mark.parametrize(
    "values",
    [
        {"max_hops": -1},
        {"max_wait_room": -1},
        {"max_wait_library": -1},
        {"max_wait_city": -1},
        {"min_stay_duration": 0},
        {"min_stay_duration": 241},
        {"hopping_scope": "country"},
        {"max_results": 0},
        {"max_results": 1001},
    ],
)
def test_invalid_hopping_parameters_are_rejected(values):
    with pytest.raises(ValueError):
        SearchParameters(start="2099-12-01T12:00", duration=240, **values)


def test_short_requests_get_a_short_default_minimum_but_explicit_minimum_is_enforced():
    value = SearchParameters(start="2099-12-01T12:00", duration=30)
    assert value.min_stay_duration == 30
    with pytest.raises(ValueError, match="Minimum stay"):
        SearchParameters(start="2099-12-01T12:00", duration=30, min_stay_duration=60)


def test_same_desk_cannot_be_split_to_bypass_maximum_booking_duration():
    assert search([(location(), [120], [seat(1, 720, 960)])]).itineraries == []


def test_unknown_city_or_coordinates_cannot_produce_a_city_route():
    first, second = location(), location(number=2)
    records = [(first, [120], [seat(1, 720, 840)]), (second, [90], [seat(2, 870, 960)])]
    del second.library.location["coordinates"]
    assert search(records).itineraries == []


def test_multi_hop_best_scores_match_exhaustive_small_schedules():
    """Independent 30-minute occupancy oracle; includes late and early switches."""
    import random

    for seed in range(35):
        rng = random.Random(seed)
        locations = [
            location(),
            location(type_id=11, physical_room="B"),
            location(number=2),
        ]
        records, resources = [], []
        for index, value in enumerate(locations):
            desks = []
            for identity in range(2):
                available = {
                    minute for minute in range(0, 180, 30) if rng.random() < 0.7
                }
                current = seat(
                    index * 2 + identity + 1, 720, 900, type_id=value.room.resource_type
                )
                for slot in current.hours:
                    minute = (int(slot.hour[:2]) * 60 + int(slot.hour[3:])) - 720
                    if minute not in available:
                        slot.state = "full"
                desks.append(current)
                resources.append((index, current.resource_id, available))
            records.append((value, [30, 60, 90], desks))

        max_hops, limit = 2, 7
        expected = []

        def walk(
            legs,
            tier=0,
            gaps=0,
            *,
            expected=expected,
            max_hops=max_hops,
            resources=resources,
        ):
            end = legs[-1][2] if legs else 0
            if end == 180:
                expected.append((tier, 10 * (len(legs) - 1) + gaps))
                return
            if len(legs) > max_hops:
                return
            for index, (area, _, available) in enumerate(resources):
                if legs and index == legs[-1][0]:
                    continue
                if not legs:
                    move, starts = 0, [0]
                else:
                    prior = resources[legs[-1][0]][0]
                    move = 1 if prior == area else 2 if prior < 2 and area < 2 else 3
                    starts = [end] if move == 1 else [end, end + 30]
                for start in starts:
                    if move == 3 and start == end:
                        continue  # Different libraries need positive walking time.
                    for duration in (30, 60, 90):
                        until = start + duration
                        if until <= 180 and all(
                            t in available for t in range(start, until, 30)
                        ):
                            walk(
                                [*legs, (index, start, until)],
                                max(tier, move),
                                gaps + start - end,
                            )

        walk([])
        expected.sort()
        parameters = SearchParameters(
            start="2099-12-01T12:00",
            duration=180,
            min_stay_duration=30,
            max_hops=max_hops,
            max_results=limit,
        )
        result = search_rooms(Snapshot(records), locations, parameters)
        actual = [
            (
                {"off": 0, "room-only": 1, "library-only": 2, "city-hopping": 3}[
                    plan.scope
                ],
                10 * plan.hops + plan.gap_minutes,
            )
            for plan in result.itineraries
        ]
        assert actual == expected[:limit], f"seed {seed}"


def test_local_room_mapping_and_directional_travel_override_apply_without_mutating_snapshot(
    tmp_path,
):
    from the_better_affluences.core.search_config import RoutingRules

    first, second = location(), location(number=2)
    first.room.physical_room_id = None
    mapping = tmp_path / "search-routing.json"
    mapping.write_text(
        '{"rooms": {"' + str(first.library.id) + '/10": "verified-A"}, '
        '"travel_minutes": {"'
        + str(first.library.id)
        + "/"
        + str(second.library.id)
        + '": 31}}'
    )
    rules = RoutingRules.load(mapping)
    records = [
        (first, [120], [seat(1, 720, 840), seat(2, 840, 960)]),
        (second, [90], [seat(3, 870, 960)]),
    ]
    p = SearchParameters(start="2099-12-01T12:00", duration=240)
    plans = search_rooms(
        Snapshot(records), [first, second], p, routing=rules
    ).itineraries
    assert any(plan.scope == "room-only" for plan in plans)
    assert not any(plan.scope == "city-hopping" for plan in plans)
    assert first.room.physical_room_id is None
    assert "physical_room_id" not in records[0][2][0].model_extra


def test_configured_city_travel_is_distinguished_from_an_estimate():
    from the_better_affluences.core.search_config import RoutingRules

    first, second = location(), location(number=2)
    rules = RoutingRules(travel_minutes={f"{first.library.id}/{second.library.id}": 10})
    records = [(first, [120], [seat(1, 720, 840)]), (second, [90], [seat(2, 870, 960)])]
    p = SearchParameters(start="2099-12-01T12:00", duration=240)
    (plan,) = search_rooms(
        Snapshot(records), [first, second], p, routing=rules
    ).itineraries
    assert plan.transfers[0].travel_minutes == 10
    assert not plan.transfers[0].travel_estimated


def test_two_room_hops_outrank_one_library_hop():
    first, other = location(), location(type_id=11, physical_room="B")
    records = [
        (
            first,
            [60, 90, 120],
            [seat(1, 720, 840), seat(2, 810, 900), seat(3, 900, 960)],
        ),
        (other, [120], [seat(4, 840, 960, type_id=11)]),
    ]
    plans = search(records, max_hops=2).itineraries
    assert plans[0].scope == "room-only" and plans[0].hops == 2
    assert any(plan.scope == "library-only" and plan.hops == 1 for plan in plans)
