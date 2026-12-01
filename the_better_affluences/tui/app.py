"""Keyboard-first Textual application for local room searches."""

import asyncio
import re
import sqlite3
import time as timer
from datetime import datetime, time, timedelta
from typing import ClassVar

import httpx
from pydantic import ValidationError
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Collapsible,
    DataTable,
    Footer,
    Input,
    LoadingIndicator,
    OptionList,
    Select,
    SelectionList,
    Static,
)
from textual.widgets.option_list import Option

from ..core.search import SearchParameters, interval
from .banner import banner
from .itineraries import describe_itinerary, itinerary_key, route_label
from .overview import OverviewPanel, describe_library
from .service import SearchService, _gather
from .state import (
    ROME,
    custom_date,
    date_choices,
    default_date,
    default_start,
    local_now,
)
from .theme import CSS
from .widgets import DateInput, DateOptions, ResultFilter, ResultTable, StartInput


class Page(Screen):
    """Shared chrome; literal text prevents interpreting upstream names as markup."""

    def header(self, name):
        return Static(Text(f"THE BETTER AFFLUENCES / {name}"), classes="header")

    def on_mount(self):
        self.set_interval(60, self.refresh_status)

    def on_screen_resume(self):
        self.app.resume_pending(self)

    def refresh_status(self):
        for label in self.query("#freshness"):
            label.update(self.app.day_label())

    def move(self, offset):
        if isinstance(self.focused, Input):
            return
        widget = self.focused
        if isinstance(widget, (OptionList, DataTable)):
            if offset > 0:
                widget.action_cursor_down()
            else:
                widget.action_cursor_up()

    def action_down(self):
        self.move(1)

    def action_up(self):
        self.move(-1)


NAV = [Binding("j", "down", show=False), Binding("k", "up", show=False)]


class BootScreen(Page):
    def compose(self) -> ComposeResult:
        yield self.header("STARTUP")
        with Vertical(classes="loading-body"):
            yield Static(
                banner(self.app.size.width, self.app.size.height - 13), id="banner"
            )
            yield Static("Loading library data", id="boot-status")
            with Horizontal(classes="boot-centered"):
                yield LoadingIndicator()
            with Horizontal(classes="boot-centered"):
                yield Input(placeholder="Email address", id="email", disabled=True)
            yield Static("", id="email-error", classes="error", markup=False)
            yield Static("Date (YYYY-MM-DD, Europe/Rome)", id="startup-date-label")
            with Horizontal(classes="boot-centered"):
                yield DateInput(
                    value=self.app.selected_day.isoformat(), id="startup-date"
                )
            yield Static("", id="date-error", classes="error", markup=False)
            with Horizontal(classes="boot-centered"):
                yield Button("Search rooms", id="start-rooms", disabled=True)
            yield Static("", id="boot-error", classes="error", markup=False)
            with Horizontal(id="boot-actions"):
                yield Button("Retry", id="retry-boot")
                yield Button("Use saved", id="saved-boot")
        yield Footer()

    def on_mount(self):
        self.query_one("#boot-actions").display = False
        self.call_after_refresh(self.app.start_boot)
        self.app.load_startup_email()

    def on_resize(self):
        if self.is_mounted:
            self.query_one("#banner", Static).update(
                banner(self.app.size.width, self.app.size.height - 13)
            )

    @on(Button.Pressed, "#start-rooms")
    @on(Input.Submitted, "#email")
    def start_rooms(self):
        self.app.submit_startup_email()

    @on(Button.Pressed, "#retry-boot")
    def retry(self):
        self.app.start_boot()

    @on(Button.Pressed, "#saved-boot")
    def saved(self):
        self.app.start_boot(saved=True)


