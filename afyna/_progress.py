# SPDX-License-Identifier: MPL-2.0

"""Pure terminal progress frames.

Bar-present metadata frames return three newline-separated rows, plus a
fourth metadata counter row when the widest counter cannot align beneath
the bar. All other frames return two rows. Frames return ``None`` when the
caller's usable interior width cannot hold a meaningful unwrapped layout.
The caller owns activity selection, timing, width measurement, and stream
redraw.
"""

from typing import Literal

from ._duration import _format_duration
from .discovery import FileDiscoveryProgress
from .metadata_inventory import MetadataInventoryProgress

_PREFERRED_INTERIOR_CELLS = 32

_DISCOVERY_LABEL = "Discovering files..."
_DISCOVERY_COUNT_CELLS = 8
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
) -> str | None:
    """Render the caller-selected activity at ``width`` interior cells.

    ``"grouping"`` is an explicit grouping/report-preparation activity; it is
    never inferred from a metadata record reaching ``N/N``. Width checks count
    code points, treating labels and bar glyphs as single-cell characters.
    """
    elapsed = _format_duration(elapsed_seconds)
    dim_elapsed = _style(elapsed, "2", color)

    if isinstance(progress, FileDiscoveryProgress):
        counts = f"{progress.discovered_occurrences:,}"
        unpadded = f"{elapsed}  {counts}"
        if width < max(len(_DISCOVERY_LABEL), len(unpadded)):
            return None
        # the right edge stays anchored to the timer rather than the frame;
        # only alignment padding gives way when the usable width is tight
        padding = min(
            max(0, _DISCOVERY_COUNT_CELLS - len(counts)), width - len(unpadded)
        )
        bottom = dim_elapsed + "  " + " " * padding + counts
        return "\n".join((_DISCOVERY_LABEL, bottom))

    if isinstance(progress, MetadataInventoryProgress):
        processed = progress.processed_occurrences
        total = progress.total_occurrences
        counts = f"{processed:,}/{total:,}"

        if total > 0 and width - _BAR_SUFFIX_CELLS >= _MIN_BAR_CELLS:
            bar_width = min(_MAX_BAR_CELLS, width - _BAR_SUFFIX_CELLS)
            middle = _render_bar(processed, total, bar_width, color)
            widest_counts = f"{total:,}/{total:,}"
            if len(elapsed) + 2 + len(widest_counts) <= bar_width:
                # align the actual counter's last digit with the bar's last
                # cell, excluding the percentage suffix; the widest counter
                # only decided that this remains a three-row frame
                gap = bar_width - len(elapsed) - len(counts)
                bottom = dim_elapsed + " " * gap + counts
                return "\n".join((_METADATA_LABEL, middle, bottom))
            # timer and counter each get a flush-left row; a counter wider
            # than the bar may still fit within the usable width, so only
            # the actual counter, never the eventual widest one, decides
            # whether this frame fits
            if width < max(len(_METADATA_LABEL), len(elapsed), len(counts)):
                return None
            return "\n".join((_METADATA_LABEL, middle, dim_elapsed, counts))

        bottom_plain = f"{elapsed}  {counts}"
        if width < max(len(_METADATA_LABEL), len(bottom_plain)):
            return None
        return "\n".join((_METADATA_LABEL, dim_elapsed + "  " + counts))

    bottom = dim_elapsed
    if width < max(len(_GROUPING_LABEL), len(elapsed)):
        return None
    return "\n".join((_GROUPING_LABEL, bottom))
