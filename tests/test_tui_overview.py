import asyncio
from uuid import UUID

import pytest
from test_search import room
from test_tui_app import Service, clock, no_hold, settle
from textual.widgets import DataTable, Input, Select, SelectionList, Static

from the_better_affluences.tui.app import SearchApp, SearchScreen


@pytest.mark.parametrize("size", [(80, 24), (120, 40)])
def test_day_overview_is_to_the_right_and_does_not_change_with_query_or_make_requests(
    size,
):
    async def scenario():
        service = Service()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=size) as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            panel = app.screen.query_one("#search-overview")
            form = app.screen.query_one("#search-form")
            assert panel.region.x >= form.region.right
            table = app.screen.query_one("#overview-table", DataTable)
            assert table.row_count == 1
            row = str(table.get_row_at(0)[0])
            assert "Test" in row and "Max 1h" in row
            assert "1h 100.0%" in row and "2h 0.0%" in row
            assert "100.0%" in str(
                app.screen.query_one("#overview-summary", Static).render()
            )
            app.screen.query_one("#start", Input).value = "13:00"
            app.screen.query_one("#duration", Select).value = 120
            await pilot.pause()
            assert str(table.get_row_at(0)[0]) == row
            assert len(service.calls) == 1
            await pilot.press("f6")
            assert app.focused.id == "overview-table"
            table = app.screen.query_one("#overview-table", DataTable)
            await pilot.press("right", "right")
            await pilot.pause()
            if table.max_scroll_x:
                assert table.scroll_x > 0
            await pilot.press("enter")
            await pilot.pause()
            assert "1/1" in str(app.screen.query_one("#detail-text", Static).render())
            await pilot.press("escape", "f6")
            assert app.focused.id == "start"
            assert isinstance(app.screen, SearchScreen)
            assert len(service.calls) == 1

    asyncio.run(scenario())


def test_library_selection_scopes_totals_without_refetching():
    class TwoLibraries(Service):
        async def load_day(self, *args, **kwargs):
            data = await super().load_day(*args, **kwargs)
            other = room().model_copy(deep=True)
            other.library.id = UUID("22222222-2222-2222-2222-222222222222")
            other.library.primary_name = "Other library"
            data.rooms = [*data.rooms, other]
            filters, desks = next(iter(data.records.values()))
            closed = desks[0].model_copy(deep=True)
            for slot in closed.hours:
                slot.state = "full"
            data.records[(str(other.library.id), 10)] = (filters, [closed])
            return data

    async def scenario():
        service = TwoLibraries()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            assert app.screen.query_one("#overview-table", DataTable).row_count == 2
            assert "50.0%" in str(
                app.screen.query_one("#overview-summary", Static).render()
            )
            await pilot.press("f3")
            await pilot.pause()
            app.screen.query_one(SelectionList).select(str(room().library.id))
            await pilot.click("#apply-libraries")
            await pilot.pause()
            assert app.screen.query_one("#overview-table", DataTable).row_count == 1
            assert "100.0%" in str(
                app.screen.query_one("#overview-summary", Static).render()
            )
            assert len(service.calls) == 1

    asyncio.run(scenario())


def test_unsupported_seats_are_marked_unknown_instead_of_closed():
    class Unsupported(Service):
        async def load_day(self, *args, **kwargs):
            data = await super().load_day(*args, **kwargs)
            next(iter(data.records.values()))[1][0].static_time_slot = True
            return data

    async def scenario():
        app = SearchApp(service=Unsupported(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            summary = str(app.screen.query_one("#overview-summary", Static).render())
            assert "Partial" in summary
            await pilot.press("f6", "enter")
            await pilot.pause()
            assert "Static time-slot" in str(
                app.screen.query_one("#detail-text", Static).render()
            )

    asyncio.run(scenario())


def test_overview_stays_keyboard_accessible_after_narrow_resize_and_back():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            await pilot.resize_terminal(60, 20)
            await pilot.pause()
            await pilot.press("f6")
            assert app.focused.id == "overview-table"
            await pilot.press("enter")
            await pilot.pause()
            assert "Test" in str(app.screen.query_one("#detail-text", Static).render())
            await pilot.press("escape")
            await pilot.resize_terminal(120, 40)
            await pilot.pause()
            assert (
                app.screen.query_one("#search-overview").region.x
                >= app.screen.query_one("#search-form").region.right
            )

    asyncio.run(scenario())


def test_hourly_overview_changes_duration_only_when_table_is_focused():
    async def scenario():
        service = Service()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(120, 40)) as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            table = app.screen.query_one("#overview-table", DataTable)
            assert [str(column.label) for column in table.columns.values()][1:] == [
                f"{hour:02}" for hour in range(8, 19)
            ]
            assert "4h" in str(
                app.screen.query_one("#overview-summary", Static).render()
            )
            await pilot.press("f6", "1")
            assert "1h" in str(
                app.screen.query_one("#overview-summary", Static).render()
            )
            assert len(service.calls) == 1
            assert str(table.get_row_at(0)[2]) != "?"
            await pilot.press("4")
            assert "4h" in str(
                app.screen.query_one("#overview-summary", Static).render()
            )

    asyncio.run(scenario())


def test_window_colors_distinguish_zero_partial_full_and_unknown():
    from the_better_affluences.tui.overview import window_box

    assert window_box(0).style == "#000000 on #D7E0EA"
    assert window_box(0.01).style.startswith("#ff0000")
    assert window_box(50).style.startswith("#7f8000")
    assert window_box(100).style.startswith("#00ff00")
    assert str(window_box(None)) == "?"