class DateScreen(Page):
    BINDINGS: ClassVar[list[Binding]] = (
        NAV
        + [
            Binding("d", "custom", "Custom date"),
            Binding("enter", "confirm", "Continue"),
        ]
        + [Binding(str(i), f"pick({i - 1})", show=False) for i in range(1, 8)]
    )

    def options_for(self, days):
        today = self.app.clock().astimezone(ROME).date()
        return [
            Option(
                Text(
                    f"{i + 1}  {day:%a}  {day.isoformat()}  "
                    + (
                        "Today"
                        if day == today
                        else "Tomorrow"
                        if day == today + timedelta(days=1)
                        else ""
                    )
                ),
                id=day.isoformat(),
            )
            for i, day in enumerate(days)
        ]

    def compose(self) -> ComposeResult:
        yield self.header("DATE")
        with Vertical(classes="body"):
            yield Static(
                "Europe/Rome / 1-7 jump / arrows or j/k move / Enter continue",
                classes="subtitle",
            )
            self.choices = date_choices(self.app.clock())
            yield DateOptions(*self.options_for(self.choices), id="days")
            yield Static("Custom date (YYYY-MM-DD)", classes="field-label")
            yield DateInput(placeholder="YYYY-MM-DD", id="custom-date")
            yield Static("", id="date-error", classes="error", markup=False)
        yield Footer()

    def on_mount(self):
        options = self.query_one(OptionList)
        selected = self.app.selected_day
        options.highlighted = (
            self.choices.index(selected) if selected in self.choices else 0
        )
        if selected not in self.choices:
            self.query_one(Input).value = selected.isoformat()
            self.query_one(Input).focus()
        else:
            options.focus()

    def refresh_status(self):
        choices = date_choices(self.app.clock())
        if choices == self.choices:
            return
        options = self.query_one(OptionList)
        selected = (
            self.choices[options.highlighted]
            if options.highlighted is not None
            else self.app.selected_day
        )
        self.choices = choices
        options.clear_options()
        options.add_options(self.options_for(choices))
        options.highlighted = choices.index(selected) if selected in choices else 0

    def action_custom(self):
        self.query_one(Input).focus()

    def action_pick(self, index):
        if not isinstance(self.focused, Input):
            options = self.query_one(OptionList)
            options.highlighted = index
            options.focus()

    def action_confirm(self):
        options = self.query_one(OptionList)
        if isinstance(self.focused, Input):
            self.confirm_custom()
        elif options.highlighted is not None:
            self.app.choose_day(self.choices[options.highlighted])

    @on(OptionList.OptionSelected)
    def chosen(self, event):
        self.app.choose_day(self.choices[event.option_index])

    @on(Input.Submitted, "#custom-date")
    def confirm_custom(self):
        try:
            day = custom_date(self.query_one(Input).value, self.app.clock())
        except ValueError as exc:
            self.query_one("#date-error", Static).update(str(exc))
            self.query_one(Input).focus()
            return
        self.app.choose_day(day)


class AvailabilityScreen(Page):
    BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "back", "Cancel")]

    def compose(self) -> ComposeResult:
        yield self.header("AVAILABILITY")
        with Vertical(classes="loading-body"):
            yield Static(
                f"{self.app.selected_day.isoformat()} / Europe/Rome", classes="subtitle"
            )
            yield LoadingIndicator()
            yield Static("Loading the whole day", id="load-status")
            yield Static("", id="load-error", classes="error", markup=False)
            with Horizontal(id="load-actions"):
                yield Button("Retry", id="retry-load")
                yield Button("Use saved", id="saved-load")
                yield Button("Back", id="back-load")
        yield Footer()

    def on_mount(self):
        self.query_one("#load-actions").display = False
        self.call_after_refresh(self.app.begin_load)

    def action_back(self):
        self.app.show_dates()

    @on(Button.Pressed, "#retry-load")
    def retry(self):
        self.app.begin_load()

    @on(Button.Pressed, "#saved-load")
    def saved(self):
        self.app.begin_load(saved=True)

    @on(Button.Pressed, "#back-load")
    def back(self):
        self.action_back()


class LibraryPicker(ModalScreen):
    BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, libraries, selected):
        super().__init__()
        self.libraries = libraries
        self.selected = set(selected)
        self.visible_ids = set(libraries)

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(
                "LIBRARIES / Space toggles / empty means All", classes="dialog-title"
            )
            yield Input(placeholder="Filter libraries", id="library-query")
            yield SelectionList(
                *[
                    (Text(name), key, key in self.selected)
                    for key, name in self.libraries.items()
                ],
                id="library-list",
            )
            yield Button("Apply", id="apply-libraries")
        yield Footer()

    @on(Input.Changed, "#library-query")
    def filter_libraries(self, event):
        widget = self.query_one(SelectionList)
        self.selected.difference_update(self.visible_ids)
        self.selected.update(widget.selected)
        query = event.value.casefold()
        self.visible_ids = {
            key for key, name in self.libraries.items() if query in name.casefold()
        }
        with widget.prevent(SelectionList.SelectedChanged):
            widget.clear_options()
            widget.add_options(
                [
                    (Text(self.libraries[key]), key, key in self.selected)
                    for key in self.libraries
                    if key in self.visible_ids
                ]
            )

    @on(Button.Pressed, "#apply-libraries")
    def apply(self):
        self.selected.difference_update(self.visible_ids)
        self.selected.update(self.query_one(SelectionList).selected)
        self.dismiss(self.selected)

    def action_cancel(self):
        self.dismiss(None)


