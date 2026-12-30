# SPDX-License-Identifier: MPL-2.0

"""Pure terminal progress frames and their synthetic preview."""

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
    assert plain == "Discovering files...\n00:04     1,234"

    colored = _format_progress_frame(record, elapsed_seconds=3.5, width=32, color=True)
    assert _plain(colored) == plain
    assert colored == ("Discovering files...\n\x1b[2m00:04\x1b[0m     1,234")
    assert record == FileDiscoveryProgress(1234)
    assert "/" not in plain and "%" not in plain


def test_discovery_count_keeps_stable_right_edge_as_digits_grow():
    for count, expected_bottom in (
        (7, "00:04         7"),
        (42, "00:04        42"),
        (1234, "00:04     1,234"),
        (123_456, "00:04   123,456"),
    ):
        frame = _format_progress_frame(
            FileDiscoveryProgress(count),
            elapsed_seconds=3.5,
            width=32,
            color=False,
        )
        assert frame is not None
        assert frame == f"Discovering files...\n{expected_bottom}"
        assert len(expected_bottom) == 15
        assert expected_bottom.endswith(f"{count:,}")


def test_discovery_narrow_width_removes_only_alignment_padding():
    record = FileDiscoveryProgress(7)
    wide = _format_progress_frame(
        record, elapsed_seconds=36_000_000.0, width=21, color=False
    )
    tight = _format_progress_frame(
        record, elapsed_seconds=36_000_000.0, width=20, color=False
    )
    assert wide is not None and tight is not None
    wide_bottom = wide.split("\n")[1]
    tight_bottom = tight.split("\n")[1]
    assert wide_bottom == "10000:00:00         7"
    assert tight_bottom == "10000:00:00        7"
    assert len(wide_bottom) == 21 and len(tight_bottom) == 20
    assert tight_bottom.removeprefix("10000:00:00  ") == "      7"
    assert (
        _format_progress_frame(
            record, elapsed_seconds=36_000_000.0, width=19, color=False
        )
        is None
    )


def test_discovery_count_wider_than_preferred_field_stays_intact():
    record = FileDiscoveryProgress(1_000_000)
    plain = _format_progress_frame(record, elapsed_seconds=3.5, width=32, color=False)
    colored = _format_progress_frame(record, elapsed_seconds=3.5, width=32, color=True)
    assert plain == "Discovering files...\n00:04  1,000,000"
    assert colored == "Discovering files...\n\x1b[2m00:04\x1b[0m  1,000,000"

    huge = FileDiscoveryProgress(10_000_000_000)
    exact = _format_progress_frame(huge, elapsed_seconds=3.5, width=21, color=False)
    assert exact is not None
    assert exact.split("\n")[1] == "00:04  10,000,000,000"
    assert (
        _format_progress_frame(huge, elapsed_seconds=3.5, width=20, color=False)
        is None
    )


@pytest.mark.parametrize(
    ("progress", "expected_bar", "expected_bottom"),
    [
        (MetadataInventoryProgress(0, 1000), "░" * 24 + "   0%", "00:12            0/1,000"),
        (
            MetadataInventoryProgress(250, 1000),
            "█" * 6 + "░" * 18 + "  25%",
            "00:12          250/1,000",
        ),
        (
            MetadataInventoryProgress(999, 1000),
            "█" * 23 + "░" + "  99%",
            "00:12          999/1,000",
        ),
        (
            MetadataInventoryProgress(1000, 1000),
            "█" * 24 + " 100%",
            "00:12        1,000/1,000",
        ),
    ],
)
def test_metadata_layout_bar_percentage_and_aligned_bottom_row_at_preferred_width(
    progress, expected_bar, expected_bottom
):
    frame = _format_progress_frame(
        progress, elapsed_seconds=12.2, width=32, color=False
    )
    assert frame is not None
    # each expected bottom row is 24 cells: the counter's last digit aligns
    # with the bar's last cell, excluding the percentage suffix after it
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
    assert lines[2] == "01:05          250/3,456"


def test_metadata_three_row_cutoff_is_exact_two_cell_gap_at_width_25_vs_24():
    # the one-hour timer 1:00:00 is 7 cells and the widest counter
    # 1,000/1,000 is 11, so three rows need a 20-cell bar: width 25 gives
    # exactly the two-cell minimum gap for the widest counter, width 24
    # drops to four rows even though a shorter actual counter would fit
    # beneath that 19-cell bar on its own
    for processed, expected_bottom in (
        (1000, "1:00:00  1,000/1,000"),
        (250, "1:00:00    250/1,000"),
    ):
        frame = _format_progress_frame(
            MetadataInventoryProgress(processed, 1000),
            elapsed_seconds=3600.0,
            width=25,
            color=False,
        )
        assert frame is not None
        lines = frame.split("\n")
        assert len(lines) == 3
        assert lines[2] == expected_bottom
        assert len(lines[2]) == 20

    for processed, counts in (
        (1000, "1,000/1,000"),
        (250, "250/1,000"),
        (0, "0/1,000"),
    ):
        frame = _format_progress_frame(
            MetadataInventoryProgress(processed, 1000),
            elapsed_seconds=3600.0,
            width=24,
            color=False,
        )
        assert frame is not None
        lines = frame.split("\n")
        assert len(lines) == 4
        assert lines[2] == "1:00:00"
        assert lines[3] == counts


