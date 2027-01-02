# SPDX-License-Identifier: MPL-2.0

"""Sealed Linux presentation snapshot transport for investigation.

This module is the Linux-specific boundary for temporary presentation
transport. It consumes prepared investigation entries and occurrences and
publishes one immutable anonymous memory descriptor to explicit readers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import errno
import fcntl
import os
import struct
from types import TracebackType
from typing import Literal

from .collection import PreparedAlbumGroupingInvestigation
from .occurrence import (
    OccurrenceInvestigationPresentation,
    format_occurrence_investigation_details,
)
from .preview import PreparedAlbumGroupingPreview, format_album_grouping_preview

_MEMFD_NAME = "afyna-investigation-presentation-snapshot"
_MAGIC = b"AFYNSNP\0"
_VERSION = 1
_FLAG_COLOR = 1
_MAX_DESCRIPTOR = (1 << 31) - 1
_KIND_CODES: dict[Literal["proposal", "unresolved"], int] = {
    "proposal": 0,
    "unresolved": 1,
}
_KINDS_BY_CODE: dict[int, Literal["proposal", "unresolved"]] = {
    0: "proposal",
    1: "unresolved",
}

# Header: magic, version, flags, collection count, directory offset, file size.
_HEADER_STRUCT = struct.Struct("<8sHHQQQ")
_HEADER_SIZE = _HEADER_STRUCT.size

# Collection directory entry: record offset, record length.
_COLLECTION_DIRECTORY_ENTRY_STRUCT = struct.Struct("<QQ")
_COLLECTION_DIRECTORY_ENTRY_SIZE = _COLLECTION_DIRECTORY_ENTRY_STRUCT.size

# Collection record prefix: kind, occurrence extent, description address,
# focused preview address, occurrence directory offset.
_COLLECTION_PREFIX_STRUCT = struct.Struct("<B7xQQQQQQ")
_COLLECTION_PREFIX_SIZE = _COLLECTION_PREFIX_STRUCT.size

# Occurrence directory entry: pathname address, searchable evidence address,
# detailed presentation address.
_OCCURRENCE_ENTRY_STRUCT = struct.Struct("<QQQQQQ")
_OCCURRENCE_ENTRY_SIZE = _OCCURRENCE_ENTRY_STRUCT.size

_REQUIRED_SEALS = (
    fcntl.F_SEAL_WRITE
    | fcntl.F_SEAL_GROW
    | fcntl.F_SEAL_SHRINK
    | fcntl.F_SEAL_SEAL
)


class PresentationSnapshotError(Exception):
    """Base class for presentation snapshot failures."""


class PresentationSnapshotConstructionError(PresentationSnapshotError):
    """A complete sealed presentation snapshot could not be constructed."""


class PresentationSnapshotRequestError(PresentationSnapshotError, ValueError):
    """A requested snapshot position or descriptor is invalid."""


class PresentationSnapshotAccessError(PresentationSnapshotError):
    """Sealed presentation data could not be located or decoded."""


class PresentationSnapshotClosedError(PresentationSnapshotAccessError):
    """An owner or borrowed reader no longer has a live snapshot descriptor."""


@dataclass(frozen=True)
class PresentationSnapshotCollection:
    """Complete collection presentation stored at one collection position."""

    kind: Literal["proposal", "unresolved"]
    description: str
    occurrence_extent: int
    focused_preview: str


@dataclass(frozen=True)
class PresentationSnapshotOccurrenceRow:
    """Bounded occurrence-row evidence without detailed metadata blocks."""

    pathname: str
    searchable_artist_evidence: str


@dataclass(frozen=True)
class PresentationSnapshotOccurrence:
    """Complete occurrence presentation stored at one occurrence position."""

    pathname: str
    searchable_artist_evidence: str
    details: str


@dataclass(frozen=True)
class _SnapshotHeader:
    color: bool
    collection_count: int
    collection_directory_offset: int
    file_size: int


@dataclass(frozen=True)
class _CollectionRecord:
    position: int
    record_offset: int
    record_length: int
    kind: Literal["proposal", "unresolved"]
    occurrence_extent: int
    description_offset: int
    description_length: int
    focused_preview_offset: int
    focused_preview_length: int
    occurrence_directory_offset: int


@dataclass(frozen=True)
class _OccurrenceAddress:
    pathname_offset: int
    pathname_length: int
    searchable_offset: int
    searchable_length: int
    details_offset: int
    details_length: int


def _close_quietly(descriptor: int) -> None:
    if descriptor < 0:
        return
    try:
        os.close(descriptor)
    except BaseException:
        # cleanup must not replace the primary failure or interruption
        pass


def _encode_required_text(value: str, *, field: str) -> bytes:
    if not isinstance(value, str):
        raise PresentationSnapshotConstructionError(
            f"{field} must be text, got {type(value).__name__}"
        )
    if not value:
        raise PresentationSnapshotConstructionError(f"{field} must not be empty")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PresentationSnapshotConstructionError(
            f"{field} cannot be encoded as UTF-8"
        ) from exc
    if b"\x00" in encoded:
        raise PresentationSnapshotConstructionError(
            f"{field} contains an unusable NUL character"
        )
    return encoded


def _pwrite_exact(descriptor: int, data: bytes | memoryview, offset: int) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        count = os.pwrite(descriptor, view[written:], offset + written)
        if count <= 0:
            raise OSError(errno.EIO, "short write to presentation snapshot")
        written += count


def _pread_exact(
    descriptor: int, offset: int, length: int, *, context: str
) -> bytes:
    if offset < 0 or length < 0:
        raise PresentationSnapshotAccessError(
            f"{context}: invalid snapshot address {offset}+{length}"
        )
    if length == 0:
        return b""
    chunks: list[bytes] = []
    position = offset
    remaining = length
    while remaining:
        try:
            chunk = os.pread(descriptor, remaining, position)
        except OSError as exc:
            raise PresentationSnapshotAccessError(
                f"{context}: unable to read sealed snapshot data: {exc}"
            ) from exc
        if not chunk:
            raise PresentationSnapshotAccessError(
                f"{context}: incomplete sealed snapshot data at offset {position}"
            )
        chunks.append(chunk)
        position += len(chunk)
        remaining -= len(chunk)
    if len(chunks) == 1:
        return chunks[0]
    return b"".join(chunks)


def _decode_required_text(raw: bytes, *, field: str) -> str:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PresentationSnapshotAccessError(
            f"{field} is not valid UTF-8"
        ) from exc
    if not text:
        raise PresentationSnapshotAccessError(f"{field} has no usable data")
    if "\x00" in text:
        raise PresentationSnapshotAccessError(
            f"{field} contains an unusable NUL character"
        )
    return text


def _apply_and_verify_seals(descriptor: int) -> None:
    try:
        fcntl.fcntl(descriptor, fcntl.F_ADD_SEALS, _REQUIRED_SEALS)
        seals = fcntl.fcntl(descriptor, fcntl.F_GET_SEALS)
    except OSError as exc:
        raise PresentationSnapshotConstructionError(
            f"unable to seal presentation snapshot descriptor: {exc}"
        ) from exc
    if not isinstance(seals, int) or (seals & _REQUIRED_SEALS) != _REQUIRED_SEALS:
        raise PresentationSnapshotConstructionError(
            f"presentation snapshot descriptor lacks required seals: {seals!r}"
        )


def _require_required_seals(descriptor: int) -> None:
    try:
        seals = fcntl.fcntl(descriptor, fcntl.F_GET_SEALS)
    except OSError as exc:
        raise PresentationSnapshotAccessError(
            f"presentation snapshot descriptor does not support sealing: {exc}"
        ) from exc
    if not isinstance(seals, int) or (seals & _REQUIRED_SEALS) != _REQUIRED_SEALS:
        raise PresentationSnapshotAccessError(
            f"presentation snapshot descriptor lacks required seals: {seals!r}"
        )


def _descriptor_identity(descriptor: int) -> tuple[int, int]:
    try:
        status = os.fstat(descriptor)
    except (OSError, OverflowError) as exc:
        raise PresentationSnapshotAccessError(
            "unable to inspect presentation snapshot descriptor"
        ) from exc
    return status.st_dev, status.st_ino


def _load_header(descriptor: int) -> _SnapshotHeader:
    try:
        status = os.fstat(descriptor)
    except (OSError, OverflowError) as exc:
        raise PresentationSnapshotAccessError(
            "unable to inspect presentation snapshot descriptor"
        ) from exc
    raw = _pread_exact(
        descriptor, 0, _HEADER_SIZE, context="presentation snapshot header"
    )
    magic, version, flags, collection_count, directory_offset, file_size = (
        _HEADER_STRUCT.unpack(raw)
    )
    if magic != _MAGIC:
        raise PresentationSnapshotAccessError(
            "unrecognized presentation snapshot header"
        )
    if version != _VERSION:
        raise PresentationSnapshotAccessError(
            f"unsupported presentation snapshot version {version}"
        )
    if flags & ~_FLAG_COLOR:
        raise PresentationSnapshotAccessError(
            f"unrecognized presentation snapshot flags 0x{flags:x}"
        )
    if file_size < _HEADER_SIZE:
        raise PresentationSnapshotAccessError(
            f"presentation snapshot extent {file_size} is smaller than its header"
        )
    if status.st_size != file_size:
        raise PresentationSnapshotAccessError(
            "presentation snapshot extent does not match its declared file size: "
            f"descriptor has {status.st_size} bytes, header declares {file_size}"
        )
    directory_size = collection_count * _COLLECTION_DIRECTORY_ENTRY_SIZE
    if (
        directory_offset < _HEADER_SIZE
        or directory_offset > file_size
        or directory_size > file_size - directory_offset
    ):
        raise PresentationSnapshotAccessError(
            "presentation snapshot collection directory lies outside the snapshot extent"
        )
    _require_required_seals(descriptor)
    return _SnapshotHeader(
        color=bool(flags & _FLAG_COLOR),
        collection_count=collection_count,
        collection_directory_offset=directory_offset,
        file_size=file_size,
    )


class _SnapshotWriter:
    __slots__ = ("_descriptor", "_offset")

    def __init__(self, descriptor: int) -> None:
        self._descriptor = descriptor
        self._offset = _HEADER_SIZE

    @property
    def offset(self) -> int:
        return self._offset

    def reserve(self, size: int) -> int:
        offset = self._offset
        self._offset += size
        return offset

    def write_bytes(self, data: bytes) -> tuple[int, int]:
        offset = self._offset
        _pwrite_exact(self._descriptor, data, offset)
        self._offset += len(data)
        return offset, len(data)

    def write_text(self, value: str, *, field: str) -> tuple[int, int]:
        return self.write_bytes(_encode_required_text(value, field=field))

    def patch_bytes(self, data: bytes, offset: int) -> None:
        if offset < 0 or offset + len(data) > self._offset:
            raise PresentationSnapshotConstructionError(
                f"invalid snapshot patch extent at offset {offset}"
            )
        _pwrite_exact(self._descriptor, data, offset)


def _write_collection(
    writer: _SnapshotWriter,
    position: int,
    entry: PreparedAlbumGroupingInvestigation,
    preview: PreparedAlbumGroupingPreview,
    *,
    color: bool,
) -> tuple[int, int]:
    if not isinstance(entry, PreparedAlbumGroupingInvestigation):
        raise PresentationSnapshotConstructionError(
            f"collection {position} is not a prepared investigation entry"
        )
    if not isinstance(preview, PreparedAlbumGroupingPreview):
        raise PresentationSnapshotConstructionError(
            f"collection {position} preview is not a prepared focused preview"
        )
    if preview.entry is not entry:
        raise PresentationSnapshotConstructionError(
            f"collection {position} preview does not correspond to its prepared entry"
        )

    kind = entry.kind
    if kind not in _KIND_CODES:
        raise PresentationSnapshotConstructionError(
            f"collection {position} has invalid outcome kind {kind!r}"
        )
    occurrence_extent = entry.occurrence_count
    if (
        isinstance(occurrence_extent, bool)
        or not isinstance(occurrence_extent, int)
        or occurrence_extent < 0
    ):
        raise PresentationSnapshotConstructionError(
            f"collection {position} has invalid occurrence extent"
        )
    if occurrence_extent != len(entry.occurrences):
        raise PresentationSnapshotConstructionError(
            f"collection {position} occurrence extent does not match its occurrences"
        )

    record_offset = writer.reserve(_COLLECTION_PREFIX_SIZE)
    description_offset, description_length = writer.write_text(
        entry.description, field=f"collection {position} compact description"
    )
    try:
        focused_preview = format_album_grouping_preview(preview, color=color)
    except Exception as exc:
        raise PresentationSnapshotConstructionError(
            f"collection {position} focused preview could not be formatted"
        ) from exc
    preview_offset, preview_length = writer.write_text(
        focused_preview, field=f"collection {position} focused preview"
    )

    occurrence_entries: list[tuple[int, int, int, int, int, int]] = []
    for occurrence_position, occurrence in enumerate(entry.occurrences):
        if not isinstance(occurrence, OccurrenceInvestigationPresentation):
            raise PresentationSnapshotConstructionError(
                f"collection {position} occurrence {occurrence_position} "
                "is not a prepared occurrence presentation"
            )
        context = f"collection {position} occurrence {occurrence_position}"
        pathname_offset, pathname_length = writer.write_text(
            occurrence.pathname, field=f"{context} pathname"
        )
        searchable_offset, searchable_length = writer.write_text(
            occurrence.searchable_artist_evidence,
            field=f"{context} searchable artist evidence",
        )
        try:
            details = format_occurrence_investigation_details(occurrence)
        except Exception as exc:
            raise PresentationSnapshotConstructionError(
                f"{context} details could not be formatted"
            ) from exc
        details_offset, details_length = writer.write_text(
            details, field=f"{context} details"
        )
        occurrence_entries.append(
            (
                pathname_offset,
                pathname_length,
                searchable_offset,
                searchable_length,
                details_offset,
                details_length,
            )
        )

    occurrence_directory_offset = writer.offset
    for addresses in occurrence_entries:
        writer.write_bytes(_OCCURRENCE_ENTRY_STRUCT.pack(*addresses))
    record_length = writer.offset - record_offset
    writer.patch_bytes(
        _COLLECTION_PREFIX_STRUCT.pack(
            _KIND_CODES[kind],
            occurrence_extent,
            description_offset,
            description_length,
            preview_offset,
            preview_length,
            occurrence_directory_offset,
        ),
        record_offset,
    )
    return record_offset, record_length


def _validate_position(value: object, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PresentationSnapshotRequestError(
            f"{label} position must be an integer, got {type(value).__name__}"
        )
    if value < 0:
        raise PresentationSnapshotRequestError(
            f"{label} position must not be negative: {value}"
        )
    return value


def _validate_stored_range(
    offset: int, length: int, *, lower: int, upper: int, field: str
) -> None:
    if length <= 0:
        raise PresentationSnapshotAccessError(f"{field} has no usable presentation data")
    if offset < lower or offset > upper or length > upper - offset:
        raise PresentationSnapshotAccessError(
            f"{field} address lies outside its record extent"
        )


def _read_stored_text(
    descriptor: int, offset: int, length: int, *, field: str
) -> str:
    raw = _pread_exact(descriptor, offset, length, context=field)
    return _decode_required_text(raw, field=field)


class PresentationSnapshotReader:
    """Borrowing positional reader over one sealed snapshot descriptor.

    The reader never owns or closes the descriptor. Its lifetime is bounded by
    the owner or process that supplied the descriptor.
    """

    __slots__ = ("_descriptor", "_owner", "_header", "_identity")

    def __init__(
        self,
        *,
        descriptor: int,
        owner: PresentationSnapshot | None,
        header: _SnapshotHeader,
        identity: tuple[int, int] | None,
    ) -> None:
        self._descriptor = descriptor
        self._owner = owner
        self._header = header
        self._identity = identity

    @classmethod
    def from_descriptor(cls, descriptor: int) -> PresentationSnapshotReader:
        """Borrow an explicitly supplied sealed snapshot descriptor."""
        if (
            isinstance(descriptor, bool)
            or not isinstance(descriptor, int)
            or descriptor < 0
            or descriptor > _MAX_DESCRIPTOR
        ):
            raise PresentationSnapshotRequestError(
                f"snapshot descriptor must be a valid non-negative integer, "
                f"got {descriptor!r}"
            )
        header = _load_header(descriptor)
        identity = _descriptor_identity(descriptor)
        return cls(
            descriptor=descriptor,
            owner=None,
            header=header,
            identity=identity,
        )

    @classmethod
    def _borrow_from_owner(
        cls, owner: PresentationSnapshot, header: _SnapshotHeader
    ) -> PresentationSnapshotReader:
        return cls(
            descriptor=-1,
            owner=owner,
            header=header,
            identity=None,
        )

    def _fd(self) -> int:
        if self._owner is not None:
            return self._owner._require_open_descriptor()
        try:
            status = os.fstat(self._descriptor)
        except (OSError, OverflowError) as exc:
            raise PresentationSnapshotAccessError(
                "borrowed presentation snapshot descriptor is no longer usable"
            ) from exc
        if self._identity is None or (status.st_dev, status.st_ino) != self._identity:
            raise PresentationSnapshotAccessError(
                "borrowed presentation snapshot descriptor no longer refers to "
                "the same sealed snapshot"
            )
        return self._descriptor

    @property
    def collection_count(self) -> int:
        self._fd()
        return self._header.collection_count

    @property
    def color(self) -> bool:
        self._fd()
        return self._header.color

    def _collection_record(
        self, descriptor: int, position: int
    ) -> _CollectionRecord:
        collection_position = _validate_position(position, label="collection")
        if collection_position >= self._header.collection_count:
            raise PresentationSnapshotRequestError(
                f"collection position {collection_position} is outside snapshot "
                f"extent {self._header.collection_count}"
            )
        directory_entry_offset = (
            self._header.collection_directory_offset
            + collection_position * _COLLECTION_DIRECTORY_ENTRY_SIZE
        )
        raw_directory_entry = _pread_exact(
            descriptor,
            directory_entry_offset,
            _COLLECTION_DIRECTORY_ENTRY_SIZE,
            context=f"collection {collection_position} directory entry",
        )
        record_offset, record_length = _COLLECTION_DIRECTORY_ENTRY_STRUCT.unpack(
            raw_directory_entry
        )
        record_end = record_offset + record_length
        if (
            record_length < _COLLECTION_PREFIX_SIZE
            or record_offset < _HEADER_SIZE
            or record_end > self._header.collection_directory_offset
        ):
            raise PresentationSnapshotAccessError(
                f"collection {collection_position} record addressing lies outside "
                "the snapshot payload"
            )
        raw_prefix = _pread_exact(
            descriptor,
            record_offset,
            _COLLECTION_PREFIX_SIZE,
            context=f"collection {collection_position} record",
        )
        (
            kind_code,
            occurrence_extent,
            description_offset,
            description_length,
            preview_offset,
            preview_length,
            occurrence_directory_offset,
        ) = _COLLECTION_PREFIX_STRUCT.unpack(raw_prefix)
        kind = _KINDS_BY_CODE.get(kind_code)
        if kind is None:
            raise PresentationSnapshotAccessError(
                f"collection {collection_position} has invalid outcome kind code "
                f"{kind_code}"
            )
        data_lower = record_offset + _COLLECTION_PREFIX_SIZE
        occurrence_directory_size = (
            occurrence_extent * _OCCURRENCE_ENTRY_SIZE
        )
        if (
            occurrence_directory_offset < data_lower
            or occurrence_directory_offset > record_end
            or occurrence_directory_size
            > record_end - occurrence_directory_offset
        ):
            raise PresentationSnapshotAccessError(
                f"collection {collection_position} occurrence directory addressing "
                "lies outside its record"
            )
        _validate_stored_range(
            description_offset,
            description_length,
            lower=data_lower,
            upper=occurrence_directory_offset,
            field=f"collection {collection_position} compact description",
        )
        _validate_stored_range(
            preview_offset,
            preview_length,
            lower=data_lower,
            upper=occurrence_directory_offset,
            field=f"collection {collection_position} focused preview",
        )
        return _CollectionRecord(
            position=collection_position,
            record_offset=record_offset,
            record_length=record_length,
            kind=kind,
            occurrence_extent=occurrence_extent,
            description_offset=description_offset,
            description_length=description_length,
            focused_preview_offset=preview_offset,
            focused_preview_length=preview_length,
            occurrence_directory_offset=occurrence_directory_offset,
        )

    def collection(self, position: int) -> PresentationSnapshotCollection:
        """Recover one collection presentation by invocation-local position."""
        descriptor = self._fd()
        record = self._collection_record(descriptor, position)
        context = f"collection {record.position}"
        description = _read_stored_text(
            descriptor,
            record.description_offset,
            record.description_length,
            field=f"{context} compact description",
        )
        focused_preview = _read_stored_text(
            descriptor,
            record.focused_preview_offset,
            record.focused_preview_length,
            field=f"{context} focused preview",
        )
        return PresentationSnapshotCollection(
            kind=record.kind,
            description=description,
            occurrence_extent=record.occurrence_extent,
            focused_preview=focused_preview,
        )

    def _occurrence_address(
        self,
        descriptor: int,
        collection_position: int,
        occurrence_position: int,
    ) -> _OccurrenceAddress:
        collection = _validate_position(collection_position, label="collection")
        occurrence = _validate_position(occurrence_position, label="occurrence")
        record = self._collection_record(descriptor, collection)
        if occurrence >= record.occurrence_extent:
            raise PresentationSnapshotRequestError(
                f"occurrence position {occurrence} is outside collection "
                f"{record.position} extent {record.occurrence_extent}"
            )
        directory_entry_offset = (
            record.occurrence_directory_offset
            + occurrence * _OCCURRENCE_ENTRY_SIZE
        )
        raw_entry = _pread_exact(
            descriptor,
            directory_entry_offset,
            _OCCURRENCE_ENTRY_SIZE,
            context=f"occurrence {occurrence} of collection {record.position} "
            "directory entry",
        )
        (
            pathname_offset,
            pathname_length,
            searchable_offset,
            searchable_length,
            details_offset,
            details_length,
        ) = _OCCURRENCE_ENTRY_STRUCT.unpack(raw_entry)
        data_lower = record.record_offset + _COLLECTION_PREFIX_SIZE
        data_upper = record.occurrence_directory_offset
        context = f"occurrence {occurrence} of collection {record.position}"
        _validate_stored_range(
            pathname_offset,
            pathname_length,
            lower=data_lower,
            upper=data_upper,
            field=f"{context} pathname",
        )
        _validate_stored_range(
            searchable_offset,
            searchable_length,
            lower=data_lower,
            upper=data_upper,
            field=f"{context} searchable artist evidence",
        )
        _validate_stored_range(
            details_offset,
            details_length,
            lower=data_lower,
            upper=data_upper,
            field=f"{context} details",
        )
        return _OccurrenceAddress(
            pathname_offset=pathname_offset,
            pathname_length=pathname_length,
            searchable_offset=searchable_offset,
            searchable_length=searchable_length,
            details_offset=details_offset,
            details_length=details_length,
        )

    def occurrence_row(
        self, collection_position: int, occurrence_position: int
    ) -> PresentationSnapshotOccurrenceRow:
        """Recover occurrence-row evidence without reading detailed previews."""
        descriptor = self._fd()
        address = self._occurrence_address(
            descriptor, collection_position, occurrence_position
        )
        context = (
            f"occurrence {occurrence_position} of collection {collection_position}"
        )
        pathname = _read_stored_text(
            descriptor,
            address.pathname_offset,
            address.pathname_length,
            field=f"{context} pathname",
        )
        searchable = _read_stored_text(
            descriptor,
            address.searchable_offset,
            address.searchable_length,
            field=f"{context} searchable artist evidence",
        )
        return PresentationSnapshotOccurrenceRow(
            pathname=pathname,
            searchable_artist_evidence=searchable,
        )

    def occurrence_details(
        self, collection_position: int, occurrence_position: int
    ) -> str:
        """Recover only the complete formatted details of one occurrence."""
        descriptor = self._fd()
        address = self._occurrence_address(
            descriptor, collection_position, occurrence_position
        )
        return _read_stored_text(
            descriptor,
            address.details_offset,
            address.details_length,
            field=f"occurrence {occurrence_position} of collection "
            f"{collection_position} details",
        )

    def occurrence(
        self, collection_position: int, occurrence_position: int
    ) -> PresentationSnapshotOccurrence:
        """Recover complete occurrence presentation at one occurrence position."""
        descriptor = self._fd()
        address = self._occurrence_address(
            descriptor, collection_position, occurrence_position
        )
        context = (
            f"occurrence {occurrence_position} of collection {collection_position}"
        )
        pathname = _read_stored_text(
            descriptor,
            address.pathname_offset,
            address.pathname_length,
            field=f"{context} pathname",
        )
        searchable = _read_stored_text(
            descriptor,
            address.searchable_offset,
            address.searchable_length,
            field=f"{context} searchable artist evidence",
        )
        details = _read_stored_text(
            descriptor,
            address.details_offset,
            address.details_length,
            field=f"{context} details",
        )
        return PresentationSnapshotOccurrence(
            pathname=pathname,
            searchable_artist_evidence=searchable,
            details=details,
        )


class PresentationSnapshot:
    """Bounded parent-side owner of one sealed presentation snapshot."""

    __slots__ = ("_descriptor", "_header", "_closed")

    def __init__(self, descriptor: int, header: _SnapshotHeader) -> None:
        self._descriptor = descriptor
        self._header = header
        self._closed = False

    def _require_open_descriptor(self) -> int:
        if self._closed or self._descriptor < 0:
            raise PresentationSnapshotClosedError(
                "presentation snapshot owner is closed"
            )
        return self._descriptor

    def __enter__(self) -> PresentationSnapshot:
        self._require_open_descriptor()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None:
            self.close()
            return
        try:
            self.close()
        except BaseException:
            # preserve the primary body failure or interruption
            pass

    def close(self) -> None:
        """Release the owner descriptor and reject any later owner access."""
        if self._closed:
            return
        descriptor = self._descriptor
        self._descriptor = -1
        self._closed = True
        if descriptor >= 0:
            os.close(descriptor)

    @property
    def collection_count(self) -> int:
        self._require_open_descriptor()
        return self._header.collection_count

    @property
    def color(self) -> bool:
        self._require_open_descriptor()
        return self._header.color

    def borrow_reader(self) -> PresentationSnapshotReader:
        """Return a reader that borrows this owner's descriptor."""
        self._require_open_descriptor()
        return PresentationSnapshotReader._borrow_from_owner(self, self._header)

    def collection(self, position: int) -> PresentationSnapshotCollection:
        """Recover one collection presentation through a borrowing reader."""
        return self.borrow_reader().collection(position)

    def occurrence_row(
        self, collection_position: int, occurrence_position: int
    ) -> PresentationSnapshotOccurrenceRow:
        """Recover occurrence-row evidence through a borrowing reader."""
        return self.borrow_reader().occurrence_row(
            collection_position, occurrence_position
        )

    def occurrence_details(
        self, collection_position: int, occurrence_position: int
    ) -> str:
        """Recover occurrence details through a borrowing reader."""
        return self.borrow_reader().occurrence_details(
            collection_position, occurrence_position
        )

    def occurrence(
        self, collection_position: int, occurrence_position: int
    ) -> PresentationSnapshotOccurrence:
        """Recover complete occurrence presentation through a borrowing reader."""
        return self.borrow_reader().occurrence(
            collection_position, occurrence_position
        )

    @property
    def descriptor(self) -> int:
        """Return the borrowed close-on-exec descriptor for explicit passing.

        The owner retains ownership and keeps the descriptor close-on-exec.
        Pass it only through an explicit child allowlist such as ``pass_fds``
        on a bounded process launch; closing it or changing its inheritability
        is outside this ownership contract.
        """
        return self._require_open_descriptor()