class SearchScreen(Page):
    BINDINGS: ClassVar[list[Binding]] = NAV + [
        Binding("escape", "back", "Back"),
        Binding("f2", "date", "Date"),
        Binding("f3", "libraries", "Libraries"),
        Binding("f5", "search", "Search"),
        Binding("f6", "overview", "Form / stats"),
        Binding("ctrl+r", "refresh", "Refresh"),
    ]

    def compose(self) -> ComposeResult:
        yield self.header("SEARCH")
        with Vertical(classes="body"):
            yield Static(
                self.app.day_label(), classes="subtitle", id="freshness", markup=False
            )
            with Horizontal(
                id="search-layout",
                classes="compact" if self.app.size.width < 80 else "",
            ):
                with Vertical(id="search-form"):
                    with VerticalScroll(id="search-fields"):
                        yield Static("01  YOUR SESSION", classes="section-title")
                        with Horizontal(classes="field-row"):
                            with Vertical(classes="field-cell"):
                                yield Static("Start / HH:MM", classes="field-label")
                                yield StartInput(
                                    value=self.app.start_text,
                                    placeholder="HH:MM",
                                    id="start",
                                    select_on_focus=True,
                                )
                            with Vertical(classes="field-cell"):
                                yield Static("Window / min", classes="field-label")
                                durations = self.app.day_data.search_durations
                                yield Select(
                                    [(f"{value} min", value) for value in durations]
                                    or [("No supported durations", 0)],
                                    value=self.app.duration,
                                    allow_blank=False,
                                    id="duration",
                                    disabled=not durations,
                                )
                        yield Static("", id="end-time", markup=False)
                        yield Static("02  DESK HOPPING", classes="section-title")
                        yield Select(
                            [
                                ("Off / same desk", "off"),
                                ("Up to same room", "room-only"),
                                ("Up to same library", "library-only"),
                                ("Up to same city", "city-hopping"),
                            ],
                            value=self.app.hopping_scope,
                            allow_blank=False,
                            id="hopping-scope",
                        )
                        with Horizontal(classes="field-row"):
                            with Vertical(classes="field-cell"):
                                yield Static("Max hops", classes="field-label")
                                yield Input(
                                    self.app.hopping_draft["max-hops"],
                                    type="integer",
                                    id="max-hops",
                                )
                            with Vertical(classes="field-cell"):
                                yield Static("Min stay / min", classes="field-label")
                                yield Input(
                                    self.app.hopping_draft["min-stay"],
                                    placeholder="60 (auto)",
                                    type="integer",
                                    id="min-stay",
                                )
                        yield Button(self.library_label(), id="libraries")
                        with Collapsible(
                            title="Gap budgets & results",
                            collapsed=True,
                            id="search-advanced",
                        ):
                            yield Static(
                                "Maximum gap per hop / minutes", classes="field-label"
                            )
                            with Horizontal(classes="field-row"):
                                for name, label in (
                                    ("room", "Room"),
                                    ("library", "Library"),
                                    ("city", "City"),
                                ):
                                    with Vertical(classes="field-cell"):
                                        yield Static(label, classes="field-label")
                                        yield Input(
                                            self.app.hopping_draft[f"max-wait-{name}"],
                                            type="integer",
                                            id=f"max-wait-{name}",
                                        )
                            yield Static(
                                "Result limit / best plans", classes="field-label"
                            )
                            yield Input(
                                self.app.hopping_draft["max-results"],
                                type="integer",
                                id="max-results",
                            )
                            yield Static(
                                "Gaps include walking. Unmapped rooms use the library tier. "
                                "City walks are estimates.",
                                classes="form-hint",
                            )
                    yield Static("", id="search-error", classes="error", markup=False)
                    yield Static("", id="search-status", markup=False)
                    with Horizontal(classes="actions", id="search-actions"):
                        yield Button(
                            "Search / Enter", id="submit-search", variant="primary"
                        )
                yield OverviewPanel(
                    self.app.day_data.overview.select(self.app.library_ids),
                    id="search-overview",
                )
        yield Footer()

    def on_resize(self):
        if self.is_mounted:
            self.query_one("#search-layout").set_class(self.size.width < 80, "compact")

    def action_overview(self):
        table = self.query_one("#overview-table", DataTable)
        if self.focused is table:
            self.query_one("#start", Input).focus()
        else:
            table.focus()

    def refresh_overview(self):
        self.query_one(OverviewPanel).update_overview(
            self.app.day_data.overview.select(self.app.library_ids)
        )

    @on(OverviewPanel.Inspect)
    def inspect_overview(self, event):
        self.app.push_screen(
            Details(describe_library(event.library), "LIBRARY OVERVIEW")
        )

    def on_mount(self):
        self.query_one("#start", Input).focus()
        self.update_end()
        self.update_hopping_controls()
        if not self.app.day_data.durations:
            self.query_one("#submit-search").disabled = True
            self.query_one("#search-status", Static).update(
                "No supported durations / F2 date / Ctrl+R refresh"
            )
            self.query_one("#search-status").display = True

    def library_label(self):
        return (
            f"Libraries: {len(self.app.library_ids)} selected"
            if self.app.library_ids
            else "Libraries: All"
        )

    @on(Input.Changed, "#start")
    def changed_start(self, event):
        self.app.start_text = event.value
        self.update_end()

    @on(Select.Changed, "#duration")
    def changed_duration(self, event):
        if isinstance(event.value, int):
            self.app.duration = event.value
            self.update_end()

    @on(Select.Changed, "#hopping-scope")
    def changed_scope(self, event):
        if isinstance(event.value, str):
            self.app.hopping_scope = event.value
            self.update_hopping_controls()
            self.app.save_search_settings()

    def update_hopping_controls(self):
        disabled = self.app.hopping_scope == "off"
        for name in ("max-hops", "max-wait-room", "max-wait-library", "max-wait-city"):
            self.query_one(f"#{name}", Input).disabled = disabled

    @on(Input.Changed)
    def changed_hopping(self, event):
        if event.input.id in self.app.hopping_draft:
            self.app.hopping_draft[event.input.id] = event.value
            self.app.save_search_settings()

    @on(Input.Submitted)
    def submit_hopping(self, event):
        if event.input.id in self.app.hopping_draft:
            self.app.submit_search()

    def update_end(self):
        self.query_one(
            "#min-stay", Input
        ).placeholder = f"{min(60, self.app.duration or 60)} (auto)"
        try:
            start = datetime.combine(
                self.app.selected_day, time.fromisoformat(self.app.start_text)
            )
            end = start + timedelta(minutes=self.app.duration)
            text = f"Until {end:%H:%M} / fixed end" + (
                " / crosses midnight" if end.date() != start.date() else ""
            )
        except ValueError:
            text = "Enter a start time; F2 changes the date"
        self.query_one("#end-time", Static).update(text)

    @on(Input.Submitted, "#start")
    @on(Button.Pressed, "#submit-search")
    def action_search(self):
        self.app.submit_search()

    @on(Button.Pressed, "#libraries")
    def action_libraries(self):
        libraries = {
            str(room.library.id): room.library.primary_name
            for room in self.app.day_data.rooms
        }

        for library_id in self.app.library_ids - libraries.keys():
            libraries[library_id] = f"Unavailable library / {library_id}"

        def selected(value):
            if value is not None:
                self.app.library_ids = value
                self.app.save_search_settings()
                self.query_one("#libraries", Button).label = self.library_label()
                self.refresh_overview()

        self.app.push_screen(LibraryPicker(libraries, self.app.library_ids), selected)

    def action_back(self):
        self.app.show_dates()

    def action_date(self):
        self.app.show_dates()

    def action_refresh(self):
        self.app.refresh_day(False)


