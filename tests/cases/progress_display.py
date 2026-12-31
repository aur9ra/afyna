# SPDX-License-Identifier: MPL-2.0

"""Private Rich-backed physical progress display tests."""

import io
import os
import re
import shutil
import traceback
from collections.abc import Callable
from types import TracebackType
from typing import Literal, Never

import pytest
from rich.console import Console
from rich.live import Live
from rich.text import Text

from afyna._progress import _format_progress_frame
from afyna._progress_display import _LiveSession, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress
from tests.support.terminal import ControlledDestination, PtyTerminal

ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")
ANSI_ANY = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_DISCOVERY = FileDiscoveryProgress(1284)
_METADATA = MetadataInventoryProgress(250, 1000)


@pytest.fixture(autouse=True)
def _capable_terminal_environment(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TTY_INTERACTIVE", raising=False)


def _clear_controls(rows: int) -> str:
    return "\r\x1b[2K" + "\x1b[1A\x1b[2K" * (rows - 1)


def _frame(
    progress: _ProgressActivity,
    *,
    columns: int,
    elapsed_seconds: float,
    color: bool = False,
) -> str:
    frame = _format_progress_frame(
        progress,
        elapsed_seconds=elapsed_seconds,
        width=columns - 1,
        color=color,
    )
    assert frame is not None
    return frame


def _styled_value(text: str) -> tuple[str, list[tuple[int, int, str]]]:
    parsed = Text.from_ansi(text)
    return parsed.plain, [
        (span.start, span.end, str(span.style)) for span in parsed.spans
    ]


def _assert_only_sgr_controls(text: str) -> None:
    assert ANSI_ANY.findall(text) == ANSI_SGR.findall(text)
    assert "\x1b" not in ANSI_SGR.sub("", text)


def test_pty_colored_frames_preserve_layout_and_style_across_variable_heights(
    monkeypatch,
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        discovery_expected = _frame(
            _DISCOVERY, columns=32, elapsed_seconds=3.5, color=True
        )
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        first_operation = terminal.read()
        _assert_only_sgr_controls(first_operation)
        assert _styled_value(first_operation) == _styled_value(discovery_expected)
        assert destination.write_calls == [first_operation]
        assert destination.flush_calls == 1

        metadata_expected = _frame(
            _METADATA, columns=32, elapsed_seconds=12.0, color=True
        )
        display.update(_METADATA, elapsed_seconds=12.0)
        second_operation = terminal.read()
        assert second_operation.startswith(_clear_controls(2))
        metadata_body = second_operation.removeprefix(_clear_controls(2))
        _assert_only_sgr_controls(metadata_body)
        assert _styled_value(metadata_body) == _styled_value(metadata_expected)
        assert metadata_body.count("\n") == 2
        assert destination.write_calls[-1] == second_operation
        assert destination.flush_calls == 2

        tall_progress = MetadataInventoryProgress(1_234_567_889, 1_234_567_890)
        tall_expected = _frame(
            tall_progress, columns=32, elapsed_seconds=12.0, color=True
        )
        display.update(tall_progress, elapsed_seconds=12.0)
        third_operation = terminal.read()
        assert third_operation.startswith(_clear_controls(3))
        tall_body = third_operation.removeprefix(_clear_controls(3))
        _assert_only_sgr_controls(tall_body)
        assert _styled_value(tall_body) == _styled_value(tall_expected)
        assert tall_body.count("\n") == 3
        assert destination.write_calls[-1] == third_operation
        assert destination.flush_calls == 3

        grouping_expected = _frame(
            "grouping", columns=32, elapsed_seconds=125.0, color=True
        )
        display.update("grouping", elapsed_seconds=125.0)
        fourth_operation = terminal.read()
        assert fourth_operation.startswith(_clear_controls(4))
        grouping_body = fourth_operation.removeprefix(_clear_controls(4))
        _assert_only_sgr_controls(grouping_body)
        assert _styled_value(grouping_body) == _styled_value(grouping_expected)
        assert grouping_body.count("\n") == 1
        assert destination.write_calls[-1] == fourth_operation
        assert destination.flush_calls == 4

        display.retire()
        assert terminal.read() == _clear_controls(2)
        assert destination.flush_calls == 5
        assert HIDE_CURSOR not in "".join(destination.write_calls)
        assert SHOW_CURSOR not in "".join(destination.write_calls)


def test_pty_no_color_emits_exact_plain_operations_and_clean_retirement(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    display1 = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=False)
    display2 = _frame(_METADATA, columns=32, elapsed_seconds=12.0, color=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == display1
        assert destination.write_calls == [display1]
        assert destination.flush_calls == 1

        display.update(_METADATA, elapsed_seconds=12.0)
        replacement = _clear_controls(2) + display2
        assert terminal.read() == replacement
        assert destination.write_calls[-1] == replacement
        assert destination.flush_calls == 2

        captured = "".join(destination.write_calls)
        assert ANSI_SGR.search(captured) is None
        assert HIDE_CURSOR not in captured and SHOW_CURSOR not in captured

        display.retire()
        retired = terminal.read()
        assert retired == _clear_controls(3)
        assert display2 not in retired
        assert "\n" not in retired
        assert HIDE_CURSOR not in retired and SHOW_CURSOR not in retired
        assert destination.flush_calls == 3

        display.retire()
        assert terminal.read() == ""
        assert destination.flush_calls == 3

        terminal.stream.write("Permanent text\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent text\n"


def test_exact_height_fit_presents_and_shorter_unowned_terminal_suppresses(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=2) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0

        terminal.resize(columns=32, rows=3)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1


def test_owned_frame_suppression_clears_and_later_frame_starts_fresh_session(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=2) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _clear_controls(2)
        assert destination.write_calls[-1] == _clear_controls(2)
        assert destination.flush_calls == 2

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        fresh = terminal.read()
        assert fresh == discovery
        assert not fresh.startswith(_clear_controls(2))
        assert destination.write_calls[-1] == discovery
        assert destination.flush_calls == 3

        display.retire()
        assert terminal.read() == _clear_controls(2)
        assert destination.flush_calls == 4


def test_formatter_none_suppression_clears_and_allows_fresh_frame(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    fitting = MetadataInventoryProgress(500, 1000)
    overlong = MetadataInventoryProgress(123_456_789, 1_234_567_890)
    assert (
        _format_progress_frame(
            overlong,
            elapsed_seconds=3600.0,
            width=24,
            color=False,
        )
        is None
    )
    first = _frame(fitting, columns=25, elapsed_seconds=3600.0)
    grouping = _frame("grouping", columns=25, elapsed_seconds=5.0)
    with PtyTerminal(columns=25, rows=6) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(fitting, elapsed_seconds=3600.0)
        assert terminal.read() == first
        assert first.count("\n") == 3

        display.update(overlong, elapsed_seconds=3600.0)
        assert terminal.read() == _clear_controls(4)
        assert destination.write_calls[-1] == _clear_controls(4)
        assert destination.flush_calls == 2

        display.update("grouping", elapsed_seconds=5.0)
        assert terminal.read() == grouping
        assert grouping.count("\n") == 1
        assert destination.flush_calls == 3


def test_identical_frame_skips_rich_refresh_write_and_flush(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    refresh_calls = 0
    original_refresh = Live.refresh

    def counted_refresh(live: Live) -> None:
        nonlocal refresh_calls
        refresh_calls += 1
        original_refresh(live)

    monkeypatch.setattr(Live, "refresh", counted_refresh)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert refresh_calls == 1
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 1
        assert terminal.read() == _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert refresh_calls == 1
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        display.update(_METADATA, elapsed_seconds=12.0)
        assert refresh_calls == 2
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 2
        assert terminal.read().endswith(
            _frame(_METADATA, columns=32, elapsed_seconds=12.0)
        )


def test_identical_frame_after_geometry_change_abandons_without_writes(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        terminal.resize(columns=40, rows=10)
        assert _frame(_DISCOVERY, columns=40, elapsed_seconds=3.5) == discovery
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == ""
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1


def test_resize_while_owned_abandons_without_cleanup_on_update_or_retire(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        initial = terminal.read()
        assert initial == _frame(_METADATA, columns=32, elapsed_seconds=12.0)

        terminal.resize(columns=40, rows=10)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1

    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        initial = terminal.read()
        terminal.resize(columns=32, rows=8)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1


def test_unavailable_dimensions_while_owned_abandon_without_cleanup(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        initial = terminal.read()
        assert initial == _frame(_METADATA, columns=32, elapsed_seconds=12.0)

        destination.fileno_error = OSError("terminal disappeared")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        destination.fileno_error = None
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [initial]
        assert destination.flush_calls == 1

    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        initial = terminal.read()
        destination.fileno_error = OSError("terminal disappeared")
        display.retire()
        destination.fileno_error = None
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


def test_zero_terminal_dimensions_are_unavailable_not_fallback(
    monkeypatch,
):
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
def test_restrictive_destination_encoding_suppresses_without_substitution(
    errors, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = MetadataInventoryProgress(250, 1000)
    frame = _frame(metadata, columns=33, elapsed_seconds=12.0)
    assert "█" in frame and "░" in frame
    with PtyTerminal(columns=33, rows=10, encoding="ascii", errors=errors) as terminal:
        assert terminal.stream.encoding == "ascii"
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(metadata, elapsed_seconds=12.0)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == []
        assert destination.flush_calls == 0

        terminal.stream.write("Permanent text\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent text\n"


def test_ascii_destination_presents_and_retires_ascii_only_frame(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=33, elapsed_seconds=3.5)
    metadata = MetadataInventoryProgress(250, 1000)
    with PtyTerminal(columns=33, rows=10, encoding="ascii") as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        display.update(metadata, elapsed_seconds=12.0)
        assert terminal.read() == _clear_controls(2)
        assert destination.write_calls[-1] == _clear_controls(2)
        assert destination.flush_calls == 2
        assert all(
            "█" not in call and "░" not in call for call in destination.write_calls
        )

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        assert destination.flush_calls == 3

        display.retire()
        assert terminal.read() == _clear_controls(2)
        assert destination.flush_calls == 4


def test_utf7_destination_receives_no_transient_frame_or_controls(
    monkeypatch,
):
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
        assert terminal.read() == discovery
        assert owned_destination.write_calls == [discovery]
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
        assert owned_destination.write_calls == [discovery]
        assert owned_destination.flush_calls == 1

        retiring_destination = ControlledDestination(terminal.stream)
        retiring_display = _ProgressDisplay(retiring_destination)
        retiring_display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        retiring_destination.use_encoding_override = True
        retiring_destination.encoding_override = encoding
        retiring_display.retire()
        assert terminal.read() == ""
        assert retiring_destination.write_calls == [discovery]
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
        assert terminal.read() == metadata
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1

        display.retire()
        assert terminal.read() == _clear_controls(3)
        assert destination.flush_calls == 2


@pytest.mark.parametrize("encoding", ["US-ASCII", "646", "ansi_x3.4-1968"])
def test_recognized_ascii_aliases_present_and_retire_ascii_frame(encoding, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=33, elapsed_seconds=3.5)
    with PtyTerminal(columns=33, rows=10, encoding=encoding) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        display.retire()
        assert terminal.read() == _clear_controls(2)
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
    assert expected.count("\n") == 3
    with PtyTerminal(columns=25, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(
            MetadataInventoryProgress(500, 1000),
            elapsed_seconds=3600.0,
        )
        assert terminal.read() == expected


@pytest.mark.parametrize(
    ("mode", "expected_exception", "expected_flushes"),
    [
        ("short_write", None, 0),
        ("write_oserror", None, 0),
        ("flush_oserror", None, 1),
        ("write_runtime_error", RuntimeError, 0),
        ("write_keyboard_interrupt", KeyboardInterrupt, 0),
        ("flush_keyboard_interrupt", KeyboardInterrupt, 1),
    ],
)
def test_delivery_failure_abandons_without_ownership_retry_or_cleanup(
    mode, expected_exception, expected_flushes, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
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
        captured = terminal.read()
        assert "\r" not in captured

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
        assert terminal.read() == discovery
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


def test_physical_broken_pipe_never_reaches_rich_default_handler(
    monkeypatch,
):
    monkeypatch.setenv("NO_COLOR", "1")
    broken_pipe_handlers: list[Console] = []

    def record_broken_pipe(console: Console) -> None:
        broken_pipe_handlers.append(console)

    monkeypatch.setattr(Console, "on_broken_pipe", record_broken_pipe)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        destination.write_error = BrokenPipeError("pipe closed")
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert broken_pipe_handlers == []
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 0
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 0
        assert terminal.read() == ""


def test_no_color_change_while_owned_clears_and_reestablishes_in_new_mode(
    monkeypatch,
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    colored_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=True)
    plain_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        first = terminal.read()
        assert _styled_value(first) == _styled_value(colored_frame)

        monkeypatch.setenv("NO_COLOR", "1")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls[1] == _clear_controls(2)
        assert destination.write_calls[2] == plain_frame
        assert terminal.read() == _clear_controls(2) + plain_frame
        assert destination.flush_calls == 3

        monkeypatch.delenv("NO_COLOR", raising=False)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls[3] == _clear_controls(2)
        recolored = destination.write_calls[4]
        _assert_only_sgr_controls(recolored)
        assert _styled_value(recolored) == _styled_value(colored_frame)
        assert terminal.read() == _clear_controls(2) + recolored
        assert destination.flush_calls == 5

        display.retire()
        assert terminal.read() == _clear_controls(2)
        assert destination.flush_calls == 6


def test_retirement_after_no_color_change_clears_owned_frame(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    colored_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=True)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        first = terminal.read()
        assert _styled_value(first) == _styled_value(colored_frame)

        monkeypatch.setenv("NO_COLOR", "1")
        display.retire()
        assert terminal.read() == _clear_controls(2)
        assert destination.write_calls[1] == _clear_controls(2)
        assert destination.flush_calls == 2

        terminal.stream.write("Permanent\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent\n"


def test_no_color_transition_clear_failure_abandons_without_new_frame(
    monkeypatch,
):
    monkeypatch.delenv("NO_COLOR", raising=False)
    colored_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=True)
    plain_frame = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5, color=False)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert _styled_value(terminal.read()) == _styled_value(colored_frame)

        monkeypatch.setenv("NO_COLOR", "1")
        destination.write_error = OSError("clear write failed")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert destination.write_calls[1] == _clear_controls(2)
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
        assert terminal.read() == metadata
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1

        monkeypatch.setenv(environment_variable, environment_value)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1

        monkeypatch.delenv(environment_variable)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1


@pytest.mark.parametrize("fault", ["short_write", "write_oserror"])
def test_clear_failure_during_suppression_abandons_without_retry_or_cleanup(
    fault, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=2) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == discovery
        assert destination.write_calls == [discovery]
        assert destination.flush_calls == 1

        if fault == "short_write":
            destination.short_write = True
        else:
            destination.write_error = OSError("clear write failed")
        display.update(_METADATA, elapsed_seconds=12.0)
        assert destination.write_calls[1] == _clear_controls(2)
        assert len(destination.write_calls) == 2
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        destination.short_write = False
        destination.write_error = None
        display.update(_DISCOVERY, elapsed_seconds=3.5)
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
def test_clear_failure_during_retirement_abandons_without_retry_or_cleanup(
    error_type, expected_exception, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1

        destination.write_error = error_type
        if expected_exception is None:
            display.retire()
        else:
            with pytest.raises(expected_exception):
                display.retire()
        assert destination.write_calls[1] == _clear_controls(3)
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
        assert terminal.read() == discovery
        assert len(destination.write_calls) == 1
        assert destination.flush_calls == 1

        destination.flush_error = OSError("flush failed")
        display.update(_METADATA, elapsed_seconds=12.0)
        replacement = _clear_controls(2) + metadata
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
        assert terminal.read() == metadata
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1

        if fault == "not_terminal":
            destination.force_isatty = False
        else:
            destination.isatty_error = OSError("terminal closed")
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == ""
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1

        destination.force_isatty = None
        destination.isatty_error = None
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert terminal.read() == ""
        assert destination.write_calls == [metadata]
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


_DOUBLE_FAULT_TYPES = [
    (RuntimeError, RuntimeError),
    (RuntimeError, KeyboardInterrupt),
    (KeyboardInterrupt, RuntimeError),
    (KeyboardInterrupt, KeyboardInterrupt),
]


def _recording_raiser(
    fault: BaseException, tracebacks: list[TracebackType]
) -> Callable[..., Never]:
    def raise_fault(*args: object) -> Never:
        try:
            raise fault
        except BaseException as error:
            tb = error.__traceback__
            assert tb is not None
            tracebacks.append(tb)
            raise

    return raise_fault


def _assert_original_traceback(
    error: BaseException,
    innermost: TracebackType,
    expected_frames: list[str],
) -> None:
    tb = error.__traceback__
    assert tb is not None
    assert [frame.name for frame in traceback.extract_tb(tb)] == expected_frames
    last_node = tb
    while last_node.tb_next is not None:
        last_node = last_node.tb_next
    assert last_node is innermost


@pytest.mark.parametrize(("primary_type", "secondary_type"), _DOUBLE_FAULT_TYPES)
def test_initial_refresh_double_fault_preserves_primary_exception(
    primary_type, secondary_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    primary = primary_type("initial refresh failed")
    secondary = secondary_type("startup teardown failed")
    tracebacks: list[TracebackType] = []
    stops: list[str] = []

    def failing_stop(*args: object) -> None:
        stops.append("stop")
        raise secondary

    monkeypatch.setattr(
        _LiveSession, "refresh", _recording_raiser(primary, tracebacks)
    )
    monkeypatch.setattr(_LiveSession, "stop", failing_stop)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)

        with pytest.raises(primary_type) as caught:
            display.update(_DISCOVERY, elapsed_seconds=3.5)

        assert caught.value is primary
        _assert_original_traceback(
            caught.value,
            tracebacks[0],
            [
                "test_initial_refresh_double_fault_preserves_primary_exception",
                "update",
                "_start_owned",
                "raise_fault",
            ],
        )
        assert stops == ["stop"]
        assert destination.write_calls == []
        assert destination.flush_calls == 0
        assert terminal.read() == ""


@pytest.mark.parametrize(("primary_type", "secondary_type"), _DOUBLE_FAULT_TYPES)
def test_owned_refresh_double_fault_abandons_without_submission_or_erase(
    primary_type, secondary_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        session = display._session
        assert session is not None

        primary = primary_type("owned refresh failed")
        secondary = secondary_type("abandon teardown failed")
        tracebacks: list[TracebackType] = []
        stops: list[str] = []

        def failing_stop(*args: object) -> None:
            stops.append("stop")
            raise secondary

        monkeypatch.setattr(
            session, "refresh", _recording_raiser(primary, tracebacks)
        )
        monkeypatch.setattr(session, "stop", failing_stop)

        with pytest.raises(primary_type) as caught:
            display.update(_DISCOVERY, elapsed_seconds=3.5)

        assert caught.value is primary
        _assert_original_traceback(
            caught.value,
            tracebacks[0],
            [
                "test_owned_refresh_double_fault_abandons_without_submission_or_erase",
                "update",
                "_refresh_owned",
                "raise_fault",
            ],
        )
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        display.update(_DISCOVERY, elapsed_seconds=4.0)
        display.retire()
        assert len(tracebacks) == 1
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""


@pytest.mark.parametrize(("primary_type", "secondary_type"), _DOUBLE_FAULT_TYPES)
def test_retirement_clear_double_fault_abandons_without_submission_or_erase(
    primary_type, secondary_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        session = display._session
        assert session is not None

        primary = primary_type("retirement clear failed")
        secondary = secondary_type("abandon teardown failed")
        tracebacks: list[TracebackType] = []
        stops: list[str] = []

        def failing_stop(*args: object) -> None:
            stops.append("stop")
            raise secondary

        monkeypatch.setattr(
            session, "clear", _recording_raiser(primary, tracebacks)
        )
        monkeypatch.setattr(session, "stop", failing_stop)

        with pytest.raises(primary_type) as caught:
            display.retire()

        assert caught.value is primary
        _assert_original_traceback(
            caught.value,
            tracebacks[0],
            [
                "test_retirement_clear_double_fault_abandons_without_submission_or_erase",
                "retire",
                "_clear_owned_frame",
                "raise_fault",
            ],
        )
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        display.retire()
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert len(tracebacks) == 1
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""


@pytest.mark.parametrize("entry_point", ["update", "retire"])
@pytest.mark.parametrize(("primary_type", "secondary_type"), _DOUBLE_FAULT_TYPES)
def test_owned_observation_double_fault_abandons_without_submission_or_erase(
    entry_point, primary_type, secondary_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        session = display._session
        assert session is not None

        primary = primary_type("observation failed")
        secondary = secondary_type("abandon teardown failed")
        tracebacks: list[TracebackType] = []
        stops: list[str] = []

        def failing_stop(*args: object) -> None:
            stops.append("stop")
            raise secondary

        monkeypatch.setattr(
            destination, "observe", _recording_raiser(primary, tracebacks)
        )
        monkeypatch.setattr(session, "stop", failing_stop)

        if entry_point == "update":
            with pytest.raises(primary_type) as caught:
                display.update(_DISCOVERY, elapsed_seconds=3.5)
        else:
            with pytest.raises(primary_type) as caught:
                display.retire()

        assert caught.value is primary
        _assert_original_traceback(
            caught.value,
            tracebacks[0],
            [
                "test_owned_observation_double_fault_abandons_without_submission_or_erase",
                entry_point,
                "_observe_destination",
                "raise_fault",
            ],
        )
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        display.update(_DISCOVERY, elapsed_seconds=4.0)
        display.retire()
        assert len(tracebacks) == 1
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""


@pytest.mark.parametrize("phase", ["update", "retire"])
@pytest.mark.parametrize(
    ("primary_type", "secondary_type"),
    [
        (RuntimeError, KeyboardInterrupt),
        (KeyboardInterrupt, RuntimeError),
    ],
)
def test_uncertain_delivery_double_fault_abandons_without_retry_or_erase(
    phase, primary_type, secondary_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        session = display._session
        assert session is not None

        primary = primary_type("delivery outcome uncertain")
        secondary = secondary_type("abandon teardown failed")
        tracebacks: list[TracebackType] = []
        submissions: list[str] = []
        stops: list[str] = []

        raiser = _recording_raiser(primary, tracebacks)

        def failing_submit(
            operation: str, observation: object, /
        ) -> bool:
            submissions.append(operation)
            return raiser(operation, observation)

        def failing_stop(*args: object) -> None:
            stops.append("stop")
            raise secondary

        monkeypatch.setattr(destination, "submit", failing_submit)
        monkeypatch.setattr(session, "stop", failing_stop)

        if phase == "update":
            with pytest.raises(primary_type) as caught:
                display.update(_DISCOVERY, elapsed_seconds=3.5)
        else:
            with pytest.raises(primary_type) as caught:
                display.retire()

        assert caught.value is primary
        _assert_original_traceback(
            caught.value,
            tracebacks[0],
            (
                [
                    "test_uncertain_delivery_double_fault_abandons_without_retry_or_erase",
                    "update",
                    "_refresh_owned",
                    "_deliver",
                    "failing_submit",
                    "raise_fault",
                ]
                if phase == "update"
                else [
                    "test_uncertain_delivery_double_fault_abandons_without_retry_or_erase",
                    "retire",
                    "_clear_owned_frame",
                    "_deliver",
                    "failing_submit",
                    "raise_fault",
                ]
            ),
        )
        assert len(submissions) == 1
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        display.update(_DISCOVERY, elapsed_seconds=4.0)
        display.retire()
        assert len(tracebacks) == 1
        assert len(submissions) == 1
        assert stops == ["stop"]
        assert destination.write_calls == [metadata]
        assert destination.flush_calls == 1
        assert terminal.read() == ""


@pytest.mark.parametrize("delivery_fault", ["write_oserror", "short_write"])
@pytest.mark.parametrize("teardown_type", [RuntimeError, KeyboardInterrupt])
def test_handled_delivery_failure_does_not_suppress_teardown_failure(
    delivery_fault, teardown_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    discovery = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        session = display._session
        assert session is not None

        teardown_fault = teardown_type("teardown failed after delivery fault")
        stops: list[str] = []

        def failing_stop(*args: object) -> None:
            stops.append("stop")
            raise teardown_fault

        monkeypatch.setattr(session, "stop", failing_stop)
        if delivery_fault == "write_oserror":
            destination.write_error = OSError("optional write failed")
        else:
            destination.short_write = True

        with pytest.raises(teardown_type) as caught:
            display.update(_DISCOVERY, elapsed_seconds=3.5)

        replacement = _clear_controls(3) + discovery
        assert caught.value is teardown_fault
        assert stops == ["stop"]
        assert destination.write_calls == [metadata, replacement]
        assert destination.flush_calls == 1
        assert terminal.read() == ""

        destination.write_error = None
        destination.short_write = False
        display.update(_METADATA, elapsed_seconds=13.0)
        display.retire()
        assert stops == ["stop"]
        assert destination.write_calls == [metadata, replacement]
        assert destination.flush_calls == 1
        assert terminal.read() == ""


@pytest.mark.parametrize("teardown_type", [RuntimeError, KeyboardInterrupt])
def test_standalone_teardown_failure_during_retirement_propagates(
    teardown_type, monkeypatch
):
    monkeypatch.setenv("NO_COLOR", "1")
    metadata = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    clear_operation = _clear_controls(3)
    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == metadata
        session = display._session
        assert session is not None

        teardown_fault = teardown_type("standalone retirement teardown failed")
        stops: list[str] = []

        def failing_stop(*args: object) -> None:
            stops.append("stop")
            raise teardown_fault

        monkeypatch.setattr(session, "stop", failing_stop)

        with pytest.raises(teardown_type) as caught:
            display.retire()

        assert caught.value is teardown_fault
        assert stops == ["stop"]
        assert destination.write_calls == [metadata, clear_operation]
        assert destination.flush_calls == 2
        assert terminal.read() == clear_operation

        display.retire()
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert stops == ["stop"]
        assert destination.write_calls == [metadata, clear_operation]
        assert destination.flush_calls == 2
        assert terminal.read() == ""
