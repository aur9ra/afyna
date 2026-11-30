# SPDX-License-Identifier: MPL-2.0

"""Grouping proposal tests using constructed evidence."""

from pathlib import Path

import pytest

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    form_exact_title_album_candidates,
    propose_grouping_from_uniform_album_artist_credit,
)
from afyna.audio.characterization import AudioFileMetadataCharacterization
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)


def _characterization(
    path: str,
    *album_artist_values: str,
    title: str = "Album",
    track_artist_credit: str | None = None,
) -> AudioFileMetadataCharacterization:
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artist_values
    )
    if track_artist_credit is not None:
        entries.append(AudioFileMetadataEntry("ARTIST", track_artist_credit))
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def test_singleton_qualifies_on_its_own_stated_attribution():
    literal = "Stated Artist "
    only = _characterization("only.flac", literal)
    candidate = ExactTitleAlbumCandidate("Album", (only,))

    proposal = propose_grouping_from_uniform_album_artist_credit(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credit == literal


def test_uniform_album_credit_preserves_all_occurrences_despite_track_artist_credits():
    album_artist_credit = "Various Artists"
    first = _characterization(
        "first.flac",
        album_artist_credit,
        album_artist_credit,
        track_artist_credit="One",
    )
    second = _characterization(
        "second.flac", album_artist_credit, track_artist_credit="Two"
    )
    third = _characterization("third.flac", album_artist_credit)
    candidate = ExactTitleAlbumCandidate("Album", (first, second, third, first))

    proposal = propose_grouping_from_uniform_album_artist_credit(candidate)

    assert proposal is not None
    assert proposal.candidate is candidate
    assert proposal.stated_album_artist_credit == album_artist_credit


def test_different_album_credits_disqualify_observations_of_the_same_path():
    first = _characterization("same.flac", "First", track_artist_credit="Track Artist")
    second = _characterization(
        "same.flac", "Second", track_artist_credit="Track Artist"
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
    stated = _characterization("stated.flac", "Artist", track_artist_credit="Artist")
    unavailable = _characterization(
        "other.flac", *album_artist_values, track_artist_credit="Artist"
    )
    singleton = ExactTitleAlbumCandidate("Album", (unavailable,))
    partially_stated = ExactTitleAlbumCandidate("Album", (stated, unavailable))

    assert propose_grouping_from_uniform_album_artist_credit(singleton) is None
    assert propose_grouping_from_uniform_album_artist_credit(partially_stated) is None


@pytest.mark.parametrize("other_credit", ["artist", "Artist "], ids=["case", "space"])
def test_album_credit_comparison_is_literal(other_credit: str):
    first = _characterization("first.flac", "Artist")
    second = _characterization("second.flac", other_credit)
    candidate = ExactTitleAlbumCandidate("Album", (first, second))

    assert propose_grouping_from_uniform_album_artist_credit(candidate) is None


def test_case_distinct_title_candidates_qualify_independently():
    upper = _characterization("upper.flac", "Artist", title="ALBUM")
    lower = _characterization("lower.flac", "Artist", title="album")
    result = form_exact_title_album_candidates((upper, lower))
    upper_candidate, lower_candidate = result.candidates

    assert upper_candidate.album_title == "ALBUM"
    assert lower_candidate.album_title == "album"
    for candidate in (upper_candidate, lower_candidate):
        proposal = propose_grouping_from_uniform_album_artist_credit(candidate)
        assert proposal is not None
        assert proposal.candidate is candidate
        assert proposal.stated_album_artist_credit == "Artist"
