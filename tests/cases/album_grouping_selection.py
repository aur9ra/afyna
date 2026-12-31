# SPDX-License-Identifier: MPL-2.0

"""Selectable album grouping tests using constructed evidence."""

from pathlib import Path

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
)
from afyna.album_grouping_selection import selectable_album_groupings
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


def test_selectable_groupings_keep_both_proposal_types_in_source_order():
    set_occurrence = _characterization("set.flac", album_artist_values=("Zeta Artist",))
    track_occurrence = _characterization(
        "track.flac", track_artist_values=("Track Artist",)
    )
    unresolved_first = _characterization(
        "first.flac", album_artist_values=("First Artist",)
    )
    unresolved_second = _characterization(
        "second.flac", album_artist_values=("Second Artist",)
    )
    unplaced_occurrence = _characterization(
        "unplaced.flac", title="", album_artist_values=("Zeta Artist",)
    )
    # display order sorts by credit and title, source order intentionally differs
    set_proposal = AlbumArtistCreditSetGroupingProposal(
        candidate=ExactTitleAlbumCandidate("Zeta", (set_occurrence,)),
        stated_album_artist_credits=frozenset({"Zeta Artist"}),
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        candidate=ExactTitleAlbumCandidate("Alpha", (track_occurrence,)),
        stated_track_artist_credit="Alpha Track Artist",
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Middle", (unresolved_first, unresolved_second))
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(set_proposal, unresolved, track_proposal),
        unplaced=(unplaced_occurrence,),
    )

    selected = selectable_album_groupings(result)

    assert selected == (set_proposal, track_proposal)
    assert selected[0] is set_proposal
    assert selected[1] is track_proposal


def test_selectable_groupings_retain_value_equal_objects_and_repeated_references():
    occurrence = _characterization(
        "occurrence.flac", track_artist_values=("Track Artist",)
    )
    candidate = ExactTitleAlbumCandidate("Album", (occurrence, occurrence))
    equal_candidate = ExactTitleAlbumCandidate("Album", (occurrence, occurrence))
    repeated = TrackArtistCreditGroupingProposal(
        candidate=candidate, stated_track_artist_credit="Track Artist"
    )
    value_equal = TrackArtistCreditGroupingProposal(
        candidate=equal_candidate, stated_track_artist_credit="Track Artist"
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(repeated, value_equal, repeated),
        unplaced=(),
    )

    selected = selectable_album_groupings(result)

    assert selected == (repeated, value_equal, repeated)
    assert selected[0] is repeated
    assert selected[1] is value_equal
    assert selected[2] is repeated
    assert selected[0].candidate.characterizations == (occurrence, occurrence)
    assert selected[0].candidate.characterizations[0] is occurrence
    assert selected[0].candidate.characterizations[1] is occurrence


def test_selectable_groupings_are_empty_for_empty_result():
    result = AlbumGroupingProposalResult(candidate_outcomes=(), unplaced=())

    assert selectable_album_groupings(result) == ()


def test_selectable_groupings_are_empty_for_unresolved_only_result():
    occurrence = _characterization(
        "unresolved.flac",
        album_artist_values=("Album Artist",),
        track_artist_values=("Track Artist",),
    )
    candidate = ExactTitleAlbumCandidate("Album", (occurrence,))
    unresolved = AlbumCandidateWithoutProposal(candidate)
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(unresolved,), unplaced=(occurrence,)
    )

    assert selectable_album_groupings(result) == ()
