# SPDX-License-Identifier: MPL-2.0

"""Compose Vorbis-comment grouping from an observed metadata inventory."""

from dataclasses import dataclass

from .album_candidates import form_exact_title_album_candidates
from .album_grouping_proposals import (
    AlbumGroupingProposalResult,
    propose_album_groupings,
)
from .audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from .audio.observation import AudioFileObservation
from .metadata_inventory import MetadataObservationInventory


@dataclass(frozen=True)
class VorbisCommentInventoryGroupingResult:
    """Grouping proposals composed from Vorbis-comment inventory evidence."""

    inventory: MetadataObservationInventory
    grouping_result: AlbumGroupingProposalResult


def propose_album_groupings_from_vorbis_comment_inventory(
    inventory: MetadataObservationInventory,
) -> VorbisCommentInventoryGroupingResult:
    """Group successful observations designated as Vorbis comments.

    The caller currently establishes that every successful outcome is to be interpreted
    as Vorbis comments. File format is not inferred from the pathname or from
    observation success. Each successful position is characterized once in
    inventory order, including outcomes without a comment block and repeated
    references to the same observation. Failures, unattempted positions, and
    discovery diagnostics remain available on the returned inventory without
    contributing candidate evidence.
    """
    characterizations = tuple(
        characterize_vorbis_comment(occurrence.outcome)
        for occurrence in inventory.occurrences
        if isinstance(occurrence.outcome, AudioFileObservation)
    )
    formation = form_exact_title_album_candidates(characterizations)
    return VorbisCommentInventoryGroupingResult(
        inventory=inventory,
        grouping_result=propose_album_groupings(formation),
    )
