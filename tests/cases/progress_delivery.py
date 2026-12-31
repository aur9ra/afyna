# SPDX-License-Identifier: MPL-2.0

"""Optional physical progress delivery through validated process stderr."""

import errno
import fcntl
import io
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TextIO, cast

import pytest

from afyna import _progress_display
from afyna._progress import _format_progress_frame
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.cli import _DeliveryStream
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress
from tests.support.terminal import PtyTerminal

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_DISCOVERY = FileDiscoveryProgress(1284)
_METADATA = MetadataInventoryProgress(250, 1000)


@pytest.fixture(autouse=True)
def _capable_terminal_environment(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TTY_INTERACTIVE", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")


def _frame(progress: _ProgressActivity, *, columns: int, elapsed_seconds: float) -> str:
    frame = _format_progress_frame(
        progress,
        elapsed_seconds=elapsed_seconds,
        width=columns - 1,
        color=False,
    )
    assert frame is not None
    return frame


_CLEAR_REGION = "\r\x1b[2K" + "\x1b[1A\x1b[2K" * 3


def _acquire(frame: str) -> str:
    rows = frame.split("\n")
    assert len(rows) == 4
    return "\r\n".join("\r\x1b[2K" + row for row in rows)


def _repaint(frame: str) -> str:
    rows = frame.split("\n")
    assert len(rows) == 4
    return _CLEAR_REGION + "\r\n".join(rows)


def _install_process_stderr(monkeypatch, stream: TextIO) -> None:
    monkeypatch.setattr(sys, "stderr", stream)
    monkeypatch.setattr(sys, "__stderr__", stream)
    # in-process tests use a PTY on an arbitrary descriptor; production
    # validates the standard stderr descriptor itself
    monkeypatch.setattr(
        _progress_display, "_STANDARD_STDERR_DESCRIPTOR", stream.fileno()
    )


@contextmanager
def _stderr_pty(
    monkeypatch,
    *,
    columns: int = 32,
    rows: int = 10,
    encoding: str = "utf-8",
) -> Iterator[PtyTerminal]:
    with PtyTerminal(
        columns=columns, rows=rows, encoding=encoding
    ) as terminal:
        _install_process_stderr(monkeypatch, terminal.stream)
        yield terminal


def _fill_pty(terminal: PtyTerminal) -> int:
    descriptor = terminal.stream.fileno()
    os.set_blocking(descriptor, False)
    count = 0
    while True:
        try:
            count += os.write(descriptor, b"x")
        except BlockingIOError:
            return count


def test_exact_utf8_and_ascii_byte_operations_establish_ownership(monkeypatch):
    recorded: list[tuple[int, bytes]] = []
    real_write = os.write

    def record_write(descriptor: int, payload: bytes) -> int:
        recorded.append((descriptor, payload))
        return real_write(descriptor, payload)

    monkeypatch.setattr(_progress_display.os, "write", record_write)
    initial = _frame(_METADATA, columns=33, elapsed_seconds=12.0)
    assert len(initial.encode("utf-8")) != len(initial)
    replacement = _frame(_DISCOVERY, columns=33, elapsed_seconds=3.5)
    with _stderr_pty(monkeypatch, columns=33) as terminal:
        display = _ProgressDisplay(_OptionalStderrDestination())

        display.update(_METADATA, elapsed_seconds=12.0)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()

        assert recorded == [
            (terminal.stream.fileno(), _acquire(initial).encode("utf-8")),
            (
                terminal.stream.fileno(),
                _repaint(replacement).encode("utf-8"),
            ),
            (terminal.stream.fileno(), _CLEAR_REGION.encode("utf-8")),
        ]
        assert terminal.read() == (
            _acquire(initial)
            + _repaint(replacement)
            + _CLEAR_REGION
        )

    recorded.clear()
    with _stderr_pty(monkeypatch, columns=33, encoding="ascii") as terminal:
        display = _ProgressDisplay(_OptionalStderrDestination())

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()

        assert recorded == [
            (terminal.stream.fileno(), _acquire(replacement).encode("ascii")),
            (terminal.stream.fileno(), _CLEAR_REGION.encode("ascii")),
        ]


