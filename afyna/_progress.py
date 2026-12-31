# SPDX-License-Identifier: MPL-2.0

"""Pure four-row terminal progress frames.

Every active frame has exactly four newline-separated logical rows:
activity label, optional bar, elapsed time, and counts. Rows that an activity
does not use remain blank. Frames return ``None`` when meaningful content
cannot fit without wrapping; optional bar decoration is dropped first.
The caller owns activity selection, timing, width measurement, and stream
redraw.
"""

from typing import Literal

from ._duration import _format_duration
from .discovery import FileDiscoveryProgress
from .metadata_inventory import MetadataInventoryProgress

_REGION_ROWS = 4
_PREFERRED_INTERIOR_CELLS = 32

_DISCOVERY_LABEL = "Discovering files..."
_METADATA_LABEL = "Reading metadata..."
_GROUPING_LABEL = "Grouping..."

_BAR_GLYPH = "█"
_TRACK_GLYPH = "░"
_MAX_BAR_CELLS = 24
_MIN_BAR_CELLS = 18
_BAR_SUFFIX_CELLS = 5  # one space plus a four-cell percentage field

_GRADIENT_START = (139, 92, 246)
_GRADIENT_END = (216, 180, 254)
_TRACK_COLOR = (74, 68, 88)


def _style(text: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if color else text


def _gradient_rgb(position: int, bar_width: int) -> tuple[int, int, int]:
    # position is measured across the full bounded bar width, never the
    # filled prefix, so a cell keeps its color as work advances
    offset = position / (bar_width - 1)
    return (
        round(_GRADIENT_START[0] + (_GRADIENT_END[0] - _GRADIENT_START[0]) * offset),
        round(_GRADIENT_START[1] + (_GRADIENT_END[1] - _GRADIENT_START[1]) * offset),
        round(_GRADIENT_START[2] + (_GRADIENT_END[2] - _GRADIENT_START[2]) * offset),
    )


def _render_bar(processed: int, total: int, bar_width: int, color: bool) -> str:
    # integer floor keeps both fill and percentage below completion until N/N
    filled_cells = processed * bar_width // total
    percentage = processed * 100 // total
    if not color:
        return (
            _BAR_GLYPH * filled_cells
            + _TRACK_GLYPH * (bar_width - filled_cells)
            + " "
            + f"{percentage:>3}%"
        )

    cells = []
    for position in range(bar_width):
        if position < filled_cells:
            red, green, blue = _gradient_rgb(position, bar_width)
        else:
            red, green, blue = _TRACK_COLOR
        glyph = _BAR_GLYPH if position < filled_cells else _TRACK_GLYPH
        cells.append(f"\x1b[38;2;{red};{green};{blue}m{glyph}")
    return "".join(cells) + "\x1b[0m " + _style(f"{percentage:>3}%", "2", True)


def _format_progress_frame(
    progress: FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"],
    *,
    elapsed_seconds: float,
    width: int,
    color: bool,
    bar: bool = True,
) -> str | None:
    """Render the caller-selected activity as four logical rows at ``width``.

    ``"grouping"`` is an explicit grouping/report-preparation activity; it is
    never inferred from a metadata record reaching ``N/N``. Width checks count
    code points, treating labels and bar glyphs as single-cell characters.
    ``bar`` allows a caller to omit optional bar decoration for a destination
    that cannot encode its glyphs.
    """
    elapsed = _format_duration(elapsed_seconds)

    if isinstance(progress, FileDiscoveryProgress):
        label = _DISCOVERY_LABEL
        counts = f"{progress.discovered_occurrences:,}"
    elif isinstance(progress, MetadataInventoryProgress):
        label = _METADATA_LABEL
        counts = (
            f"{progress.processed_occurrences:,}/"
            f"{progress.total_occurrences:,}"
        )
    else:
        label = _GROUPING_LABEL
        counts = ""

    bar_row = ""
    if (
        isinstance(progress, MetadataInventoryProgress)
        and bar
        and progress.total_occurrences > 0
        and width - _BAR_SUFFIX_CELLS >= _MIN_BAR_CELLS
    ):
        bar_width = min(_MAX_BAR_CELLS, width - _BAR_SUFFIX_CELLS)
        bar_row = _render_bar(
            progress.processed_occurrences,
            progress.total_occurrences,
            bar_width,
            color,
        )

    if width < max(len(label), len(elapsed), len(counts)):
        return None

    rows = (
        label,
        bar_row,
        _style(elapsed, "2", color),
        counts,
    )
    assert len(rows) == _REGION_ROWS
    return "\n".join(rows)
