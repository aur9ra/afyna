# SPDX-License-Identifier: MPL-2.0

"""Physical terminal progress display backed by Rich's ``Live`` interface.

A display owns at most one transient frame on an actual terminal destination.
Rich renders into a dedicated in-memory console; every generated operation is
delivered by Afyna only after eligibility, geometry, fit, and duplicate checks
have passed. Rich startup and shutdown output stays in memory.
"""

import codecs
import io
import os
import time
from collections.abc import Callable
from typing import Literal, Protocol

from rich.cells import cell_len
from rich.console import Console
from rich.live import Live
from rich.text import Text

from ._progress import _format_progress_frame
from .discovery import FileDiscoveryProgress
from .metadata_inventory import MetadataInventoryProgress

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_ProgressActivityKind = Literal["discovery", "metadata", "grouping"]
_SUPPORTED_ENCODINGS = frozenset({"utf-8", "ascii"})
_ORDINARY_UPDATE_INTERVAL_SECONDS = 0.1


class _Destination(Protocol):
    def write(self, text: str, /) -> int: ...

    def flush(self) -> None: ...


class _LiveSession:
    """One in-memory Rich console and Live instance for an owned frame."""

    def __init__(self, *, width: int, height: int, no_color: bool) -> None:
        self._output = io.StringIO()
        self._console = Console(
            file=self._output,
            force_terminal=True,
            force_interactive=True,
            force_jupyter=False,
            color_system="truecolor",
            no_color=no_color,
            width=width,
            height=height,
            highlight=False,
            markup=False,
            emoji=False,
        )
        self._live = Live(
            console=self._console,
            auto_refresh=False,
            redirect_stdout=False,
            redirect_stderr=False,
            screen=False,
            transient=False,
            vertical_overflow="visible",
        )
        self._live.start(refresh=False)
        # Rich startup output is only a memory artifact; the physical cursor is
        # never hidden or redirected by this display
        self._discard_output()

    def _discard_output(self) -> None:
        self._output.seek(0)
        self._output.truncate(0)

    def refresh(self, renderable: Text) -> str:
        self._discard_output()
        self._live.update(renderable)
        self._live.refresh()
        return self._output.getvalue()

    def clear(self) -> str:
        return self.refresh(Text(""))

    def stop(self) -> None:
        self._discard_output()
        try:
            self._live.stop()
        finally:
            self._output.close()


