# SPDX-License-Identifier: MPL-2.0

"""Run a standalone automatic dynamic progress display preview.

Callbacks run faster than 10 Hz through the synchronous admission gate on the
actual terminal destination without running inspection. Each active frame owns
a fixed four-row region; retirement clears it before the closing permanent
line. Use ``--cycles`` to extend the run while resizing the terminal or
checking behavior at the bottom of the screen.

Examples:
    uv run --locked --python 3.13 python -m tests.support.progress_dynamic_preview
    NO_COLOR=1 uv run --locked --python 3.13 python -m tests.support.progress_dynamic_preview
    uv run --locked --python 3.13 python -m tests.support.progress_dynamic_preview --cycles 8
"""

import argparse
import sys
import time
from collections.abc import Sequence
from typing import Literal

from afyna._progress_display import (
    _OptionalStderrDestination,
    _ProgressDisplay,
    _ProgressGate,
)
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)

_SEQUENCE: tuple[tuple[_ProgressActivity, float], ...] = (
    (FileDiscoveryProgress(0), 0.1),
    (FileDiscoveryProgress(137), 0.8),
    (FileDiscoveryProgress(1284), 2.1),
    (MetadataInventoryProgress(0, 1000), 2.4),
    (MetadataInventoryProgress(120, 1000), 3.3),
    (MetadataInventoryProgress(250, 1000), 4.2),
    (MetadataInventoryProgress(500, 1000), 5.4),
    (MetadataInventoryProgress(750, 1000), 6.3),
    (MetadataInventoryProgress(999, 1000), 7.1),
    (MetadataInventoryProgress(1000, 1000), 7.2),
    (MetadataInventoryProgress(1_234_567, 12_345_678), 7.6),
    (MetadataInventoryProgress(6_000_000, 12_345_678), 8.4),
    (MetadataInventoryProgress(12_345_678, 12_345_678), 9.2),
    ("grouping", 9.4),
)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run an automatic synthetic progress display preview."
    )
    parser.add_argument(
        "--cycles",
        type=int,
        default=3,
        help="number of synthetic activity cycles to display",
    )
    parser.add_argument(
        "--interval-seconds",
        type=float,
        default=0.04,
        help="delay between callback updates (default is faster than 10 Hz)",
    )
    arguments = parser.parse_args(argv)
    if arguments.cycles < 1:
        parser.error("--cycles must be at least 1")
    if arguments.interval_seconds < 0:
        parser.error("--interval-seconds must not be negative")
    return arguments


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parse_args(argv)
    display = _ProgressDisplay(_OptionalStderrDestination())
    gate = _ProgressGate(display)
    status = 0
    try:
        for _ in range(arguments.cycles):
            for progress, elapsed_seconds in _SEQUENCE:
                gate.update(progress, elapsed_seconds=elapsed_seconds)
                time.sleep(arguments.interval_seconds)
    except KeyboardInterrupt:
        status = 130
    finally:
        gate.retire()

    if status == 130:
        return status
    sys.stderr.write("Progress display preview complete.\n")
    sys.stderr.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
