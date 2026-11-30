import asyncio

from test_tui_app import Service, clock, no_hold
from textual.widgets import Input, Static

from the_better_affluences.tui.app import BootScreen, SearchApp, SearchScreen
from the_better_affluences.tui.service import SearchService


def test_saved_email_survives_service_restart(tmp_path):
    async def scenario():
        service = SearchService(data_dir=tmp_path)
        assert await service.load_email() == ""
        await service.save_email("person@example.org")
        assert (
            await SearchService(data_dir=tmp_path).load_email() == "person@example.org"
        )

    asyncio.run(scenario())


def test_start_waits_for_fetch_and_saves_email():
    async def scenario():
        fetch = asyncio.Event()

        class Slow(Service):
            email = "old@example.org"

            async def load_email(self):
                return self.email

            async def save_email(self, value):
                self.email = value

            async def load_static(self, progress):
                await fetch.wait()
                return await super().load_static(progress)

        service = Slow()
        app = SearchApp(service=service, clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.screen.query_one("#email", Input).value == "old@example.org"
            app.screen.query_one("#email", Input).value = "new@example.org"
            await pilot.click("#start-rooms")
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            assert service.email == "new@example.org"
            fetch.set()
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, SearchScreen)

    asyncio.run(scenario())


def test_ready_still_requires_valid_start_and_reports_save_errors():
    async def scenario():
        class Settings(Service):
            async def load_email(self):
                return ""

            async def save_email(self, value):
                raise OSError("Cannot save settings")

        app = SearchApp(service=Settings(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            await pilot.click("#start-rooms")
            await pilot.pause()
            assert (
                "email"
                in str(app.screen.query_one("#email-error", Static).render()).lower()
            )
            app.screen.query_one("#email", Input).value = "person@example.org"
            await pilot.click("#start-rooms")
            await pilot.pause()
            assert "Cannot save settings" in str(
                app.screen.query_one("#email-error", Static).render()
            )
            assert isinstance(app.screen, BootScreen)

    asyncio.run(scenario())


def test_ready_waits_for_start_and_continues_after_valid_submission():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, SearchScreen)
            assert app.email == "person@example.org"

    asyncio.run(scenario())


def test_static_failure_after_start_can_use_saved_data():
    async def scenario():
        fetch = asyncio.Event()

        class Failing(Service):
            async def load_static(self, progress):
                await fetch.wait()
                raise ValueError("Fetch failed")

            async def saved_static(self):
                from test_search import room

                return [room()]

        app = SearchApp(service=Failing(), clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.click("#start-rooms")
            await pilot.pause()
            fetch.set()
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            assert "Fetch failed" in str(
                app.screen.query_one("#boot-error", Static).render()
            )
            await pilot.click("#saved-boot")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, SearchScreen)

    asyncio.run(scenario())


def test_startup_centers_controls_and_uses_selected_date():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            for selector in ("#banner", "#email", "#startup-date", "#start-rooms"):
                region = app.screen.query_one(selector).region
                assert abs((region.x * 2 + region.width) - 80) <= 1
            app.screen.query_one("#startup-date", Input).value = "2099-12-03"
            await pilot.click("#start-rooms")
            await pilot.pause()
            await app.workers.wait_for_complete()
            assert app.service.calls[0][0].isoformat() == "2099-12-03"

    asyncio.run(scenario())


def test_startup_rejects_invalid_date():
    async def scenario():
        app = SearchApp(service=Service(), clock=clock, startup_wait=no_hold)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.screen.query_one("#startup-date", Input).value = "bad"
            await pilot.click("#start-rooms")
            await pilot.pause()
            assert isinstance(app.screen, BootScreen)
            assert "YYYY-MM-DD" in str(
                app.screen.query_one("#date-error", Static).render()
            )
            assert not app.service.calls

    asyncio.run(scenario())
