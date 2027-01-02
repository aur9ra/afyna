# SPDX-License-Identifier: MPL-2.0

"""Compact NUL-framed native record encoding shared by interactive boundaries."""

import unicodedata

RECORD_TERMINATOR = b"\x00"

_DIM = b"\x1b[2m"
_RESET = b"\x1b[0m"


def _is_safe_description(description: str) -> bool:
    return all(
        character.isprintable() or unicodedata.category(character) == "Zs"
        for character in description
    )


def encode_compact_record(
    description: str, occurrence_count: int, *, prefix: bytes = b""
) -> bytes:
    """Encode one literal-safe NUL-terminated record with dimmed count.

    Raises ``ValueError`` for an unsafe description or unusable count so callers
    can reject an entire population instead of emitting partial records.
    """
    if isinstance(occurrence_count, bool) or not isinstance(occurrence_count, int):
        raise ValueError("occurrence count must be an integer")
    if occurrence_count < 0:
        raise ValueError("occurrence count must be non-negative")
    if not _is_safe_description(description):
        raise ValueError("description contains unsafe characters")
    count = _DIM + b"(" + str(occurrence_count).encode("ascii") + b")" + _RESET
    return prefix + description.encode("utf-8") + b" " + count + RECORD_TERMINATOR
