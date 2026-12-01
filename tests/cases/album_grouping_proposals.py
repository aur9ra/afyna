# SPDX-License-Identifier: MPL-2.0

"""Grouping proposal tests using constructed evidence."""

from pathlib import Path

import pytest

from afyna import (
    AlbumArtistCreditGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    ExactTitleAlbumCandidateFormationResult,
    TrackArtistCreditGroupingProposal,
    form_exact_title_album_candidates,
    propose_album_groupings,
    propose_grouping_from_uniform_album_artist_credit,
    propose_grouping_from_uniform_track_artist_credit,
)
from afyna.audio.characterization import AudioFileMetadataCharacterization
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)


def _characterization(
    path: str,
    *,
    title: str = "Album",
    album_artist_values: tuple[str, ...] = (),
    track_artist_values: tuple[str, ...] = (),
) -> AudioFileMetadataCharacterization:
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artist_values
    )
    entries.extend(
        AudioFileMetadataEntry("ARTIST", value) for value in track_artist_values
    )
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def test_singleton_qualifies_on_its_own_stated_attribution():
    literal = "Stated Artist "
    only = _characterization("only.flac", album_artist_values=(literal,))
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    proposal = propose_grouping_from_uniform_album_artist_credit(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credit == literal


def test_uniform_album_credit_preserves_all_occurrences_despite_track_artist_credits():
    album_artist_credit = "Various Artists"
    first = _characterization(
        "first.flac",
        album_artist_values=(album_artist_credit, album_artist_credit),
        track_artist_values=("One",),
    )
    second = _characterization(
        "second.flac",
        album_artist_values=(album_artist_credit,),
        track_artist_values=("Two",),
    )
    third = _characterization("third.flac", album_artist_values=(album_artist_credit,))
    candidate = ExactTitleAlbumCandidate("Album", (first, second, third, first))

    proposal = propose_grouping_from_uniform_album_artist_credit(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credit == album_artist_credit


def test_different_album_credits_disqualify_observations_of_the_same_path():
    first = _characterization(
        "same.flac",
        album_artist_values=("First",),
        track_artist_values=("Track Artist",),
    )
    second = _characterization(
        "same.flac",
        album_artist_values=("Second",),
        track_artist_values=("Track Artist",),
    )
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    assert propose_grouping_from_uniform_album_artist_credit(candidate) is None


def test_empty_candidate_yields_no_proposal():
    candidate = ExactTitleAlbumCandidate("Album", ())

    assert propose_grouping_from_uniform_album_artist_credit(candidate) is None


@pytest.mark.parametrize(
    "album_artist_values",
    [(), ("\u2003",), ("Artist", ""), ("Artist", "Other")],
    ids=["absent", "blank-only", "mixed", "distinct"],
)
def test_any_unavailable_album_credit_prevents_a_proposal(
    album_artist_values: tuple[str, ...],
):
    stated = _characterization(
        "stated.flac",
        album_artist_values=("Artist",),
        track_artist_values=("Artist",),
    )
    unavailable = _characterization(
        "other.flac",
        album_artist_values=album_artist_values,
        track_artist_values=("Artist",),
    )
    singleton = ExactTitleAlbumCandidate("Album", (unavailable,))
    partially_stated = ExactTitleAlbumCandidate("Album", (stated, unavailable))

    assert propose_grouping_from_uniform_album_artist_credit(singleton) is None
    assert propose_grouping_from_uniform_album_artist_credit(partially_stated) is None


@pytest.mark.parametrize("other_credit", ["artist", "Artist "], ids=["case", "space"])
def test_album_credit_comparison_is_literal(other_credit: str):
    first = _characterization("first.flac", album_artist_values=("Artist",))
    second = _characterization("second.flac", album_artist_values=(other_credit,))
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    assert propose_grouping_from_uniform_album_artist_credit(candidate) is None


def test_case_distinct_title_candidates_qualify_independently():
    upper = _characterization(
        "upper.flac", album_artist_values=("Artist",), title="ALBUM"
    )
    lower = _characterization(
        "lower.flac", album_artist_values=("Artist",), title="album"
    )
    result = form_exact_title_album_candidates((upper, lower))
    upper_candidate, lower_candidate = result.candidates

    assert upper_candidate.album_title == "ALBUM"
    assert lower_candidate.album_title == "album"
    for candidate in (upper_candidate, lower_candidate):
        proposal = propose_grouping_from_uniform_album_artist_credit(candidate)
        assert proposal is not None
        assert proposal.candidate is candidate
        assert proposal.stated_album_artist_credit == "Artist"


def test_track_artist_proposal_for_singleton_without_album_artist():
    literal = " Stated Artist "
    only = _characterization("only.flac", track_artist_values=(literal,))
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    proposal = propose_grouping_from_uniform_track_artist_credit(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_track_artist_credit == literal


def test_uniform_track_artist_qualifies_with_blank_album_artists_and_repetitions():
    literal = "Stated Artist"
    absent = _characterization("same.flac", track_artist_values=(literal,))
    blank = _characterization(
        "same.flac",
        album_artist_values=("", "\u2003"),
        track_artist_values=(literal,),
    )
    candidate = ExactTitleAlbumCandidate("Album", (absent, blank, absent))

    proposal = propose_grouping_from_uniform_track_artist_credit(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_track_artist_credit == literal


def test_empty_candidate_yields_no_track_artist_proposal():
    candidate = ExactTitleAlbumCandidate("Album", ())

    assert propose_grouping_from_uniform_track_artist_credit(candidate) is None


def test_singleton_without_track_artist_yields_no_proposal():
    only = _characterization("only.flac")
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    assert propose_grouping_from_uniform_track_artist_credit(candidate) is None


@pytest.mark.parametrize(
    "track_artist_values",
    [(), ("\t",), ("Artist", "Other")],
    ids=["absent", "blank", "conflicting"],
)
def test_unavailable_track_artist_vetoes_a_uniform_credit(
    track_artist_values: tuple[str, ...],
):
    stated = _characterization("stated.flac", track_artist_values=("Artist",))
    unavailable = _characterization(
        "other.flac", track_artist_values=track_artist_values
    )
    candidate = ExactTitleAlbumCandidate("Album", (stated, unavailable))

    assert propose_grouping_from_uniform_track_artist_credit(candidate) is None


def test_track_artist_comparison_is_literal_even_for_the_same_path():
    first = _characterization("same.flac", track_artist_values=("Artist",))
    second = _characterization("same.flac", track_artist_values=("Artist ",))
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    assert propose_grouping_from_uniform_track_artist_credit(candidate) is None


@pytest.mark.parametrize(
    ("first_album_artist_values", "second_album_artist_values"),
    [
        (("Artist",), ("Artist",)),
        ((), ("Artist",)),
        ((), ("", "Artist")),
        ((), ("Artist", "Other")),
    ],
    ids=["uniform", "partial-same-literal", "mixed-blank-nonblank", "conflicting"],
)
def test_nonblank_album_artist_evidence_vetoes_a_track_artist_proposal(
    first_album_artist_values: tuple[str, ...],
    second_album_artist_values: tuple[str, ...],
):
    first = _characterization(
        "first.flac",
        album_artist_values=first_album_artist_values,
        track_artist_values=("Artist",),
    )
    second = _characterization(
        "second.flac",
        album_artist_values=second_album_artist_values,
        track_artist_values=("Artist",),
    )
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    assert propose_grouping_from_uniform_track_artist_credit(candidate) is None


def test_formation_consumer_preserves_candidate_order_and_identity():
    track_artist = _characterization(
        "track.flac", title="Track credit", track_artist_values=("Track Artist",)
    )
    partially_credited = _characterization(
        "partial.flac",
        title="Unresolved",
        album_artist_values=("Album Artist",),
        track_artist_values=("Track Artist",),
    )
    uncredited = _characterization(
        "uncredited.flac", title="Unresolved", track_artist_values=("Track Artist",)
    )
    album_artist = _characterization(
        "album.flac", title="Album credit", album_artist_values=("Album Artist",)
    )
    track_candidate = ExactTitleAlbumCandidate(
        "Track credit", (track_artist, track_artist)
    )
    unresolved_candidate = ExactTitleAlbumCandidate(
        "Unresolved", (partially_credited, uncredited, partially_credited)
    )
    album_candidate = ExactTitleAlbumCandidate("Album credit", (album_artist,))
    formation = ExactTitleAlbumCandidateFormationResult(
        (track_candidate, unresolved_candidate, album_candidate), ()
    )

    result = propose_album_groupings(formation)

    assert isinstance(result, AlbumGroupingProposalResult)
    track_outcome, unresolved_outcome, album_outcome = result.candidate_outcomes
    assert isinstance(track_outcome, TrackArtistCreditGroupingProposal)
    assert track_outcome.candidate is track_candidate
    assert track_outcome.stated_track_artist_credit == "Track Artist"
    assert isinstance(unresolved_outcome, AlbumCandidateWithoutProposal)
    assert unresolved_outcome.candidate is unresolved_candidate
    assert isinstance(album_outcome, AlbumArtistCreditGroupingProposal)
    assert album_outcome.candidate is album_candidate
    assert album_outcome.stated_album_artist_credit == "Album Artist"


def test_formation_consumer_passes_through_unplaced_with_repetitions():
    credited = _characterization("credited.flac", album_artist_values=("Artist",))
    untitled = _characterization(
        "untitled.flac", title="", album_artist_values=("Artist",)
    )
    other_untitled = _characterization(
        "other.flac", title="\t", track_artist_values=("Track Artist",)
    )
    formation = ExactTitleAlbumCandidateFormationResult(
        (ExactTitleAlbumCandidate("Album", (credited,)),),
        (untitled, other_untitled, untitled),
    )

    result = propose_album_groupings(formation)

    assert result.unplaced is formation.unplaced


def test_all_unplaced_formation_has_no_candidate_outcomes():
    untitled = _characterization(
        "untitled.flac", title="", track_artist_values=("Artist",)
    )
    formation = ExactTitleAlbumCandidateFormationResult((), (untitled,))

    result = propose_album_groupings(formation)

    assert result.candidate_outcomes == ()
    assert result.unplaced is formation.unplaced