@pytest.mark.parametrize("stage", ("initial", "replacement", "retirement"))
@pytest.mark.parametrize(
    "fault", ("short", "zero", "oserror", "broken_pipe", "blocked")
)
def test_uncertain_writes_abandon_permanently_without_retry_or_cleanup(
    stage, fault, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    failure_at = 1 if stage == "initial" else 2
    attempts: list[bytes] = []
    real_write = os.write

    def controlled_write(descriptor: int, payload: bytes) -> int:
        attempts.append(payload)
        if len(attempts) != failure_at:
            return real_write(descriptor, payload)
        if fault == "short":
            return max(len(payload) - 1, 0)
        if fault == "zero":
            return 0
        if fault == "oserror":
            raise OSError("terminal write failed")
        if fault == "broken_pipe":
            raise BrokenPipeError("terminal closed")
        raise BlockingIOError("terminal output full")

    with _stderr_pty(monkeypatch) as terminal:
        monkeypatch.setattr(_progress_display.os, "write", controlled_write)
        display = _ProgressDisplay(_OptionalStderrDestination())

        if stage != "initial":
            display.update(_DISCOVERY, elapsed_seconds=3.5)
            assert terminal.read() == _acquire(initial)
            assert attempts == [_acquire(initial).encode("utf-8")]

        if stage == "initial":
            display.update(_DISCOVERY, elapsed_seconds=3.5)
        elif stage == "replacement":
            display.update(_METADATA, elapsed_seconds=12.0)
        else:
            display.retire()

        assert len(attempts) == failure_at
        assert terminal.read() == ""

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert len(attempts) == failure_at
        assert terminal.read() == ""


@pytest.mark.parametrize("stage", ("initial", "replacement", "retirement"))
@pytest.mark.parametrize(
    "exception",
    [
        RuntimeError("unexpected delivery failure"),
        KeyboardInterrupt(),
    ],
    ids=("runtime_error", "keyboard_interrupt"),
)
def test_unexpected_delivery_errors_and_interruption_propagate_after_abandon(
    stage, exception, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    failure_at = 1 if stage == "initial" else 2
    attempts: list[bytes] = []
    real_write = os.write

    def controlled_write(descriptor: int, payload: bytes) -> int:
        attempts.append(payload)
        if len(attempts) == failure_at:
            raise exception
        return real_write(descriptor, payload)

    with _stderr_pty(monkeypatch) as terminal:
        monkeypatch.setattr(_progress_display.os, "write", controlled_write)
        display = _ProgressDisplay(_OptionalStderrDestination())

        if stage != "initial":
            display.update(_DISCOVERY, elapsed_seconds=3.5)
            assert terminal.read() == _acquire(initial)

        expected_type = type(exception)
        with pytest.raises(expected_type) as caught:
            if stage == "initial":
                display.update(_DISCOVERY, elapsed_seconds=3.5)
            elif stage == "replacement":
                display.update(_METADATA, elapsed_seconds=12.0)
            else:
                display.retire()

        assert caught.value is exception
        assert len(attempts) == failure_at
        assert terminal.read() == ""

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert len(attempts) == failure_at
        assert terminal.read() == ""


@pytest.mark.parametrize("action", ("update", "retire"))
def test_changed_destination_while_owned_abandons_without_clearing_replacement(
    action, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with (
        PtyTerminal(columns=32, rows=10) as original,
        PtyTerminal(columns=32, rows=10) as replacement,
    ):
        _install_process_stderr(monkeypatch, original.stream)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert original.read() == _acquire(initial)

        _install_process_stderr(monkeypatch, replacement.stream)
        if action == "update":
            display.update(_METADATA, elapsed_seconds=12.0)
        else:
            display.retire()
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()

        assert original.read() == ""
        assert replacement.read() == ""


@pytest.mark.parametrize("action", ("update", "retire"))
def test_repointed_descriptor_while_owned_abandons_without_clearing_replacement_tty(
    action, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with (
        PtyTerminal(columns=32, rows=10) as original,
        PtyTerminal(columns=32, rows=10) as replacement,
    ):
        descriptor = original.stream.fileno()
        saved_descriptor = os.dup(descriptor)
        _install_process_stderr(monkeypatch, original.stream)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert original.read() == _acquire(initial)

        os.dup2(replacement.stream.fileno(), descriptor)
        try:
            if action == "update":
                display.update(_METADATA, elapsed_seconds=12.0)
            else:
                display.retire()
            display.update(_DISCOVERY, elapsed_seconds=3.5)
            display.retire()
        finally:
            os.dup2(saved_descriptor, descriptor)
            os.close(saved_descriptor)

        assert original.read() == ""
        assert replacement.read() == ""


def test_destination_repointed_between_observation_and_submission_is_not_written(
    monkeypatch,
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with (
        PtyTerminal(columns=32, rows=10) as original,
        PtyTerminal(columns=32, rows=10) as replacement,
    ):
        _install_process_stderr(monkeypatch, original.stream)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert original.read() == _acquire(initial)

        descriptor = original.stream.fileno()
        saved_descriptor = os.dup(descriptor)
        real_format = _progress_display._format_progress_frame
        repointed = [False]

        def repointing_format(*args, **kwargs):
            frame = real_format(*args, **kwargs)
            if not repointed[0]:
                os.dup2(replacement.stream.fileno(), descriptor)
                repointed[0] = True
            return frame

        monkeypatch.setattr(
            _progress_display, "_format_progress_frame", repointing_format
        )
        try:
            display.update(_METADATA, elapsed_seconds=12.0)
        finally:
            os.dup2(saved_descriptor, descriptor)
            os.close(saved_descriptor)

        assert repointed[0] is True
        assert original.read() == ""
        assert replacement.read() == ""
        display.retire()
        assert original.read() == ""
        assert replacement.read() == ""


def _new_stderr_text_wrapper(stream: TextIO) -> io.TextIOWrapper:
    # wrap the same open descriptor without taking ownership of closing it
    raw = io.FileIO(stream.fileno(), mode="w", closefd=False)
    return io.TextIOWrapper(
        io.BufferedWriter(raw),
        encoding=stream.encoding or "utf-8",
        errors="strict",
        newline="",
    )


@pytest.mark.parametrize("action", ("update", "retire"))
def test_same_descriptor_stream_substitution_while_owned_abandons(
    action, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=10) as terminal:
        _install_process_stderr(monkeypatch, terminal.stream)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)

        replacement_stream = _new_stderr_text_wrapper(terminal.stream)
        try:
            assert replacement_stream is not terminal.stream
            monkeypatch.setattr(sys, "stderr", replacement_stream)
            monkeypatch.setattr(sys, "__stderr__", replacement_stream)
            if action == "update":
                display.update(_METADATA, elapsed_seconds=12.0)
            else:
                display.retire()
            display.update(_DISCOVERY, elapsed_seconds=3.5)
            display.retire()
            assert terminal.read() == ""
        finally:
            monkeypatch.setattr(sys, "stderr", terminal.stream)
            monkeypatch.setattr(sys, "__stderr__", terminal.stream)
            replacement_stream.close()


def test_same_descriptor_stream_substitution_before_submission_is_not_written(
    monkeypatch,
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with PtyTerminal(columns=32, rows=10) as terminal:
        _install_process_stderr(monkeypatch, terminal.stream)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)

        real_format = _progress_display._format_progress_frame
        replacement_stream = _new_stderr_text_wrapper(terminal.stream)
        substituted = [False]

        def substituting_format(*args, **kwargs):
            frame = real_format(*args, **kwargs)
            if not substituted[0]:
                monkeypatch.setattr(sys, "stderr", replacement_stream)
                monkeypatch.setattr(sys, "__stderr__", replacement_stream)
                substituted[0] = True
            return frame

        monkeypatch.setattr(
            _progress_display, "_format_progress_frame", substituting_format
        )
        try:
            display.update(_METADATA, elapsed_seconds=12.0)
        finally:
            monkeypatch.setattr(sys, "stderr", terminal.stream)
            monkeypatch.setattr(sys, "__stderr__", terminal.stream)
            replacement_stream.close()

        assert substituted[0] is True
        assert terminal.read() == ""
        display.retire()
        assert terminal.read() == ""


def test_destination_observation_ignores_volatile_stat_timestamps(monkeypatch):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    replacement = _frame(_METADATA, columns=32, elapsed_seconds=12.0)
    with _stderr_pty(monkeypatch) as terminal:
        descriptor = terminal.stream.fileno()
        real_fstat = os.fstat
        offset = [0]

        class AdvancingStat:
            def __init__(self, real, seconds):
                for name in dir(real):
                    if not name.startswith("st_"):
                        continue
                    value = getattr(real, name)
                    if name in ("st_atime_ns", "st_mtime_ns", "st_ctime_ns"):
                        value += seconds * 1_000_000_000
                    elif name in ("st_atime", "st_mtime", "st_ctime"):
                        value += seconds
                    setattr(self, name, value)

        def advancing_fstat(target_descriptor: int):
            real = real_fstat(target_descriptor)
            if target_descriptor != descriptor:
                return real
            return AdvancingStat(real, offset[0])

        monkeypatch.setattr(_progress_display.os, "fstat", advancing_fstat)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)

        offset[0] = 1
        display.update(_METADATA, elapsed_seconds=12.0)
        assert terminal.read() == _repaint(replacement)

        offset[0] = 2
        display.retire()
        assert terminal.read() == _CLEAR_REGION


def test_redirected_process_stderr_receives_no_progress_or_terminal_probe(
    tmp_path, monkeypatch
):
    def forbidden_size(*args: object, **kwargs: object) -> object:
        raise AssertionError("redirected destination consulted terminal size")

    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("redirected destination received progress bytes")

    output = tmp_path / "stderr.txt"
    with output.open("w", encoding="utf-8") as stream:
        _install_process_stderr(monkeypatch, stream)
        monkeypatch.setattr(os, "get_terminal_size", forbidden_size)
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
    assert output.read_text() == ""


@pytest.mark.parametrize("wrapped", (False, True), ids=("raw", "required-wrapper"))
def test_ambiguous_stderr_substitution_suppresses_without_leak(
    wrapped, monkeypatch
):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("substituted stderr received progress bytes")

    with (
        PtyTerminal(columns=32, rows=10) as canonical,
        PtyTerminal(columns=32, rows=10) as substitute,
    ):
        _install_process_stderr(monkeypatch, canonical.stream)
        selected: object = (
            _DeliveryStream(substitute.stream) if wrapped else substitute.stream
        )
        monkeypatch.setattr(sys, "stderr", selected)
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()

        assert canonical.read() == ""
        assert substitute.read() == ""


@pytest.mark.parametrize("wrapped", (False, True), ids=("raw", "required-wrapper"))
def test_substituted_stderr_while_owned_abandons_without_clearing_or_leak(
    wrapped, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with (
        PtyTerminal(columns=32, rows=10) as canonical,
        PtyTerminal(columns=32, rows=10) as substitute,
    ):
        _install_process_stderr(monkeypatch, canonical.stream)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert canonical.read() == _acquire(initial)

        selected: object = (
            _DeliveryStream(substitute.stream) if wrapped else substitute.stream
        )
        monkeypatch.setattr(sys, "stderr", selected)

        def forbidden_write(descriptor: int, payload: bytes) -> int:
            raise AssertionError("substituted destination received progress bytes")

        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()

        assert canonical.read() == ""
        assert substitute.read() == ""


@pytest.mark.parametrize("destination", [object(), "stderr", None])
def test_unsupported_canonical_destinations_suppress(destination, monkeypatch):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("unsupported destination received progress bytes")

    monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
    monkeypatch.setattr(sys, "stderr", destination)
    monkeypatch.setattr(sys, "__stderr__", destination)
    display = _ProgressDisplay(_OptionalStderrDestination())
    display.update(_METADATA, elapsed_seconds=12.0)
    display.retire()


@pytest.mark.parametrize(
    "descriptor", [None, -1, True], ids=("none", "negative", "boolean")
)
def test_nonstandard_stream_fileno_values_suppress(descriptor, monkeypatch):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("malformed destination received progress bytes")

    class MalformedStream:
        encoding = "utf-8"

        def fileno(self):
            return descriptor

    stream = MalformedStream()
    monkeypatch.setattr(sys, "stderr", stream)
    monkeypatch.setattr(sys, "__stderr__", stream)
    monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
    display = _ProgressDisplay(_OptionalStderrDestination())
    display.update(_METADATA, elapsed_seconds=12.0)
    display.retire()


def test_unexpected_destination_selection_error_propagates(monkeypatch):
    selection_calls = 0

    def broken_selection(
        destination: _OptionalStderrDestination, stderr: object
    ) -> None:
        nonlocal selection_calls
        selection_calls += 1
        raise ZeroDivisionError("unexpected selection failure")

    monkeypatch.setattr(
        _OptionalStderrDestination, "_select_stream", broken_selection
    )
    display = _ProgressDisplay(_OptionalStderrDestination())
    with pytest.raises(ZeroDivisionError):
        display.update(_METADATA, elapsed_seconds=12.0)

    display.update(_METADATA, elapsed_seconds=12.0)
    display.retire()
    assert selection_calls == 1


def test_nonstandard_canonical_stream_with_matching_descriptor_suppresses(
    monkeypatch,
):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("nonstandard canonical stream received progress bytes")

    with _stderr_pty(monkeypatch) as terminal:

        class NonstandardStderr:
            encoding = "utf-8"

            def fileno(self) -> int:
                return terminal.stream.fileno()

            def isatty(self) -> bool:
                return True

        stream = NonstandardStderr()
        monkeypatch.setattr(sys, "stderr", stream)
        monkeypatch.setattr(sys, "__stderr__", stream)
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()


def test_wrong_standard_descriptor_with_matching_stream_suppresses(monkeypatch):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("wrong descriptor received progress bytes")

    with (
        PtyTerminal(columns=32, rows=10) as expected,
        PtyTerminal(columns=32, rows=10) as other,
    ):
        _install_process_stderr(monkeypatch, expected.stream)
        monkeypatch.setattr(sys, "stderr", other.stream)
        monkeypatch.setattr(sys, "__stderr__", other.stream)
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()


def test_capturing_delivery_stream_subclass_is_not_peeled(monkeypatch):
    intercepted: list[str] = []

    class CapturingDeliveryStream(_DeliveryStream):
        def write(self, text: str) -> int:
            intercepted.append(text)
            return super().write(text)

        def flush(self) -> None:
            intercepted.append("flush")
            super().flush()

    with _stderr_pty(monkeypatch) as terminal:
        wrapper = CapturingDeliveryStream(terminal.stream)
        monkeypatch.setattr(sys, "stderr", wrapper)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert intercepted == []
        assert wrapper.failures == []
        assert terminal.read() == ""


@pytest.mark.parametrize("method", ("write", "flush"))
def test_required_wrapper_instance_method_override_is_not_peeled(
    method, monkeypatch
):
    with _stderr_pty(monkeypatch) as terminal:
        wrapper = _DeliveryStream(terminal.stream)

        def intercept(*args: object) -> int:
            raise AssertionError("instance-overridden wrapper method called")

        monkeypatch.setattr(wrapper, method, intercept)
        monkeypatch.setattr(sys, "stderr", wrapper)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert wrapper.failures == []
        assert terminal.read() == ""


@pytest.mark.parametrize(
    ("layer", "method"),
    [
        (layer, method)
        for layer in ("stream", "buffer", "raw")
        for method in ("write", "flush", "fileno")
    ],
)
def test_instance_overrides_on_stderr_layers_suppress_observation(
    layer, method, monkeypatch
):
    with _stderr_pty(monkeypatch) as terminal:
        stream = cast(io.TextIOWrapper, terminal.stream)
        buffer = getattr(stream, "buffer")
        target = {
            "stream": stream,
            "buffer": buffer,
            "raw": getattr(buffer, "raw"),
        }[layer]

        def override(*args: object) -> None:
            # benign no-op so closing the PTY stream in teardown can flush
            return None

        monkeypatch.setattr(target, method, override)
        assert _OptionalStderrDestination().observe() is None


def test_nested_required_delivery_wrapper_is_not_peeled(monkeypatch):
    with _stderr_pty(monkeypatch) as terminal:
        inner = _DeliveryStream(terminal.stream)
        outer = _DeliveryStream(cast(TextIO, inner))
        monkeypatch.setattr(sys, "stderr", outer)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert inner.failures == []
        assert outer.failures == []
        assert terminal.read() == ""


def test_optional_delivery_does_not_flush_shared_stderr_buffer(monkeypatch):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with _stderr_pty(monkeypatch) as terminal:
        wrapper = _DeliveryStream(terminal.stream)
        monkeypatch.setattr(sys, "stderr", wrapper)
        terminal.stream.write("Buffered")
        assert terminal.read() == ""
        display = _ProgressDisplay(_OptionalStderrDestination())

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)
        display.retire()
        assert terminal.read() == _CLEAR_REGION
        terminal.stream.flush()
        assert terminal.read() == "Buffered"


def test_unsupported_encoding_suppresses_on_real_pty(monkeypatch):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("ineligible encoding received progress bytes")

    with _stderr_pty(monkeypatch, columns=33, encoding="utf-7") as terminal:
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert terminal.read() == ""


def test_submit_rejects_empty_and_unavailable_operations_without_writing(
    monkeypatch,
):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("rejected operation reached physical write")

    with _stderr_pty(monkeypatch) as terminal:
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        destination = _OptionalStderrDestination()
        observation = destination.observe()
        assert observation is not None
        assert destination.submit("", observation) is False

        monkeypatch.setattr(sys, "stderr", "substitute")
        assert destination.submit("frame", observation) is False
        monkeypatch.setattr(sys, "stderr", terminal.stream)

        monkeypatch.setattr(sys, "__stderr__", object())
        assert destination.submit("frame", observation) is False


def test_submit_strictly_rejects_unencodable_operation(monkeypatch):
    def forbidden_write(descriptor: int, payload: bytes) -> int:
        raise AssertionError("unencodable operation reached physical write")

    with _stderr_pty(monkeypatch, encoding="ascii"):
        destination = _OptionalStderrDestination()
        observation = destination.observe()
        assert observation is not None
        monkeypatch.setattr(_progress_display.os, "write", forbidden_write)
        assert destination.submit("█", observation) is False


def test_optional_delivery_leaves_required_wrapper_accounting_and_history_untouched(
    monkeypatch,
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with _stderr_pty(monkeypatch) as terminal:
        wrapper = _DeliveryStream(terminal.stream)
        monkeypatch.setattr(sys, "stderr", wrapper)
        failure_history = wrapper.failures
        existing = OSError("required delivery failed")
        failure_history.append(existing)
        display = _ProgressDisplay(_OptionalStderrDestination())

        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)
        assert wrapper.failures is failure_history and failure_history == [existing]

        real_write = os.write
        monkeypatch.setattr(
            _progress_display.os,
            "write",
            lambda descriptor, payload: (_ for _ in ()).throw(
                OSError("optional delivery failed")
            ),
        )
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert wrapper.failures is failure_history
        assert failure_history == [existing]
        assert wrapper.stream is terminal.stream
        assert terminal.read() == ""

        monkeypatch.setattr(_progress_display.os, "write", real_write)
        succeeding = _ProgressDisplay(_OptionalStderrDestination())
        succeeding.update(_DISCOVERY, elapsed_seconds=3.5)
        succeeding.retire()
        assert terminal.read() == _acquire(initial) + _CLEAR_REGION
        assert wrapper.failures is failure_history
        assert failure_history == [existing]
        assert wrapper.stream is terminal.stream


def test_failed_optional_erase_replay_does_not_precede_required_output(monkeypatch):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with _stderr_pty(monkeypatch) as terminal:
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)

        filler = _fill_pty(terminal)
        assert filler > 0
        display.retire()
        assert terminal.read() == "x" * filler

        terminal.stream.write("Permanent\n")
        terminal.stream.flush()
        assert terminal.read() == "Permanent\n"

        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert terminal.read() == ""


@pytest.mark.parametrize("exception_type", (KeyboardInterrupt, RuntimeError))
def test_interruption_during_retirement_validation_abandons_without_delivery(
    exception_type, monkeypatch
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with _stderr_pty(monkeypatch) as terminal:
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)

        interruption = exception_type("retirement validation interrupted")
        should_interrupt = [False]
        real_get_terminal_size = os.get_terminal_size

        def checking_terminal_size(descriptor: int):
            if should_interrupt[0]:
                raise interruption
            return real_get_terminal_size(descriptor)

        attempts = []
        real_write = os.write

        def recording_write(descriptor: int, payload: bytes) -> int:
            attempts.append((descriptor, payload))
            return real_write(descriptor, payload)

        monkeypatch.setattr(
            _progress_display.os, "get_terminal_size", checking_terminal_size
        )
        monkeypatch.setattr(_progress_display.os, "write", recording_write)

        should_interrupt[0] = True
        with pytest.raises(exception_type) as caught:
            display.retire()

        assert caught.value is interruption
        assert attempts == []
        assert terminal.read() == ""

        should_interrupt[0] = False
        display.retire()
        display.update(_METADATA, elapsed_seconds=12.0)
        display.retire()
        assert attempts == []
        assert terminal.read() == ""


def test_interruption_in_delivery_revalidation_abandons_without_delivery(
    monkeypatch,
):
    initial = _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    with _stderr_pty(monkeypatch) as terminal:
        destination = _OptionalStderrDestination()
        display = _ProgressDisplay(destination)
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        assert terminal.read() == _acquire(initial)

        prepared = [False]
        inject_interrupt = [False]
        real_format = _progress_display._format_progress_frame

        def tracking_format(*args, **kwargs):
            prepared[0] = True
            return real_format(*args, **kwargs)

        interruption = KeyboardInterrupt("delivery revalidation interrupted")
        real_observe = destination.observe

        def checking_observe():
            if inject_interrupt[0] and prepared[0]:
                raise interruption
            return real_observe()

        monkeypatch.setattr(
            _progress_display, "_format_progress_frame", tracking_format
        )
        monkeypatch.setattr(destination, "observe", checking_observe)
        attempts = []
        real_write = os.write

        def recording_write(descriptor: int, payload: bytes) -> int:
            attempts.append((descriptor, payload))
            return real_write(descriptor, payload)

        monkeypatch.setattr(_progress_display.os, "write", recording_write)
        inject_interrupt[0] = True
        with pytest.raises(KeyboardInterrupt) as caught:
            display.update(_METADATA, elapsed_seconds=12.0)

        assert caught.value is interruption
        assert prepared[0] is True
        assert attempts == []
        assert terminal.read() == ""

        inject_interrupt[0] = False
        display.retire()
        display.update(_DISCOVERY, elapsed_seconds=3.5)
        display.retire()
        assert attempts == []
        assert terminal.read() == ""


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _subprocess_env(marker: Path) -> dict[str, str]:
    return {**os.environ, "AFYNA_OPTIONAL_FAILURE_MARKER": str(marker)}


@contextmanager
def _process_pty(
    *, columns: int = 32, rows: int = 10
) -> Iterator[tuple[int, int]]:
    master, slave = pty.openpty()
    try:
        attributes = termios.tcgetattr(slave)
        attributes[1] &= ~termios.OPOST
        termios.tcsetattr(slave, termios.TCSANOW, attributes)
        fcntl.ioctl(
            master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0)
        )
        os.set_blocking(master, False)
        yield master, slave
    finally:
        os.close(master)
        os.close(slave)


def _read_available(descriptor: int) -> bytes:
    chunks = []
    while True:
        try:
            chunk = os.read(descriptor, 65_536)
        except BlockingIOError:
            break
        except OSError as error:
            if error.errno == errno.EIO:
                break
            raise
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


@dataclass(frozen=True)
class _PtyProcessResult:
    returncode: int
    stdout: bytes
    stderr_output: bytes


def _run_python(
    code: str,
    *args: str,
    flags: Sequence[str] = (),
    stdout: int | None = subprocess.PIPE,
    stderr: int | None = subprocess.PIPE,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, *flags, "-c", code, *args],
        cwd=PROJECT_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        env=env,
        timeout=20,
    )


