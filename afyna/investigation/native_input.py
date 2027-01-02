# SPDX-License-Identifier: MPL-2.0

"""Native NUL-framed input records for prepared mixed investigation entries."""

from typing import Literal

from ..compact_record import encode_compact_record
from .collection import PreparedAlbumGroupingInvestigation

_RECORD_PREFIXES: dict[Literal["proposal", "unresolved"], bytes] = {
    "proposal": b"+ ",
    "unresolved": b"? ",
}


def encode_album_grouping_investigation_input(
    entries: tuple[PreparedAlbumGroupingInvestigation, ...],
) -> bytes | None:
    """Encode every prepared entry as one ordered NUL-terminated native record.

    Each record carries the structural outcome prefix, the already prepared
    description, and the dim-styled occurrence count. Any unusable entry rejects
    the whole population; ``None`` distinguishes rejection from the empty bytes
    of a legitimately empty population.
    """
    encoded: list[bytes] = []
    for entry in entries:
        prefix = _RECORD_PREFIXES.get(entry.kind)
        if prefix is None:
            return None
        try:
            encoded.append(
                encode_compact_record(
                    entry.description,
                    entry.occurrence_count,
                    prefix=prefix,
                )
            )
        except ValueError:
            return None
    return b"".join(encoded)
