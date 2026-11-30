from uuid import UUID

import pytest
from test_search import desk, room

from the_better_affluences.core.search import Filters
from the_better_affluences.core.statistics import summarize_libraries


def seat(resource_id, available, *, granularity=30, **kwargs):
    return desk(
        hours=[
            {
                "hour": f"{9 + i * granularity // 60:02}:{i * granularity % 60:02}",
                "state": "available" if flag else "closed",
                "granularity": granularity,
                "places_bookable": int(flag),
            }
            for i, flag in enumerate(available)
        ],
        **kwargs,
    ).model_copy(update={"resource_id": resource_id})


def overview(desks, durations=(60, 120, 180, 240)):
    value = room()
    return summarize_libraries(
        [value],
        {(str(value.library.id), 10): (Filters(durations=list(durations)), desks)},
    )


def test_library_durations_and_seat_time_use_different_denominators():
    result = overview(
        [
            seat(1, [True] * 8),
            seat(2, [True] * 4 + [False] * 4),
            seat(3, [True, True, False, True, True, False, False, False]),
            seat(4, [False] * 8),
        ]
    )
    (library,) = result.libraries
    assert library.seats == library.analyzed_seats == 4
    assert library.max_minutes == 240
    assert [library.duration_percent(minutes) for minutes in (60, 120, 180, 240)] == [
        75,
        50,
        25,
        25,
    ]
    assert library.available_minutes == 480
    assert library.total_minutes == 960
    assert result.seat_time_percent == 50


def test_free_windows_cannot_bridge_gaps_or_closed_blocks():
    value = seat(1, [True] * 4)
    value.hours[2].hour = "11:00"
    value.hours[3].hour = "11:30"
    (library,) = overview([value]).libraries
    assert library.max_minutes == 60
    assert library.duration_percent(120) == 0
    assert library.duration_percent(60) == 100


def test_booking_policy_and_slot_boundaries_limit_bookable_duration():
    (library,) = overview([seat(1, [True] * 8)], durations=(90, 120)).libraries
    assert library.max_minutes == 120
    assert library.duration_percent(60) == 0
    assert library.duration_percent(120) == 100
    assert library.duration_percent(240) == 0
    (library,) = overview(
        [seat(1, [True], granularity=120)], durations=(60, 120)
    ).libraries
    assert library.duration_percent(60) == 0
    assert library.duration_percent(120) == 100


def test_seat_time_is_weighted_by_actual_slot_length_and_zero_capacity_is_unavailable():
    first = seat(1, [True, False])
    first.hours[0].granularity = 60
    first.hours[1].hour = "10:00"
    second = seat(2, [True])
    second.hours[0].places_bookable = 0
    result = overview([first, second])
    assert result.available_minutes == 60
    assert result.total_minutes == 120
    assert result.seat_time_percent == 50


def test_overall_percentage_is_weighted_across_libraries_and_scope_can_change_locally():
    first = room()
    second = room().model_copy(deep=True)
    second.library.id = UUID("22222222-2222-2222-2222-222222222222")
    second.library.primary_name = "Other library"
    records = {
        (str(first.library.id), 10): (Filters(durations=[60]), [seat(1, [True, True])]),
        (str(second.library.id), 10): (Filters(durations=[60]), [seat(2, [False] * 6)]),
    }
    result = summarize_libraries([first, second], records)
    assert result.seat_time_percent == 25
    assert result.select({str(first.library.id)}).seat_time_percent == 100
    assert result.select(set()) == result
    assert len(result.libraries) == 2


@pytest.mark.parametrize("bad", ["static", "duplicate", "overlap", "invalid-hour"])
def test_unknown_or_malformed_seats_are_excluded_and_marked_incomplete(bad):
    value = seat(1, [True, True])
    if bad == "static":
        value.static_time_slot = True
    elif bad == "duplicate":
        value.hours[1].hour = "09:00"
    elif bad == "overlap":
        value.hours[0].granularity = 60
    else:
        value.hours[0].hour = "nope"
    result = overview([value])
    (library,) = result.libraries
    assert library.seats == 1
    assert library.analyzed_seats == 0
    assert library.unknown_seats == 1
    assert library.duration_percent(60) is None
    assert result.seat_time_percent is None
    assert library.issues


