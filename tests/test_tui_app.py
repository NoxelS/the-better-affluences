import asyncio
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from test_search import desk, room
from textual.widgets import DataTable, Input, Select, Static

from the_better_affluences.core.search import Filters
from the_better_affluences.tui.app import (
    AvailabilityScreen,
    BootScreen,
    DateScreen,
    ResultsScreen,
    SearchApp,
    SearchScreen,
)
from the_better_affluences.tui.service import DayData


async def no_hold():
    pass


def clock():
    return datetime(2099, 12, 1, 8, tzinfo=ZoneInfo("Europe/Rome"))


class Service:
    def __init__(self):
        self.calls = []
        self.fail = False

    async def load_email(self):
        return "person@example.org"

    async def load_search_settings(self):
        return {}

    async def save_search_settings(self, value):
        pass

    async def save_email(self, value):
        self.email = value

    async def load_static(self, progress):
        progress("Libraries 1/1")
        return [room()]

    async def load_day(self, rooms, day, progress, *, force=False):
        self.calls.append((day, force))
        progress("Room types 1/1")
        if self.fail:
            raise ValueError("Bad response")
        return DayData(
            day,
            rooms,
            {(str(room().library.id), 10): (Filters(durations=[60, 120]), [desk()])},
            datetime.now(UTC),
            float("inf"),
        )

    async def saved_static(self):
        raise FileNotFoundError("No saved libraries")

    async def saved_day(self, day):
        raise FileNotFoundError("No saved day")


async def settle(app, pilot):
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()
    if (
        isinstance(app.screen, BootScreen)
        and app.boot_ready
        and not app.start_requested
    ):
        await pilot.click("#start-rooms")
        await app.workers.wait_for_complete()
        await pilot.pause()


@pytest.mark.parametrize("first", ["fetch", "hold"])
def test_boot_requires_both_fetch_and_minimum_display_time(first):
    async def scenario():
        fetch = asyncio.Event()
        hold = asyncio.Event()

        class Delayed(Service):
            async def load_static(self, progress):
                await fetch.wait()
                return [room()]

        app = SearchApp(service=Delayed(), clock=clock, startup_wait=hold.wait)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            (fetch if first == "fetch" else hold).set()
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            fetch.set()
            hold.set()
            await settle(app, pilot)
            assert isinstance(app.screen, SearchScreen)

    asyncio.run(scenario())


def test_keyboard_flow_search_details_and_back_preserve_draft_without_requests():
    async def scenario():
        service = Service()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await settle(app, pilot)
            assert isinstance(app.screen, SearchScreen)
            assert app.focused.id == "start"
            app.screen.query_one("#start", Input).value = "09:00"
            app.screen.query_one("#duration", Select).value = 60
            await pilot.press("enter")
            await settle(app, pilot)
            assert isinstance(app.screen, ResultsScreen)
            assert app.screen.query_one(DataTable).row_count == 1
            await pilot.press("enter")
            await pilot.pause()
            assert "Desk" in str(app.screen.query_one("#detail-text", Static).render())
            await pilot.press("escape", "e")
            await pilot.pause()
            assert isinstance(app.screen, SearchScreen)
            assert app.screen.query_one("#start", Input).value == "09:00"
            assert app.screen.query_one("#duration", Select).value == 60
            assert len(service.calls) == 1
            await pilot.press("f2")
            await pilot.pause()
            assert isinstance(app.screen, DateScreen)

    asyncio.run(scenario())


def test_custom_date_rejects_bad_input_then_confirms_and_allows_normal_typing():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            await pilot.press("f2")
            await pilot.press("d")
            assert app.focused.id == "custom-date"
            await pilot.press("q", "j", "k", "s", "e", "/")
            assert app.screen.query_one(Input).value == "qjkse/"
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, DateScreen)
            assert app.focused.id == "custom-date"
            app.screen.query_one(Input).value = "2099-12-10"
            await pilot.press("enter")
            await settle(app, pilot)
            assert isinstance(app.screen, SearchScreen)
            assert app.selected_day == date(2099, 12, 10)

    asyncio.run(scenario())


