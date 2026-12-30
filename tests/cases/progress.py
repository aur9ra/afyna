# SPDX-License-Identifier: MPL-2.0

"""Pure three-row terminal progress frames and their synthetic preview."""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from afyna._duration import _format_duration
from afyna._progress import _format_progress_frame
from afyna.cli import _format_elapsed
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress
from tests.support import progress_preview

ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")
ANSI_ANY = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
BAR_CELL = re.compile(r"\x1b\[(38;2;\d+;\d+;\d+)m([█░])")

_METADATA = MetadataInventoryProgress(250, 1000)
_DISCOVERY = FileDiscoveryProgress(1284)


def _plain(frame: str | None) -> str:
    assert frame is not None
    return ANSI_SGR.sub("", frame)


def test_discovery_frame_has_label_cumulative_count_and_dim_elapsed():
    record = FileDiscoveryProgress(1234)
    plain = _format_progress_frame(record, elapsed_seconds=3.5, width=32, color=False)
    assert plain == "Discovering files...\n\n00:00:04  1,234"

    colored = _format_progress_frame(record, elapsed_seconds=3.5, width=32, color=True)
    assert _plain(colored) == plain
    assert colored == ("Discovering files...\n\n\x1b[2m00:00:04\x1b[0m  1,234")
    assert record == FileDiscoveryProgress(1234)
    assert "/" not in plain and "%" not in plain


@pytest.mark.parametrize(
    ("progress", "expected_bar", "expected_bottom"),
    [
        (MetadataInventoryProgress(0, 1000), "░" * 24 + "   0%", "00:00:12  0/1,000"),
        (
            MetadataInventoryProgress(250, 1000),
            "█" * 6 + "░" * 18 + "  25%",
            "00:00:12  250/1,000",
        ),
        (
            MetadataInventoryProgress(999, 1000),
            "█" * 23 + "░" + "  99%",
            "00:00:12  999/1,000",
        ),
        (
            MetadataInventoryProgress(1000, 1000),
            "█" * 24 + " 100%",
            "00:00:12  1,000/1,000",
        ),
    ],
)
def test_metadata_layout_bar_percentage_and_bottom_row_at_preferred_width(
    progress, expected_bar, expected_bottom
):
    frame = _format_progress_frame(
        progress, elapsed_seconds=12.2, width=32, color=False
    )
    assert frame is not None
    assert frame.split("\n") == ["Reading metadata...", expected_bar, expected_bottom]
    for line in frame.split("\n"):
        assert len(line) <= 32

    colored = _format_progress_frame(
        progress, elapsed_seconds=12.2, width=32, color=True
    )
    assert _plain(colored) == frame


def test_metadata_before_completion_never_rounds_to_full_or_hundred_percent():
    # 9999/10000 would round to 100% and a full cell at coarse rounding
    frame = _format_progress_frame(
        MetadataInventoryProgress(9999, 10000),
        elapsed_seconds=60,
        width=32,
        color=True,
    )
    assert frame is not None
    middle_plain = _plain(frame).split("\n")[1]
    assert "99%" in middle_plain
    assert "100%" not in middle_plain
    assert "░" in middle_plain


@pytest.mark.parametrize("width", [23, 24, 25, 26, 27, 28, 29, 40])
def test_bar_width_adapts_between_minimum_and_bound_without_exceeding_width(width):
    frame = _format_progress_frame(
        MetadataInventoryProgress(500, 1000),
        elapsed_seconds=12.0,
        width=width,
        color=True,
    )
    assert frame is not None
    lines = frame.split("\n")
    bar_row = ANSI_SGR.sub("", lines[1])
    expected_bar_cells = min(24, width - 5)
    assert bar_row.count("█") + bar_row.count("░") == expected_bar_cells
    for line in lines:
        assert len(ANSI_SGR.sub("", line)) <= width


