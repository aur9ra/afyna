# SPDX-License-Identifier: MPL-2.0

"""Render synthetic four-row progress frames for terminal inspection.

Every frame has four stable logical rows: activity label, optional bar,
elapsed time, and counts. Rows an activity does not use stay blank. Every run
also ends with metadata counter-layout boundaries at a fixed timer (1:00:00)
and total (1,000): the ordinary layouts at widths 32 and 24, the bar-width
cutoffs at 25 versus 24 and 23 versus 22, and the barless width-22 layout.
Two long-counter cases at width 24 follow: a 24-cell counter fitting on row
four beside a 19-cell bar, and a 25-cell counter that returns no frame.

Examples:
    uv run --locked --python 3.13 python -m tests.support.progress_preview --color --width 32
    NO_COLOR=1 uv run --locked --python 3.13 python -m tests.support.progress_preview --width 32
    uv run --locked --python 3.13 python -m tests.support.progress_preview --no-color --width 22
"""

import argparse
import os
import sys
from collections.abc import Sequence
from typing import Literal

from afyna._progress import _PREFERRED_INTERIOR_CELLS, _format_progress_frame
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress

_ScenarioProgress = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_SCENARIOS: tuple[tuple[str, _ScenarioProgress, float], ...] = (
    ("discovery start", FileDiscoveryProgress(0), 0.4),
    ("discovery running", FileDiscoveryProgress(1284), 3.5),
    ("metadata 0/1000", MetadataInventoryProgress(0, 1000), 4.0),
    ("metadata 250/1000", MetadataInventoryProgress(250, 1000), 7.5),
    ("metadata 500/1000", MetadataInventoryProgress(500, 1000), 12.1),
    ("metadata just below N/N (999/1000)", MetadataInventoryProgress(999, 1000), 24.9),
    ("metadata at N/N (1000/1000)", MetadataInventoryProgress(1000, 1000), 25.0),
    ("metadata empty (0/0)", MetadataInventoryProgress(0, 0), 25.2),
    ("grouping and report preparation", "grouping", 25.6),
)

# fixed timer renders as 1:00:00; 250 shows a shorter actual counter while
# 1,000 shows the widest counter with the exact two-cell gap at width 25
_BOUNDARY_ELAPSED_SECONDS = 3600.0
_BOUNDARY_WIDTHS = (32, 24, 25, 23, 22)
_BOUNDARY_PROCESSED = (250, 1000)

# at width 24 the bar is 19 cells: the first counter is 24 cells and fits
# flush left, the second is 25 cells and exceeds the usable width
_LONG_COUNTER_WIDTH = 24
_LONG_COUNTER_TOTAL = 1_234_567_890
_LONG_COUNTER_PROCESSED = (12_345_678, 123_456_789)


def _print_scenario(
    title: str,
    progress: _ScenarioProgress,
    elapsed_seconds: float,
    width: int,
    color: bool,
) -> None:
    print(f"=== {title} (width={width}, color={color}) ===")
    frame = _format_progress_frame(
        progress,
        elapsed_seconds=elapsed_seconds,
        width=width,
        color=color,
    )
    print(frame if frame is not None else "<no frame>")


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render synthetic progress frames.")
    colors = parser.add_mutually_exclusive_group()
    colors.add_argument("--color", dest="color", action="store_true")
    colors.add_argument("--no-color", dest="color", action="store_false")
    parser.set_defaults(color=None)
    parser.add_argument(
        "--width",
        type=int,
        default=_PREFERRED_INTERIOR_CELLS,
        help="usable interior cells",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    color = (
        sys.stdout.isatty() and not os.environ.get("NO_COLOR")
        if args.color is None
        else args.color
    )
    for index, (title, progress, elapsed_seconds) in enumerate(_SCENARIOS):
        if index:
            print()
        _print_scenario(title, progress, elapsed_seconds, args.width, color)

    print()
    print("=== metadata counter layout boundaries (timer 1:00:00, total 1,000) ===")
    for width in _BOUNDARY_WIDTHS:
        for processed in _BOUNDARY_PROCESSED:
            print()
            _print_scenario(
                f"metadata {processed:,}/1,000",
                MetadataInventoryProgress(processed, 1000),
                _BOUNDARY_ELAPSED_SECONDS,
                width,
                color,
            )

    print()
    print("=== metadata long counter (width=24, bar 19 cells, timer 1:00:00) ===")
    for processed in _LONG_COUNTER_PROCESSED:
        print()
        _print_scenario(
            f"metadata {processed:,}/{_LONG_COUNTER_TOTAL:,}",
            MetadataInventoryProgress(processed, _LONG_COUNTER_TOTAL),
            _BOUNDARY_ELAPSED_SECONDS,
            _LONG_COUNTER_WIDTH,
            color,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
