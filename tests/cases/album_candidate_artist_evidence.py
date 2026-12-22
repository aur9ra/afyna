# SPDX-License-Identifier: MPL-2.0

"""Album-candidate artist-evidence aggregation tests with constructed evidence."""

from pathlib import Path

from afyna.album_candidate_artist_evidence import (
    AlbumCandidateArtistEvidence,
    ArtistCreditEvidenceCount,
    summarize_album_candidate_artist_evidence,
)
from afyna.album_candidates import ExactTitleAlbumCandidate
from afyna.audio.characterization import (
    AudioFileMetadataCharacterization,
    MetadataFieldCharacterization,
)
from afyna.audio.observation import AudioFileMetadataEntry, AudioFileObservation


def _characterization(
    path: str,
    *,
    album_artist_values: tuple[str, ...] = (),
    track_artist_values: tuple[str, ...] = (),
) -> AudioFileMetadataCharacterization:
    album_artist_entries = tuple(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artist_values
    )
    track_artist_entries = tuple(
        AudioFileMetadataEntry("ARTIST", value) for value in track_artist_values
    )
    return AudioFileMetadataCharacterization(
        observation=AudioFileObservation(
            Path(path), album_artist_entries + track_artist_entries
        ),
        album_title=MetadataFieldCharacterization(()),
        album_artist_credit=MetadataFieldCharacterization(album_artist_entries),
        track_artist_credit=MetadataFieldCharacterization(track_artist_entries),
    )


def _count(
    nonblank_credits: tuple[str, ...],
    has_blank_entry: bool,
    occurrence_count: int,
) -> ArtistCreditEvidenceCount:
    return ArtistCreditEvidenceCount(
        nonblank_credits=frozenset(nonblank_credits),
        has_blank_entry=has_blank_entry,
        occurrence_count=occurrence_count,
    )


def test_empty_candidate_yields_empty_distributions():
    candidate = ExactTitleAlbumCandidate("Album", ())

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(),
        track_artist=(),
    )


def test_absent_blank_substantive_and_substantive_with_blank_patterns_differ():
    first = _characterization(
        "first.flac",
        track_artist_values=("Track Artist", ""),
    )
    second = _characterization("second.flac", album_artist_values=("",))
    third = _characterization(
        "third.flac",
        album_artist_values=("Album Artist",),
        track_artist_values=("Track Artist",),
    )
    fourth = _characterization(
        "fourth.flac",
        album_artist_values=("Album Artist", "   "),
        track_artist_values=("\u2003",),
    )
    candidate = ExactTitleAlbumCandidate("Album", (first, second, third, fourth))

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(
            _count((), False, 1),
            _count((), True, 1),
            _count(("Album Artist",), False, 1),
            _count(("Album Artist",), True, 1),
        ),
        track_artist=(
            _count(("Track Artist",), True, 1),
            _count((), False, 1),
            _count(("Track Artist",), False, 1),
            _count((), True, 1),
        ),
    )


def test_exact_literal_distinctions_remain_separate():
    characterizations = (
        _characterization(
            "one.flac",
            album_artist_values=("Artist",),
            track_artist_values=("Singer",),
        ),
        _characterization(
            "two.flac",
            album_artist_values=("artist",),
            track_artist_values=("singer",),
        ),
        _characterization(
            "three.flac",
            album_artist_values=("Artist ",),
            track_artist_values=("Singer ",),
        ),
        _characterization(
            "four.flac",
            album_artist_values=(" Artist",),
            track_artist_values=(" Singer",),
        ),
        _characterization(
            "five.flac",
            album_artist_values=("Bj\u00f6rk",),
            track_artist_values=("Bj\u00f6rk",),
        ),
        _characterization(
            "six.flac",
            album_artist_values=("Bjo\u0308rk",),
            track_artist_values=("Bjo\u0308rk",),
        ),
        _characterization(
            "seven.flac",
            album_artist_values=("A, B",),
            track_artist_values=("X / Y",),
        ),
        _characterization(
            "eight.flac",
            album_artist_values=("A", "B"),
            track_artist_values=("X", "Y"),
        ),
        _characterization(
            "nine.flac",
            album_artist_values=("A",),
            track_artist_values=("X",),
        ),
    )

    candidate = ExactTitleAlbumCandidate("Album", characterizations)

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(
            _count(("Artist",), False, 1),
            _count(("artist",), False, 1),
            _count(("Artist ",), False, 1),
            _count((" Artist",), False, 1),
            _count(("Bj\u00f6rk",), False, 1),
            _count(("Bjo\u0308rk",), False, 1),
            _count(("A, B",), False, 1),
            _count(("A", "B"), False, 1),
            _count(("A",), False, 1),
        ),
        track_artist=(
            _count(("Singer",), False, 1),
            _count(("singer",), False, 1),
            _count(("Singer ",), False, 1),
            _count((" Singer",), False, 1),
            _count(("Bj\u00f6rk",), False, 1),
            _count(("Bjo\u0308rk",), False, 1),
            _count(("X / Y",), False, 1),
            _count(("X", "Y"), False, 1),
            _count(("X",), False, 1),
        ),
    )


