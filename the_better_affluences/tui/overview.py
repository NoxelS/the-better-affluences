"""Compact whole-day library statistics, rendered without rescanning slots."""

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import DataTable, Static

from ..core.statistics import DURATIONS, DayOverview, LibraryStatistics
from .widgets import ResultTable


def percentage(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}%"


def duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    return (f"{hours}h" if hours else "") + (
        f"{remainder}m" if remainder else ""
    ) or "0m"


def describe_library(library: LibraryStatistics) -> str:
    maximum = duration(library.max_minutes) if library.analyzed_seats else "n/a"
    lines = [
        library.name,
        f"{library.analyzed_seats}/{library.seats} seats analyzed",
        f"Max continuous booking: {maximum}",
        "",
        "Seats with at least one allowed window (any start):",
    ]
    for minutes in DURATIONS:
        count = library.duration_seats[DURATIONS.index(minutes)]
        lines.append(
            f"{duration(minutes)}: {count}/{library.analyzed_seats} seats / {percentage(library.duration_percent(minutes))}"
        )
    lines.extend(
        [
            "",
            f"Free seat-time: {percentage(library.seat_time_percent)}",
            f"{library.available_minutes / 30:g}/{library.total_minutes / 30:g} blocks x 30m",
            "Includes reported closed/full blocks; missing hours are unknown.",
        ]
    )
    if library.issues:
        lines.extend(["", "Excluded from analysis:", *library.issues])
    return "\n".join(lines)


class OverviewPanel(Vertical):
    class Inspect(Message):
        def __init__(self, library: LibraryStatistics):
            super().__init__()
            self.library = library

    def __init__(self, overview: DayOverview, **kwargs):
        super().__init__(**kwargs)
        self.overview = overview
        self.selected_id = None

    def compose(self) -> ComposeResult:
        yield Static("", id="overview-summary", markup=False)
        yield ResultTable(id="overview-table", cursor_type="row")

    def on_mount(self):
        self.redraw()

    def on_resize(self):
        if self.is_mounted:
            self.redraw()

    def update_overview(self, overview: DayOverview):
        self.overview = overview
        self.redraw()

    def redraw(self):
        table = self.query_one(DataTable)
        overview = self.overview
        summary = Text("DAY OVERVIEW / any start\n", style="bold #5B8CFF")
        summary.append(
            f"Free seat-time: {percentage(overview.seat_time_percent)}\n",
            style="#56D4DD",
        )
        unknown = sum(library.unknown_seats for library in overview.libraries)
        seats = (
            f"{overview.seats - unknown}/{overview.seats}"
            if unknown
            else str(overview.seats)
        )
        summary.append(
            f"{overview.available_minutes / 30:g}/{overview.total_minutes / 30:g} x 30m / {seats} seats",
            style="#8493A5",
        )
        if any(library.issues for library in overview.libraries):
            summary.append("\nPartial data / Enter details", style="#E5B567")
        if not overview.libraries:
            summary.append("\nNo libraries in this snapshot", style="#8493A5")
        self.query_one(Static).update(summary)
        with self.app.batch_update():
            table.clear(columns=True)
            table.add_column(
                "LIBRARY / MAX / SEAT PERCENTAGES", width=max(16, self.size.width - 4)
            )
            for index, library in enumerate(overview.libraries):
                maximum = (
                    duration(library.max_minutes) if library.analyzed_seats else "n/a"
                )
                text = Text(
                    library.name + "\n",
                    style="bold #D7E0EA",
                    no_wrap=True,
                    overflow="ellipsis",
                )
                seats = (
                    f"{library.analyzed_seats}/{library.seats}"
                    if library.issues
                    else str(library.seats)
                )
                text.append(
                    f"Max {maximum} / Free {percentage(library.seat_time_percent)} / {seats} seats\n",
                    style="#8493A5",
                )
                text.append(
                    " ".join(
                        f"{minutes // 60}h {percentage(library.duration_percent(minutes))}"
                        for minutes in DURATIONS
                    ),
                    style="#56D4DD",
                )
                table.add_row(text, key=library.library_id, height=3)
                if library.library_id == self.selected_id:
                    table.move_cursor(row=index)

    @on(DataTable.RowHighlighted, "#overview-table")
    def selected(self, event):
        self.selected_id = event.row_key.value
        event.stop()

    @on(DataTable.RowSelected, "#overview-table")
    def inspect_library(self, event):
        event.stop()
        for library in self.overview.libraries:
            if library.library_id == event.row_key.value:
                self.post_message(self.Inspect(library))
                break