def _run_python_on_pty(
    code: str,
    *args: str,
    flags: Sequence[str] = (),
    stdout: int = subprocess.PIPE,
    env: dict[str, str] | None = None,
) -> _PtyProcessResult:
    with _process_pty() as (master, slave):
        result = _run_python(
            code,
            *args,
            flags=flags,
            stdout=stdout,
            stderr=slave,
            env=env,
        )
        output = _read_available(master)
    return _PtyProcessResult(result.returncode, result.stdout, output)


@contextmanager
def _popen_on_pty(
    code: str,
    *args: str,
    env: dict[str, str] | None = None,
    pass_fds: tuple[int, ...] = (),
) -> Iterator[tuple[subprocess.Popen[bytes], int]]:
    with _process_pty() as (master, slave):
        proc = subprocess.Popen(
            [sys.executable, "-c", code, *args],
            cwd=PROJECT_ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=slave,
            env=env,
            pass_fds=pass_fds,
        )
        try:
            yield proc, master
        finally:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()


_OPTIONAL_FAILURE_PRELUDE = r"""
import os, sys
import afyna._progress_display as progress_display
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

def run_optional_failure():
    real_os_write = os.write
    attempts = []
    def fail_optional_write(descriptor, payload):
        attempts.append(payload)
        return 0
    progress_display.os.write = fail_optional_write
    try:
        display = _ProgressDisplay(_OptionalStderrDestination())
        display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
        display.update(FileDiscoveryProgress(1285), elapsed_seconds=4.0)
        display.retire()
    finally:
        progress_display.os.write = real_os_write
    if len(attempts) != 1 or not attempts[0]:
        raise RuntimeError(f"optional attempts: {attempts!r}")
    with open(os.environ["AFYNA_OPTIONAL_FAILURE_MARKER"], "w", encoding="utf-8") as marker:
        marker.write(str(len(attempts)))
"""


