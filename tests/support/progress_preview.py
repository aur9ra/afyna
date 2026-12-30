# SPDX-License-Identifier: MPL-2.0

"""Render synthetic three-row progress frames for terminal inspection.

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


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render synthetic three-row progress frames."
    )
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
        print(f"=== {title} (width={args.width}, color={color}) ===")
        frame = _format_progress_frame(
            progress,
            elapsed_seconds=elapsed_seconds,
            width=args.width,
            color=color,
        )
        print(frame if frame is not None else "<no frame>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
