# SPDX-License-Identifier: MPL-2.0

"""Native mixed collection record encoding tests."""

from dataclasses import replace
from pathlib import Path
from typing import Literal, cast

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
)
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from afyna.investigation.collection import (
    PreparedAlbumGroupingInvestigation,
    prepare_album_grouping_investigation,
)
from afyna.investigation.native_input import (
    encode_album_grouping_investigation_input,
)

_SOURCE = Path("/incoming")


def _characterization(
    path: str,
    *,
    title: str,
    album_artists: tuple[str, ...] = (),
):
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artists
    )
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def _prepare(*outcomes):
    result = AlbumGroupingProposalResult(
        candidate_outcomes=tuple(outcomes), unplaced=()
    )
    return prepare_album_grouping_investigation(result, source_directory=_SOURCE)


def _prepared_entry() -> PreparedAlbumGroupingInvestigation:
    return PreparedAlbumGroupingInvestigation(
        outcome=AlbumCandidateWithoutProposal(ExactTitleAlbumCandidate("Safe", ())),
        kind="unresolved",
        description="Safe",
        occurrence_count=0,
        selectable_proposal=None,
        occurrences=(),
    )


def _record(prefix: bytes, description: str, occurrence_count: int) -> bytes:
    return (
        prefix
        + description.encode("utf-8")
        + b" "
        + b"\x1b[2m("
        + str(occurrence_count).encode("ascii")
        + b")\x1b[0m\x00"
    )


def test_prepared_mixed_population_encodes_exact_native_records():
    set_occurrence = _characterization(
        "/incoming/Set/01.flac", title="Café 東京", album_artists=("Björk",)
    )
    set_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Café 東京", (set_occurrence, set_occurrence)),
        frozenset({"Björk"}),
    )
    literal_occurrence = _characterization(
        "/incoming/Literal/01.flac", title="Line\nBreak"
    )
    literal_unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Line\nBreak", (literal_occurrence,))
    )
    empty_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("No matches", ()), frozenset({"Zero Artist"})
    )
    empty_unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Empty supplied candidate", ())
    )

    entries = _prepare(
        set_proposal, literal_unresolved, empty_proposal, empty_unresolved
    )
    encoded = encode_album_grouping_investigation_input(entries)

    assert [entry.description for entry in entries] == [
        "Björk — Café 東京",
        r'"Line\nBreak"',
        "Zero Artist — No matches",
        "Empty supplied candidate",
    ]
    expected_records = (
        _record(b"+ ", "Björk — Café 東京", 2),
        _record(b"? ", r'"Line\nBreak"', 1),
        _record(b"+ ", "Zero Artist — No matches", 0),
        _record(b"? ", "Empty supplied candidate", 0),
    )
    assert encoded is not None
    assert encoded == b"".join(expected_records)
    assert encoded.count(b"\x00") == len(entries)


def test_nonempty_unresolved_only_population_encodes_in_order():
    occurrence = _characterization(
        "/incoming/Only/01.flac",
        title="Only",
        album_artists=("First", "Second"),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Only", (occurrence,))
    )
    entries = _prepare(unresolved, unresolved)

    assert len(entries) == 2
    assert [entry.kind for entry in entries] == ["unresolved", "unresolved"]
    assert encode_album_grouping_investigation_input(entries) == (
        _record(b"? ", "Only", 1) * 2
    )


def test_empty_population_encodes_as_empty_bytes_distinct_from_rejection():
    assert encode_album_grouping_investigation_input(_prepare()) == b""
    invalid = replace(_prepared_entry(), description="bad\x00rest")
    assert encode_album_grouping_investigation_input((invalid,)) is None


def test_repeated_and_value_equal_entries_keep_positions_and_multiplicity():
    entry = _prepared_entry()
    value_equal = replace(entry)
    entries = (entry, value_equal, entry)

    assert entry == value_equal
    assert entry is not value_equal
    assert encode_album_grouping_investigation_input(entries) == (
        _record(b"? ", "Safe", 0) * 3
    )


@pytest.mark.parametrize(
    "description",
    [
        pytest.param("bad\x1b[31m", id="terminal-escape"),
        pytest.param("bad\x00rest", id="embedded-nul"),
        pytest.param("bad\nrest", id="newline"),
        pytest.param("bad\u202erest", id="bidi-control"),
        pytest.param("bad\ud800rest", id="unusable-utf8"),
    ],
)
def test_unsafe_or_unencodable_description_rejects_whole_population(description):
    entry = _prepared_entry()
    invalid = replace(entry, description=description)

    assert encode_album_grouping_investigation_input((entry,)) is not None
    assert encode_album_grouping_investigation_input((invalid,)) is None
    assert encode_album_grouping_investigation_input((entry, invalid)) is None


def test_unusable_structural_values_reject_whole_population():
    entry = _prepared_entry()
    invalid_kind = replace(entry, kind=cast(Literal["proposal", "unresolved"], "other"))
    invalid_entries = (
        replace(entry, occurrence_count=-1),
        replace(entry, occurrence_count=True),
        invalid_kind,
    )

    for invalid in invalid_entries:
        assert encode_album_grouping_investigation_input((entry, invalid)) is None