_BACKPRESSURE_PRELUDE = r"""
import os, sys
import afyna._progress_display as progress_display
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

def fill_stderr():
    os.set_blocking(2, False)
    count = 0
    while True:
        try:
            count += os.write(2, b"x")
        except BlockingIOError:
            return count
"""


def test_subprocess_redirected_stderr_keeps_only_permanent_output():
    code = r"""
import sys
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
sys.stderr.write("Permanent\n")
sys.stderr.flush()
"""
    result = _run_python(code)

    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b"Permanent\n"


def test_subprocess_unbuffered_stderr_supports_optional_delivery():
    code = r"""
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
"""
    result = _run_python_on_pty(code, flags=("-u",))

    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr_output == (
        _acquire(_frame(_DISCOVERY, columns=32, elapsed_seconds=3.5))
        + _CLEAR_REGION
    ).encode("utf-8")


def test_subprocess_stdout_alias_substitution_does_not_receive_progress():
    code = r"""
import sys
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

sys.stderr = sys.__stderr__ = sys.stdout
display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
"""
    with (
        _process_pty() as (stdout_master, stdout_slave),
        _process_pty() as (stderr_master, stderr_slave),
    ):
        result = _run_python(code, stdout=stdout_slave, stderr=stderr_slave)
        stdout_output = _read_available(stdout_master)
        stderr_output = _read_available(stderr_master)

    assert result.returncode == 0
    assert stdout_output == b""
    assert stderr_output == b""