def test_metadata_four_row_layout_and_existing_bar_boundary():
    # with the 7-cell one-hour timer, width 24 is an ordinary four-row
    # layout: the bar is 19 cells and the actual counter may be wider than
    # the bar within the usable width
    frame = _format_progress_frame(
        MetadataInventoryProgress(500, 1000),
        elapsed_seconds=3600.0,
        width=24,
        color=False,
    )
    assert frame is not None
    assert frame.split("\n") == [
        "Reading metadata...",
        "█" * 9 + "░" * 10 + "  50%",
        "1:00:00",
        "500/1,000",
    ]

    # width 23 keeps the minimum 18-cell bar, still on four rows
    frame = _format_progress_frame(
        MetadataInventoryProgress(500, 1000),
        elapsed_seconds=3600.0,
        width=23,
        color=False,
    )
    assert frame is not None
    assert frame.split("\n") == [
        "Reading metadata...",
        "█" * 9 + "░" * 9 + "  50%",
        "1:00:00",
        "500/1,000",
    ]

    # width 22 drops the bar entirely and keeps the two-row barless layout
    frame = _format_progress_frame(
        MetadataInventoryProgress(500, 1000),
        elapsed_seconds=3600.0,
        width=22,
        color=False,
    )
    assert frame is not None
    assert frame.split("\n") == [
        "Reading metadata...",
        "1:00:00  500/1,000",
    ]


def test_metadata_exact_fit_counter_fits_and_over_width_counter_returns_none():
    # the eventual widest counter (27 cells) exceeds width 24, but an early
    # actual counter that exactly fits is still shown on its own row
    frame = _format_progress_frame(
        MetadataInventoryProgress(12_345_678, 1_234_567_890),
        elapsed_seconds=12.0,
        width=24,
        color=False,
    )
    assert frame is not None
    lines = frame.split("\n")
    assert len(lines) == 4
    assert lines[2] == "00:12"
    assert lines[3] == "12,345,678/1,234,567,890"
    assert len(lines[3]) == 24

    # one cell wider than the usable width cannot be shown unwrapped
    assert (
        _format_progress_frame(
            MetadataInventoryProgress(123_456_789, 1_234_567_890),
            elapsed_seconds=12.0,
            width=24,
            color=False,
        )
        is None
    )

    # an early frame is not suppressed merely because the eventual widest
    # counter will exceed the width; it returns None once the actual
    # counter itself no longer fits
    early = _format_progress_frame(
        MetadataInventoryProgress(0, 1_234_567_890_123),
        elapsed_seconds=12.0,
        width=24,
        color=False,
    )
    assert early is not None
    assert early.split("\n")[3] == "0/1,234,567,890,123"
    assert (
        _format_progress_frame(
            MetadataInventoryProgress(1_234_567_890_123, 1_234_567_890_123),
            elapsed_seconds=12.0,
            width=24,
            color=False,
        )
        is None
    )


@pytest.mark.parametrize(
    ("width", "processed"),
    [(32, 250), (26, 1000), (25, 250), (24, 500), (23, 500), (22, 500)],
)
def test_metadata_color_does_not_change_visible_layout(width, processed):
    plain = _format_progress_frame(
        MetadataInventoryProgress(processed, 1000),
        elapsed_seconds=12.0,
        width=width,
        color=False,
    )
    colored = _format_progress_frame(
        MetadataInventoryProgress(processed, 1000),
        elapsed_seconds=12.0,
        width=width,
        color=True,
    )
    assert plain is not None
    assert colored is not None
    assert _plain(colored) == plain


def test_empty_metadata_shows_counts_without_bar_or_percentage():
    for color in (False, True):
        frame = _format_progress_frame(
            MetadataInventoryProgress(0, 0),
            elapsed_seconds=0.0,
            width=32,
            color=color,
        )
        assert frame is not None
        expected_bottom = "\x1b[2m00:00\x1b[0m  0/0" if color else "00:00  0/0"
        assert frame.split("\n") == [
            "Reading metadata...",
            expected_bottom,
        ]
        assert "█" not in frame and "░" not in frame and "%" not in frame


