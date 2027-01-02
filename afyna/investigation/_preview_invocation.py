# SPDX-License-Identifier: MPL-2.0

"""Shared validated components for private presentation helper invocation."""

from __future__ import annotations

import os
import sys

HELPER_MODULE = "afyna.investigation._preview_helper"
STANDARD_STREAMS = frozenset({0, 1, 2})


class PreviewHelperInvocationError(RuntimeError):
    """A production private presentation helper invocation cannot be formed."""


def interpreter_invocation_path() -> str:
    """Return the validated running interpreter path preserved for children."""
    executable = sys.executable
    if not isinstance(executable, str) or not executable:
        raise PreviewHelperInvocationError(
            "running interpreter invocation path is unavailable"
        )
    if not os.path.isabs(executable):
        raise PreviewHelperInvocationError(
            "running interpreter invocation path is not absolute"
        )
    if not os.path.isfile(executable) or not os.access(executable, os.X_OK):
        raise PreviewHelperInvocationError(
            "running interpreter invocation path is not executable"
        )
    return executable


def format_address(value: int, *, label: str) -> str:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PreviewHelperInvocationError(f"{label} must be a non-negative integer")
    return str(value)


def format_snapshot_descriptor(descriptor: int) -> str:
    text = format_address(descriptor, label="snapshot descriptor")
    if descriptor in STANDARD_STREAMS:
        raise PreviewHelperInvocationError(
            "snapshot descriptor must differ from standard streams"
        )
    return text