def test_subprocess_stdout_stream_with_lying_fileno_does_not_impersonate_stderr():
    code = r"""
import os, sys
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

sys.stderr = sys.__stderr__ = sys.stdout
sys.stderr.fileno = lambda: 2
display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
sys.stderr.write("Required\n")
sys.stderr.flush()
os._exit(0)
"""
    with (
        _process_pty() as (stdout_master, stdout_slave),
        _process_pty() as (stderr_master, stderr_slave),
    ):
        result = _run_python(code, stdout=stdout_slave, stderr=stderr_slave)
        stdout_output = _read_available(stdout_master)
        stderr_output = _read_available(stderr_master)

    assert result.returncode == 0, stderr_output
    assert stdout_output == b"Required\n"
    assert stderr_output == b""


@pytest.mark.parametrize(
    ("mode", "override_target"),
    (
        ("", "stream"),
        ("-u", "stream"),
        ("", "buffer"),
    ),
    ids=("stream_write", "unbuffered_stream_write", "buffer_write"),
)
def test_subprocess_instance_method_override_suppresses_optional_delivery(
    mode, override_target
):
    code = r"""
import os, sys
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

captured = []
def capture(payload):
    captured.append(payload)
    return len(payload)

target = sys.argv[1]
if target == "stream":
    sys.stderr.write = capture
elif target == "buffer":
    sys.stderr.buffer.write = capture
else:
    raise RuntimeError(f"unknown override target: {target}")

display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
optional_captures = len(captured)
sys.stderr.write("Required\n")
os.write(1, f"{optional_captures} {len(captured)}\n".encode("ascii"))
os._exit(0)
"""
    flags = (mode,) if mode else ()
    result = _run_python_on_pty(code, override_target, flags=flags)

    assert result.returncode == 0
    assert result.stdout == b"0 1\n"
    assert result.stderr_output == b""