def test_metadata_bottom_elapsed_starts_under_bar_start():
    frame = _format_progress_frame(
        MetadataInventoryProgress(250, 3456),
        elapsed_seconds=65.0,
        width=32,
        color=False,
    )
    lines = _plain(frame).split("\n")
    assert lines[1].startswith("█")
    assert lines[2] == "00:01:05  250/3,456"


def test_empty_metadata_shows_counts_without_bar_or_percentage():
    for color in (False, True):
        frame = _format_progress_frame(
            MetadataInventoryProgress(0, 0),
            elapsed_seconds=0.0,
            width=32,
            color=color,
        )
        assert frame is not None
        assert _plain(frame).split("\n") == [
            "Reading metadata...",
            "",
            "00:00:00  0/0",
        ]
        assert "█" not in frame and "░" not in frame and "%" not in frame


def test_narrow_metadata_drops_bar_before_wrapping_or_truncating_counts():
    frame = _format_progress_frame(
        MetadataInventoryProgress(123, 5678),
        elapsed_seconds=4.0,
        width=19,
        color=False,
    )
    assert frame is not None
    assert frame.split("\n") == [
        "Reading metadata...",
        "",
        "00:00:04  123/5,678",
    ]

    # one cell narrower than the bottom row cannot hold the counts meaningfully
    assert (
        _format_progress_frame(
            MetadataInventoryProgress(123, 5678),
            elapsed_seconds=4.0,
            width=18,
            color=False,
        )
        is None
    )


@pytest.mark.parametrize("width", [0, 1, 10])
def test_unfittable_width_returns_no_frame(width):
    for progress in (_DISCOVERY, _METADATA, "grouping"):
        assert (
            _format_progress_frame(
                progress, elapsed_seconds=1.0, width=width, color=True
            )
            is None
        )


def test_grouping_is_explicit_three_row_indeterminate_display_without_metadata():
    # even with an N/N metadata-shaped caller width, grouping comes only from
    # the explicit activity selection
    frame = _format_progress_frame(
        "grouping", elapsed_seconds=125.0, width=32, color=True
    )
    assert frame is not None
    lines = frame.split("\n")
    assert len(lines) == 3
    plain_lines = _plain(frame).split("\n")
    assert plain_lines[0] == "Grouping..."
    assert plain_lines[1] == ""
    assert plain_lines[2] == "00:02:05"
    assert lines[2] == "\x1b[2m00:02:05\x1b[0m"
    for forbidden in ("100%", "%", "/", "█", "░", "✓", "Reading metadata..."):
        assert forbidden not in _plain(frame)
    assert ANSI_ANY.findall(frame) == ANSI_SGR.findall(frame)

    assert (
        _format_progress_frame("grouping", elapsed_seconds=125.0, width=10, color=False)
        is None
    )


def test_filled_colors_are_positional_and_stable_across_fill_levels():
    colors_by_fill = {}
    for processed in (250, 750):
        frame = _format_progress_frame(
            MetadataInventoryProgress(processed, 1000),
            elapsed_seconds=10.0,
            width=32,
            color=True,
        )
        assert frame is not None
        row = frame.split("\n")[1]
        cells = BAR_CELL.findall(row)
        assert len(cells) == 24
        filled_codes = [code for code, glyph in cells if glyph == "█"]
        track_codes = [code for code, glyph in cells if glyph == "░"]
        assert track_codes and len(set(track_codes)) == 1
        assert not set(filled_codes) & set(track_codes)
        colors_by_fill[processed] = (filled_codes, track_codes[0])

    quarter_filled, quarter_track = colors_by_fill[250]
    three_quarters_filled, three_quarters_track = colors_by_fill[750]
    assert len(quarter_filled) == 6
    assert len(three_quarters_filled) == 18
    assert three_quarters_filled[:6] == quarter_filled
    assert quarter_track == three_quarters_track
    # the purple gradient itself varies across positions rather than one flat code
    assert len(set(quarter_filled)) > 1