def test_repeated_and_reordered_entries_form_one_pattern_per_field():
    first = _characterization(
        "first.flac",
        album_artist_values=("Alpha", "Beta", "Alpha"),
        track_artist_values=("One", "Two", "One"),
    )
    second = _characterization(
        "second.flac",
        album_artist_values=("Beta", "Alpha"),
        track_artist_values=("Two", "One"),
    )
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(_count(("Alpha", "Beta"), False, 2),),
        track_artist=(_count(("One", "Two"), False, 2),),
    )


def test_multivalued_clean_and_blank_accompanied_patterns_differ():
    clean = _characterization(
        "clean.flac",
        album_artist_values=("Alpha", "Beta"),
        track_artist_values=("One", "Two"),
    )
    blank_accompanied = _characterization(
        "blank.flac",
        album_artist_values=("Alpha", "Beta", ""),
        track_artist_values=("One", "Two", "   "),
    )
    candidate = ExactTitleAlbumCandidate("Album", (clean, blank_accompanied))

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(
            _count(("Alpha", "Beta"), False, 1),
            _count(("Alpha", "Beta"), True, 1),
        ),
        track_artist=(
            _count(("One", "Two"), False, 1),
            _count(("One", "Two"), True, 1),
        ),
    )


def test_nonadjacent_patterns_preserve_first_observed_order_over_frequency():
    characterizations = (
        _characterization(
            "one.flac",
            album_artist_values=("A",),
            track_artist_values=("T1",),
        ),
        _characterization(
            "two.flac",
            album_artist_values=("B",),
            track_artist_values=("T2",),
        ),
        _characterization(
            "three.flac",
            album_artist_values=("C",),
            track_artist_values=("T1",),
        ),
        _characterization(
            "four.flac",
            album_artist_values=("B",),
            track_artist_values=("T2",),
        ),
        _characterization(
            "five.flac",
            album_artist_values=("A",),
            track_artist_values=("T2",),
        ),
        _characterization(
            "six.flac",
            album_artist_values=("B",),
            track_artist_values=("T2",),
        ),
    )
    candidate = ExactTitleAlbumCandidate("Album", characterizations)

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(
            _count(("A",), False, 2),
            _count(("B",), False, 3),
            _count(("C",), False, 1),
        ),
        track_artist=(
            _count(("T1",), False, 2),
            _count(("T2",), False, 4),
        ),
    )


def test_repeated_references_and_same_path_observations_count_each_position():
    first = _characterization(
        "shared.flac",
        album_artist_values=("Alpha",),
        track_artist_values=("One",),
    )
    second = _characterization(
        "shared.flac",
        album_artist_values=("Beta",),
        track_artist_values=("Two",),
    )
    candidate = ExactTitleAlbumCandidate("Album", (first, second, first))

    evidence = summarize_album_candidate_artist_evidence(candidate)

    assert evidence == AlbumCandidateArtistEvidence(
        album_artist=(
            _count(("Alpha",), False, 2),
            _count(("Beta",), False, 1),
        ),
        track_artist=(
            _count(("One",), False, 2),
            _count(("Two",), False, 1),
        ),
    )