def build_presentation_snapshot(
    entries: Sequence[PreparedAlbumGroupingInvestigation],
    previews: Sequence[PreparedAlbumGroupingPreview],
    *,
    color: bool = False,
) -> PresentationSnapshot:
    """Eagerly build and seal one invocation-local presentation snapshot."""
    if not isinstance(color, bool):
        raise PresentationSnapshotConstructionError("color must be a bool")
    descriptor = -1
    try:
        if len(entries) != len(previews):
            raise PresentationSnapshotConstructionError(
                "prepared entries and focused previews must have the same length"
            )
        descriptor = os.memfd_create(
            _MEMFD_NAME, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING
        )
        if os.get_inheritable(descriptor):
            raise PresentationSnapshotConstructionError(
                "presentation snapshot descriptor must start close-on-exec"
            )
        writer = _SnapshotWriter(descriptor)
        collection_entries: list[tuple[int, int]] = []
        for position, (entry, preview) in enumerate(
            zip(entries, previews, strict=True)
        ):
            collection_entries.append(
                _write_collection(
                    writer,
                    position,
                    entry,
                    preview,
                    color=color,
                )
            )
        collection_directory_offset = writer.offset
        for record_offset, record_length in collection_entries:
            writer.write_bytes(
                _COLLECTION_DIRECTORY_ENTRY_STRUCT.pack(
                    record_offset, record_length
                )
            )
        file_size = writer.offset
        flags = _FLAG_COLOR if color else 0
        writer.patch_bytes(
            _HEADER_STRUCT.pack(
                _MAGIC,
                _VERSION,
                flags,
                len(collection_entries),
                collection_directory_offset,
                file_size,
            ),
            0,
        )
        _apply_and_verify_seals(descriptor)
        header = _load_header(descriptor)
        return PresentationSnapshot(descriptor, header)
    except PresentationSnapshotConstructionError:
        _close_quietly(descriptor)
        raise
    except Exception as exc:
        _close_quietly(descriptor)
        raise PresentationSnapshotConstructionError(
            f"unable to construct presentation snapshot: {exc}"
        ) from exc
    except BaseException:
        _close_quietly(descriptor)
        raise