class Details(ModalScreen):
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "close", "Close"),
        Binding("enter", "close", show=False),
    ]

    def __init__(self, text, title="ROOM DETAILS"):
        super().__init__()
        self.text = text
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.title_text, classes="dialog-title")
            with VerticalScroll(id="detail-scroll"):
                yield Static(Text(self.text), id="detail-text")
            yield Button("Close / Esc", id="close-detail")
        yield Footer()

    @on(Button.Pressed, "#close-detail")
    def action_close(self):
        self.dismiss()


class BookingPlan(ModalScreen):
    BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "close", "Close")]

    def __init__(self, plan):
        super().__init__()
        self.plan = plan
        self.busy = False
        self.confirming = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static("ITINERARY / BOOKING PLAN", classes="dialog-title")
            with VerticalScroll(id="detail-scroll"):
                yield Static(
                    Text(describe_itinerary(self.plan) + f"\nEmail: {self.app.email}"),
                    id="detail-text",
                )
                yield Static("", id="booking-status", markup=False)
            yield Button("Request bookings", id="book-plan", variant="primary")
            yield Button("Close / Esc", id="close-booking")
        yield Footer()

    @on(Button.Pressed, "#book-plan")
    def request_booking(self):
        if self.busy:
            return
        if not self.confirming:
            self.confirming = True
            self.query_one("#booking-status", Static).update(
                "Submit requests for every listed stay? Confirm below. Each may require email confirmation."
            )
            self.query_one("#book-plan", Button).label = "Confirm requests"
            return
        self.busy = True
        self.query_one("#book-plan", Button).disabled = True
        self.query_one("#close-booking", Button).disabled = True
        self.submit()

    @work
    async def submit(self):
        self.query_one("#booking-status", Static).update(
            "Checking availability and sending requests…"
        )
        try:
            outcomes = await self.app.service.book_itinerary(self.plan, self.app.email)
            lines = [
                f"{item.stay.start:%H:%M}-{item.stay.end:%H:%M} {item.stay.desks[0].resource_name}: {item.status}"
                for item in outcomes
            ]
            self.query_one("#booking-status", Static).update(
                "\n".join(lines) + "\nCheck your email to confirm or cancel requests."
            )
        except Exception:  # noqa: BLE001
            self.query_one("#booking-status", Static).update(
                "Booking interrupted; check your email before retrying."
            )
        finally:
            self.busy = False
            self.query_one("#close-booking", Button).disabled = False

    @on(Button.Pressed, "#close-booking")
    def action_close(self):
        if not self.busy:
            self.dismiss()


