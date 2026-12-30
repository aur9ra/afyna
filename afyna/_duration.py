# SPDX-License-Identifier: MPL-2.0

"""Shared unstyled duration formatting."""

import math


def _format_duration(duration_seconds: float) -> str:
    """Format a non-negative duration as HH:MM:SS, rounded half up."""
    whole_seconds = math.floor(duration_seconds)
    # floor plus fractional comparison avoids float addition rounding up a
    # representable value just below an exact half-second tie
    if duration_seconds - whole_seconds >= 0.5:
        whole_seconds += 1
    hours, remainder = divmod(whole_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
