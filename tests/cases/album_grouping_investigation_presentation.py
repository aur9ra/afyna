# SPDX-License-Identifier: MPL-2.0

"""Mixed candidate-outcome investigation presentation tests."""

from pathlib import Path

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
)
from afyna.album_grouping_investigation_presentation import (
    prepare_album_grouping_investigation,
)
from afyna.album_grouping_presentation import compact_proposal_description
from afyna.audio.characterization import AudioFileMetadataCharacterization
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)

_SOURCE = Path("/incoming")


def _characterization(
    path: str,
    *,
    title: str,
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


def test_mixed_outcomes_keep_supplied_order_identity_and_occurrence_preparation():
    set_occurrence = _characterization(
        "/incoming/Set/01.flac", title="Zeta", album_artist_values=("Zeta Artist",)
    )
    unresolved_first = _characterization(
        "/incoming/Middle/01.flac", title="Middle", album_artist_values=("First",)
    )
    unresolved_second = _characterization(
        "/incoming/Middle/02.flac", title="Middle", album_artist_values=("Second",)
    )
    track_occurrence = _characterization(
        "/incoming/Track/01.flac", title="Alpha", track_artist_values=("Track Artist",)
    )
    unplaced_occurrence = _characterization("/outside/unplaced.flac", title="Unplaced")
    set_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Zeta", (set_occurrence,)),
        frozenset({"Zeta Artist"}),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Middle", (unresolved_first, unresolved_second))
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Alpha", (track_occurrence,)),
        "Track Artist",
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(set_proposal, unresolved, track_proposal),
        unplaced=(unplaced_occurrence,),
    )

    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)

    assert [entry.outcome for entry in entries] == [
        set_proposal,
        unresolved,
        track_proposal,
    ]
    assert entries[0].outcome is set_proposal
    assert entries[1].outcome is unresolved
    assert entries[2].outcome is track_proposal
    assert [entry.kind for entry in entries] == ["proposal", "unresolved", "proposal"]
    assert [entry.description for entry in entries] == [
        "Zeta Artist — Zeta",
        "Middle",
        "Track Artist — Alpha",
    ]
    assert [entry.occurrence_count for entry in entries] == [1, 2, 1]
    assert [entry.selectable_proposal for entry in entries] == [
        set_proposal,
        None,
        track_proposal,
    ]
    assert entries[0].selectable_proposal is set_proposal
    assert entries[1].selectable_proposal is None
    assert entries[2].selectable_proposal is track_proposal
    assert [occurrence.pathname for occurrence in entries[0].occurrences] == [
        "Set/01.flac"
    ]
    assert [occurrence.pathname for occurrence in entries[1].occurrences] == [
        "Middle/01.flac",
        "Middle/02.flac",
    ]
    assert [occurrence.pathname for occurrence in entries[2].occurrences] == [
        "Track/01.flac"
    ]


def test_eligibility_follows_outcome_type_not_candidate_metadata():
    unresolved_occurrence = _characterization(
        "/incoming/Looks Proposed/01.flac",
        title="Looks Proposed",
        album_artist_values=("Uniform Artist",),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Looks Proposed", (unresolved_occurrence,))
    )
    track_occurrence = _characterization(
        "/incoming/Still Selected/01.flac",
        title="Still Selected",
        album_artist_values=("First",),
        track_artist_values=("Second",),
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Still Selected", (track_occurrence,)),
        "Supplied Credit",
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(unresolved, track_proposal), unplaced=()
    )

    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)

    assert entries[0].outcome is unresolved
    assert entries[0].kind == "unresolved"
    assert entries[0].selectable_proposal is None
    assert entries[1].outcome is track_proposal
    assert entries[1].kind == "proposal"
    assert entries[1].selectable_proposal is track_proposal


def test_repeated_outcomes_and_same_path_evidence_keep_each_position():
    shared = _characterization(
        "/incoming/Shared/01.flac",
        title="Album",
        track_artist_values=("Track Artist",),
    )
    same_path_other_evidence = _characterization(
        "/incoming/Shared/01.flac", title="Album", track_artist_values=("Guest",)
    )
    repeated = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Album", (shared, shared, same_path_other_evidence)),
        "Track Artist",
    )
    value_equal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Album", (shared, shared, same_path_other_evidence)),
        "Track Artist",
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(repeated, value_equal, repeated), unplaced=()
    )

    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)

    assert repeated == value_equal
    assert repeated is not value_equal
    assert [entry.outcome for entry in entries] == [repeated, value_equal, repeated]
    assert entries[0].outcome is repeated
    assert entries[1].outcome is value_equal
    assert entries[2].outcome is repeated
    assert entries[0].outcome is entries[2].outcome
    assert entries[1].outcome is not entries[0].outcome
    assert entries[0].selectable_proposal is repeated
    assert entries[1].selectable_proposal is value_equal
    assert entries[2].selectable_proposal is repeated
    assert [entry.occurrence_count for entry in entries] == [3, 3, 3]
    for entry in entries:
        assert [occurrence.pathname for occurrence in entry.occurrences] == [
            "Shared/01.flac",
            "Shared/01.flac",
            "Shared/01.flac",
        ]
        assert entry.occurrences[0] == entry.occurrences[1]
        assert entry.occurrences[2] != entry.occurrences[0]
        assert (
            entry.occurrences[0].track_artist.entries[0].value
            != entry.occurrences[2].track_artist.entries[0].value
        )
    assert entries[0].occurrences == entries[1].occurrences


