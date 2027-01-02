# SPDX-License-Identifier: MPL-2.0

"""Sealed presentation snapshot transport tests."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
import errno
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import cast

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
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from afyna.investigation import _presentation_snapshot as snapshot_module
from afyna.investigation._presentation_snapshot import (
    PresentationSnapshot,
    PresentationSnapshotAccessError,
    PresentationSnapshotClosedError,
    PresentationSnapshotCollection,
    PresentationSnapshotConstructionError,
    PresentationSnapshotOccurrence,
    PresentationSnapshotOccurrenceRow,
    PresentationSnapshotReader,
    PresentationSnapshotRequestError,
    build_presentation_snapshot,
)
from afyna.investigation.collection import prepare_album_grouping_investigation
from afyna.investigation.occurrence import format_occurrence_investigation_details
from afyna.investigation.preview import (
    format_album_grouping_preview,
    prepare_album_grouping_previews,
)

_SOURCE = Path("/incoming")
_REPO_ROOT = Path(__file__).resolve().parents[3]


def _characterization(
    path: str,
    *,
    title: str = "Album",
    album_artists: tuple[str, ...] = (),
    track_artists: tuple[str, ...] = (),
):
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artists
    )
    entries.extend(AudioFileMetadataEntry("ARTIST", value) for value in track_artists)
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def _prepare(result: AlbumGroupingProposalResult):
    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)
    return entries, prepare_album_grouping_previews(entries)


def _mixed_preparation():
    set_occurrence = _characterization(
        "/incoming/Set/01.flac", title="Zeta", album_artists=("Zeta Artist",)
    )
    unresolved_first = _characterization(
        "/incoming/Middle/01.flac", title="Middle", album_artists=("First",)
    )
    unresolved_second = _characterization(
        "/incoming/Middle/02.flac", title="Middle", album_artists=("Second",)
    )
    shared = _characterization(
        "/incoming/Shared/01.flac", title="Shared", track_artists=("Track Artist",)
    )
    same_path_other_evidence = _characterization(
        "/incoming/Shared/01.flac", title="Shared", track_artists=("Guest",)
    )
    set_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Zeta", (set_occurrence,)),
        frozenset({"Zeta Artist"}),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate(
            "Middle", (unresolved_first, unresolved_second)
        )
    )
    track_occurrences = (shared, shared, same_path_other_evidence)
    track_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Shared", track_occurrences),
        "Track Artist",
    )
    value_equal_track = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Shared", track_occurrences),
        "Track Artist",
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(
            set_proposal,
            unresolved,
            track_proposal,
            track_proposal,
            value_equal_track,
        ),
        unplaced=(),
    )
    entries, previews = _prepare(result)
    return entries, previews


def _single_occurrence_preparation():
    occurrence = _characterization(
        "/incoming/One/01.flac",
        title="One",
        album_artists=("Artist",),
        track_artists=("Singer",),
    )
    outcome = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("One", (occurrence,))
    )
    result = AlbumGroupingProposalResult(candidate_outcomes=(outcome,), unplaced=())
    return _prepare(result)


def _bounded_preparation():
    big_title = "H" * 6000
    outcomes = []
    for index in range(11):
        title = "Small" if index == 5 else f"{big_title}{index:02d}"
        occurrence = _characterization(
            f"/incoming/Bounded/{index:02d}/01.flac",
            title=title,
            track_artists=("Artist",),
        )
        outcomes.append(
            AlbumCandidateWithoutProposal(
                ExactTitleAlbumCandidate(title, (occurrence,))
            )
        )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=tuple(outcomes), unplaced=()
    )
    return _prepare(result)


def _record_created_descriptors(monkeypatch) -> list[int]:
    created: list[int] = []
    original = os.memfd_create

    def record(name: str, flags: int = 0) -> int:
        descriptor = original(name, flags)
        created.append(descriptor)
        return descriptor

    monkeypatch.setattr(snapshot_module.os, "memfd_create", record)
    return created


@contextmanager
def _record_preads(monkeypatch) -> Iterator[list[tuple[int, int]]]:
    reads: list[tuple[int, int]] = []
    original = os.pread

    def record(descriptor: int, length: int, offset: int) -> bytes:
        reads.append((offset, length))
        return original(descriptor, length, offset)

    monkeypatch.setattr(snapshot_module.os, "pread", record)
    try:
        yield reads
    finally:
        monkeypatch.setattr(snapshot_module.os, "pread", original)


def _snapshot_bytes(owner: PresentationSnapshot) -> bytes:
    descriptor = owner.descriptor
    size = os.fstat(descriptor).st_size
    chunks: list[bytes] = []
    offset = 0
    while offset < size:
        chunk = os.pread(descriptor, size - offset, offset)
        if not chunk:
            raise AssertionError("sealed snapshot ended before its declared size")
        chunks.append(chunk)
        offset += len(chunk)
    return b"".join(chunks)


@contextmanager
def _sealed_blob(content: bytes, *, seal: bool = True) -> Iterator[int]:
    descriptor = os.memfd_create(
        "afyna-test-presentation-snapshot",
        os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING,
    )
    try:
        view = memoryview(content)
        written = 0
        while written < len(view):
            count = os.write(descriptor, view[written:])
            if count <= 0:
                raise AssertionError("test snapshot write made no progress")
            written += count
        if seal:
            fcntl.fcntl(descriptor, fcntl.F_ADD_SEALS, snapshot_module._REQUIRED_SEALS)
        yield descriptor
    finally:
        os.close(descriptor)


def _header_fields(raw: bytearray) -> list[int]:
    return list(snapshot_module._HEADER_STRUCT.unpack_from(raw, 0))


def _pack_header(raw: bytearray, fields: list[int]) -> None:
    snapshot_module._HEADER_STRUCT.pack_into(raw, 0, *fields)


def _collection_prefix(
    raw: bytearray, position: int = 0
) -> tuple[int, list[int]]:
    header = _header_fields(raw)
    directory_offset = header[4]
    record_offset, _ = snapshot_module._COLLECTION_DIRECTORY_ENTRY_STRUCT.unpack_from(
        raw,
        directory_offset
        + position * snapshot_module._COLLECTION_DIRECTORY_ENTRY_SIZE,
    )
    prefix = list(
        snapshot_module._COLLECTION_PREFIX_STRUCT.unpack_from(raw, record_offset)
    )
    return record_offset, prefix


def _pack_collection_prefix(
    raw: bytearray, record_offset: int, prefix: list[int]
) -> None:
    snapshot_module._COLLECTION_PREFIX_STRUCT.pack_into(
        raw, record_offset, *prefix
    )


def _occurrence_entry(
    raw: bytearray, collection_position: int = 0, occurrence_position: int = 0
) -> tuple[int, list[int]]:
    _, prefix = _collection_prefix(raw, collection_position)
    occurrence_directory_offset = prefix[6]
    entry_offset = (
        occurrence_directory_offset
        + occurrence_position * snapshot_module._OCCURRENCE_ENTRY_SIZE
    )
    entry = list(snapshot_module._OCCURRENCE_ENTRY_STRUCT.unpack_from(raw, entry_offset))
    return entry_offset, entry


def _pack_occurrence_entry(
    raw: bytearray, entry_offset: int, entry: list[int]
) -> None:
    snapshot_module._OCCURRENCE_ENTRY_STRUCT.pack_into(raw, entry_offset, *entry)


def test_mixed_snapshot_round_trips_positions_multiplicity_and_fidelity():
    entries, previews = _mixed_preparation()

    with build_presentation_snapshot(entries, previews) as owner:
        reader = owner.borrow_reader()
        assert owner.collection_count == reader.collection_count == len(entries) == 5
        assert owner.color is False
        assert reader.color is False

        for collection_position, (entry, preview) in enumerate(
            zip(entries, previews, strict=True)
        ):
            expected_collection = PresentationSnapshotCollection(
                kind=entry.kind,
                description=entry.description,
                occurrence_extent=entry.occurrence_count,
                focused_preview=format_album_grouping_preview(
                    preview, color=False
                ),
            )
            assert reader.collection(collection_position) == expected_collection
            assert owner.collection(collection_position) == expected_collection

            for occurrence_position, occurrence in enumerate(entry.occurrences):
                expected_row = PresentationSnapshotOccurrenceRow(
                    pathname=occurrence.pathname,
                    searchable_artist_evidence=(
                        occurrence.searchable_artist_evidence
                    ),
                )
                expected_details = format_occurrence_investigation_details(
                    occurrence
                )
                assert (
                    reader.occurrence_row(collection_position, occurrence_position)
                    == expected_row
                )
                assert (
                    owner.occurrence_row(collection_position, occurrence_position)
                    == expected_row
                )
                assert (
                    reader.occurrence_details(
                        collection_position, occurrence_position
                    )
                    == expected_details
                )
                assert (
                    owner.occurrence_details(
                        collection_position, occurrence_position
                    )
                    == expected_details
                )
                assert reader.occurrence(
                    collection_position, occurrence_position
                ) == PresentationSnapshotOccurrence(
                    pathname=expected_row.pathname,
                    searchable_artist_evidence=(
                        expected_row.searchable_artist_evidence
                    ),
                    details=expected_details,
                )

        assert entries[2].outcome is entries[3].outcome
        assert entries[4].outcome is not entries[2].outcome
        assert reader.collection(2) == reader.collection(3) == reader.collection(4)
        assert reader.collection(0) != reader.collection(1)

        shared_entry = entries[2]
        assert [occurrence.pathname for occurrence in shared_entry.occurrences] == [
            "Shared/01.flac",
            "Shared/01.flac",
            "Shared/01.flac",
        ]
        rows = [reader.occurrence_row(2, position) for position in range(3)]
        assert [row.pathname for row in rows] == [
            "Shared/01.flac",
            "Shared/01.flac",
            "Shared/01.flac",
        ]
        assert rows[0] == rows[1]
        assert rows[0] != rows[2]
        assert reader.occurrence_details(2, 0) == reader.occurrence_details(2, 1)
        assert reader.occurrence_details(2, 0) != reader.occurrence_details(2, 2)
        assert reader.occurrence_row(1, 0) != reader.occurrence_row(1, 1)


def test_construction_reuses_prepared_presentations_without_recomputation(
    monkeypatch,
):
    entries, previews = _mixed_preparation()

    def fail_recomputation(*args, **kwargs):
        raise AssertionError("snapshot recomputed prepared presentation evidence")

    for target in (
        "afyna.album_candidate_artist_evidence."
        "summarize_album_candidate_artist_evidence",
        "afyna.investigation.preview.summarize_album_candidate_artist_evidence",
        "afyna.investigation.occurrence."
        "prepare_occurrence_investigation_presentation",
        "afyna.investigation.collection."
        "prepare_occurrence_investigation_presentation",
        "afyna.investigation.preview.prepare_album_grouping_preview",
        "afyna.investigation.preview.prepare_album_grouping_previews",
    ):
        monkeypatch.setattr(target, fail_recomputation)
    for name in (
        "prepare_occurrence_investigation_presentation",
        "prepare_album_grouping_preview",
        "prepare_album_grouping_previews",
        "summarize_album_candidate_artist_evidence",
    ):
        if hasattr(snapshot_module, name):
            monkeypatch.setattr(snapshot_module, name, fail_recomputation)

    with build_presentation_snapshot(entries, previews) as owner:
        assert owner.collection(2) == PresentationSnapshotCollection(
            kind=entries[2].kind,
            description=entries[2].description,
            occurrence_extent=entries[2].occurrence_count,
            focused_preview=format_album_grouping_preview(
                previews[2], color=False
            ),
        )

    altered_occurrence = replace(
        entries[0].occurrences[0],
        pathname="Prepared/Independent.flac",
        searchable_artist_evidence="prepared searchable evidence",
    )
    altered_entry = replace(
        entries[0],
        description="Prepared compact description",
        occurrences=(altered_occurrence,),
        occurrence_count=1,
    )
    altered_preview = replace(
        previews[0], entry=altered_entry, title="Prepared Preview Title"
    )
    with build_presentation_snapshot(
        (altered_entry, *entries[1:]), (altered_preview, *previews[1:])
    ) as owner:
        collection = owner.collection(0)
        assert collection.description == "Prepared compact description"
        assert collection.focused_preview.startswith(
            "Proposed: Prepared Preview Title (1)"
        )
        assert owner.occurrence_row(0, 0) == PresentationSnapshotOccurrenceRow(
            pathname="Prepared/Independent.flac",
            searchable_artist_evidence="prepared searchable evidence",
        )
        assert owner.occurrence_details(
            0, 0
        ) == format_occurrence_investigation_details(altered_occurrence)


def test_color_choice_is_applied_once_at_construction():
    entries, previews = _mixed_preparation()

    with build_presentation_snapshot(entries, previews, color=True) as colored:
        reader = colored.borrow_reader()
        assert colored.color is True
        assert reader.color is True
        for collection_position, (entry, preview) in enumerate(
            zip(entries, previews, strict=True)
        ):
            collection = reader.collection(collection_position)
            assert collection.focused_preview == format_album_grouping_preview(
                preview, color=True
            )
            assert "\x1b[" in collection.focused_preview
            assert collection.description == entry.description
            assert "\x1b" not in collection.description
            for occurrence_position, occurrence in enumerate(entry.occurrences):
                assert reader.occurrence_details(
                    collection_position, occurrence_position
                ) == format_occurrence_investigation_details(occurrence)

    with build_presentation_snapshot(entries, previews) as plain:
        reader = plain.borrow_reader()
        assert reader.color is False
        assert reader.collection(0).focused_preview == format_album_grouping_preview(
            previews[0], color=False
        )
        assert "\x1b[" not in reader.collection(0).focused_preview


def test_empty_population_and_zero_occurrence_entries_are_valid():
    with build_presentation_snapshot((), ()) as empty_owner:
        reader = empty_owner.borrow_reader()
        assert empty_owner.collection_count == reader.collection_count == 0
        assert empty_owner.color is False
        assert reader.color is False
        for position in (0, 1, -1):
            with pytest.raises(PresentationSnapshotRequestError):
                reader.collection(position)
            with pytest.raises(PresentationSnapshotRequestError):
                empty_owner.collection(position)
        for collection_position, occurrence_position in (
            (0, 0),
            (-1, 0),
            (0, -1),
        ):
            with pytest.raises(PresentationSnapshotRequestError):
                reader.occurrence_row(collection_position, occurrence_position)
            with pytest.raises(PresentationSnapshotRequestError):
                reader.occurrence_details(
                    collection_position, occurrence_position
                )

    empty_unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Empty Unresolved", ())
    )
    empty_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Empty Proposed", ()), "Track Artist"
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(empty_unresolved, empty_proposal), unplaced=()
    )
    entries, previews = _prepare(result)

    with build_presentation_snapshot(entries, previews) as owner:
        reader = owner.borrow_reader()
        assert owner.collection_count == 2
        for collection_position, (entry, preview) in enumerate(
            zip(entries, previews, strict=True)
        ):
            collection = reader.collection(collection_position)
            assert collection.kind == entry.kind
            assert collection.description == entry.description
            assert collection.occurrence_extent == 0
            assert collection.focused_preview == format_album_grouping_preview(
                preview, color=False
            )
            with pytest.raises(PresentationSnapshotRequestError):
                reader.occurrence_row(collection_position, 0)
            with pytest.raises(PresentationSnapshotRequestError):
                reader.occurrence_details(collection_position, 0)
            with pytest.raises(PresentationSnapshotRequestError):
                reader.occurrence(collection_position, -1)


def test_real_linux_snapshot_is_sealed_against_modification_and_resizing():
    entries, previews = _mixed_preparation()
    owner = build_presentation_snapshot(entries, previews)
    descriptor = owner.descriptor
    try:
        assert os.get_inheritable(descriptor) is False
        seals = fcntl.fcntl(descriptor, fcntl.F_GET_SEALS)
        assert isinstance(seals, int)
        assert seals & snapshot_module._REQUIRED_SEALS == (
            snapshot_module._REQUIRED_SEALS
        )
        size = os.fstat(descriptor).st_size
        assert size > snapshot_module._HEADER_SIZE

        with pytest.raises(OSError) as modification:
            os.pwrite(descriptor, b"!", 0)
        assert modification.value.errno == errno.EPERM

        for target in (0, size + 1):
            with pytest.raises(OSError) as resizing:
                os.ftruncate(descriptor, target)
            assert resizing.value.errno == errno.EPERM

        with pytest.raises(OSError) as resealing:
            fcntl.fcntl(
                descriptor, fcntl.F_ADD_SEALS, fcntl.F_SEAL_FUTURE_WRITE
            )
        assert resealing.value.errno == errno.EPERM

        borrowed_reader = PresentationSnapshotReader.from_descriptor(descriptor)
        assert borrowed_reader.collection(0).kind == "proposal"
    finally:
        owner.close()
    with pytest.raises(OSError):
        os.fstat(descriptor)


def test_owner_cleanup_rejects_stale_access_and_handles_reused_descriptors(
    monkeypatch,
):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)
    owner = build_presentation_snapshot(entries, previews)
    owner_descriptor = created[-1]
    borrowed_reader = owner.borrow_reader()

    owner.close()
    owner.close()
    with pytest.raises(OSError):
        os.fstat(owner_descriptor)
    with pytest.raises(PresentationSnapshotClosedError):
        borrowed_reader.collection(0)
    with pytest.raises(PresentationSnapshotClosedError):
        borrowed_reader.collection_count
    with pytest.raises(PresentationSnapshotClosedError):
        owner.descriptor

    replacement = os.open(os.devnull, os.O_RDONLY)
    try:
        if replacement != owner_descriptor:
            os.dup2(replacement, owner_descriptor)
            os.close(replacement)
            replacement = owner_descriptor
        os.fstat(owner_descriptor)
        with pytest.raises(PresentationSnapshotClosedError):
            owner.collection(0)
        with pytest.raises(PresentationSnapshotClosedError):
            owner.borrow_reader()
        with pytest.raises(PresentationSnapshotClosedError):
            owner.descriptor
    finally:
        os.close(replacement)


def test_owner_context_cleanup_and_borrowed_lifetime_semantics(monkeypatch):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)

    owner = build_presentation_snapshot(entries, previews)
    owner_descriptor = created[-1]
    assert os.get_inheritable(owner_descriptor) is False
    with owner:
        assert owner.collection_count == len(entries)
    with pytest.raises(OSError):
        os.fstat(owner_descriptor)

    owner = build_presentation_snapshot(entries, previews)
    owner_descriptor = created[-1]
    with pytest.raises(RuntimeError, match="body failure"):
        with owner:
            raise RuntimeError("body failure")
    with pytest.raises(OSError):
        os.fstat(owner_descriptor)

    owner = build_presentation_snapshot(entries, previews)
    owner_descriptor = created[-1]
    with pytest.raises(KeyboardInterrupt):
        with owner:
            raise KeyboardInterrupt
    with pytest.raises(OSError):
        os.fstat(owner_descriptor)

    owner = build_presentation_snapshot(entries, previews)
    borrowed_reader = owner.borrow_reader()
    duplicate = os.dup(owner.descriptor)
    try:
        assert os.get_inheritable(duplicate) is False
        independent_reader = PresentationSnapshotReader.from_descriptor(duplicate)
        owner.close()
        with pytest.raises(PresentationSnapshotClosedError):
            borrowed_reader.collection(0)
        with pytest.raises(PresentationSnapshotClosedError):
            owner.collection(0)
        with pytest.raises(PresentationSnapshotClosedError):
            owner.descriptor
        assert independent_reader.collection(0) == (
            PresentationSnapshotCollection(
                kind=entries[0].kind,
                description=entries[0].description,
                occurrence_extent=entries[0].occurrence_count,
                focused_preview=format_album_grouping_preview(
                    previews[0], color=False
                ),
            )
        )
        os.close(duplicate)
        duplicate = -1
        with pytest.raises(PresentationSnapshotAccessError):
            independent_reader.collection(0)
    finally:
        if duplicate >= 0:
            os.close(duplicate)
        owner.close()


def test_context_cleanup_failure_preserves_primary_failure(monkeypatch):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)
    owner = build_presentation_snapshot(entries, previews)
    owner_descriptor = created[-1]
    real_close = os.close
    close_attempts: list[int] = []

    def failing_close(descriptor: int) -> None:
        close_attempts.append(descriptor)
        if descriptor == owner_descriptor:
            raise OSError(errno.EIO, "simulated close failure")
        real_close(descriptor)

    monkeypatch.setattr(snapshot_module.os, "close", failing_close)
    try:
        with pytest.raises(RuntimeError, match="primary body failure"):
            with owner:
                raise RuntimeError("primary body failure")
        assert owner_descriptor in close_attempts
        os.fstat(owner_descriptor)
    finally:
        monkeypatch.setattr(snapshot_module.os, "close", real_close)
        real_close(owner_descriptor)

    owner = build_presentation_snapshot(entries, previews)
    owner_descriptor = created[-1]
    ordinary_close_attempts: list[int] = []

    def failing_ordinary_close(descriptor: int) -> None:
        ordinary_close_attempts.append(descriptor)
        if descriptor == owner_descriptor:
            raise OSError(errno.EIO, "simulated ordinary close failure")
        real_close(descriptor)

    monkeypatch.setattr(snapshot_module.os, "close", failing_ordinary_close)
    try:
        with pytest.raises(OSError, match="simulated ordinary close failure"):
            with owner:
                pass
        assert owner_descriptor in ordinary_close_attempts
    finally:
        monkeypatch.setattr(snapshot_module.os, "close", real_close)
        real_close(owner_descriptor)


def test_readers_do_not_share_cursor_state():
    entries, previews = _mixed_preparation()
    owner = build_presentation_snapshot(entries, previews)
    try:
        descriptor = owner.descriptor
        first = PresentationSnapshotReader.from_descriptor(descriptor)
        second = PresentationSnapshotReader.from_descriptor(descriptor)
        assert os.lseek(descriptor, 0, os.SEEK_CUR) == 0
        assert first.collection(1) == second.collection(1)
        assert first.occurrence_row(1, 0) == second.occurrence_row(1, 0)
        assert (
            second.occurrence_details(1, 1)
            == first.occurrence_details(1, 1)
        )
        assert os.lseek(descriptor, 0, os.SEEK_CUR) == 0
    finally:
        owner.close()


def test_positional_reads_are_bounded_without_decoding_unrequested_details(
    monkeypatch,
):
    entries, previews = _bounded_preparation()
    owner = build_presentation_snapshot(entries, previews)
    try:
        file_size = os.fstat(owner.descriptor).st_size
        assert file_size > 100_000
        reader = owner.borrow_reader()

        with _record_preads(monkeypatch) as reads:
            small = reader.collection(5)
        small_ranges = list(reads)
        assert small == PresentationSnapshotCollection(
            kind=entries[5].kind,
            description=entries[5].description,
            occurrence_extent=entries[5].occurrence_count,
            focused_preview=format_album_grouping_preview(
                previews[5], color=False
            ),
        )
        small_bytes = sum(length for _, length in small_ranges)
        assert small_bytes < 1024
        assert small_bytes < file_size // 50

        with _record_preads(monkeypatch) as reads:
            details = reader.occurrence_details(1, 0)
        detail_ranges = list(reads)
        detail_bytes = len(details.encode("utf-8"))
        assert details == format_occurrence_investigation_details(
            entries[1].occurrences[0]
        )
        assert detail_bytes > 5000
        detail_reads = [
            span for span in detail_ranges if span[1] == detail_bytes
        ]
        assert len(detail_reads) == 1
        detail_offset, detail_length = detail_reads[0]
        assert sum(length for _, length in detail_ranges) < detail_bytes + 512

        with _record_preads(monkeypatch) as reads:
            row = reader.occurrence_row(1, 0)
        row_ranges = list(reads)
        occurrence = entries[1].occurrences[0]
        assert row == PresentationSnapshotOccurrenceRow(
            pathname=occurrence.pathname,
            searchable_artist_evidence=(
                occurrence.searchable_artist_evidence
            ),
        )
        row_bytes = sum(length for _, length in row_ranges)
        assert row_bytes < 1024
        assert row_bytes * 5 < detail_bytes
        for offset, length in row_ranges:
            assert not (
                offset < detail_offset + detail_length
                and detail_offset < offset + length
            )
    finally:
        owner.close()


def test_construction_rejects_unusable_and_mismatched_prepared_data(
    monkeypatch,
):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)

    with pytest.raises(PresentationSnapshotConstructionError, match="same length"):
        build_presentation_snapshot(entries, previews[:-1])

    bad_entry = replace(entries[0], description="")
    bad_preview = replace(previews[0], entry=bad_entry)
    with pytest.raises(
        PresentationSnapshotConstructionError, match="compact description"
    ):
        build_presentation_snapshot(
            (bad_entry, *entries[1:]), (bad_preview, *previews[1:])
        )
    with pytest.raises(OSError):
        os.fstat(created[-1])

    bad_occurrence = replace(entries[0].occurrences[0], pathname="")
    bad_entry = replace(entries[0], occurrences=(bad_occurrence,))
    bad_preview = replace(previews[0], entry=bad_entry)
    with pytest.raises(PresentationSnapshotConstructionError, match="pathname"):
        build_presentation_snapshot(
            (bad_entry, *entries[1:]), (bad_preview, *previews[1:])
        )
    with pytest.raises(OSError):
        os.fstat(created[-1])

    with pytest.raises(PresentationSnapshotConstructionError, match="correspond"):
        build_presentation_snapshot(
            entries, (previews[1], previews[0], *previews[2:])
        )
    with pytest.raises(OSError):
        os.fstat(created[-1])


def test_construction_failures_close_descriptor_and_preserve_cause(monkeypatch):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)
    original_pwrite = os.pwrite

    def failing_pwrite(
        descriptor: int, data: memoryview, offset: int
    ) -> int:
        if created and descriptor == created[-1]:
            raise OSError(errno.ENOSPC, "simulated snapshot write failure")
        return original_pwrite(descriptor, data, offset)

    monkeypatch.setattr(snapshot_module.os, "pwrite", failing_pwrite)
    with pytest.raises(PresentationSnapshotConstructionError) as failure:
        build_presentation_snapshot(entries, previews)
    assert isinstance(failure.value.__cause__, OSError)
    assert failure.value.__cause__.errno == errno.ENOSPC
    with pytest.raises(OSError):
        os.fstat(created[-1])


def test_construction_interruption_releases_descriptor(monkeypatch):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)
    real_pwrite = os.pwrite

    def interrupting_pwrite(
        descriptor: int, data: memoryview, offset: int
    ) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(snapshot_module.os, "pwrite", interrupting_pwrite)
    with pytest.raises(KeyboardInterrupt):
        build_presentation_snapshot(entries, previews)
    with pytest.raises(OSError):
        os.fstat(created[-1])
    monkeypatch.setattr(snapshot_module.os, "pwrite", real_pwrite)


def test_construction_interruption_cleanup_preserves_primary_failure(monkeypatch):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)
    real_pwrite = os.pwrite
    real_close = os.close
    close_attempts: list[int] = []

    def interrupting_pwrite(
        descriptor: int, data: memoryview, offset: int
    ) -> int:
        raise KeyboardInterrupt

    def failing_close(descriptor: int) -> None:
        close_attempts.append(descriptor)
        if created and descriptor == created[-1]:
            raise OSError(errno.EIO, "simulated cleanup close failure")
        real_close(descriptor)

    monkeypatch.setattr(snapshot_module.os, "pwrite", interrupting_pwrite)
    monkeypatch.setattr(snapshot_module.os, "close", failing_close)
    try:
        with pytest.raises(KeyboardInterrupt):
            build_presentation_snapshot(entries, previews)
        assert created[-1] in close_attempts
        os.fstat(created[-1])
    finally:
        monkeypatch.setattr(snapshot_module.os, "pwrite", real_pwrite)
        monkeypatch.setattr(snapshot_module.os, "close", real_close)
        real_close(created[-1])


def test_construction_requires_and_verifies_all_required_seals(monkeypatch):
    entries, previews = _mixed_preparation()
    created = _record_created_descriptors(monkeypatch)
    original_fcntl = fcntl.fcntl

    def failing_add_seals(
        descriptor: int, operation: int, argument: int = 0
    ) -> int:
        if (
            operation == fcntl.F_ADD_SEALS
            and created
            and descriptor == created[-1]
        ):
            raise OSError(errno.EPERM, "simulated seal failure")
        return original_fcntl(descriptor, operation, argument)

    monkeypatch.setattr(snapshot_module.fcntl, "fcntl", failing_add_seals)
    with pytest.raises(PresentationSnapshotConstructionError) as failure:
        build_presentation_snapshot(entries, previews)
    assert isinstance(failure.value.__cause__, OSError)
    assert failure.value.__cause__.errno == errno.EPERM
    with pytest.raises(OSError):
        os.fstat(created[-1])

    monkeypatch.setattr(snapshot_module.fcntl, "fcntl", original_fcntl)

    def missing_write_seal(
        descriptor: int, operation: int, argument: int = 0
    ) -> int:
        result = original_fcntl(descriptor, operation, argument)
        if (
            operation == fcntl.F_GET_SEALS
            and created
            and descriptor == created[-1]
        ):
            return result & ~fcntl.F_SEAL_WRITE
        return result

    monkeypatch.setattr(snapshot_module.fcntl, "fcntl", missing_write_seal)
    with pytest.raises(
        PresentationSnapshotConstructionError, match="lacks required seals"
    ):
        build_presentation_snapshot(entries, previews)
    with pytest.raises(OSError):
        os.fstat(created[-1])


@pytest.mark.parametrize("position", [-1, -2, 5, 6, True, 1.0, None, "0"])
def test_invalid_collection_positions_are_rejected(position):
    entries, previews = _mixed_preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        reader = owner.borrow_reader()
        with pytest.raises(PresentationSnapshotRequestError) as error:
            reader.collection(cast(int, position))
        assert "collection" in str(error.value)


@pytest.mark.parametrize(
    ("collection_position", "occurrence_position"),
    [
        (-1, 0),
        (5, 0),
        (0, -1),
        (0, 1),
        (0, True),
        (True, 0),
        (0, None),
        ("0", 0),
    ],
)
def test_invalid_occurrence_positions_are_rejected(
    collection_position, occurrence_position
):
    entries, previews = _mixed_preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        reader = owner.borrow_reader()
        for lookup in (
            reader.occurrence_row,
            reader.occurrence_details,
            reader.occurrence,
        ):
            with pytest.raises(PresentationSnapshotRequestError):
                lookup(
                    cast(int, collection_position),
                    cast(int, occurrence_position),
                )


def test_reader_rejects_invalid_incomplete_and_unusable_sealed_data():
    entries, previews = _single_occurrence_preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        raw = bytearray(_snapshot_bytes(owner))

    bad_magic = bytearray(raw)
    bad_magic[0] ^= 0xFF
    with _sealed_blob(bytes(bad_magic)) as descriptor:
        with pytest.raises(PresentationSnapshotAccessError, match="unrecognized"):
            PresentationSnapshotReader.from_descriptor(descriptor)

    with _sealed_blob(bytes(raw[:-1])) as descriptor:
        with pytest.raises(PresentationSnapshotAccessError, match="size"):
            PresentationSnapshotReader.from_descriptor(descriptor)

    bad_directory = bytearray(raw)
    header = _header_fields(bad_directory)
    header[4] = len(bad_directory)
    _pack_header(bad_directory, header)
    with _sealed_blob(bytes(bad_directory)) as descriptor:
        with pytest.raises(PresentationSnapshotAccessError, match="directory"):
            PresentationSnapshotReader.from_descriptor(descriptor)

    with _sealed_blob(bytes(raw), seal=False) as descriptor:
        with pytest.raises(PresentationSnapshotAccessError, match="seals"):
            PresentationSnapshotReader.from_descriptor(descriptor)

    bad_record = bytearray(raw)
    header = _header_fields(bad_record)
    directory_offset = header[4]
    _, record_length = (
        snapshot_module._COLLECTION_DIRECTORY_ENTRY_STRUCT.unpack_from(
            bad_record, directory_offset
        )
    )
    snapshot_module._COLLECTION_DIRECTORY_ENTRY_STRUCT.pack_into(
        bad_record, directory_offset, len(bad_record), record_length
    )
    with _sealed_blob(bytes(bad_record)) as descriptor:
        reader = PresentationSnapshotReader.from_descriptor(descriptor)
        with pytest.raises(PresentationSnapshotAccessError, match="record addressing"):
            reader.collection(0)

    bad_kind = bytearray(raw)
    record_offset, prefix = _collection_prefix(bad_kind)
    prefix[0] = 99
    _pack_collection_prefix(bad_kind, record_offset, prefix)
    with _sealed_blob(bytes(bad_kind)) as descriptor:
        reader = PresentationSnapshotReader.from_descriptor(descriptor)
        with pytest.raises(PresentationSnapshotAccessError, match="outcome kind"):
            reader.collection(0)

    bad_description = bytearray(raw)
    record_offset, prefix = _collection_prefix(bad_description)
    prefix[3] = 0
    _pack_collection_prefix(bad_description, record_offset, prefix)
    with _sealed_blob(bytes(bad_description)) as descriptor:
        reader = PresentationSnapshotReader.from_descriptor(descriptor)
        with pytest.raises(
            PresentationSnapshotAccessError, match="compact description"
        ):
            reader.collection(0)

    bad_details = bytearray(raw)
    entry_offset, entry = _occurrence_entry(bad_details)
    entry[5] = 0
    _pack_occurrence_entry(bad_details, entry_offset, entry)
    with _sealed_blob(bytes(bad_details)) as descriptor:
        reader = PresentationSnapshotReader.from_descriptor(descriptor)
        with pytest.raises(PresentationSnapshotAccessError, match="details"):
            reader.occurrence_details(0, 0)


def test_snapshot_access_failures_are_observable():
    entries, previews = _single_occurrence_preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        borrowed = os.dup(owner.descriptor)
        try:
            reader = PresentationSnapshotReader.from_descriptor(borrowed)
            os.close(borrowed)
            borrowed = -1
            with pytest.raises(
                PresentationSnapshotAccessError, match="no longer usable"
            ):
                reader.collection(0)
            with pytest.raises(
                PresentationSnapshotAccessError, match="no longer usable"
            ):
                reader.collection_count
            with pytest.raises(
                PresentationSnapshotAccessError, match="no longer usable"
            ):
                reader.color
        finally:
            if borrowed >= 0:
                os.close(borrowed)

    probe = os.open(os.devnull, os.O_RDONLY)
    os.close(probe)
    with pytest.raises(PresentationSnapshotAccessError, match="inspect"):
        PresentationSnapshotReader.from_descriptor(probe)

    for descriptor in (
        -1,
        True,
        "3",
        None,
        2**31,
        2**63,
        10**100,
    ):
        with pytest.raises(PresentationSnapshotRequestError):
            PresentationSnapshotReader.from_descriptor(cast(int, descriptor))


def test_borrowed_reader_rejects_reused_descriptor_identity(monkeypatch):
    entries, previews = _single_occurrence_preparation()
    other_occurrence = _characterization(
        "/incoming/Other/01.flac",
        title="Other",
        album_artists=("Other Artist",),
    )
    other_entries, other_previews = _prepare(
        AlbumGroupingProposalResult(
            candidate_outcomes=(
                AlbumCandidateWithoutProposal(
                    ExactTitleAlbumCandidate("Other", (other_occurrence,))
                ),
            ),
            unplaced=(),
        )
    )
    created = _record_created_descriptors(monkeypatch)
    first_owner = build_presentation_snapshot(entries, previews)
    borrowed = os.dup(first_owner.descriptor)
    reader = PresentationSnapshotReader.from_descriptor(borrowed)
    second_owner = build_presentation_snapshot(other_entries, other_previews)
    second_descriptor = created[-1]
    try:
        os.close(borrowed)
        os.dup2(second_descriptor, borrowed)
        with pytest.raises(
            PresentationSnapshotAccessError, match="same sealed snapshot"
        ):
            reader.collection(0)
        with pytest.raises(
            PresentationSnapshotAccessError, match="same sealed snapshot"
        ):
            reader.collection_count
        with pytest.raises(
            PresentationSnapshotAccessError, match="same sealed snapshot"
        ):
            reader.color
    finally:
        os.close(borrowed)
        second_owner.close()
        first_owner.close()


_CHILD_READER_SCRIPT = r"""
import json
import os
import sys
from afyna.investigation._presentation_snapshot import PresentationSnapshotReader

