# SPDX-License-Identifier: MPL-2.0

"""Summarize retained artist-credit evidence for album candidates."""

from collections.abc import Iterable
from dataclasses import dataclass

from .album_candidates import ExactTitleAlbumCandidate
from .audio.characterization import MetadataFieldCharacterization


@dataclass(frozen=True)
class ArtistCreditEvidenceCount:
    """One observed artist-credit pattern and its candidate-position count.

    A pattern keeps the complete set of distinct nonblank literals and whether
    any matching entry was empty or whitespace-only. Literal equality is exact,
    so case, surrounding whitespace, Unicode representation, and delimiters are
    not normalized away.
    """

    nonblank_credits: frozenset[str]
    has_blank_entry: bool
    occurrence_count: int


@dataclass(frozen=True)
class AlbumCandidateArtistEvidence:
    """First-observed artist-credit patterns for album and track fields.

    Each field distribution accounts for every candidate position once, in
    independent first-observed pattern order.
    """

    album_artist: tuple[ArtistCreditEvidenceCount, ...]
    track_artist: tuple[ArtistCreditEvidenceCount, ...]


def _artist_credit_pattern(
    field: MetadataFieldCharacterization,
) -> tuple[frozenset[str], bool]:
    values = tuple(entry.value for entry in field.matching_entries)
    nonblank_credits = frozenset(
        value for value in values if value and not value.isspace()
    )
    has_blank_entry = any(not value or value.isspace() for value in values)
    return nonblank_credits, has_blank_entry


def _summarize_artist_field(
    fields: Iterable[MetadataFieldCharacterization],
) -> tuple[ArtistCreditEvidenceCount, ...]:
    counts: dict[tuple[frozenset[str], bool], int] = {}
    for field in fields:
        pattern = _artist_credit_pattern(field)
        counts[pattern] = counts.get(pattern, 0) + 1

    return tuple(
        ArtistCreditEvidenceCount(
            nonblank_credits=nonblank_credits,
            has_blank_entry=has_blank_entry,
            occurrence_count=occurrence_count,
        )
        for (nonblank_credits, has_blank_entry), occurrence_count in counts.items()
    )


def summarize_album_candidate_artist_evidence(
    candidate: ExactTitleAlbumCandidate,
) -> AlbumCandidateArtistEvidence:
    """Count each retained artist-credit pattern across all candidate positions."""
    return AlbumCandidateArtistEvidence(
        album_artist=_summarize_artist_field(
            occurrence.album_artist_credit for occurrence in candidate.characterizations
        ),
        track_artist=_summarize_artist_field(
            occurrence.track_artist_credit for occurrence in candidate.characterizations
        ),
    )
