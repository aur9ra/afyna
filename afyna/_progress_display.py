# SPDX-License-Identifier: MPL-2.0

"""Physical terminal progress display using a four-row fixed region.

A display owns at most one transient region on an actual terminal destination.
Every fixed-region operation is delivered by Afyna only after eligibility,
geometry, fit, and duplicate checks have passed. Acquire clears and writes the
whole region, repaint rewrites every row including blanks, and retirement
clears every row; uncertain destination, geometry, or delivery abandons
without speculative clearing.
"""

import codecs
import io
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from ._progress import _REGION_ROWS, _format_progress_frame
from .discovery import FileDiscoveryProgress
from .metadata_inventory import MetadataInventoryProgress

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_ProgressActivityKind = Literal["discovery", "metadata", "grouping"]
_SUPPORTED_ENCODINGS = frozenset({"utf-8", "ascii"})
_ORDINARY_UPDATE_INTERVAL_SECONDS = 0.1
_STANDARD_STDERR_DESCRIPTOR = 2


def _supported_codec_name(encoding: object) -> str | None:
    if not isinstance(encoding, str) or not encoding:
        return None
    try:
        codec_name = codecs.lookup(encoding).name
    except (LookupError, ValueError):
        return None
    if codec_name not in _SUPPORTED_ENCODINGS:
        return None
    return codec_name


@dataclass(frozen=True)
class _DestinationObservation:
    descriptor: int
    geometry: tuple[int, int]
    encoding: str
    identity: object


class _Destination(Protocol):
    def observe(self) -> _DestinationObservation | None: ...

    def submit(
        self, operation: str, observation: _DestinationObservation, /
    ) -> bool: ...


def _has_instance_stream_overrides(instance: object) -> bool:
    attributes = vars(instance)
    return (
        "write" in attributes
        or "flush" in attributes
        or "fileno" in attributes
    )


def _standard_stderr_raw_file(stream: object) -> io.FileIO | None:
    if type(stream) is not io.TextIOWrapper or _has_instance_stream_overrides(
        stream
    ):
        return None
    buffer = getattr(stream, "buffer", None)
    if type(buffer) is io.FileIO:
        # unbuffered standard streams such as CPython's ``-u`` mode
        return None if _has_instance_stream_overrides(buffer) else buffer
    if type(buffer) is not io.BufferedWriter or _has_instance_stream_overrides(
        buffer
    ):
        return None
    raw = getattr(buffer, "raw", None)
    if type(raw) is not io.FileIO or _has_instance_stream_overrides(raw):
        return None
    return raw


@dataclass(frozen=True)
class _PhysicalStderrSelection:
    """One validated descriptor-transparent process-stderr selection."""

    stream: object
    descriptor: int
    target: tuple[int, int, int, int]