descriptor = int(sys.argv[1])
collection_position = int(sys.argv[2])
occurrence_position = int(sys.argv[3])
if len(sys.argv) > 4 and sys.argv[4] == "wait":
    sys.stdin.buffer.read(1)
reader = PresentationSnapshotReader.from_descriptor(descriptor)
collection = reader.collection(collection_position)
row = reader.occurrence_row(collection_position, occurrence_position)
details = reader.occurrence_details(collection_position, occurrence_position)
occurrence = reader.occurrence(collection_position, occurrence_position)
inherited = []
for name in os.listdir("/proc/self/fd"):
    try:
        target = os.readlink("/proc/self/fd/" + name)
    except OSError:
        continue
    if "afyna-investigation-presentation-snapshot" in target:
        inherited.append(int(name))
print(json.dumps({
    "collection": {
        "kind": collection.kind,
        "description": collection.description,
        "occurrence_extent": collection.occurrence_extent,
        "focused_preview": collection.focused_preview,
    },
    "row": {
        "pathname": row.pathname,
        "searchable": row.searchable_artist_evidence,
    },
    "details": details,
    "occurrence": {
        "pathname": occurrence.pathname,
        "searchable": occurrence.searchable_artist_evidence,
        "details": occurrence.details,
    },
    "inherited": sorted(inherited),
    "color": reader.color,
    "collection_count": reader.collection_count,
}))
"""

_CHILD_UNRELATED_ACCESS_SCRIPT = r"""
import json
import os
import sys
from afyna.investigation._presentation_snapshot import (
    PresentationSnapshotAccessError,
    PresentationSnapshotReader,
)

