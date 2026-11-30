import pytest
from pydantic import ValidationError

from the_better_affluences.core.search import (
    Desk,
    Room,
    SearchParameters,
    desk_matches,
    interval,
    load_rooms,
    search_rooms,
)


def parameters(**kwargs):
    return SearchParameters(start="2099-12-01T09:00", duration=60, **kwargs)


def desk(hours=None, **kwargs):
    return Desk(
        resource_id=1,
        resource_name="Desk",
        resource_type=10,
        site_timezone="Europe/Rome",
        static_time_slot=False,
        hours=hours
        if hours is not None
        else [
            {
                "hour": hour,
                "state": "available",
                "granularity": 30,
                "places_bookable": 1,
            }
            for hour in ["09:00", "09:30"]
        ],
        **kwargs,
    )


def room():
    return Room.model_validate(
        {
            "library": {
                "id": "11111111-1111-1111-1111-111111111111",
                "slug": "test",
                "primary_name": "Test",
                "status": [],
                "booking_available": True,
            },
            "room": {
                "resource_type": 10,
                "image": None,
                "localized_description": "Study",
            },
        }
    )


def test_continuous_interval():
    start, end = interval(parameters(), "Europe/Rome")
    assert desk_matches(desk(), start, end)
    assert not desk_matches(desk(hours=desk().hours[:1]), start, end)
    blocked = desk()
    blocked.hours[1].places_bookable = 0
    assert not desk_matches(blocked, start, end)
    blocked = desk()
    blocked.hours[1].state = "full"
    assert not desk_matches(blocked, start, end)
    assert not desk_matches(desk(min_places=2), start, end)
    assert not desk_matches(desk(), start, end.replace(minute=45))


def test_input_validation():
    with pytest.raises(NotImplementedError, match="Not implemented"):
        parameters(people=2)
    with pytest.raises(ValidationError):
        parameters(people=0)
    with pytest.raises(ValidationError):
        SearchParameters(start="2099-12-01T09:00", duration=0)
    with pytest.raises(ValueError, match="Cross-midnight"):
        interval(SearchParameters(start="2099-12-01T23:30", duration=60), "Europe/Rome")


class FakeAPI:
    def reservation_filters(self, site_id, type_id, date):
        assert date == "2099-12-01"
        return {"durations": [30, 60]}

    def availability(self, *args):
        return [desk().model_dump()]


def test_matching_and_progress():
    progress = []
    result = search_rooms(
        FakeAPI(), [room()], parameters(), on_checked=lambda: progress.append(1)
    )
    assert len(result.matches) == 1
    assert result.matches[0].desks[0].resource_id == 1
    assert result.failures == []
    assert progress == [1]


def test_failure_is_separate_from_no_availability():
    class Broken(FakeAPI):
        def availability(self, *args):
            return {"unexpected": True}

    progress = []
    result = search_rooms(
        Broken(), [room()], parameters(), on_checked=lambda: progress.append(1)
    )
    assert result.matches == []
    assert len(result.failures) == 1
    assert progress == [1]

    class Empty(FakeAPI):
        def availability(self, *args):
            return []

    result = search_rooms(Empty(), [room()], parameters())
    assert result.matches == result.failures == []


def test_unsupported_duration_skips_availability():
    class Unsupported(FakeAPI):
        def reservation_filters(self, *args):
            return {"durations": [30]}

        def availability(self, *args):
            pytest.fail("Should not request availability")

    assert search_rooms(Unsupported(), [room()], parameters()).matches == []


def test_missing_database_does_not_create_file(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError, match="fetch_static_data"):
        load_rooms(path)
    assert not path.exists()