class _OptionalStderrDestination:
    """Deliver optional operations directly to borrowed, validated stderr.

    Stderr is assumed stable while a frame is owned. One exact required-delivery
    wrapper around canonical ``sys.__stderr__`` is transparent; optional
    operations never enter its buffered path or failure accounting. Delivery
    revalidates the prior observation and performs one strict synchronous write
    with no flush, retry, or fallback destination.
    """

    @staticmethod
    def _unwrap_required_delivery(stream: object) -> object | None:
        from .cli import _DeliveryStream

        if type(stream) is _DeliveryStream:
            if "write" in vars(stream) or "flush" in vars(stream):
                return None
            return stream.stream
        return stream

    def _select_stream(self, stderr: object) -> _PhysicalStderrSelection | None:
        if os.name != "posix":
            return None
        stream = self._unwrap_required_delivery(stderr)
        # only canonical standard process stderr is descriptor-transparent;
        # replacements and nested wrappers are ambiguous and fail closed
        if stream is None or stream is not getattr(sys, "__stderr__", None):
            return None
        raw = _standard_stderr_raw_file(stream)
        if raw is None or not isinstance(stream, io.TextIOWrapper):
            return None
        # read the underlying FileIO descriptor through built-in methods so
        # instance overrides or a mismatched wrapper cannot lie about the target
        try:
            raw_descriptor = io.FileIO.fileno(raw)
            stream_descriptor = io.TextIOWrapper.fileno(stream)
        except (OSError, ValueError):
            return None
        if (
            raw_descriptor != stream_descriptor
            or raw_descriptor != _STANDARD_STDERR_DESCRIPTOR
        ):
            return None
        try:
            metadata = os.fstat(raw_descriptor)
        except OSError:
            return None
        return _PhysicalStderrSelection(
            stream=stream,
            descriptor=raw_descriptor,
            target=(
                metadata.st_dev,
                metadata.st_ino,
                metadata.st_mode,
                metadata.st_rdev,
            ),
        )

    def observe(self) -> _DestinationObservation | None:
        selection = self._select_stream(sys.stderr)
        if selection is None:
            return None
        descriptor = selection.descriptor
        try:
            if not os.isatty(descriptor):
                return None
            terminal_size = os.get_terminal_size(descriptor)
        except (OSError, ValueError):
            return None
        if terminal_size.columns <= 1 or terminal_size.lines <= 0:
            return None
        encoding = _supported_codec_name(
            getattr(selection.stream, "encoding", None)
        )
        if encoding is None:
            return None
        return _DestinationObservation(
            descriptor=descriptor,
            geometry=(terminal_size.columns - 1, terminal_size.lines),
            encoding=encoding,
            # preserve both the Python stream object and the kernel target
            identity=selection,
        )

    def submit(
        self, operation: str, observation: _DestinationObservation, /
    ) -> bool:
        if not operation or self.observe() != observation:
            return False
        try:
            payload = operation.encode(observation.encoding, "strict")
        except UnicodeEncodeError:
            # a frame outside the destination encoding is never substituted
            return False
        try:
            written = os.write(observation.descriptor, payload)
        except OSError:
            return False
        return written == len(payload)


_CLEAR_LINE = "\x1b[2K"
_CURSOR_UP_ONE = "\x1b[1A"
_ROW_SEPARATOR = "\r\n"
_CLEAR_REGION = "\r" + _CLEAR_LINE + (_CURSOR_UP_ONE + _CLEAR_LINE) * (
    _REGION_ROWS - 1
)


def _acquire_operation(frame: str) -> str:
    rows = frame.split("\n")
    return _ROW_SEPARATOR.join("\r" + _CLEAR_LINE + row for row in rows)


def _repaint_operation(frame: str) -> str:
    return _CLEAR_REGION + _ROW_SEPARATOR.join(frame.split("\n"))