descriptor = int(sys.argv[1])
inherited = []
for name in os.listdir("/proc/self/fd"):
    try:
        target = os.readlink("/proc/self/fd/" + name)
    except OSError:
        continue
    if "afyna-investigation-presentation-snapshot" in target:
        inherited.append(int(name))
rejected = False
try:
    PresentationSnapshotReader.from_descriptor(descriptor)
except PresentationSnapshotAccessError:
    rejected = True
print(json.dumps({"inherited": sorted(inherited), "rejected": rejected}))
"""

_ISOLATION_SCRIPT = r"""
import json
import sys
import afyna.investigation
import afyna.investigation.collection
import afyna.investigation.occurrence
import afyna.investigation.preview
import afyna.album_grouping_report
import afyna.album_grouping_selection
import afyna.selected_album_grouping_report

pure = {
    "snapshot_loaded": any("_presentation_snapshot" in name for name in sys.modules),
    "fcntl_loaded": "fcntl" in sys.modules,
    "subprocess_loaded": "subprocess" in sys.modules,
    "picker_loaded": any("album_grouping_picker" in name for name in sys.modules),
}
import afyna.investigation._presentation_snapshot
snapshot = {
    "fcntl_loaded": "fcntl" in sys.modules,
    "subprocess_loaded": "subprocess" in sys.modules,
    "picker_loaded": any("album_grouping_picker" in name for name in sys.modules),
}
print(json.dumps({"pure": pure, "snapshot": snapshot}))
"""


def _expected_child_reader_payload(
    owner: PresentationSnapshot,
    collection_position: int,
    occurrence_position: int,
    *,
    inherited: list[int],
    collection_count: int,
):
    collection = owner.collection(collection_position)
    row = owner.occurrence_row(collection_position, occurrence_position)
    details = owner.occurrence_details(collection_position, occurrence_position)
    occurrence = owner.occurrence(collection_position, occurrence_position)
    return {
        "collection": {
            "kind": collection.kind,
            "description": collection.description,
            "occurrence_extent": collection.occurrence_extent,
            "focused_preview": collection.focused_preview,
        },
        "row": {
            "pathname": row.pathname,
            "searchable": row.searchable_artist_evidence,
        },
        "details": details,
        "occurrence": {
            "pathname": occurrence.pathname,
            "searchable": occurrence.searchable_artist_evidence,
            "details": occurrence.details,
        },
        "inherited": inherited,
        "color": owner.color,
        "collection_count": collection_count,
    }


def test_explicit_child_handoff_recovers_presentation_independently(monkeypatch):
    entries, previews = _mixed_preparation()
    owner = build_presentation_snapshot(entries, previews)
    descriptor = owner.descriptor
    collection_position, occurrence_position = 1, 1
    expected = _expected_child_reader_payload(
        owner,
        collection_position,
        occurrence_position,
        inherited=[descriptor],
        collection_count=len(entries),
    )
    set_inheritable_calls: list[tuple[int, bool]] = []
    original_set_inheritable = os.set_inheritable

    def record_set_inheritable(fd: int, inheritable: bool) -> None:
        set_inheritable_calls.append((fd, inheritable))
        original_set_inheritable(fd, inheritable)

    monkeypatch.setattr(
        snapshot_module.os, "set_inheritable", record_set_inheritable
    )
    try:
        assert os.get_inheritable(descriptor) is False
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                _CHILD_READER_SCRIPT,
                str(descriptor),
                str(collection_position),
                str(occurrence_position),
            ],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            close_fds=True,
            pass_fds=(descriptor,),
            timeout=30,
        )
        assert os.get_inheritable(descriptor) is False
        assert all(fd != descriptor for fd, _ in set_inheritable_calls)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == expected
        assert owner.descriptor == descriptor
    finally:
        owner.close()


def test_unrelated_child_isolation_and_inherited_copy_lifetime():
    entries, previews = _mixed_preparation()
    owner = build_presentation_snapshot(entries, previews)
    descriptor = owner.descriptor
    collection_position, occurrence_position = 1, 1
    expected = _expected_child_reader_payload(
        owner,
        collection_position,
        occurrence_position,
        inherited=[descriptor],
        collection_count=len(entries),
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CHILD_READER_SCRIPT,
            str(descriptor),
            str(collection_position),
            str(occurrence_position),
            "wait",
        ],
        cwd=_REPO_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        close_fds=True,
        pass_fds=(descriptor,),
    )
    try:
        assert os.get_inheritable(descriptor) is False
        unrelated = subprocess.run(
            [
                sys.executable,
                "-c",
                _CHILD_UNRELATED_ACCESS_SCRIPT,
                str(descriptor),
            ],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            close_fds=False,
            timeout=30,
        )
        assert unrelated.returncode == 0, unrelated.stderr
        assert json.loads(unrelated.stdout) == {
            "inherited": [],
            "rejected": True,
        }
        assert os.get_inheritable(descriptor) is False
        owner.close()
        stdout, stderr = process.communicate(input="go", timeout=30)
        assert process.returncode == 0, stderr
        assert json.loads(stdout) == expected
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)
        owner.close()


def test_pure_and_noninteractive_capabilities_stay_isolated():
    result = subprocess.run(
        [sys.executable, "-c", _ISOLATION_SCRIPT],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "pure": {
            "snapshot_loaded": False,
            "fcntl_loaded": False,
            "subprocess_loaded": False,
            "picker_loaded": False,
        },
        "snapshot": {
            "fcntl_loaded": True,
            "subprocess_loaded": False,
            "picker_loaded": False,
        },
    }