def test_availability_error_has_retry_and_does_not_masquerade_as_empty_results():
    async def scenario():
        service = Service()
        service.fail = True
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            assert isinstance(app.screen, AvailabilityScreen)
            assert "Bad response" in str(
                app.screen.query_one("#load-error", Static).render()
            )
            service.fail = False
            await pilot.click("#retry-load")
            await settle(app, pilot)
            assert isinstance(app.screen, SearchScreen)

    asyncio.run(scenario())


def test_results_filter_and_refresh_are_keyboard_accessible():
    async def scenario():
        service = Service()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(app, pilot)
            app.screen.query_one("#start", Input).value = "09:00"
            app.screen.query_one("#duration", Select).value = 60
            await pilot.press("f5")
            await settle(app, pilot)
            await pilot.press("/")
            await pilot.press("q")
            assert app.screen.query_one(DataTable).row_count == 0
            assert len(service.calls) == 1
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen.query_one(DataTable).row_count == 1
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert isinstance(app.screen, ResultsScreen)
            assert service.calls[-1] == (date(2099, 12, 1), True)

    asyncio.run(scenario())


def test_cancelled_date_cannot_navigate_after_a_late_completion():
    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()

        class Slow(Service):
            async def load_day(self, *args, **kwargs):
                entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()
                return await super().load_day(*args, **kwargs)

        app = SearchApp(service=Slow(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.click("#start-rooms")
            await asyncio.wait_for(entered.wait(), 2)
            await pilot.press("escape")
            assert isinstance(app.screen, DateScreen)
            release.set()
            await settle(app, pilot)
            assert isinstance(app.screen, DateScreen)

    asyncio.run(scenario())


def test_help_can_remain_open_while_loading_completes():
    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()

        class Slow(Service):
            async def load_day(self, *args, **kwargs):
                entered.set()
                await release.wait()
                return await super().load_day(*args, **kwargs)

        app = SearchApp(service=Slow(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.click("#start-rooms")
            await entered.wait()
            await pilot.press("f1")
            release.set()
            await settle(app, pilot)
            assert "KEYBOARD HELP" in str(
                app.screen.query_one(".dialog-title", Static).render()
            )
            await pilot.press("escape")
            await settle(app, pilot)
            assert isinstance(app.screen, SearchScreen)

    asyncio.run(scenario())


def test_library_picker_retains_selection_when_filtered():
    async def scenario():
        from textual.widgets import SelectionList

        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            await pilot.press("f3")
            await pilot.pause()
            selection = app.screen.query_one(SelectionList)
            selection.select(str(room().library.id))
            app.screen.query_one(Input).value = "does not match"
            await pilot.pause()
            await pilot.click("#apply-libraries")
            await pilot.pause()
            assert app.library_ids == {str(room().library.id)}

    asyncio.run(scenario())


def test_custom_date_remains_selected_after_returning_to_dates():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            await pilot.press("f2")
            await pilot.press("d")
            app.screen.query_one(Input).value = "2099-12-10"
            await pilot.press("enter")
            await settle(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            assert app.focused.id == "custom-date"
            await pilot.press("enter")
            await settle(app, pilot)
            assert app.selected_day == date(2099, 12, 10)

    asyncio.run(scenario())


def test_search_action_fits_a_standard_terminal_without_scrolling():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await settle(app, pilot)
            action = app.screen.query_one("#submit-search")
            assert action.region.bottom <= app.screen.query_one("Footer").region.y

    asyncio.run(scenario())


def test_date_choices_roll_forward_at_rome_midnight():
    async def scenario():
        current = [datetime(2099, 12, 1, 23, 59, tzinfo=ZoneInfo("Europe/Rome"))]
        app = SearchApp(
            service=Service(), clock=lambda: current[0], startup_wait=no_hold
        )
        async with app.run_test() as pilot:
            await settle(app, pilot)
            await pilot.press("f2")
            current[0] += timedelta(minutes=2)
            app.screen.refresh_status()
            assert app.screen.choices[0] == date(2099, 12, 2)

    asyncio.run(scenario())


def test_empty_day_explains_why_search_is_unavailable():
    async def scenario():
        class Empty(Service):
            async def load_day(self, rooms, day, progress, **kwargs):
                return DayData(day, [], {}, datetime.now(UTC), float("inf"))

        app = SearchApp(service=Empty(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            assert app.screen.query_one("#submit-search").disabled
            assert "No supported durations" in str(
                app.screen.query_one("#search-status", Static).render()
            )

    asyncio.run(scenario())