def test_narrow_metadata_drops_bar_before_wrapping_or_truncating_counts():
    frame = _format_progress_frame(
        MetadataInventoryProgress(123, 1234567),
        elapsed_seconds=4.0,
        width=20,
        color=False,
    )
    assert frame is not None
    assert frame.split("\n") == [
        "Reading metadata...",
        "00:04  123/1,234,567",
    ]

    # one cell narrower than the bottom row cannot hold the counts meaningfully
    assert (
        _format_progress_frame(
            MetadataInventoryProgress(123, 1234567),
            elapsed_seconds=4.0,
            width=19,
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


def test_grouping_is_explicit_two_row_indeterminate_display_without_metadata():
    # even with an N/N metadata-shaped caller width, grouping comes only from
    # the explicit activity selection
    frame = _format_progress_frame(
        "grouping", elapsed_seconds=125.0, width=32, color=True
    )
    assert frame is not None
    lines = frame.split("\n")
    assert len(lines) == 2
    plain_lines = _plain(frame).split("\n")
    assert plain_lines[0] == "Grouping..."
    assert plain_lines[1] == "02:05"
    assert lines[1] == "\x1b[2m02:05\x1b[0m"
    for forbidden in ("100%", "%", "/", "█", "░", "✓", "Reading metadata..."):
        assert forbidden not in _plain(frame)
    assert ANSI_ANY.findall(frame) == ANSI_SGR.findall(frame)

    assert (
        _format_progress_frame("grouping", elapsed_seconds=125.0, width=32, color=False)
        == "Grouping...\n02:05"
    )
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
        == "Discovering files...\n00:01         7"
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
        (0.49, "00:00"),
        (0.5, "00:01"),
        (59.5, "01:00"),
        (3599.4, "59:59"),
        (3600.0, "1:00:00"),
        (3599.5, "1:00:00"),
        (3661.4, "1:01:01"),
        (86400.0, "24:00:00"),
        (360000.0, "100:00:00"),
    ],
)
def test_progress_reuses_shared_half_up_unbounded_hour_duration(seconds, expected):
    assert _format_duration(seconds) == expected
    assert _format_elapsed(seconds, color=False) == f"Elapsed: {expected}"
    frame = _format_progress_frame(
        "grouping", elapsed_seconds=seconds, width=32, color=False
    )
    assert frame is not None and frame.split("\n")[1] == expected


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

    boundary_header = (
        "=== metadata counter layout boundaries (timer 1:00:00, total 1,000) ==="
    )
    long_header = (
        "=== metadata long counter (width=24, bar 19 cells, timer 1:00:00) ==="
    )
    assert boundary_header in wide
    assert long_header in wide
    plain_wide = _plain(wide)
    # the only deliberate <no frame> is the final long-counter case; every
    # scenario and boundary before it must still render a frame
    assert plain_wide.count("<no frame>") == 1
    plain_before_long, long_section = plain_wide.split(long_header, 1)
    assert "<no frame>" not in plain_before_long
    plain_boundary = plain_before_long.split(boundary_header, 1)[1]
    expected_rows = {32: 3, 24: 4, 25: 3, 23: 4, 22: 2}
    for width, row_count in expected_rows.items():
        marker = f"metadata 1,000/1,000 (width={width}, color=True) ===\n"
        assert marker in plain_boundary
        section = plain_boundary.split(marker, 1)[1].split("\n=== ", 1)[0]
        lines = section.rstrip("\n").split("\n")
        assert len(lines) == row_count
        if width == 32:
            assert lines[2] == "1:00:00      1,000/1,000"
        elif width == 25:
            assert lines[2] == "1:00:00  1,000/1,000"
        elif width in (24, 23):
            assert lines[2] == "1:00:00"
            assert lines[3] == "1,000/1,000"
        else:
            assert lines[1] == "1:00:00  1,000/1,000"

    exact_marker = "metadata 12,345,678/1,234,567,890 (width=24, color=True) ===\n"
    assert exact_marker in long_section
    exact_section = long_section.split(exact_marker, 1)[1].split("\n=== ", 1)[0]
    exact_lines = exact_section.rstrip("\n").split("\n")
    assert len(exact_lines) == 4
    assert exact_lines[1].count("█") + exact_lines[1].count("░") == 19
    assert exact_lines[2] == "1:00:00"
    assert exact_lines[3] == "12,345,678/1,234,567,890"
    over_marker = "metadata 123,456,789/1,234,567,890 (width=24, color=True) ===\n"
    assert over_marker in long_section
    assert long_section.split(over_marker, 1)[1].rstrip("\n") == "<no frame>"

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
    # the width-22 scenarios themselves are barless; the boundary section
    # that follows renders its own fixed widths, bars included
    narrow_scenarios, narrow_boundary = narrow.split(boundary_header, 1)
    assert "█" not in narrow_scenarios and "░" not in narrow_scenarios
    assert "█" in narrow_boundary and "░" in narrow_boundary
    assert "\x1b" not in narrow
    # exactly one deliberate <no frame>, in the final long-counter case
    assert narrow.count("<no frame>") == 1
    narrow_before_long, narrow_long = narrow.split(long_header, 1)
    assert "<no frame>" not in narrow_before_long
    assert "12,345,678/1,234,567,890" in narrow_long
    assert (
        "metadata 123,456,789/1,234,567,890 (width=24, color=False) ===\n<no frame>"
        in narrow_long
    )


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
