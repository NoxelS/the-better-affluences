"""Standard widgets with visible primary keyboard actions."""

from typing import ClassVar

from textual.binding import Binding
from textual.widgets import DataTable, Input, OptionList


class DateOptions(OptionList):
    BINDINGS: ClassVar[list[Binding]] = [Binding("enter", "select", "Continue")]


class DateInput(Input):
    BINDINGS: ClassVar[list[Binding]] = [Binding("enter", "submit", "Continue")]


class StartInput(Input):
    BINDINGS: ClassVar[list[Binding]] = [Binding("enter", "submit", "Search")]


class ResultFilter(Input):
    BINDINGS: ClassVar[list[Binding]] = [Binding("enter", "submit", "Results")]


class ResultTable(DataTable):
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("enter", "select_cursor", "Details"),
        Binding("home", "scroll_top", show=False),
        Binding("end", "scroll_bottom", show=False),
    ]