class _ProgressDisplay:
    """Render transient progress frames on one actual terminal destination."""

    def __init__(self, destination: _Destination) -> None:
        self._destination = destination
        self._session: _LiveSession | None = None
        self._owned_geometry: tuple[int, int] | None = None
        self._owned_no_color: bool | None = None
        self._last_frame: str | None = None
        self._abandoned = False
        self._retired = False

    def update(self, progress: _ProgressActivity, *, elapsed_seconds: float) -> None:
        if self._retired or self._abandoned:
            return

        geometry = self._destination_geometry()
        encoding = self._destination_encoding()
        no_color = os.environ.get("NO_COLOR", "") != ""
        if geometry is None or encoding is None:
            if self._session is not None:
                self._abandon()
            return

        usable_width, height = geometry
        if self._session is not None and geometry != self._owned_geometry:
            # TODO: investigate safe resize/reflow recovery. After a shrink and
            # regrowth the old region may be stale, so clearing it from
            # remembered geometry is not known to be safe.
            self._abandon()
            return

        if self._session is not None and no_color != self._owned_no_color:
            # a style-mode change needs a fresh in-memory console, but the
            # unchanged geometry still lets us clear the owned region safely
            self._clear_owned_frame()
            if self._abandoned:
                return

        frame = _format_progress_frame(
            progress,
            elapsed_seconds=elapsed_seconds,
            width=usable_width,
            color=not no_color,
        )
        if self._session is not None:
            if frame is None or not self._can_encode_frame(frame, encoding):
                self._clear_owned_frame()
                return
            if frame == self._last_frame:
                return
            renderable = Text.from_ansi(frame)
            if not self._fits(renderable, width=usable_width, height=height):
                self._clear_owned_frame()
                return
            self._refresh_owned(renderable, frame)
            return

        if frame is None or not self._can_encode_frame(frame, encoding):
            return
        renderable = Text.from_ansi(frame)
        if not self._fits(renderable, width=usable_width, height=height):
            return
        self._start_owned(
            renderable,
            frame,
            width=usable_width,
            height=height,
            no_color=no_color,
        )

    def retire(self) -> None:
        if self._retired:
            return
        self._retired = True
        if self._abandoned or self._session is None:
            return
        geometry = self._destination_geometry()
        encoding = self._destination_encoding()
        if geometry is None or encoding is None or geometry != self._owned_geometry:
            self._abandon()
            return
        self._clear_owned_frame()

    def _destination_geometry(self) -> tuple[int, int] | None:
        # Rich Live declines control updates on dumb or explicitly
        # non-interactive terminals; do not mistake its empty operation for a
        # failed delivery after a session has already been created
        if os.environ.get("TERM", "").lower() in ("dumb", "unknown"):
            return None
        if os.environ.get("TTY_INTERACTIVE") == "0":
            return None

        isatty = getattr(self._destination, "isatty", None)
        if isatty is None:
            return None
        try:
            if not isatty():
                return None
        except (OSError, ValueError):
            return None

        fileno = getattr(self._destination, "fileno", None)
        if fileno is None:
            return None
        try:
            descriptor = fileno()
            terminal_size = os.get_terminal_size(descriptor)
        except (OSError, ValueError):
            return None
        if terminal_size.columns <= 1 or terminal_size.lines <= 0:
            return None
        # reserve one right-edge column for terminal wrap behavior
        return terminal_size.columns - 1, terminal_size.lines

    def _destination_encoding(self) -> str | None:
        encoding = getattr(self._destination, "encoding", None)
        if not isinstance(encoding, str) or not encoding:
            return None
        try:
            codec_name = codecs.lookup(encoding).name
        except (LookupError, ValueError):
            return None
        if codec_name not in _SUPPORTED_ENCODINGS:
            return None
        return codec_name

    @staticmethod
    def _can_encode_frame(frame: str, encoding: str) -> bool:
        try:
            frame.encode(encoding, "strict")
        except UnicodeEncodeError:
            return False
        return True

    @staticmethod
    def _fits(renderable: Text, *, width: int, height: int) -> bool:
        lines = renderable.plain.split("\n")
        return len(lines) <= height and all(cell_len(line) <= width for line in lines)

    def _start_owned(
        self,
        renderable: Text,
        frame: str,
        *,
        width: int,
        height: int,
        no_color: bool,
    ) -> None:
        session = _LiveSession(width=width, height=height, no_color=no_color)
        try:
            operation = session.refresh(renderable)
        except BaseException:
            session.stop()
            raise
        self._session = session
        if self._deliver(operation):
            self._owned_geometry = (width, height)
            self._owned_no_color = no_color
            self._last_frame = frame

    def _refresh_owned(self, renderable: Text, frame: str) -> None:
        session = self._session
        assert session is not None
        try:
            operation = session.refresh(renderable)
        except BaseException:
            self._abandon()
            raise
        if self._deliver(operation):
            self._last_frame = frame

    def _clear_owned_frame(self) -> None:
        session = self._session
        assert session is not None
        try:
            operation = session.clear()
        except BaseException:
            self._abandon()
            raise
        if not self._deliver(operation):
            return
        self._session = None
        self._owned_geometry = None
        self._owned_no_color = None
        self._last_frame = None
        session.stop()

    def _deliver(self, operation: str) -> bool:
        # Rich has already advanced its rendering state; only a complete write
        # and flush can establish trusted ownership of the generated operation
        if not operation:
            self._abandon()
            return False
        try:
            written = self._destination.write(operation)
            if written != len(operation):
                self._abandon()
                return False
            self._destination.flush()
        except OSError:
            self._abandon()
            return False
        except BaseException:
            self._abandon()
            raise
        return True

    def _abandon(self) -> None:
        self._abandoned = True
        session = self._session
        self._session = None
        self._owned_geometry = None
        self._owned_no_color = None
        self._last_frame = None
        if session is not None:
            session.stop()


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