def test_colored_frames_contain_only_sgr_styling_and_strip_to_plain():
    records = (
        _DISCOVERY,
        MetadataInventoryProgress(1, 3),
        MetadataInventoryProgress(3, 3),
        MetadataInventoryProgress(0, 0),
        "grouping",
    )
    for record in records:
        for width in (18, 32, 80):
            plain = _format_progress_frame(
                record, elapsed_seconds=59.5, width=width, color=False
            )
            colored = _format_progress_frame(
                record, elapsed_seconds=59.5, width=width, color=True
            )
            if plain is None:
                assert colored is None
                continue
            assert colored is not None
            assert _plain(colored) == plain
            assert ANSI_ANY.findall(colored) == ANSI_SGR.findall(colored)
            assert "\x1b" not in ANSI_SGR.sub("", colored)
            assert "\x1b" not in plain


def test_formatter_reads_no_clock_environment_or_terminal_and_preserves_inputs(
    monkeypatch,
):
    def forbidden(*args, **kwargs):
        raise AssertionError("formatter consulted ambient state")

    monkeypatch.setattr(time, "monotonic", forbidden)
    monkeypatch.setattr(time, "time", forbidden)
    monkeypatch.setattr(os, "get_terminal_size", forbidden)
    monkeypatch.setattr(shutil, "get_terminal_size", forbidden)
    monkeypatch.setattr(sys.stdout, "isatty", forbidden)

    discovery = FileDiscoveryProgress(7)
    metadata = MetadataInventoryProgress(3, 7)
    assert (
        _format_progress_frame(discovery, elapsed_seconds=1.25, width=32, color=False)
        == "Discovering files...\n\n00:00:01  7"
    )
    assert (
        _format_progress_frame(metadata, elapsed_seconds=1.25, width=32, color=False)
        is not None
    )
    assert (
        _format_progress_frame("grouping", elapsed_seconds=1.25, width=32, color=False)
        is not None
    )
    assert discovery == FileDiscoveryProgress(7)
    assert metadata == MetadataInventoryProgress(3, 7)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0.49, "00:00:00"),
        (0.5, "00:00:01"),
        (59.5, "00:01:00"),
        (3599.5, "01:00:00"),
        (3661.4, "01:01:01"),
        (360000.0, "100:00:00"),
    ],
)
def test_progress_reuses_shared_half_up_unbounded_hour_duration(seconds, expected):
    assert _format_duration(seconds) == expected
    assert _format_elapsed(seconds, color=False) == f"Elapsed: {expected}"
    frame = _format_progress_frame(
        "grouping", elapsed_seconds=seconds, width=32, color=False
    )
    assert frame is not None and frame.split("\n")[2] == expected


def test_progress_preview_runs_wide_colored_no_color_and_narrow():
    project_root = Path(__file__).resolve().parents[2]

    wide = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.support.progress_preview",
            "--color",
            "--width",
            "32",
        ],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "\x1b[38;2;" in wide
    assert ANSI_ANY.findall(wide) == ANSI_SGR.findall(wide)
    assert "=== discovery start" in wide
    assert "metadata just below N/N (999/1000)" in wide
    assert "metadata at N/N (1000/1000)" in wide
    assert "metadata empty (0/0)" in wide
    assert "grouping and report preparation" in wide

    narrow = subprocess.run(
        [
            sys.executable,
            "-m",
            "tests.support.progress_preview",
            "--no-color",
            "--width",
            "22",
        ],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "█" not in narrow and "░" not in narrow
    assert "\x1b" not in narrow
    assert "<no frame>" not in narrow


def test_progress_preview_auto_color_honors_tty_and_no_color(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    monkeypatch.delenv("NO_COLOR", raising=False)
    assert progress_preview.main(["--width", "32"]) == 0
    auto_colored = capsys.readouterr().out
    assert "\x1b[38;2;" in auto_colored

    monkeypatch.setenv("NO_COLOR", "1")
    assert progress_preview.main(["--width", "32"]) == 0
    suppressed = capsys.readouterr().out
    assert "\x1b" not in suppressed
    assert "999/1,000" in suppressed and "1,000/1,000" in suppressed