def test_closed_and_empty_data_are_different_from_unknown():
    (library,) = overview([seat(1, [False] * 8)]).libraries
    assert library.duration_percent(60) == 0
    assert library.seat_time_percent == 0
    (library,) = overview([]).libraries
    assert library.seats == 0
    assert library.seat_time_percent is None
    (library,) = overview([seat(1, [])]).libraries
    assert library.analyzed_seats == 1
    assert library.duration_percent(60) == 0
    assert library.seat_time_percent is None


def test_single_person_eligibility_and_duplicate_resource_identity():
    (library,) = overview([seat(1, [True] * 8, min_places=2)]).libraries
    assert library.duration_percent(60) == 0
    assert library.max_minutes == 0
    assert library.seat_time_percent == 0
    value = seat(2, [True, True])
    (library,) = overview([value, value]).libraries
    assert library.seats == 1
    assert library.available_minutes == 60


def test_conflicting_duplicate_times_are_unknown_without_crashing():
    value = seat(1, [True, False])
    value.hours[1].hour = value.hours[0].hour
    (library,) = overview([value]).libraries
    assert library.analyzed_seats == 0
    assert library.unknown_seats == 1


def test_a_booking_ending_at_midnight_is_unsupported_like_the_search_engine():
    value = seat(1, [True, True])
    value.hours[0].hour = "23:00"
    value.hours[1].hour = "23:30"
    (library,) = overview([value], durations=(30, 60)).libraries
    assert library.max_minutes == 30
    assert library.duration_percent(60) == 0
    assert library.seat_time_percent == 100


def test_daylight_saving_windows_follow_search_interval_rules():
    from datetime import date

    value = seat(1, [True] * 6)
    for slot, hour in zip(
        value.hours, ["01:00", "01:30", "02:00", "02:30", "03:00", "03:30"], strict=True
    ):
        slot.hour = hour
    item = room()
    result = summarize_libraries(
        [item],
        {(str(item.library.id), 10): (Filters(durations=[60, 120]), [value])},
        day=date(2030, 10, 27),
    )
    (library,) = result.libraries
    assert library.max_minutes == 60
    assert library.duration_percent(120) == 0


def test_library_aggregates_multiple_room_types_with_their_own_policies():
    first = room()
    second = room().model_copy(deep=True)
    second.room.resource_type = 11
    other = seat(2, [True] * 8)
    other.resource_type = 11
    result = summarize_libraries(
        [first, second],
        {
            (str(first.library.id), 10): (
                Filters(durations=[60]),
                [seat(1, [True] * 8)],
            ),
            (str(second.library.id), 11): (Filters(durations=[120, 240]), [other]),
        },
    )
    (library,) = result.libraries
    assert library.seats == 2
    assert library.max_minutes == 240
    assert library.duration_percent(60) == 50
    assert library.duration_percent(120) == 50
    assert library.duration_percent(240) == 50


def test_missing_room_and_conflicting_resource_records_are_visible_as_partial():
    value = room()
    missing = summarize_libraries([value], {})
    assert missing.libraries[0].issues == ("Missing room type 10",)
    first = seat(1, [True, True])
    second = seat(1, [False, False])
    (library,) = overview([first, second]).libraries
    assert library.seats == 1
    assert library.unknown_seats == 1
    assert library.seat_time_percent is None


def test_hourly_windows_count_only_fully_known_bookable_desks():
    missing = seat(3, [True] * 8)
    missing.hours = missing.hours[:2]
    (library,) = overview(
        [seat(1, [True] * 8), seat(2, [False] * 8), missing]
    ).libraries
    assert library.window_percent(9 * 60, 240) == 50
    assert library.window_percent(9 * 60, 60) == 100 * 2 / 3
    assert library.window_percent(8 * 60, 60) is None
    assert library.window_percent(9 * 60, 180) == 50
    (restricted,) = overview([seat(1, [True] * 8)], durations=(60,)).libraries
    assert restricted.window_percent(9 * 60, 120) == 0


def test_hourly_window_with_known_but_unaligned_slot_is_not_unknown():
    (library,) = overview([seat(1, [True], granularity=120)]).libraries
    assert library.window_percent(9 * 60, 60) == 0
    assert library.window_percent(10 * 60, 60) == 0
    assert library.window_percent(9 * 60, 120) == 100
