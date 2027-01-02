# SPDX-License-Identifier: MPL-2.0

"""Mixed candidate-outcome presentation for occurrence investigation."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .album_grouping_presentation import compact_proposal_description, literal
from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    TrackArtistCreditGroupingProposal,
)
from .occurrence_investigation_presentation import (
    OccurrenceInvestigationPresentation,
    prepare_occurrence_investigation_presentation,
)

_Outcome = (
    AlbumArtistCreditSetGroupingProposal
    | TrackArtistCreditGroupingProposal
    | AlbumCandidateWithoutProposal
)


@dataclass(frozen=True)
class PreparedAlbumGroupingInvestigation:
    """One supplied outcome prepared for investigation without reordering."""

    outcome: _Outcome
    kind: Literal["proposal", "unresolved"]
    description: str
    occurrence_count: int
    selectable_proposal: (
        AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal | None
    )
    occurrences: tuple[OccurrenceInvestigationPresentation, ...]


def _description(outcome: _Outcome) -> str:
    if isinstance(outcome, AlbumCandidateWithoutProposal):
        return literal(outcome.candidate.album_title)
    return compact_proposal_description(outcome)


def _prepare_outcome(
    outcome: _Outcome, *, source_directory: Path
) -> PreparedAlbumGroupingInvestigation:
    if isinstance(outcome, AlbumCandidateWithoutProposal):
        kind: Literal["proposal", "unresolved"] = "unresolved"
        selectable_proposal = None
    else:
        kind = "proposal"
        selectable_proposal = outcome
    characterizations = outcome.candidate.characterizations
    return PreparedAlbumGroupingInvestigation(
        outcome=outcome,
        kind=kind,
        description=_description(outcome),
        occurrence_count=len(characterizations),
        selectable_proposal=selectable_proposal,
        occurrences=tuple(
            prepare_occurrence_investigation_presentation(
                characterization, source_directory=source_directory
            )
            for characterization in characterizations
        ),
    )


def prepare_album_grouping_investigation(
    result: AlbumGroupingProposalResult,
    *,
    source_directory: Path,
) -> tuple[PreparedAlbumGroupingInvestigation, ...]:
    """Prepare every supplied candidate outcome in order for investigation.

    Unplaced occurrences are outside this mixed population. Any included
    occurrence with an incompatible lexical source context rejects the whole
    preparation.
    """
    if not source_directory.is_absolute():
        raise ValueError("source_directory must be an absolute path")
    return tuple(
        _prepare_outcome(outcome, source_directory=source_directory)
        for outcome in result.candidate_outcomes
    )
