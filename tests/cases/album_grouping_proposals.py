# SPDX-License-Identifier: MPL-2.0

"""Grouping proposal tests using constructed evidence."""

from pathlib import Path

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    ExactTitleAlbumCandidateFormationResult,
    TrackArtistCreditGroupingProposal,
    form_exact_title_album_candidates,
    propose_album_groupings,
    propose_grouping_from_uniform_album_artist_credit_set,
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


def test_singleton_qualifies_on_its_own_stated_literal():
    literal = "Stated Artist "
    only = _characterization("only.flac", album_artist_values=(literal,))
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    proposal = propose_grouping_from_uniform_album_artist_credit_set(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credits == frozenset({literal})


def test_uniform_single_literal_across_occurrences_qualifies():
    first = _characterization(
        "first.flac",
        album_artist_values=("Various Artists", "Various Artists"),
        track_artist_values=("One",),
    )
    second = _characterization(
        "second.flac",
        album_artist_values=("Various Artists",),
        track_artist_values=("Two",),
    )
    third = _characterization("third.flac", album_artist_values=("Various Artists",))
    candidate = ExactTitleAlbumCandidate("Album", (first, second, third, first))

    proposal = propose_grouping_from_uniform_album_artist_credit_set(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credits == frozenset({"Various Artists"})


def test_case_distinct_title_candidates_qualify_independently():
    upper = _characterization(
        "upper.flac", album_artist_values=("Artist",), title="ALBUM"
    )
    lower = _characterization(
        "lower.flac", album_artist_values=("Artist",), title="album"
    )
    formation = form_exact_title_album_candidates((upper, lower))
    upper_candidate, lower_candidate = formation.candidates

    assert upper_candidate.album_title == "ALBUM"
    assert lower_candidate.album_title == "album"

    result = propose_album_groupings(formation)

    for outcome, expected_candidate in zip(
        result.candidate_outcomes,
        (upper_candidate, lower_candidate),
        strict=True,
    ):
        assert isinstance(outcome, AlbumArtistCreditSetGroupingProposal)
        assert outcome.candidate is expected_candidate


def test_singleton_with_two_album_artist_field_aliases_qualifies():
    only = characterize_vorbis_comment(
        AudioFileObservation(
            Path("only.flac"),
            (
                AudioFileMetadataEntry("ALBUM", "Album"),
                AudioFileMetadataEntry("ALBUMARTIST", "First Artist"),
                AudioFileMetadataEntry("ALBUM_ARTIST", "Second Artist"),
            ),
        )
    )
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    proposal = propose_grouping_from_uniform_album_artist_credit_set(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credits == frozenset(
        {"First Artist", "Second Artist"}
    )


def test_reordered_and_repeated_literals_form_the_same_set():
    first = _characterization(
        "first.flac", album_artist_values=("Alpha", "Beta", "Alpha")
    )
    second = _characterization("second.flac", album_artist_values=("Beta", "Alpha"))
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    proposal = propose_grouping_from_uniform_album_artist_credit_set(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credits == frozenset({"Alpha", "Beta"})


def test_empty_candidate_yields_no_album_artist_set_proposal():
    candidate = ExactTitleAlbumCandidate("Album", ())

    assert propose_grouping_from_uniform_album_artist_credit_set(candidate) is None


@pytest.mark.parametrize(
    "other_album_artist_values",
    [
        (),
        ("Alpha",),
        ("Alpha", "Gamma"),
        ("Alpha", "Beta", ""),
        ("Alpha", "Beta", "\u2003"),
        ("alpha", "Beta"),
        ("Alpha ", "Beta"),
    ],
    ids=[
        "absent",
        "missing-entry",
        "partial-overlap",
        "mixed-empty",
        "mixed-whitespace",
        "case-difference",
        "surrounding-whitespace",
    ],
)
def test_nonmatching_album_artist_sets_prevent_a_proposal(
    other_album_artist_values: tuple[str, ...],
):
    stated = _characterization("same.flac", album_artist_values=("Alpha", "Beta"))
    other = _characterization(
        "same.flac", album_artist_values=other_album_artist_values
    )
    candidate = ExactTitleAlbumCandidate("Album", (stated, other))

    assert propose_grouping_from_uniform_album_artist_credit_set(candidate) is None


@pytest.mark.parametrize(
    "album_artist_values",
    [
        (),
        ("",),
        ("\u2003",),
        ("Alpha", ""),
        ("Alpha", "\u2003"),
    ],
    ids=[
        "absent",
        "empty",
        "whitespace-only",
        "mixed-empty",
        "mixed-whitespace",
    ],
)
def test_ineligible_singleton_album_artist_evidence_prevents_proposal(
    album_artist_values: tuple[str, ...],
):
    only = _characterization("only.flac", album_artist_values=album_artist_values)
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    assert propose_grouping_from_uniform_album_artist_credit_set(candidate) is None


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

    case_variant = _characterization("same.flac", track_artist_values=("artist",))
    case_candidate = ExactTitleAlbumCandidate("Album", (first, case_variant))

    assert propose_grouping_from_uniform_track_artist_credit(case_candidate) is None


@pytest.mark.parametrize(
    ("first_album_artist_values", "second_album_artist_values"),
    [
        (("Artist",), ("Artist",)),
        ((), ("Artist",)),
        ((), ("", "Artist")),
        ((), ("Artist", "Other")),
        (("Artist", "Other"), ()),
    ],
    ids=[
        "uniform",
        "partial-same-literal",
        "mixed-blank-nonblank",
        "conflicting",
        "first-conflicting",
    ],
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
    set_artist = _characterization(
        "set.flac",
        title="Set credit",
        album_artist_values=("First Artist", "Second Artist"),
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
    set_candidate = ExactTitleAlbumCandidate("Set credit", (set_artist,))
    unresolved_candidate = ExactTitleAlbumCandidate(
        "Unresolved", (partially_credited, uncredited, partially_credited)
    )
    album_candidate = ExactTitleAlbumCandidate("Album credit", (album_artist,))
    formation = ExactTitleAlbumCandidateFormationResult(
        (track_candidate, set_candidate, unresolved_candidate, album_candidate), ()
    )

    result = propose_album_groupings(formation)

    track_outcome, set_outcome, unresolved_outcome, album_outcome = (
        result.candidate_outcomes
    )
    assert isinstance(track_outcome, TrackArtistCreditGroupingProposal)
    assert track_outcome.candidate is track_candidate
    assert track_outcome.stated_track_artist_credit == "Track Artist"
    assert isinstance(set_outcome, AlbumArtistCreditSetGroupingProposal)
    assert set_outcome.candidate is set_candidate
    assert set_outcome.stated_album_artist_credits == frozenset(
        {"First Artist", "Second Artist"}
    )
    assert isinstance(unresolved_outcome, AlbumCandidateWithoutProposal)
    assert unresolved_outcome.candidate is unresolved_candidate
    assert isinstance(album_outcome, AlbumArtistCreditSetGroupingProposal)
    assert album_outcome.candidate is album_candidate
    assert album_outcome.stated_album_artist_credits == frozenset({"Album Artist"})


def test_formation_consumer_preserves_positions_for_value_equal_candidates():
    occurrences = (
        _characterization("track.flac", track_artist_values=("Track Artist",)),
    )
    candidate = ExactTitleAlbumCandidate("Album", occurrences)
    equal_candidate = ExactTitleAlbumCandidate("Album", occurrences)
    formation = ExactTitleAlbumCandidateFormationResult(
        (candidate, candidate, equal_candidate, candidate), ()
    )

    result = propose_album_groupings(formation)

    for outcome, expected_candidate in zip(
        result.candidate_outcomes,
        (candidate, candidate, equal_candidate, candidate),
        strict=True,
    ):
        assert isinstance(outcome, TrackArtistCreditGroupingProposal)
        assert outcome.candidate is expected_candidate


def test_formation_consumer_passes_through_unplaced_with_repetitions():
    credited = _characterization("credited.flac", album_artist_values=("Artist",))
    first = _characterization(
        "untitled.flac", title="", album_artist_values=("Artist",)
    )
    other = _characterization(
        "other.flac", title="\t", track_artist_values=("Track Artist",)
    )
    equal_first = _characterization(
        "untitled.flac", title="", album_artist_values=("Artist",)
    )
    formation = ExactTitleAlbumCandidateFormationResult(
        (ExactTitleAlbumCandidate("Album", (credited,)),),
        (first, other, equal_first, first),
    )

    result = propose_album_groupings(formation)

    for actual, expected in zip(
        result.unplaced, (first, other, equal_first, first), strict=True
    ):
        assert actual is expected


def test_all_unplaced_formation_has_no_candidate_outcomes():
    untitled = _characterization(
        "untitled.flac", title="", track_artist_values=("Artist",)
    )
    formation = ExactTitleAlbumCandidateFormationResult((), (untitled,))

    result = propose_album_groupings(formation)

    assert result.candidate_outcomes == ()
    (unplaced,) = result.unplaced
    assert unplaced is untitled
