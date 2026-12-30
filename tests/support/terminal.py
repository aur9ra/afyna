# SPDX-License-Identifier: MPL-2.0

"""Pseudo-terminal capture and controlled failure delivery for display tests."""

from __future__ import annotations

import fcntl
import os
import pty
import select
import struct
import termios
from typing import TextIO

from afyna._progress_display import (
    _DestinationObservation,
    _supported_codec_name,
)


class PtyTerminal:
    """A real pseudo-terminal whose output is captured without line translation."""

    def __init__(
        self,
        *,
        columns: int,
        rows: int,
        encoding: str = "utf-8",
        errors: str = "strict",
    ) -> None:
        self._master_fd, slave_fd = pty.openpty()
        attributes = termios.tcgetattr(slave_fd)
        attributes[1] &= ~termios.OPOST
        termios.tcsetattr(slave_fd, termios.TCSANOW, attributes)
        self.resize(columns=columns, rows=rows)
        self.stream: TextIO = os.fdopen(
            slave_fd,
            "w",
            encoding=encoding,
            errors=errors,
            buffering=1,
            newline="",
        )
        os.set_blocking(self._master_fd, False)

    def resize(self, *, columns: int, rows: int) -> None:
        fcntl.ioctl(
            self._master_fd,
            termios.TIOCSWINSZ,
            struct.pack("HHHH", rows, columns, 0, 0),
        )

    def read(self) -> str:
        chunks: list[bytes] = []
        while True:
            ready, _, _ = select.select([self._master_fd], [], [], 0)
            if not ready:
                break
            try:
                chunk = os.read(self._master_fd, 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")

    def close(self) -> None:
        self.stream.close()
        os.close(self._master_fd)

    def __enter__(self) -> PtyTerminal:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class ControlledDestination:
    """A real destination wrapper that can count and induce delivery failures."""

    def __init__(self, target: TextIO) -> None:
        self.target = target
        self.write_calls: list[str] = []
        self.flush_calls = 0
        self.write_error: BaseException | None = None
        self.flush_error: BaseException | None = None
        self.isatty_error: BaseException | None = None
        self.fileno_error: BaseException | None = None
        self.force_isatty: bool | None = None
        self.short_write = False
        self.use_encoding_override = False
        self.encoding_override: str | None = None
        self.identity: object = self

    @property
    def encoding(self) -> str | None:
        if self.use_encoding_override:
            return self.encoding_override
        return self.target.encoding

    def observe(self) -> _DestinationObservation | None:
        try:
            if not self.isatty():
                return None
            descriptor = self.fileno()
            terminal_size = os.get_terminal_size(descriptor)
        except (OSError, ValueError):
            return None
        if terminal_size.columns <= 1 or terminal_size.lines <= 0:
            return None
        encoding = _supported_codec_name(self.encoding)
        if encoding is None:
            return None
        # reserve one right-edge column for terminal wrap behavior
        return _DestinationObservation(
            descriptor=descriptor,
            geometry=(terminal_size.columns - 1, terminal_size.lines),
            encoding=encoding,
            identity=self.identity,
        )

    def submit(self, text: str, observation: _DestinationObservation, /) -> bool:
        if not text or self.observe() != observation:
            return False
        if self.write(text) != len(text):
            return False
        self.flush()
        return True

    def write(self, text: str) -> int:
        self.write_calls.append(text)
        if self.write_error is not None:
            raise self.write_error
        if self.short_write:
            return max(len(text) - 1, 0)
        return self.target.write(text)

    def flush(self) -> None:
        self.flush_calls += 1
        if self.flush_error is not None:
            raise self.flush_error
        self.target.flush()

    def isatty(self) -> bool:
        if self.isatty_error is not None:
            raise self.isatty_error
        if self.force_isatty is not None:
            return self.force_isatty
        return self.target.isatty()

    def fileno(self) -> int:
        if self.fileno_error is not None:
            raise self.fileno_error
        return self.target.fileno()
