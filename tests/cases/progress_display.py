# SPDX-License-Identifier: MPL-2.0

"""Private fixed-region physical progress display tests."""

import io
import os
import re
import shutil
from typing import Literal

import pytest

from afyna._progress import _format_progress_frame
from afyna._progress_display import _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress
from tests.support.terminal import ControlledDestination, PtyTerminal, VirtualTerminal

ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")
ANSI_ANY = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_DISCOVERY = FileDiscoveryProgress(1284)
_METADATA = MetadataInventoryProgress(250, 1000)
_CLEAR_LINE = "\x1b[2K"
_CURSOR_UP = "\x1b[1A"
_ROW_SEPARATOR = "\r\n"
_CLEAR_REGION = "\r" + _CLEAR_LINE + (_CURSOR_UP + _CLEAR_LINE) * 3


@pytest.fixture(autouse=True)
def _capable_terminal_environment(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TTY_INTERACTIVE", raising=False)


def _frame(
    progress: _ProgressActivity,
    *,
    columns: int,
    elapsed_seconds: float,
    color: bool = False,
    bar: bool = True,
) -> str:
    frame = _format_progress_frame(
        progress,
        elapsed_seconds=elapsed_seconds,
        width=columns - 1,
        color=color,
        bar=bar,
    )
    assert frame is not None
    assert len(frame.split("\n")) == 4
    return frame


def _acquire(frame: str) -> str:
    rows = frame.split("\n")
    assert len(rows) == 4
    return _ROW_SEPARATOR.join("\r" + _CLEAR_LINE + row for row in rows)


def _repaint(frame: str) -> str:
    rows = frame.split("\n")
    assert len(rows) == 4
    return _CLEAR_REGION + _ROW_SEPARATOR.join(rows)


def _assert_established_controls(text: str) -> None:
    escapes = ANSI_ANY.findall(text)
    assert all(
        escape in (_CLEAR_LINE, _CURSOR_UP) or ANSI_SGR.fullmatch(escape)
        for escape in escapes
    )
    assert HIDE_CURSOR not in text and SHOW_CURSOR not in text
    assert "\x1b" not in ANSI_ANY.sub("", text)


def test_pty_colored_frames_preserve_four_row_layout_and_style_across_phases(
    monkeypatch,
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        discovery_expected = _frame(
            _DISCOVERY, columns=32, elapsed_seconds=3.5, color=True
        )
        assert "\x1b[38;2;" not in discovery_expected
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        first_operation = terminal.read()
        assert first_operation == _acquire(discovery_expected)
        _assert_established_controls(first_operation)
        assert destination.write_calls == [first_operation]
        assert destination.flush_calls == 1

        metadata_expected = _frame(
            _METADATA, columns=32, elapsed_seconds=12.0, color=True
        )
        assert "\x1b[38;2;" in metadata_expected
        display.update(_METADATA, elapsed_seconds=12.0)
        second_operation = terminal.read()
        assert second_operation == _repaint(metadata_expected)
        _assert_established_controls(second_operation)
        assert second_operation.startswith(_CLEAR_REGION)
        assert destination.write_calls[-1] == second_operation
        assert destination.flush_calls == 2

        grouping_expected = _frame(
            "grouping", columns=32, elapsed_seconds=125.0, color=True
        )
        assert grouping_expected.split("\n") == [
            "Grouping...",
            "",
            "\x1b[2m02:05\x1b[0m",
            "",
        ]
        display.update("grouping", elapsed_seconds=125.0)
        fourth_operation = terminal.read()
        assert fourth_operation == _repaint(grouping_expected)
        _assert_established_controls(fourth_operation)
        assert fourth_operation.startswith(_CLEAR_REGION)
        assert destination.write_calls[-1] == fourth_operation
        assert destination.flush_calls == 3

        display.retire()
        assert terminal.read() == _CLEAR_REGION
        assert destination.flush_calls == 4
        assert HIDE_CURSOR not in "".join(destination.write_calls)
        assert SHOW_CURSOR not in "".join(destination.write_calls)

        terminal.stream.write("Permanent text\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent text\n"


def test_virtual_terminal_visible_region_clears_blank_rows_and_retires(
    monkeypatch,
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    grouping = _frame("grouping", columns=32, elapsed_seconds=125.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        screen = VirtualTerminal(columns=32, rows=10)
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        screen.feed(terminal.read())
        assert screen.text_rows()[:4] == discovery.split("\n")
        assert (screen.row, screen.column) == (3, len("1,234"))

        display.update(_METADATA, elapsed_seconds=12.0)
        screen.feed(terminal.read())
        assert screen.text_rows()[:4] == metadata.split("\n")

        display.update("grouping", elapsed_seconds=125.0)
        screen.feed(terminal.read())
        assert screen.text_rows()[:4] == grouping.split("\n")
        assert screen.text_rows()[4:] == [""] * 6

        display.retire()
        screen.feed(terminal.read())
        assert screen.text_rows() == [""] * 10
        assert (screen.row, screen.column) == (0, 0)

        terminal.stream.write("Permanent\n")
        terminal.stream.flush()
        screen.feed(terminal.read())
        assert screen.text_rows()[0] == "Permanent"


def test_virtual_terminal_acquisition_near_bottom_keeps_four_rows(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    screen = VirtualTerminal(columns=32, rows=6)
    screen.feed("a\r\nb\r\nc\r\nd\r\ne\r\n")
    assert screen.text_rows() == ["a", "b", "c", "d", "e", ""]
    with PtyTerminal(columns=32, rows=6) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        screen.feed(terminal.read())
    assert screen.text_rows() == ["d", "e", *discovery.split("\n")]


def test_pty_no_color_emits_plain_operations_and_clean_retirement(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    display1 = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    display2 = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        first = terminal.read()
        assert first == _acquire(display1)
        assert destination.write_calls == [first]
        assert destination.flush_calls == 1

        display.update(_METADATA, elapsed_seconds=12.0)
        replacement = _repaint(display2)
        assert terminal.read() == replacement
        assert destination.write_calls[-1] == replacement
        assert destination.flush_calls == 2

        captured = "".join(destination.write_calls)
        assert ANSI_SGR.search(captured) is None
        assert HIDE_CURSOR not in captured and SHOW_CURSOR not in captured

        display.retire()
        retired = terminal.read()
        assert retired == _CLEAR_REGION
        assert display2 not in retired
        assert "\n" not in retired and "\r\n" not in retired
        assert HIDE_CURSOR not in retired and SHOW_CURSOR not in retired
        assert destination.flush_calls == 3

        display.retire()
        assert terminal.read() == ""
        assert destination.flush_calls == 3

        terminal.stream.write("Permanent text\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent text\n"


def test_minimum_height_requires_four_rows_and_presents_at_height_four(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=3) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0

        terminal.resize(columns=32, rows=4)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _acquire(metadata)
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        display.retire()
        assert terminal.read() == _CLEAR_REGION


def test_owned_fit_failure_retires_normally_and_stays_static(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    fitting = MetadataInventoryProgress(500, 1000)
    overlong = MetadataInventoryProgress(123_456_789, 1_234_567_890)
    assert (
        _format_progress_frame(
            overlong, elapsed_seconds=3600.0, width=24, color=False
        )
        is None
    )
    first = _frame(fitting, columns=25, elapsed_seconds=3600.0)
    grouping = _frame("grouping", columns=25, elapsed_seconds=5.0)
    with PtyTerminal(columns=25, rows=6) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(fitting, elapsed_seconds=3600.0)
        assert terminal.read() == _acquire(first)
        assert destination.flush_calls == 1

        display.update(overlong, elapsed_seconds=3600.0)
        assert terminal.read() == _CLEAR_REGION
        assert destination.write_calls[-1] == _CLEAR_REGION
        assert destination.flush_calls == 2

        display.update("grouping", elapsed_seconds=5.0)
        display.update(fitting, elapsed_seconds=3600.0)
        display.retire()
        assert terminal.read() == ""
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 2
        assert grouping not in destination.write_calls


def test_identical_frame_skips_redraw_without_extra_write_or_flush(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls == [_acquire(discovery)]
        assert destination.flush_calls == 1
        assert terminal.read() == _acquire(discovery)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        display.update(_METADATA, elapsed_seconds=12.0)
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 2
        assert terminal.read() == _repaint(metadata)


@pytest.mark.parametrize(
    ("resize", "action"),
    [
        ((40, 10), "update"),
        ((32, 8), "update"),
        ((40, 10), "retire"),
        ((32, 8), "retire"),
    ],
    ids=("width_update", "height_update", "width_retire", "height_retire"),
)
def test_geometry_change_while_owned_abandons_without_cleanup(
    resize, action, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        initial = _acquire(_frame(_METADATA, columns=32, elapsed_seconds=12.0))
        assert terminal.read() == initial

        terminal.resize(columns=resize[0], rows=resize[1])
        if action == "update":
            display.update(_DISCOVERY, elapsed_seconds=3.5)
        else:
            display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1


@pytest.mark.parametrize("entry_point", ["update", "retire"])
def test_unavailable_dimensions_while_owned_abandon_without_cleanup(
    entry_point, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        initial = _acquire(_frame(_METADATA, columns=32, elapsed_seconds=12.0))
        assert terminal.read() == initial

        destination.fileno_error = OSError("terminal disappeared")
        if entry_point == "update":
            display.update(_DISCOVERY, elapsed_seconds=3.5)
        else:
            display.retire()
        destination.fileno_error = None
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1


def test_redirected_destination_gets_no_transient_output(monkeypatch):
    def forbidden_size(*args: object, **kwargs: object) -> object:
        raise AssertionError("redirected destination consulted terminal size")

    monkeypatch.setattr(os, "get_terminal_size", forbidden_size)
    output = io.StringIO()
    display = _ProgressDisplay(ControlledDestination(output))
    display.update(_METADATA, elapsed_seconds=12.0)
    display.retire()
    assert output.getvalue() == ""


@pytest.mark.parametrize("fault", ["missing_fileno", "size_error"])
def test_unavailable_terminal_size_suppresses_without_fallback(fault, monkeypatch):
    def forbidden_fallback(*args: object, **kwargs: object) -> object:
        raise AssertionError("terminal-size fallback used")

    monkeypatch.setattr(shutil, "get_terminal_size", forbidden_fallback)
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        if fault == "missing_fileno":
            destination.fileno_error = OSError("no terminal fd")
        else:

            def unavailable_size(descriptor: int) -> object:
                raise OSError("no terminal size")

            monkeypatch.setattr(os, "get_terminal_size", unavailable_size)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0


def test_zero_terminal_dimensions_are_unavailable_not_fallback(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=0, rows=0) as terminal:
        assert os.get_terminal_size(terminal.stream.fileno()) == os.terminal_size(
            (0, 0)
        )
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0


@pytest.mark.parametrize("errors", ["strict", "backslashreplace"])
def test_ascii_destination_omits_optional_bar_without_substitution(
    errors, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = MetadataInventoryProgress(250, 1000)
    discovery = _frame(_DISCOVERY, columns=33, elapsed_seconds=3.5)
    barless_metadata = _frame(
        metadata, columns=33, elapsed_seconds=12.0, bar=False
    )
    with PtyTerminal(columns=33, rows=10, encoding="ascii", errors=errors) as terminal:
        assert terminal.stream.encoding == "ascii"
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(discovery)
        display.update(metadata, elapsed_seconds=12.0)
        assert terminal.read() == _repaint(barless_metadata)
        assert all(
            "█" not in call and "░" not in call
            for call in destination.write_calls
        )
        display.retire()
        assert terminal.read() == _CLEAR_REGION

        terminal.stream.write("Permanent text\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent text\n"


def test_utf7_destination_receives_no_transient_frame_or_controls(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=33, rows=10, encoding="utf-7") as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.update(
            MetadataInventoryProgress(250, 1000),
            elapsed_seconds=12.0,
        )
        display.update("grouping", elapsed_seconds=5.0)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0

        terminal.stream.write("Permanent text\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent text\n"


@pytest.mark.parametrize(
    "encoding",
    [None, "", "not-a-real-codec", "utf-7", "latin-1", "utf-16", "utf-8-sig"],
)
def test_ineligible_destination_encoding_suppresses_and_abandons_without_cleanup(
    encoding, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=33, elapsed_seconds=3.5)
    with PtyTerminal(columns=33, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        destination.use_encoding_override = True
        destination.encoding_override = encoding
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.update(
            MetadataInventoryProgress(250, 1000),
            elapsed_seconds=12.0,
        )
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0

        destination.use_encoding_override = False
        owned_destination = ControlledDestination(terminal.stream)
        owned_display = _ProgressDisplay(owned_destination)
        owned_display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(discovery)
        assert owned_destination.write_calls == [_acquire(discovery)]
        assert owned_destination.flush_calls == 1

        owned_destination.use_encoding_override = True
        owned_destination.encoding_override = encoding
        owned_display.update(
            MetadataInventoryProgress(250, 1000),
            elapsed_seconds=12.0,
        )
        owned_destination.use_encoding_override = False
        owned_display.update("grouping", elapsed_seconds=5.0)
        owned_display.retire()
        assert terminal.read() == ""
        assert owned_destination.write_calls == [_acquire(discovery)]
        assert owned_destination.flush_calls == 1

        retiring_destination = ControlledDestination(terminal.stream)
        retiring_display = _ProgressDisplay(retiring_destination)
        retiring_display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(discovery)
        retiring_destination.use_encoding_override = True
        retiring_destination.encoding_override = encoding
        retiring_display.retire()
        assert terminal.read() == ""
        assert retiring_destination.write_calls == [_acquire(discovery)]
        assert retiring_destination.flush_calls == 1


def test_malformed_destination_encoding_names_are_ineligible(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=33, rows=10) as terminal:
        for encoding in ("bad\x00codec", "\ud800"):
            destination = ControlledDestination(terminal.stream)
            destination.use_encoding_override = True
            destination.encoding_override = encoding
            display = _ProgressDisplay(destination)
            display.update(_DISCOVERY, elapsed_seconds=3.5)
            display.retire()
            assert terminal.read() == ""
            assert destination.write_calls == []
            assert destination.flush_calls == 0


@pytest.mark.parametrize("encoding", ["utf8", "UTF_8", "cp65001"])
def test_recognized_utf8_aliases_present_and_retire_metadata(encoding, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=33, elapsed_seconds=12.0)
    with PtyTerminal(columns=33, rows=10, encoding=encoding) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _acquire(metadata)
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        display.retire()
        assert terminal.read() == _CLEAR_REGION
        assert destination.flush_calls == 2


@pytest.mark.parametrize("encoding", ["US-ASCII", "646", "ansi_x3.4-1968"])
def test_recognized_ascii_aliases_present_and_retire_ascii_frame(encoding, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=33, elapsed_seconds=3.5)
    with PtyTerminal(columns=33, rows=10, encoding=encoding) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(discovery)
        assert destination.write_calls == [_acquire(discovery)]
        assert destination.flush_calls == 1

        display.retire()
        assert terminal.read() == _CLEAR_REGION
        assert destination.flush_calls == 2


def test_actual_destination_dimensions_drive_layout_not_environment(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "20")
    expected = _frame(
        MetadataInventoryProgress(500, 1000),
        columns=25,
        elapsed_seconds=3600.0,
    )
    with PtyTerminal(columns=25, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(
            MetadataInventoryProgress(500, 1000),
            elapsed_seconds=3600.0,
        )
        assert terminal.read() == _acquire(expected)


@pytest.mark.parametrize(
    ("mode", "expected_exception", "expected_flushes", "delivered"),
    [
        ("short_write", None, 0, False),
        ("write_oserror", None, 0, False),
        ("flush_oserror", None, 1, True),
        ("write_runtime_error", RuntimeError, 0, False),
        ("write_keyboard_interrupt", KeyboardInterrupt, 0, False),
        ("flush_keyboard_interrupt", KeyboardInterrupt, 1, True),
    ],
)
def test_delivery_failure_abandons_without_ownership_retry_or_cleanup(
    mode, expected_exception, expected_flushes, delivered, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    acquisition = _acquire(_frame(_DISCOVERY, columns=32, elapsed_seconds=3.5))
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        if mode == "short_write":
            destination.short_write = True
        elif mode == "write_oserror":
            destination.write_error = OSError("write failed")
        elif mode == "flush_oserror":
            destination.flush_error = OSError("flush failed")
        elif mode == "write_runtime_error":
            destination.write_error = RuntimeError("unexpected write failure")
        elif mode == "write_keyboard_interrupt":
            destination.write_error = KeyboardInterrupt()
        elif mode == "flush_keyboard_interrupt":
            destination.flush_error = KeyboardInterrupt()

        display = _ProgressDisplay(destination)
        if expected_exception is None:
            display.update(_DISCOVERY, elapsed_seconds=3.5)
        else:
            with pytest.raises(expected_exception):
                display.update(_DISCOVERY, elapsed_seconds=3.5)

        assert len(destination.write_calls) == 1
        assert destination.flush_calls == expected_flushes
        assert terminal.read() == (acquisition if delivered else "")

        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == expected_flushes
        assert terminal.read() == ""


@pytest.mark.parametrize("fault", ["write_oserror", "short_write"])
def test_changed_frame_failure_abandons_without_retry_or_cleanup(fault, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(discovery)
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 1

        if fault == "write_oserror":
            destination.write_error = OSError("write failed")
        else:
            destination.short_write = True
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == ""
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1

        destination.write_error = None
        destination.short_write = False
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert terminal.read() == ""
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1


def test_no_color_change_while_owned_repaints_region_in_new_mode(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    colored_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=True)
    plain_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        first = terminal.read()
        assert first == _acquire(colored_frame)
        assert "\x1b[2m" in first

        monkeypatch.setenv("NO_COLOR", "1")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls[1] == _repaint(plain_frame)
        assert terminal.read() == _repaint(plain_frame)
        assert ANSI_SGR.search(destination.write_calls[1]) is None
        assert destination.flush_calls == 2

        monkeypatch.delenv("NO_COLOR", raising=False)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls[2] == _repaint(colored_frame)
        assert terminal.read() == _repaint(colored_frame)
        assert destination.flush_calls == 3

        display.retire()
        assert terminal.read() == _CLEAR_REGION
        assert destination.flush_calls == 4


def test_retirement_after_no_color_change_clears_owned_frame(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    colored_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=True)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(colored_frame)

        monkeypatch.setenv("NO_COLOR", "1")
        display.retire()
        assert terminal.read() == _CLEAR_REGION
        assert destination.write_calls[1] == _CLEAR_REGION
        assert destination.flush_calls == 2

        terminal.stream.write("Permanent\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent\n"


def test_no_color_transition_repaint_failure_abandons_without_new_mode_frame(
    monkeypatch,
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    colored_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=True)
    plain_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(colored_frame)

        monkeypatch.setenv("NO_COLOR", "1")
        destination.write_error = OSError("repaint write failed")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls[1] == _repaint(plain_frame)
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        destination.write_error = None
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1
        assert plain_frame not in destination.write_calls


@pytest.mark.parametrize(
    ("environment_variable", "environment_value"),
    [("TERM", "dumb"), ("TERM", "unknown"), ("TTY_INTERACTIVE", "0")],
)
def test_ineligible_terminal_environment_suppresses_until_capable(
    environment_variable, environment_value, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv(environment_variable, environment_value)
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0

        monkeypatch.delenv(environment_variable)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _acquire(metadata)
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        monkeypatch.setenv(environment_variable, environment_value)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        monkeypatch.delenv(environment_variable)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1


@pytest.mark.parametrize("fault", ["short_write", "write_oserror"])
def test_fit_failure_retirement_clear_failure_abandons_without_retry(
    fault, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    fitting = _frame(
        MetadataInventoryProgress(500, 1000),
        columns=25,
        elapsed_seconds=3600.0,
    )
    with PtyTerminal(columns=25, rows=6) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(
            MetadataInventoryProgress(500, 1000), elapsed_seconds=3600.0
        )
        assert terminal.read() == _acquire(fitting)
        assert destination.write_calls == [_acquire(fitting)]
        assert destination.flush_calls == 1

        if fault == "short_write":
            destination.short_write = True
        else:
            destination.write_error = OSError("clear write failed")
        display.update(
            MetadataInventoryProgress(123_456_789, 1_234_567_890),
            elapsed_seconds=3600.0,
        )
        assert destination.write_calls[1] == _CLEAR_REGION
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        destination.short_write = False
        destination.write_error = None
        display.update(
            MetadataInventoryProgress(500, 1000), elapsed_seconds=3600.0
        )
        display.retire()
        assert terminal.read() == ""
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1


@pytest.mark.parametrize(
    ("error_type", "expected_exception"),
    [
        (OSError("clear write failed"), None),
        (KeyboardInterrupt(), KeyboardInterrupt),
    ],
)
def test_clear_failure_during_retirement_abandons_without_retry(
    error_type, expected_exception, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _acquire(metadata)
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        destination.write_error = error_type
        if expected_exception is None:
            display.retire()
        else:
            with pytest.raises(expected_exception):
                display.retire()
        assert destination.write_calls[1] == _CLEAR_REGION
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        destination.write_error = None
        display.retire()
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1
        assert terminal.read() == ""


def test_changed_frame_flush_failure_abandons_without_retry_or_cleanup(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(discovery)
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 1

        destination.flush_error = OSError("flush failed")
        display.update(_METADATA, elapsed_seconds=12.0)
        replacement = _repaint(metadata)
        assert terminal.read() == replacement
        assert destination.write_calls[1] == replacement
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 2

        destination.flush_error = None
        display.update("grouping", elapsed_seconds=5.0)
        display.retire()
        assert terminal.read() == ""
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 2


@pytest.mark.parametrize("fault", ["not_terminal", "isatty_error"])
def test_destination_ceasing_to_be_terminal_abandons_without_cleanup(
    fault, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _acquire(metadata)
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        if fault == "not_terminal":
            destination.force_isatty = False
        else:
            destination.isatty_error = OSError("terminal closed")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1

        destination.force_isatty = None
        destination.isatty_error = None
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1


def test_retirement_without_owned_frame_writes_nothing(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.retire()
        display.retire()
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0


@pytest.mark.parametrize("entry_point", ["update", "retire"])
@pytest.mark.parametrize(
    "exception_type", [RuntimeError, KeyboardInterrupt], ids=("runtime", "interrupt")
)
def test_owned_observation_exception_propagates_and_abandons(
    entry_point, exception_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _acquire(metadata)

        primary = exception_type("observation failed")

        def failing_observe():
            raise primary

        monkeypatch.setattr(destination, "observe", failing_observe)
        with pytest.raises(exception_type) as caught:
            if entry_point == "update":
                display.update(_DISCOVERY, elapsed_seconds=3.5)
            else:
                display.retire()

        assert caught.value is primary
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        monkeypatch.undo()
        monkeypatch.setenv("NO_COLOR", "1")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [_acquire(metadata)]
        assert destination.flush_calls == 1
