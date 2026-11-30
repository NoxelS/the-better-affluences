import asyncio

import pytest
from test_hopping import location, seat
from test_tui_app import Service, clock, no_hold, settle
from textual.widgets import DataTable, Input, Select, Static

from the_better_affluences.core.search import Filters
from the_better_affluences.tui.app import ResultsScreen, SearchApp, SearchScreen


class HoppingService(Service):
    async def load_day(self, *args, **kwargs):
        data = await super().load_day(*args, **kwargs)
        value = location()
        data.rooms = [value]
        data.records = {
            (str(value.library.id), 10): (
                Filters(durations=[120]),
                [seat(120, 720, 840), seat(140, 840, 960)],
            )
        }
        return data


@pytest.mark.parametrize("size", [(80, 24), (120, 40), (60, 20)])
def test_hopping_controls_search_timeline_and_preserved_draft(size):
    async def scenario():
        service = HoppingService()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=size) as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            screen = app.screen
            assert (
                screen.query_one("#submit-search").region.bottom
                <= screen.query_one("Footer").region.y
            )
            screen.query_one("#start", Input).value = "12:00"
            # The total window is not a legal single booking duration.
            screen.query_one("#duration", Select).value = 240
            assert screen.query_one("#hopping-scope", Select).value == "city-hopping"
            for name, value in [
                ("max-hops", "2"),
                ("min-stay", "90"),
                ("max-wait-room", "15"),
                ("max-wait-library", "20"),
                ("max-wait-city", "25"),
                ("max-results", "25"),
            ]:
                screen.query_one(f"#{name}", Input).value = value
            await pilot.press("f5")
            await settle(app, pilot)
            assert isinstance(app.screen, ResultsScreen)
            assert app.last_parameters.min_stay_duration == 90
            assert app.last_parameters.max_results == 25
            assert app.last_parameters.max_hops == 2
            assert app.last_parameters.max_wait_room == 15
            assert app.last_parameters.max_wait_library == 20
            assert app.last_parameters.max_wait_city == 25
            assert app.screen.query_one("#result-table", DataTable).row_count == 1
            assert "95.6" in str(
                app.screen.query_one("#result-table", DataTable).get_row_at(0)
            )
            await pilot.press("enter")
            await pilot.pause()
            detail = str(app.screen.query_one("#detail-text", Static).render())
            assert "120" in detail and "140" in detail
            assert "14:00" in detail and "240 min seated" in detail
            await pilot.press("escape", "e")
            await pilot.pause()
            assert isinstance(app.screen, SearchScreen)
            assert app.screen.query_one("#min-stay", Input).value == "90"
            assert app.screen.query_one("#max-results", Input).value == "25"
            app.screen.query_one("#hopping-scope", Select).value = "off"
            await pilot.pause()
            assert app.screen.query_one("#max-hops", Input).disabled
            await pilot.press("f5")
            await settle(app, pilot)
            assert app.result.itineraries == []
            assert len(service.calls) == 1

    asyncio.run(scenario())


def test_invalid_hopping_input_stays_in_form_with_explanation():
    async def scenario():
        app = SearchApp(service=HoppingService(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            app.screen.query_one("#max-wait-library", Input).value = "-1"
            await pilot.press("f5")
            await settle(app, pilot)
            assert isinstance(app.screen, SearchScreen)
            assert app.screen.query_one("#search-error").display
            assert "Max wait library" in str(
                app.screen.query_one("#search-error", Static).render()
            )
            assert app.focused.id == "max-wait-library"

    asyncio.run(scenario())


def test_results_include_hopping_and_select_zero_hops_first_on_every_search():
    class MixedService(HoppingService):
        has_direct = True

        async def load_day(self, *args, **kwargs):
            data = await super().load_day(*args, **kwargs)
            filters, desks = next(iter(data.records.values()))
            filters.durations.append(240)
            if self.has_direct:
                desks.append(
                    seat(99, 720, 960).model_copy(
                        update={"resource_name": "Full-window desk 99"}
                    )
                )
            return data

    async def scenario():
        service = MixedService()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await settle(app, pilot)
            await pilot.press("enter")
            await settle(app, pilot)
            app.screen.query_one("#start", Input).value = "12:00"
            app.screen.query_one("#duration", Select).value = 240
            await pilot.press("f5")
            await settle(app, pilot)
            assert app.result.itineraries[0].hops == 0
            assert any(plan.hops > 0 for plan in app.result.itineraries[1:])
            assert "1 same-desk" in str(
                app.screen.query_one("#result-status", Static).render()
            )
            assert app.screen.query_one("#result-table", DataTable).cursor_row == 0

            await pilot.press("down")
            await pilot.pause()
            assert (
                app.screen.visible_matches[
                    app.screen.query_one("#result-table", DataTable).cursor_row
                ].hops
                > 0
            )
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert app.screen.query_one("#result-table", DataTable).cursor_row == 0
            assert "99" in str(app.screen.query_one("#preview", Static).render())

            service.has_direct = False
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert [plan.hops for plan in app.result.itineraries] == [1]
            assert "0 same-desk / 1 hopping" in str(
                app.screen.query_one("#result-status", Static).render()
            )

            service.has_direct = True
            await pilot.press("ctrl+r")
            await settle(app, pilot)
            assert app.result.itineraries[0].hops == 0
            assert any(plan.hops > 0 for plan in app.result.itineraries[1:])
            assert "99" in str(app.screen.query_one("#preview", Static).render())
            assert app.last_parameters.hopping_scope == "city-hopping"

    asyncio.run(scenario())