class ResultsScreen(Page):
    BINDINGS: ClassVar[list[Binding]] = NAV + [
        Binding("escape", "back", "Edit"),
        Binding("e", "back", show=False),
        Binding("/", "filter", "Filter"),
        Binding("s", "sort", "Sort"),
        Binding("enter", "details", "Details"),
        Binding("f2", "date", "Date"),
        Binding("ctrl+r", "refresh", "Refresh"),
        Binding("f4", "failures", "Failures"),
    ]

    def compose(self) -> ComposeResult:
        yield self.header("RESULTS")
        with Vertical(classes="body"):
            yield Static(
                self.app.day_label(), classes="subtitle", id="freshness", markup=False
            )
            yield Static("", id="result-status", markup=False)
            yield ResultFilter(
                placeholder="Filter library, room or desk / Esc clears",
                id="result-filter",
            )
            with Vertical(id="result-content"):
                yield ResultTable(
                    id="result-table", cursor_type="row", zebra_stripes=True
                )
                yield Static("", id="preview", markup=False)
        yield Footer()

    def on_mount(self):
        self.configure_columns()
        self.sort_count = self.app.result_sort_count
        self.visible_matches = []
        self.populate()
        self.query_one(DataTable).focus()

    def configure_columns(self):
        table = self.query_one(DataTable)
        content = self.query_one("#result-content")
        wide = self.size.width >= 120
        content.set_class(wide, "wide")
        table.clear(columns=True)
        width = max(24, self.size.width - 6 - (42 if wide else 0))
        table.add_column("Score", width=6)
        table.add_column("Route / room", width=max(12, width - 25))
        table.add_column("Hops", width=4)
        table.add_column("Gap", width=6)

    def on_resize(self):
        if self.is_mounted and hasattr(self, "visible_matches"):
            self.configure_columns()
            self.populate(self.query_one(Input).value)

    def check_action(self, action, parameters):
        if action == "failures":
            return bool(self.app.result.failures)
        return True

    def populate(self, query=""):
        table = self.query_one(DataTable)
        query = query.casefold()
        matches = [
            plan
            for plan in self.app.result.itineraries
            if query
            in (
                route_label(plan)
                + " "
                + " ".join(
                    desk.resource_name for stay in plan.stays for desk in stay.desks
                )
            ).casefold()
        ]
        matches.sort(
            key=lambda plan: (
                -plan.score,
                route_label(plan).casefold() if self.sort_count else "",
                itinerary_key(plan),
            )
        )
        self.visible_matches = matches
        selected = self.app.result_key
        with self.app.batch_update():
            table.clear()
            for index, match in enumerate(matches):
                key = itinerary_key(match)
                color = {
                    "off": "#8FE3BF",
                    "room-only": "#56D4DD",
                    "library-only": "#E5B567",
                    "city-hopping": "#B9A1FF",
                }[match.scope]
                table.add_row(
                    Text(f"{match.score:.1f}", style=f"bold {color}"),
                    Text(
                        route_label(match)
                        + "\n"
                        + " -> ".join(
                            stay.desks[0].resource_name for stay in match.stays
                        ),
                        no_wrap=True,
                        overflow="ellipsis",
                    ),
                    str(match.hops),
                    f"{match.gap_minutes} min",
                    key=key,
                    height=2,
                )
                if key == selected:
                    table.move_cursor(row=index)
        failures = len(self.app.result.failures)
        parameters = self.app.last_parameters
        end = parameters.start + timedelta(minutes=parameters.duration)
        text = f"{parameters.start:%H:%M}-{end:%H:%M}  /  {len(matches)} plans  /  ranked by comfort"
        if self.app.result.itineraries:
            direct = sum(plan.hops == 0 for plan in matches)
            text += f"\n{direct} same-desk / {len(matches) - direct} hopping / zero-hop plans first"
        if self.app.result.limited:
            text += f"\nBest {parameters.max_results} results / raise the result limit to explore more"
        if failures:
            text += (
                f"\nIncomplete: {failures} room types could not be checked / F4 details"
            )
        elif not matches:
            text += "\nNo matches / Edit parameters, change date, or refresh"
            if parameters.hopping_scope == "room-only":
                text += "\nRoom hops require verified room mappings; same-desk plans remain eligible."
        self.query_one("#result-status", Static).update(text)
        if not matches:
            self.query_one("#preview", Static).update("")

    @on(Input.Submitted, "#result-filter")
    def finish_filter(self):
        self.query_one(DataTable).focus()

    @on(Input.Changed, "#result-filter")
    def filter_changed(self, event):
        self.populate(event.value)

    @on(DataTable.RowHighlighted)
    def highlighted(self, event):
        if event.cursor_row < len(self.visible_matches):
            match = self.visible_matches[event.cursor_row]
            self.app.result_key = event.row_key.value
            self.query_one("#preview", Static).update(
                Text(describe_itinerary(match, compact=True))
            )

    @on(DataTable.RowSelected)
    def row_selected(self):
        self.action_details()

    def action_details(self):
        row = self.query_one(DataTable).cursor_row
        if row >= len(self.visible_matches):
            return
        match = self.visible_matches[row]
        self.app.push_screen(BookingPlan(match))

    def action_filter(self):
        widget = self.query_one(Input)
        widget.display = True
        widget.focus()

    def action_sort(self):
        self.sort_count = not self.sort_count
        self.app.result_sort_count = self.sort_count
        self.populate(self.query_one(Input).value)

    def action_back(self):
        widget = self.query_one(Input)
        if self.focused is widget:
            widget.value = ""
            widget.display = False
            self.query_one(DataTable).focus()
        else:
            self.app.switch_screen(SearchScreen())

    def action_date(self):
        self.app.show_dates()

    def action_refresh(self):
        self.app.refresh_day(True)

    def action_failures(self):
        if self.app.result.failures:
            text = "\n\n".join(
                f"{failure.library_id}/{failure.resource_type}: {failure.message}"
                for failure in self.app.result.failures
            )
            self.app.push_screen(Details(text, "INCOMPLETE SEARCH"))


