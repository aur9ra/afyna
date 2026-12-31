# SPDX-License-Identifier: MPL-2.0

"""Selectable proposal views of a grouping proposal result."""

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