@pytest.mark.parametrize(
    "closed_descriptors",
    ((0,), (1,), (0, 1)),
    ids=("stdin_closed", "stdout_closed", "stdin_stdout_closed"),
)
def test_subprocess_closed_standard_descriptors_stay_closed(closed_descriptors):
    code = r"""
import errno, os, sys
from afyna._progress_display import _OptionalStderrDestination, _ProgressDisplay
from afyna.discovery import FileDiscoveryProgress

closed = [int(value) for value in sys.argv[1].split(",")]
for descriptor in closed:
    os.close(descriptor)

def assert_closed(descriptor):
    try:
        os.fstat(descriptor)
    except OSError as error:
        if error.errno == errno.EBADF:
            return
        raise
    raise RuntimeError(f"standard descriptor {descriptor} was reopened")

display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
for descriptor in closed:
    assert_closed(descriptor)
display.retire()
for descriptor in closed:
    assert_closed(descriptor)
os._exit(0)
"""
    closed_list = ",".join(map(str, closed_descriptors))
    result = _run_python_on_pty(code, closed_list)
    expected = (
        _acquire(_frame(_DISCOVERY, columns=32, elapsed_seconds=3.5))
        + _CLEAR_REGION
    ).encode("utf-8")

    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr_output == expected


def test_subprocess_optional_failure_leaves_no_buffered_replay_at_shutdown():
    code = _BACKPRESSURE_PRELUDE + r"""
display = _ProgressDisplay(_OptionalStderrDestination())
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
count = fill_stderr()
real_os_write = os.write
retire_results = []
def observe_retire_write(descriptor, payload):
    try:
        result = real_os_write(descriptor, payload)
    except BaseException as error:
        retire_results.append(error)
        raise
    retire_results.append(result)
    return result
progress_display.os.write = observe_retire_write
display.retire()
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
os.write = real_os_write
if len(retire_results) != 1 or not isinstance(retire_results[0], BlockingIOError):
    raise RuntimeError(f"retire attempts: {retire_results!r}")
sys.stdout.write(f"done {count} {type(retire_results[0]).__name__}\n")
sys.stdout.flush()
"""
    result = _run_python_on_pty(code)

    assert result.returncode == 0
    parts = result.stdout.split()
    assert len(parts) == 3 and parts[0] == b"done"
    fill_count = int(parts[1])
    assert fill_count > 0
    assert parts[2] == b"BlockingIOError"
    assert result.stderr_output == (
        _acquire(_frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)).encode(
            "utf-8"
        )
        + b"x" * fill_count
    )
    assert b"Exception ignored" not in result.stderr_output
    assert b"Traceback" not in result.stderr_output


