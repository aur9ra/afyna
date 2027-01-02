# SPDX-License-Identifier: MPL-2.0

"""Private installed helper for bounded investigation presentation retrieval."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import errno
import os
import sys

from ._presentation_snapshot import (
    PresentationSnapshot,
    PresentationSnapshotError,
    PresentationSnapshotReader,
    PresentationSnapshotRequestError,
)
from ._preview_invocation import (
    HELPER_MODULE,
    STANDARD_STREAMS,
    PreviewHelperInvocationError as PreviewHelperInvocationError,
    format_address,
    format_snapshot_descriptor,
    interpreter_invocation_path,
)

_MAX_ADDRESS_DIGITS = 20
_SUCCESS_STATUS = 0
_UNAVAILABLE_STATUS = 1
_INVALID_REQUEST_STATUS = 2
_INVALID_REQUEST_DIAGNOSTIC = b"afyna presentation helper: invalid request\n"
_UNAVAILABLE_DIAGNOSTIC = (
    b"afyna presentation helper: presentation unavailable or delivery failed\n"
)


class _InvalidRequest(Exception):
    """Helper arguments do not match the closed request contract."""


@dataclass(frozen=True)
class _GroupingRequest:
    descriptor: int
    collection_position: int


@dataclass(frozen=True)
class _OccurrenceRequest:
    descriptor: int
    collection_position: int
    occurrence_position: int


type _Request = _GroupingRequest | _OccurrenceRequest


def grouping_preview_invocation(
    snapshot: PresentationSnapshot, collection_position: int
) -> tuple[str, ...]:
    """Build the isolated helper invocation for one focused grouping preview."""
    executable = interpreter_invocation_path()
    descriptor_text = format_snapshot_descriptor(snapshot.descriptor)
    return (
        executable,
        "-I",
        "-m",
        HELPER_MODULE,
        "grouping",
        descriptor_text,
        format_address(collection_position, label="collection position"),
    )


def occurrence_details_invocation(
    snapshot: PresentationSnapshot,
    collection_position: int,
    occurrence_position: int,
) -> tuple[str, ...]:
    """Build the isolated helper invocation for one occurrence's details."""
    executable = interpreter_invocation_path()
    descriptor_text = format_snapshot_descriptor(snapshot.descriptor)
    return (
        executable,
        "-I",
        "-m",
        HELPER_MODULE,
        "occurrence",
        descriptor_text,
        format_address(collection_position, label="collection position"),
        format_address(occurrence_position, label="occurrence position"),
    )


def _parse_address(value: str) -> int:
    if not value or len(value) > _MAX_ADDRESS_DIGITS:
        raise _InvalidRequest
    if value != "0" and value.startswith("0"):
        raise _InvalidRequest
    result = 0
    for character in value:
        if "0" <= character <= "9":
            result = result * 10 + (ord(character) - ord("0"))
        else:
            raise _InvalidRequest
    return result


def _parse_descriptor(value: str) -> int:
    descriptor = _parse_address(value)
    if descriptor in STANDARD_STREAMS:
        raise _InvalidRequest
    return descriptor


def _parse_request(arguments: Sequence[str]) -> _Request:
    if not arguments:
        raise _InvalidRequest
    operation = arguments[0]
    if operation == "grouping":
        if len(arguments) != 3:
            raise _InvalidRequest
        return _GroupingRequest(
            descriptor=_parse_descriptor(arguments[1]),
            collection_position=_parse_address(arguments[2]),
        )
    if operation == "occurrence":
        if len(arguments) != 4:
            raise _InvalidRequest
        return _OccurrenceRequest(
            descriptor=_parse_descriptor(arguments[1]),
            collection_position=_parse_address(arguments[2]),
            occurrence_position=_parse_address(arguments[3]),
        )
    raise _InvalidRequest


def _retrieve_presentation(request: _Request) -> str:
    reader = PresentationSnapshotReader.from_descriptor(request.descriptor)
    if isinstance(request, _GroupingRequest):
        return reader.collection(request.collection_position).focused_preview
    return reader.occurrence_details(
        request.collection_position, request.occurrence_position
    )


def _write_all(descriptor: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        count = os.write(descriptor, view[written:])
        if count <= 0:
            raise OSError(errno.EIO, "short write")
        written += count


def _report_failure(status: int) -> None:
    diagnostic = (
        _INVALID_REQUEST_DIAGNOSTIC
        if status == _INVALID_REQUEST_STATUS
        else _UNAVAILABLE_DIAGNOSTIC
    )
    try:
        _write_all(2, diagnostic)
    except Exception:
        # reporting must not depend on stderr being writable or replace the status
        pass


def main(arguments: Sequence[str] | None = None) -> int:
    """Consume one closed helper request and deliver the stored presentation."""
    if arguments is None:
        arguments = sys.argv[1:]
    try:
        request = _parse_request(arguments)
    except _InvalidRequest:
        _report_failure(_INVALID_REQUEST_STATUS)
        return _INVALID_REQUEST_STATUS

    try:
        payload = _retrieve_presentation(request).encode("utf-8")
    except PresentationSnapshotRequestError:
        _report_failure(_INVALID_REQUEST_STATUS)
        return _INVALID_REQUEST_STATUS
    except PresentationSnapshotError:
        _report_failure(_UNAVAILABLE_STATUS)
        return _UNAVAILABLE_STATUS
    except Exception:
        _report_failure(_UNAVAILABLE_STATUS)
        return _UNAVAILABLE_STATUS

    try:
        _write_all(1, payload)
    except Exception:
        _report_failure(_UNAVAILABLE_STATUS)
        return _UNAVAILABLE_STATUS
    return _SUCCESS_STATUS


if __name__ == "__main__":
    raise SystemExit(main())
