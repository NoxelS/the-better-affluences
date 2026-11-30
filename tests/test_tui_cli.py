import sys

import pytest

from the_better_affluences import cli


def test_entry_point_configures_data_and_concurrency(monkeypatch, tmp_path):
    captured = []

    class App:
        def __init__(self, *, service):
            captured.append(service)

        def run(self):
            captured.append("ran")

    monkeypatch.setattr("the_better_affluences.tui.app.SearchApp", App)
    monkeypatch.setattr(
        sys,
        "argv",
        ["the-better-affluences", "--data-dir", str(tmp_path), "--concurrency", "4"],
    )
    cli.main()
    assert captured[0].data_dir == tmp_path
    assert captured[0].concurrency == 4
    assert captured[1] == "ran"


def test_zero_concurrency_is_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["the-better-affluences", "--concurrency", "0"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