def test_subprocess_optional_failure_then_required_stderr_success():
    code = _BACKPRESSURE_PRELUDE + r"""
from afyna.cli import _DeliveryStream

delivery = _DeliveryStream(sys.stderr)
sys.stderr = delivery
display = _ProgressDisplay(_OptionalStderrDestination())
count = fill_stderr()
real_os_write = os.write
optional_results = []
def observe_optional_write(descriptor, payload):
    try:
        result = real_os_write(descriptor, payload)
    except BaseException as error:
        optional_results.append(error)
        raise
    optional_results.append(result)
    return result
progress_display.os.write = observe_optional_write
display.update(FileDiscoveryProgress(1284), elapsed_seconds=3.5)
display.retire()
os.write = real_os_write
if len(optional_results) != 1 or not isinstance(optional_results[0], BlockingIOError):
    raise RuntimeError(f"optional attempts: {optional_results!r}")
if delivery.failures:
    raise RuntimeError("optional failure was recorded")
sys.stdout.write(f"ready {count} {len(optional_results)}\n")
sys.stdout.flush()
sys.stdin.readline()
delivery.write("Permanent\n")
delivery.flush()
if delivery.failures:
    raise RuntimeError("required success recorded failure")
sys.stdout.write("finished\n")
sys.stdout.flush()
"""
    with _popen_on_pty(code) as (proc, master):
        assert proc.stdin is not None and proc.stdout is not None
        stdout_ready, _, _ = select.select([proc.stdout], [], [], 10)
        assert stdout_ready
        ready = proc.stdout.readline()
        parts = ready.split()
        assert len(parts) == 3 and parts[0] == b"ready"
        fill_count = int(parts[1])
        assert fill_count > 0 and parts[2] == b"1"
        assert _read_available(master) == b"x" * fill_count

        proc.stdin.write(b"go\n")
        proc.stdin.flush()
        proc.stdin.close()
        proc.wait(timeout=20)
        remaining_stdout = proc.stdout.read()
        output = _read_available(master)

    assert proc.returncode == 0
    assert remaining_stdout == b"finished\n"
    assert output == b"Permanent\n"


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /dev/full")
def test_subprocess_optional_failure_then_required_stdout_failure(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    marker = tmp_path / "optional-failure"
    code = _OPTIONAL_FAILURE_PRELUDE + r"""
from afyna import cli

original_run_inspection = cli._run_inspection
def run_inspection(argv):
    run_optional_failure()
    return original_run_inspection(argv)

cli._run_inspection = run_inspection
sys.exit(cli.main())
"""
    acquisition = _acquire(
        _frame(_DISCOVERY, columns=32, elapsed_seconds=3.5)
    ).encode("utf-8")
    full_fd = os.open("/dev/full", os.O_WRONLY)
    try:
        result = _run_python_on_pty(
            code,
            "inspect",
            str(empty),
            stdout=full_fd,
            env=_subprocess_env(marker),
        )
    finally:
        os.close(full_fd)

    output = result.stderr_output
    assert marker.read_text() == "1"
    assert result.returncode == 1
    assert acquisition not in output
    assert _CLEAR_REGION.encode("utf-8") not in output
    assert output.count(b"could not write standard output") == 1
    assert b"Files discovered: 0" in output
    assert b"Traceback" not in output
    assert b"Exception ignored" not in output


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /dev/full")
def test_subprocess_optional_failure_then_required_stderr_failure(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    marker = tmp_path / "optional-failure"
    code = _OPTIONAL_FAILURE_PRELUDE + r"""
from afyna import cli

original_run_inspection = cli._run_inspection
def run_inspection(argv):
    run_optional_failure()
    full_fd = os.open("/dev/full", os.O_WRONLY)
    os.dup2(full_fd, 2)
    if full_fd != 2:
        os.close(full_fd)
    return original_run_inspection(argv)

cli._run_inspection = run_inspection
sys.exit(cli.main())
"""
    result = _run_python_on_pty(
        code, "inspect", str(empty), env=_subprocess_env(marker)
    )

    assert marker.read_text() == "1"
    assert result.returncode == 1
    assert result.stdout == b""
    assert result.stderr_output == b""
    assert b"Traceback" not in result.stderr_output
    assert b"Exception ignored" not in result.stderr_output


def test_subprocess_optional_failure_then_unexpected_execution_error(tmp_path):
    marker = tmp_path / "optional-failure"
    code = _OPTIONAL_FAILURE_PRELUDE + r"""
from afyna import cli

def run_inspection(argv):
    run_optional_failure()
    raise RuntimeError("inspection exploded")

cli._run_inspection = run_inspection
sys.exit(cli.main())
"""
    result = _run_python_on_pty(
        code, "inspect", "/unused", env=_subprocess_env(marker)
    )

    assert marker.read_text() == "1"
    assert result.returncode == 1
    assert result.stdout == b""
    assert result.stderr_output == (
        b"afyna: inspection failed: RuntimeError: inspection exploded\n"
    )
    assert b"Traceback" not in result.stderr_output
    assert b"Exception ignored" not in result.stderr_output


def test_subprocess_optional_failure_then_sigint_is_silent_status_130(tmp_path):
    marker = tmp_path / "optional-failure"
    code = _OPTIONAL_FAILURE_PRELUDE + r"""
import time
from afyna import cli

ready_fd = int(sys.argv[1])
def run_inspection(argv):
    run_optional_failure()
    os.write(ready_fd, b"1")
    os.close(ready_fd)
    time.sleep(30)
    return 0

cli._run_inspection = run_inspection
sys.exit(cli.main())
"""
    read_fd, write_fd = os.pipe()
    try:
        with _popen_on_pty(
            code,
            str(write_fd),
            env=_subprocess_env(marker),
            pass_fds=(write_fd,),
        ) as (proc, master):
            os.close(write_fd)
            write_fd = -1
            try:
                ready, _, _ = select.select([read_fd], [], [], 10)
                assert ready
                assert os.read(read_fd, 1) == b"1"
                assert marker.read_text() == "1"
                proc.send_signal(signal.SIGINT)
                out, _ = proc.communicate(timeout=10)
                output = _read_available(master)
            finally:
                if write_fd != -1:
                    os.close(write_fd)
    finally:
        os.close(read_fd)

    assert proc.returncode == 130
    assert out == b""
    assert output == b""
    assert b"Traceback" not in output
    assert b"Exception ignored" not in output