def test_empty_and_unplaced_only_results_return_no_entries():
    unplaced = _characterization("/outside/unplaced.flac", title="Unplaced")
    results = (
        AlbumGroupingProposalResult(candidate_outcomes=(), unplaced=()),
        AlbumGroupingProposalResult(candidate_outcomes=(), unplaced=(unplaced,)),
    )

    for result in results:
        assert (
            prepare_album_grouping_investigation(result, source_directory=_SOURCE) == ()
        )


def test_unresolved_only_repeated_outcomes_remain_investigable():
    occurrence = _characterization(
        "/incoming/Only/01.flac",
        title="Only",
        album_artist_values=("First", "Second"),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Only", (occurrence,))
    )
    value_equal = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Only", (occurrence,))
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(unresolved, value_equal, unresolved), unplaced=()
    )

    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)

    assert [entry.outcome for entry in entries] == [
        unresolved,
        value_equal,
        unresolved,
    ]
    assert entries[0].outcome is unresolved
    assert entries[1].outcome is value_equal
    assert entries[2].outcome is unresolved
    assert entries[0].outcome is entries[2].outcome
    assert entries[1].outcome is not entries[0].outcome
    for entry in entries:
        assert entry.kind == "unresolved"
        assert entry.description == "Only"
        assert entry.occurrence_count == 1
        assert entry.selectable_proposal is None
        assert [occurrence.pathname for occurrence in entry.occurrences] == [
            "Only/01.flac"
        ]


def test_source_directory_must_be_absolute_at_entry_even_without_occurrences():
    unplaced = _characterization("/incoming/Unplaced/01.flac", title="Unplaced")
    results = (
        AlbumGroupingProposalResult(candidate_outcomes=(), unplaced=()),
        AlbumGroupingProposalResult(candidate_outcomes=(), unplaced=(unplaced,)),
    )

    for result in results:
        with pytest.raises(ValueError):
            prepare_album_grouping_investigation(
                result, source_directory=Path("relative/source")
            )


def test_included_unresolved_incompatible_occurrence_rejects_whole_preparation():
    valid_occurrence = _characterization(
        "/incoming/Valid/01.flac", title="Valid", album_artist_values=("Artist",)
    )
    valid_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Valid", (valid_occurrence,)),
        frozenset({"Artist"}),
    )
    incompatible_occurrence = _characterization(
        "/outside/Included/01.flac", title="Included"
    )
    included_unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Included", (incompatible_occurrence,))
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(valid_proposal, included_unresolved), unplaced=()
    )

    with pytest.raises(ValueError):
        prepare_album_grouping_investigation(result, source_directory=_SOURCE)


def test_compact_descriptions_reuse_existing_proposal_and_title_conventions():
    album_occurrence = _characterization(
        "/incoming/Album/01.flac",
        title="Title — Part",
        album_artist_values=("Credit",),
    )
    album_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Title — Part", (album_occurrence,)),
        frozenset({"Credit"}),
    )
    unresolved_occurrence = _characterization(
        "/incoming/Unresolved/01.flac", title="Unresolved — Title"
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Unresolved — Title", (unresolved_occurrence,))
    )
    padded_occurrence = _characterization(
        "/incoming/Padded/01.flac", title="  Padded  "
    )
    padded = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("  Padded  ", (padded_occurrence,))
    )
    multiline_occurrence = _characterization(
        "/incoming/Multiline/01.flac", title="Line\nBreak"
    )
    multiline = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Line\nBreak", (multiline_occurrence,))
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(album_proposal, unresolved, padded, multiline),
        unplaced=(),
    )

    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)

    assert entries[0].description == compact_proposal_description(album_proposal)
    assert entries[0].description == 'Credit — "Title — Part"'
    assert entries[1].description == "Unresolved — Title"
    assert entries[2].description == '"  Padded  "'
    assert entries[3].description == r'"Line\nBreak"'
    assert all("\n" not in entry.description for entry in entries)
    assert all("\x1b" not in entry.description for entry in entries)
    assert [(entry.kind, entry.occurrence_count) for entry in entries] == [
        ("proposal", 1),
        ("unresolved", 1),
        ("unresolved", 1),
        ("unresolved", 1),
    ]