class SearchApp(App):
    CSS = CSS
    TITLE = "The Better Affluences"
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("f1", "help", "Help"),
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]

    def __init__(self, *, service=None, clock=local_now, startup_wait=None):
        super().__init__()
        self.service = service if service is not None else SearchService()
        self.clock = clock
        self.startup_wait = (
            startup_wait if startup_wait is not None else lambda: asyncio.sleep(1)
        )
        self.selected_day = default_date(clock())
        self.rooms = []
        self.boot_ready = False
        self.start_requested = False
        self.email = ""
        self.day_data = None
        self.start_text = ""
        self.duration = 0
        self.hopping_scope = "city-hopping"
        self.hopping_draft = {
            "max-hops": "1",
            "min-stay": "",
            "max-wait-room": "0",
            "max-wait-library": "30",
            "max-wait-city": "30",
            "max-results": "100",
        }
        self.library_ids = set()
        self.settings_ready = False
        self.settings_pending = None
        self.settings_task = None
        self.last_parameters = None
        self.result_key = None
        self.result_sort_count = False
        self.overview_duration = 240
        self.pending_navigation = None
        self.generation = 0
        self.rerun = False
        self.force_load = False

    def on_mount(self):
        self.theme = "textual-dark"
        self.animation_level = "none"
        self.push_screen(BootScreen())

    def page(self):
        return next(
            screen for screen in reversed(self.screen_stack) if isinstance(screen, Page)
        )

    def when_visible(self, screen, generation, callback):
        if generation != self.generation or screen not in self.screen_stack:
            return
        if self.screen is screen:
            callback()
        else:
            self.pending_navigation = (screen, generation, callback)

    def resume_pending(self, screen):
        pending = self.pending_navigation
        if pending is not None and pending[0] is screen:
            self.pending_navigation = None
            self.call_after_refresh(self.when_visible, *pending)

    def load_error(self, screen, prefix, message):
        screen.query_one(f"#{prefix}-error", Static).update(message)
        screen.query_one(f"#{prefix}-actions").display = True
        screen.query_one(LoadingIndicator).display = False
        screen.query_one(f"#retry-{prefix}", Button).focus()

    @work(exclusive=True, group="email-load")
    async def load_startup_email(self):
        screen = self.page()
        try:
            email = await self.service.load_email()
        except (OSError, sqlite3.Error) as exc:
            email = ""
            screen.query_one("#email-error", Static).update(
                f"Could not load email: {exc}"
            )
        try:
            self.restore_search_settings(await self.service.load_search_settings())
            self.settings_ready = True
        except (OSError, sqlite3.Error) as exc:
            screen.query_one("#email-error", Static).update(
                f"Could not load search settings; changes will not be saved: {exc}"
            )
        field = screen.query_one("#email", Input)
        field.value = email
        field.disabled = False
        screen.query_one("#start-rooms", Button).disabled = False
        field.focus()

    def restore_search_settings(self, settings):
        scope = settings.get("scope")
        if isinstance(scope, str) and scope in {
            "off",
            "room-only",
            "library-only",
            "city-hopping",
        }:
            self.hopping_scope = scope
        draft = settings.get("draft")
        if isinstance(draft, dict):
            for name in self.hopping_draft:
                value = draft.get(name)
                if not isinstance(value, str):
                    continue
                if name == "min-stay" and value == "":
                    self.hopping_draft[name] = value
                elif value.isascii() and value.isdigit():
                    number = int(value)
                    if (name not in {"min-stay", "max-results"} or number > 0) and (
                        name != "max-results" or number <= 1000
                    ):
                        self.hopping_draft[name] = value
        libraries = settings.get("libraries")
        if isinstance(libraries, list) and all(
            isinstance(item, str) for item in libraries
        ):
            self.library_ids = set(libraries)

    def save_search_settings(self):
        if not self.settings_ready:
            return
        self.settings_pending = {
            "scope": self.hopping_scope,
            "draft": dict(self.hopping_draft),
            "libraries": sorted(self.library_ids),
        }
        if self.settings_task is None or self.settings_task.done():
            self.settings_task = asyncio.create_task(self._flush_search_settings())

    async def _flush_search_settings(self):
        while self.settings_pending is not None:
            settings, self.settings_pending = self.settings_pending, None
            try:
                await self.service.save_search_settings(settings)
            except (OSError, sqlite3.Error) as exc:
                self.notify(f"Could not save search settings: {exc}", severity="error")

    async def on_unmount(self):
        if self.settings_task is not None:
            await self.settings_task

    @work(exclusive=True, group="email-save")
    async def submit_startup_email(self):
        screen = self.page()
        field = screen.query_one("#email", Input)
        email = field.value.strip()
        error = screen.query_one("#email-error", Static)
        if not re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", email):
            error.update("Enter a valid email address")
            field.focus()
            return
        date_field = screen.query_one("#startup-date", Input)
        try:
            day = custom_date(date_field.value, self.clock())
        except ValueError as exc:
            screen.query_one("#date-error", Static).update(str(exc))
            date_field.focus()
            return
        screen.query_one("#date-error", Static).update("")
        button = screen.query_one("#start-rooms", Button)
        field.disabled = button.disabled = True
        try:
            await self.service.save_email(email)
        except (OSError, sqlite3.Error) as exc:
            error.update(f"Could not save email: {exc}")
            field.disabled = button.disabled = False
            field.focus()
            return
        error.update("")
        self.email = email
        self.selected_day = day
        date_field.disabled = True
        self.start_requested = True
        if not self.boot_ready:
            screen.query_one("#boot-status", Static).update("Waiting for library data")
        self.continue_boot(screen, self.generation)

    def continue_boot(self, screen, generation):
        if not (self.boot_ready and self.start_requested):
            return

        def ready():
            try:
                custom_date(self.selected_day.isoformat(), self.clock())
            except ValueError as exc:
                self.start_requested = False
                screen.query_one("#date-error", Static).update(str(exc))
                screen.query_one("#email", Input).disabled = False
                date_field = screen.query_one("#startup-date", Input)
                date_field.disabled = False
                screen.query_one("#start-rooms", Button).disabled = False
                date_field.focus()
                return
            self.choose_day(self.selected_day)

        self.when_visible(screen, generation, ready)

    def start_boot(self, saved=False):
        self.generation += 1
        self.boot_ready = False
        self.boot(saved, self.generation)

    @work(exclusive=True, group="boot", exit_on_error=True)
    async def boot(self, saved, generation):
        screen = self.page()
        screen.query_one("#boot-actions").display = False
        screen.query_one("#boot-error", Static).update("")
        indicator = screen.query_one(LoadingIndicator)
        indicator.display = True
        indicator.auto_refresh = 0.125
        last_progress = [0.0]

        def progress(message):
            now = timer.monotonic()
            if (
                generation == self.generation
                and self.screen is screen
                and (
                    now - last_progress[0] >= 0.1
                    or message.startswith(("Saving", "Calculating"))
                )
            ):
                last_progress[0] = now
                screen.query_one("#boot-status", Static).update(message)

        try:
            fetch = (
                self.service.saved_static()
                if saved
                else self.service.load_static(progress)
            )
            rooms, _ = await _gather([fetch, self.startup_wait()])

            if generation == self.generation and screen in self.screen_stack:
                self.rooms = rooms
                self.boot_ready = True
                indicator.display = False
                screen.query_one("#boot-status", Static).update("Library data ready")
                self.continue_boot(screen, generation)
        except (httpx.HTTPError, OSError, sqlite3.Error, ValueError, KeyError) as exc:
            message = str(exc)
            self.when_visible(
                screen, generation, lambda: self.load_error(screen, "boot", message)
            )

    def choose_day(self, day):
        try:
            custom_date(day.isoformat(), self.clock())
        except ValueError as exc:
            self.screen.query_one("#date-error", Static).update(str(exc))
            return
        self.selected_day = day
        self.rerun = False
        self.force_load = False
        self.switch_screen(AvailabilityScreen())

    def show_dates(self):
        self.generation += 1
        self.workers.cancel_group(self, "load")
        self.workers.cancel_group(self, "search")
        self.switch_screen(DateScreen())

    def refresh_day(self, rerun):
        self.rerun = rerun
        self.force_load = True
        self.switch_screen(AvailabilityScreen())

    def begin_load(self, saved=False):
        self.generation += 1
        self.load_day(saved, self.generation)

    @work(exclusive=True, group="load", exit_on_error=True)
    async def load_day(self, saved, generation):
        screen = self.page()
        screen.query_one("#load-actions").display = False
        screen.query_one("#load-error", Static).update("")
        indicator = screen.query_one(LoadingIndicator)
        indicator.display = True
        indicator.auto_refresh = 0.125
        last_progress = [0.0]

        def progress(message):
            now = timer.monotonic()
            if (
                generation == self.generation
                and self.screen is screen
                and (
                    now - last_progress[0] >= 0.1
                    or message.startswith(("Saving", "Calculating"))
                )
            ):
                last_progress[0] = now
                screen.query_one("#load-status", Static).update(message)

        try:
            data = (
                await self.service.saved_day(self.selected_day)
                if saved
                else await self.service.load_day(
                    self.rooms, self.selected_day, progress, force=self.force_load
                )
            )
            progress("Calculating day overview")
            await asyncio.to_thread(lambda: data.overview)
            self.when_visible(screen, generation, lambda: self.accept_day(data))
        except (httpx.HTTPError, OSError, sqlite3.Error, ValueError, KeyError) as exc:
            message = str(exc)
            self.when_visible(
                screen, generation, lambda: self.load_error(screen, "load", message)
            )

    def accept_day(self, data):
        self.day_data = data
        if not self.start_text:
            self.start_text = default_start(self.selected_day, self.clock())
        durations = data.search_durations
        if self.duration not in durations:
            self.duration = (
                120 if 120 in durations else durations[0] if durations else 0
            )
        self.switch_screen(SearchScreen())
        if self.rerun and self.last_parameters:
            self.rerun = False
            self.call_after_refresh(self.submit_search)

    def day_label(self):
        data = self.day_data
        if data.expires_at == 0:
            freshness = f"SAVED / age unknown / {data.fetched_at:%m-%d %H:%M} UTC"
        else:
            age = max(
                0,
                int(
                    (
                        datetime.now(data.fetched_at.tzinfo) - data.fetched_at
                    ).total_seconds()
                    // 60
                ),
            )
            freshness = f"{'STALE / ' if data.stale else ''}source {age} min old"
        return f"{self.selected_day.isoformat()} / Europe/Rome / {freshness}"

    def submit_search(self):
        if not isinstance(self.screen, SearchScreen):
            return
        screen = self.screen
        invalid_field = "start"
        try:
            if not re.fullmatch(r"\d{2}:\d{2}", self.start_text):
                raise ValueError("Start must use HH:MM")
            start = datetime.combine(
                self.selected_day, time.fromisoformat(self.start_text), ROME
            )
            if start <= self.clock():
                raise ValueError("Start must be in the future")
            if self.duration <= 0:
                raise ValueError(
                    "No supported durations for this date. Change date or refresh."
                )
            draft = self.hopping_draft
            numeric = {}
            for name in draft:
                invalid_field = name
                if name == "min-stay" and not draft[name]:
                    numeric[name] = None
                    continue
                try:
                    numeric[name] = int(draft[name])
                except ValueError:
                    raise ValueError(
                        f"{name.replace('-', ' ').capitalize()} must use a whole number"
                    ) from None
            parameters = SearchParameters(
                start=start,
                duration=self.duration,
                hopping_scope=self.hopping_scope,
                max_hops=numeric["max-hops"],
                min_stay_duration=numeric["min-stay"],
                max_wait_room=numeric["max-wait-room"],
                max_wait_library=numeric["max-wait-library"],
                max_wait_city=numeric["max-wait-city"],
                max_results=numeric["max-results"],
            )
            invalid_field = "start"
            interval(parameters, "Europe/Rome")
        except (ValueError, NotImplementedError) as exc:
            message = str(exc)
            if isinstance(exc, ValidationError):
                error = exc.errors()[0]
                field = str(error["loc"][0]) if error["loc"] else "min_stay_duration"
                invalid_field = (
                    "min-stay"
                    if field == "min_stay_duration"
                    else field.replace("_", "-")
                )
                message = (
                    f"{invalid_field.replace('-', ' ').capitalize()}: {error['msg']}"
                )
            screen.query_one("#search-error", Static).update(message)
            screen.query_one("#search-error").display = True
            if invalid_field.startswith("max-wait") or invalid_field == "max-results":
                screen.query_one("#search-advanced", Collapsible).collapsed = False
            widget = (
                screen.query_one(f"#{invalid_field}")
                if invalid_field in {"start", *self.hopping_draft}
                else screen.query_one("#start")
            )
            if widget.disabled:
                widget = screen.query_one("#start")
            widget.focus()
            return
        screen.query_one("#search-error").display = False
        screen.query_one("#search-status", Static).update("Searching local data")
        screen.query_one("#search-status").display = True
        self.generation += 1
        self.run_search(parameters, self.generation)

    @work(exclusive=True, group="search", exit_on_error=True)
    async def run_search(self, parameters, generation):
        screen = self.screen
        try:
            result = await asyncio.to_thread(
                self.day_data.search, parameters, set(self.library_ids)
            )

            def ready():
                self.last_parameters = parameters
                self.result = result
                self.result_key = None
                self.switch_screen(ResultsScreen())

            self.when_visible(screen, generation, ready)
        except (httpx.HTTPError, OSError, sqlite3.Error, ValueError, KeyError) as exc:
            if generation == self.generation and self.screen is screen:
                screen.query_one("#search-error", Static).update(str(exc))
                screen.query_one("#search-error").display = True
                screen.query_one("#search-status").display = False

    def action_help(self):
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(
            Details(
                "GLOBAL\nF1 Help / Ctrl+Q Quit / Tab and Shift+Tab move focus\n\n"
                "DATE\nArrows or j/k move / 1-7 select / Enter continue / d custom date\n\n"
                "LOADING\nEsc cancels availability loading\n\n"
                "SEARCH\nEnter or F5 search / F2 date / F3 libraries / Ctrl+R refresh\n"
                "F6 switches form / day overview; Enter opens library details\n\n"
                "HOPPING\nScope is a ceiling: room, library, then same city.\n"
                "Single-desk and hopping plans are included; zero hops rank first.\n"
                "Gaps include walking and reduce seated time; the end stays fixed.\n"
                "Each stay must meet the minimum and the library's booking rules.\n"
                "Room hops require verified room IDs. City travel is estimated.\n\n"
                "OVERVIEW\n1-4h: desks with an allowed continuous window at any start.\n"
                "Hourly cells: 1-4 choose duration; left/right scroll.\n"
                "Black 0%, red above 0%, green 100%; ? means unknown.\n"
                "Free seat-time: available / all reported time, including closed blocks.\n\n"
                "RESULTS\nArrows or j/k move / Enter details / / filter / s sort\n"
                "e or Esc edit / F2 date / Ctrl+R refresh / F4 failures\n\n"
                "Text input keeps ordinary letter keys.\nAll times use Europe/Rome.",
                "KEYBOARD HELP",
            )
        )