class _ProgressDisplay:
    """Render transient progress on one owned four-row terminal region."""

    def __init__(self, destination: _Destination) -> None:
        self._destination = destination
        self._owns_region = False
        self._owned_geometry: tuple[int, int] | None = None
        self._owned_destination_identity: object | None = None
        self._last_frame: str | None = None
        self._abandoned = False
        self._retired = False

    def update(self, progress: _ProgressActivity, *, elapsed_seconds: float) -> None:
        if self._retired or self._abandoned:
            return

        try:
            observation = self._observe_destination()
        except BaseException:
            self._abandon()
            raise
        if self._owns_region:
            if observation is None:
                self._abandon()
                return
            if (
                observation.identity != self._owned_destination_identity
                or observation.geometry != self._owned_geometry
            ):
                # TODO: investigate safe resize/reflow recovery. after a shrink
                # and regrowth the old region may be stale, so clearing it from
                # remembered geometry is not known to be safe
                self._abandon()
                return
            frame = self._select_frame(progress, elapsed_seconds, observation)
            if frame is None:
                # the region anchor is still trustworthy, so retire once and
                # stay static; abandonment is reserved for uncertainty
                self._retired = True
                self._clear_owned_region(observation)
                return
            if frame == self._last_frame:
                return
            self._repaint_owned(frame, observation)
            return

        if observation is None:
            return
        if observation.geometry[1] < _REGION_ROWS:
            return
        frame = self._select_frame(progress, elapsed_seconds, observation)
        if frame is None:
            return
        self._acquire_owned(frame, observation)

    def retire(self) -> None:
        if self._retired:
            return
        self._retired = True
        if self._abandoned or not self._owns_region:
            return
        try:
            observation = self._observe_destination()
            if (
                observation is None
                or observation.identity != self._owned_destination_identity
                or observation.geometry != self._owned_geometry
            ):
                self._abandon()
                return
            self._clear_owned_region(observation)
        except BaseException:
            self._abandon()
            raise

    def _observe_destination(self) -> _DestinationObservation | None:
        if os.environ.get("TERM", "").lower() in ("dumb", "unknown"):
            return None
        if os.environ.get("TTY_INTERACTIVE") == "0":
            return None
        return self._destination.observe()

    def _select_frame(
        self,
        progress: _ProgressActivity,
        elapsed_seconds: float,
        observation: _DestinationObservation,
    ) -> str | None:
        width = observation.geometry[0]
        no_color = os.environ.get("NO_COLOR", "") != ""
        frame = _format_progress_frame(
            progress,
            elapsed_seconds=elapsed_seconds,
            width=width,
            color=not no_color,
        )
        if frame is None:
            return None
        if self._can_encode_frame(frame, observation.encoding):
            return frame
        # omit optional bar decoration before giving up meaningful content
        barless = _format_progress_frame(
            progress,
            elapsed_seconds=elapsed_seconds,
            width=width,
            color=not no_color,
            bar=False,
        )
        if barless is None:
            return None
        if self._can_encode_frame(barless, observation.encoding):
            return barless
        return None

    @staticmethod
    def _can_encode_frame(frame: str, encoding: str) -> bool:
        try:
            frame.encode(encoding, "strict")
        except UnicodeEncodeError:
            return False
        return True

    def _acquire_owned(
        self, frame: str, observation: _DestinationObservation
    ) -> None:
        if not self._deliver(_acquire_operation(frame), observation):
            return
        self._owns_region = True
        self._owned_geometry = observation.geometry
        self._owned_destination_identity = observation.identity
        self._last_frame = frame

    def _repaint_owned(
        self, frame: str, observation: _DestinationObservation
    ) -> None:
        if self._deliver(_repaint_operation(frame), observation):
            self._last_frame = frame

    def _clear_owned_region(self, observation: _DestinationObservation) -> None:
        if not self._deliver(_CLEAR_REGION, observation):
            return
        self._release_region()

    def _release_region(self) -> None:
        self._owns_region = False
        self._owned_geometry = None
        self._owned_destination_identity = None
        self._last_frame = None

    def _deliver(
        self, operation: str, observation: _DestinationObservation
    ) -> bool:
        if not operation:
            self._abandon()
            return False
        try:
            delivered = self._destination.submit(operation, observation)
        except OSError:
            self._abandon()
            return False
        except BaseException:
            self._abandon()
            raise
        if not delivered:
            self._abandon()
            return False
        return True

    def _abandon(self) -> None:
        self._abandoned = True
        self._release_region()


class _ProgressDisplayTarget(Protocol):
    """Receiver of admitted progress updates and retirement."""

    def update(
        self, progress: _ProgressActivity, *, elapsed_seconds: float
    ) -> None: ...

    def retire(self) -> None: ...


def _progress_activity_kind(progress: _ProgressActivity) -> _ProgressActivityKind:
    if isinstance(progress, FileDiscoveryProgress):
        return "discovery"
    if isinstance(progress, MetadataInventoryProgress):
        return "metadata"
    return "grouping"


class _ProgressGate:
    """Synchronously limit admitted progress updates before the display.

    The first opportunity and explicit activity transitions are admitted
    immediately. Ordinary updates in the same activity are admitted once per
    provisional interval, measured from the last admission. Declined updates
    do no display work, and admitted updates are always counted toward the
    interval regardless of whether the display renders them.
    """

    def __init__(
        self,
        display: _ProgressDisplayTarget,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._display = display
        self._clock = clock
        self._last_admitted_at: float | None = None
        self._activity: _ProgressActivityKind | None = None

    def update(self, progress: _ProgressActivity, *, elapsed_seconds: float) -> None:
        now = self._clock()
        activity = _progress_activity_kind(progress)
        if self._last_admitted_at is not None and activity == self._activity:
            if now < self._last_admitted_at + _ORDINARY_UPDATE_INTERVAL_SECONDS:
                return
        self._last_admitted_at = now
        self._activity = activity
        self._display.update(progress, elapsed_seconds=elapsed_seconds)

    def retire(self) -> None:
        self._display.retire()
