# SPDX-License-Identifier: MPL-2.0

"""Nonbinding grouping proposals for exact-title album candidates."""

from dataclasses import dataclass

from .album_candidates import (
    ExactTitleAlbumCandidate,
    ExactTitleAlbumCandidateFormationResult,
)
from .audio.characterization import AudioFileMetadataCharacterization


@dataclass(frozen=True)
class AlbumArtistCreditGroupingProposal:
    """Support from one exact stated album-artist credit for a candidate.

    A proposal does not establish album membership, completeness, or boundaries.
    """

    candidate: ExactTitleAlbumCandidate
    stated_album_artist_credit: str


def propose_grouping_from_uniform_album_artist_credit(
    candidate: ExactTitleAlbumCandidate,
) -> AlbumArtistCreditGroupingProposal | None:
    """Propose a nonempty candidate whose occurrences state the same credit.

    Credits are compared exactly as stated. A singleton qualifies on its own
    stated attribution. Returning ``None`` does not count against common
    membership.
    """
    occurrences = iter(candidate.characterizations)
    first = next(occurrences, None)
    if first is None:
        return None

    first_credit = first.album_artist_credit.single_stated_value
    if first_credit is None or any(
        occurrence.album_artist_credit.single_stated_value != first_credit
        for occurrence in occurrences
    ):
        return None

    return AlbumArtistCreditGroupingProposal(
        candidate=candidate, stated_album_artist_credit=first_credit
    )


@dataclass(frozen=True)
class TrackArtistCreditGroupingProposal:
    """Support from one exact stated track-artist credit for a candidate.

    A proposal does not infer album-artist attribution or establish membership,
    completeness, release identity, or resolved boundaries.
    """

    candidate: ExactTitleAlbumCandidate
    stated_track_artist_credit: str


def propose_grouping_from_uniform_track_artist_credit(
    candidate: ExactTitleAlbumCandidate,
) -> TrackArtistCreditGroupingProposal | None:
    """Propose a nonempty candidate with one literal track-artist credit.

    Every occurrence must state that credit, and no retained album-artist
    entry may be nonblank. A singleton can qualify on its own stated credit.
    """
    occurrences = iter(candidate.characterizations)
    first_occurrence = next(occurrences, None)
    if (
        first_occurrence is None
        or first_occurrence.album_artist_credit.has_nonblank_value
    ):
        return None

    first_credit = first_occurrence.track_artist_credit.single_stated_value
    if first_credit is None or any(
        occurrence.album_artist_credit.has_nonblank_value
        or occurrence.track_artist_credit.single_stated_value != first_credit
        for occurrence in occurrences
    ):
        return None

    return TrackArtistCreditGroupingProposal(
        candidate=candidate, stated_track_artist_credit=first_credit
    )


@dataclass(frozen=True)
class AlbumCandidateWithoutProposal:
    """A whole candidate unsupported by any current proposal rule."""

    candidate: ExactTitleAlbumCandidate


@dataclass(frozen=True)
class AlbumGroupingProposalResult:
    """One nonbinding outcome per candidate, in formation order.

    Original candidates and individually unplaced characterizations are
    retained unchanged. Original global interleaving is not reconstructed.
    """

    candidate_outcomes: tuple[
        AlbumArtistCreditGroupingProposal
        | TrackArtistCreditGroupingProposal
        | AlbumCandidateWithoutProposal,
        ...,
    ]
    unplaced: tuple[AudioFileMetadataCharacterization, ...]


def propose_album_groupings(
    formation: ExactTitleAlbumCandidateFormationResult,
) -> AlbumGroupingProposalResult:
    """Apply the current rules to whole candidates, leaving unplaced evidence alone."""
    return AlbumGroupingProposalResult(
        candidate_outcomes=tuple(
            propose_grouping_from_uniform_album_artist_credit(candidate)
            or propose_grouping_from_uniform_track_artist_credit(candidate)
            or AlbumCandidateWithoutProposal(candidate)
            for candidate in formation.candidates
        ),
        unplaced=formation.unplaced,
    )
