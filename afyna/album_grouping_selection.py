# SPDX-License-Identifier: MPL-2.0

"""Selectable and prepared proposal views of a grouping proposal result."""

from dataclasses import dataclass

from .album_grouping_presentation import (
    compact_proposal_description,
    proposal_order_key,
)
from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    TrackArtistCreditGroupingProposal,
)


def selectable_album_groupings(
    result: AlbumGroupingProposalResult,
) -> tuple[
    AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal, ...
]:
    """Return the original proposals in supplied order, without reinterpretation.

    An empty tuple means no proposals are available; it does not record an
    operator choice.
    """
    return tuple(
        outcome
        for outcome in result.candidate_outcomes
        if not isinstance(outcome, AlbumCandidateWithoutProposal)
    )


@dataclass(frozen=True)
class AlbumGroupingChoice:
    """One prepared choice retaining the original proposal by reference."""

    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal
    description: str
    occurrence_count: int


def prepare_album_grouping_choices(
    proposals: tuple[
        AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal, ...
    ],
) -> tuple[AlbumGroupingChoice, ...]:
    """Prepare one choice per supplied proposal in deterministic order.

    Descriptions are unstyled single-line plain text. The tuple position is the
    invocation-local association; identical descriptions and repeated proposals
    remain separate choices.
    """
    ordered = sorted(proposals, key=proposal_order_key)
    return tuple(
        AlbumGroupingChoice(
            proposal=proposal,
            description=compact_proposal_description(proposal),
            occurrence_count=len(proposal.candidate.characterizations),
        )
        for proposal in ordered
    )
