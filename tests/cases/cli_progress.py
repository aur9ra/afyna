# SPDX-License-Identifier: MPL-2.0

"""CLI live-progress composition, ownership handoff, and process integration."""

import contextlib
import errno
import fcntl
import io
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from afyna import (
    AudioFileObservation,
    FileDiscoveryInventory,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
    cli,
)
from afyna import _progress_display
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress
from tests.support.terminal import PtyTerminal

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(autouse=True)
def _terminal_environment(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TTY_INTERACTIVE", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)


class _Stream:
    def __init__(
        self,
        *,
        isatty: bool = False,
        name: str = "",
        events: list[tuple] | None = None,
        clock: list[float] | None = None,
    ):
        self._isatty = isatty
        self._name = name
        self._events = events
        self._clock = clock
        self.value = ""
        self.writes: list[str] = []
        self.flushes = 0

    def isatty(self) -> bool:
        if self._clock is not None:
            self._clock[0] += 17.0
        return self._isatty

    def write(self, text: str) -> int:
        if self._events is not None:
            self._events.append(("write", self._name))
        if self._clock is not None:
            self._clock[0] += 11.0
        self.writes.append(text)
        self.value += text
        return len(text)

    def flush(self) -> None:
        self.flushes += 1
        if self._events is not None:
            self._events.append(("flush", self._name))
        if self._clock is not None:
            self._clock[0] += 13.0


class _GateSpy:
    """Controlled redraw gate recording updates, retirements, and work cost."""

    def __init__(
        self,
        clock: list[float],
        events: list[tuple],
        *,
        update_cost: float = 0.0,
        retire_cost: float = 0.0,
        retire_failure: BaseException | None = None,
    ):
        self._clock = clock
        self._events = events
        self._update_cost = update_cost
        self._retire_cost = retire_cost
        self._retire_failure = retire_failure
        self.updates: list[tuple[object, float]] = []
        self.retire_calls = 0
        self._retired = False

    def update(self, progress: object, *, elapsed_seconds: float) -> None:
        self.updates.append((progress, elapsed_seconds))
        self._events.append(("update", progress))
        self._clock[0] += self._update_cost

    def retire(self) -> None:
        # like the real display, retirement work happens at most once per gate
        if self._retired:
            return
        self._retired = True
        self.retire_calls += 1
        self._events.append(("retire",))
        self._clock[0] += self._retire_cost
        if self._retire_failure is not None:
            raise self._retire_failure


def _install_streams(
    monkeypatch,
    *,
    stdout_isatty: bool = False,
    stderr_isatty: bool = False,
    events: list[tuple] | None = None,
    clock: list[float] | None = None,
) -> tuple[_Stream, _Stream]:
    stdout = _Stream(
        isatty=stdout_isatty, name="stdout", events=events, clock=clock
    )
    stderr = _Stream(
        isatty=stderr_isatty, name="stderr", events=events, clock=clock
    )
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    return stdout, stderr


def _install_gate(
    monkeypatch, clock: list[float], events: list[tuple], **gate_kwargs
) -> _GateSpy:
    spy = _GateSpy(clock, events, **gate_kwargs)

    def make_gate():
        clock[0] += 100.0  # presentation setup precedes the monotonic start
        events.append(("setup",))
        return spy

    monkeypatch.setattr(cli, "_make_progress_gate", make_gate)
    return spy


def test_launcher_script_targets_explicit_console_handoff():
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as handle:
        config = tomllib.load(handle)
    assert config["project"]["scripts"] == {"afyna": "afyna.cli:_console_main"}


def test_live_phase_order_and_elapsed_boundaries(monkeypatch):
    source = Path("/work/source")
    clock = [1000.0]
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events, clock=clock)
    gate = _install_gate(
        monkeypatch, clock, events, update_cost=6.0, retire_cost=50.0
    )
    monkeypatch.setattr(cli.time, "monotonic", lambda: clock[0])

    path = source / "track.flac"
    discovery_inventory = FileDiscoveryInventory(files=[path])
    metadata_inventory = MetadataObservationInventory(
        occurrences=(
            MetadataObservationOccurrence(path, AudioFileObservation(path, ())),
        ),
        discovery_errors=(),
    )

    original_parse = cli._parse_arguments

    def tracked_parse(argv):
        parsed = original_parse(argv)
        clock[0] += 30.0
        events.append(("parse",))
        return parsed

    monkeypatch.setattr(cli, "_parse_arguments", tracked_parse)

    def fake_discover(source_directory, *, on_progress=None):
        assert source_directory == source
        assert on_progress is not None
        clock[0] += 3.0
        on_progress(FileDiscoveryProgress(0))
        clock[0] += 2.0
        on_progress(FileDiscoveryProgress(2))
        clock[0] += 1.0
        return discovery_inventory

    def fake_observe(inventory, *, on_progress=None):
        assert inventory is discovery_inventory
        assert on_progress is not None
        clock[0] += 4.0
        on_progress(MetadataInventoryProgress(0, 2))
        clock[0] += 3.0
        on_progress(MetadataInventoryProgress(2, 2))
        clock[0] += 2.0
        # N/N callbacks have not entered grouping
        assert ("update", "grouping") not in events
        events.append(("observe_return",))
        return metadata_inventory

    original_grouping = cli.propose_album_groupings_from_vorbis_comment_inventory

    def tracked_grouping(inventory):
        assert inventory is metadata_inventory
        events.append(("grouping_call",))
        result = original_grouping(inventory)
        clock[0] += 10.0
        return result

    original_format = cli.format_album_grouping_report

    def tracked_format(result, *, extended=False, color=False):
        events.append(("format_grouping",))
        formatted = original_format(result, extended=extended, color=color)
        clock[0] += 4.0
        return formatted

    original_prepare = cli._prepare_inspection_stderr

    def tracked_prepare(inventory, source_dir, *, color=False):
        prepared = original_prepare(inventory, source_dir, color=color)
        clock[0] += 5.0
        events.append(("prepare_stderr",))
        return prepared

    original_assemble = cli._assemble_inspection_stderr

    def tracked_assemble(prepared, elapsed_seconds, *, color=False):
        events.append(("assemble", elapsed_seconds))
        clock[0] += 7.0
        return original_assemble(prepared, elapsed_seconds, color=color)

    monkeypatch.setattr(cli, "discover_files", fake_discover)
    monkeypatch.setattr(cli, "observe_metadata_inventory", fake_observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", tracked_grouping
    )
    monkeypatch.setattr(cli, "format_album_grouping_report", tracked_format)
    monkeypatch.setattr(cli, "_prepare_inspection_stderr", tracked_prepare)
    monkeypatch.setattr(cli, "_assemble_inspection_stderr", tracked_assemble)

    status = cli._run_inspection(["inspect", str(source)], live_progress=True)

    assert status == 0
    assert [p for p, _ in gate.updates] == [
        FileDiscoveryProgress(0),
        FileDiscoveryProgress(2),
        MetadataInventoryProgress(0, 2),
        MetadataInventoryProgress(2, 2),
        "grouping",
    ]
    # elapsed samples include prior work and synchronous gate updates only
    assert [elapsed for _, elapsed in gate.updates] == [
        3.0,
        11.0,
        22.0,
        31.0,
        39.0,
    ]

    kinds = [event[0] for event in events]
    assert kinds.index("parse") < kinds.index("setup")
    assert kinds.index("observe_return") < kinds.index("grouping_call")
    grouping_event_index = events.index(("update", "grouping"))
    assert events[grouping_event_index + 1] == ("grouping_call",)
    retire_index = kinds.index("retire")
    assemble_index = next(i for i, e in enumerate(events) if e[0] == "assemble")
    first_write = next(i for i, e in enumerate(events) if e[0] == "write")
    assert grouping_event_index < retire_index < assemble_index < first_write
    # no pre-progress or pre-retirement writes or flushes of any kind
    assert "write" not in kinds[:retire_index]
    assert "flush" not in kinds[:retire_index]

    # 64 s measured interval; setup 100, retire 50, assembly 7, writes/flushes excluded
    assert gate.retire_calls == 1
    assert events[assemble_index] == ("assemble", 64.0)
    assert "Elapsed: 01:04" in stderr.value
    assert stderr.value.startswith("─")
    assert stdout.value.startswith("Album grouping\n")


def test_live_empty_inventory_enters_grouping_after_zero_over_zero(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()

    clock = [0.0]
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events, clock=clock)
    gate = _install_gate(monkeypatch, clock, events)

    original_observe = cli.observe_metadata_inventory
    original_grouping = cli.propose_album_groupings_from_vorbis_comment_inventory

    def tracked_observe(inventory, *, on_progress=None):
        result = original_observe(inventory, on_progress=on_progress)
        events.append(("observe_return",))
        return result

    def tracked_grouping(inventory):
        events.append(("grouping_call",))
        return original_grouping(inventory)

    monkeypatch.setattr(cli, "observe_metadata_inventory", tracked_observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", tracked_grouping
    )

    assert cli._run_inspection(["inspect", str(source)], live_progress=True) == 0

    assert [progress for progress, _ in gate.updates] == [
        FileDiscoveryProgress(0),
        MetadataInventoryProgress(0, 0),
        "grouping",
    ]
    kinds = [event[0] for event in events]
    assert kinds.index("observe_return") < kinds.index("grouping_call")
    assert gate.retire_calls == 1
    assert "Files discovered: 0   Metadata observed: 0" in stderr.value
    assert stdout.value.startswith("Album grouping\n")


@pytest.mark.parametrize("failure_kind", ("error", "interrupt"))
def test_live_failure_after_metadata_nn_skips_grouping_and_retires(
    tmp_path, monkeypatch, failure_kind
):
    failure: BaseException = (
        RuntimeError("failure after N/N")
        if failure_kind == "error"
        else KeyboardInterrupt()
    )
    clock = [10.0]
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events, clock=clock)
    gate = _install_gate(monkeypatch, clock, events)

    path = tmp_path / "a.flac"
    discovery_inventory = FileDiscoveryInventory(files=[path])

    def fake_discover(source, *, on_progress=None):
        return discovery_inventory

    def failing_observe(inventory, *, on_progress=None):
        assert on_progress is not None
        on_progress(MetadataInventoryProgress(1, 1))
        raise failure

    def forbidden_grouping(inventory):
        raise AssertionError("grouping called after failed metadata inventory")

    monkeypatch.setattr(cli, "discover_files", fake_discover)
    monkeypatch.setattr(cli, "observe_metadata_inventory", failing_observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", forbidden_grouping
    )

    with pytest.raises(BaseException) as raised:
        cli._run_inspection(["inspect", str(tmp_path)], live_progress=True)

    assert raised.value is failure
    assert [p for p, _ in gate.updates] == [MetadataInventoryProgress(1, 1)]
    assert gate.retire_calls == 1
    assert ("retire",) in events
    assert stdout.writes == [] and stderr.writes == []


@pytest.mark.parametrize(
    "retire_failure", [RuntimeError("retire boom"), KeyboardInterrupt()]
)
def test_standalone_retirement_failure_propagates_without_permanent_output(
    tmp_path, monkeypatch, retire_failure
):
    clock = [0.0]
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events, clock=clock)
    gate = _install_gate(
        monkeypatch, clock, events, retire_failure=retire_failure
    )

    def forbidden_assemble(*args, **kwargs):
        raise AssertionError("assembly ran after failed retirement")

    monkeypatch.setattr(cli, "_assemble_inspection_stderr", forbidden_assemble)

    with pytest.raises(BaseException) as raised:
        cli._run_inspection(["inspect", str(tmp_path)], live_progress=True)

    assert raised.value is retire_failure
    assert gate.retire_calls == 1
    assert stdout.writes == [] and stderr.writes == []
    assert not any(event[0] in ("write", "flush") for event in events)


@pytest.mark.parametrize(
    ("primary_kind", "retire_failure"),
    (
        ("error", RuntimeError("secondary retire failure")),
        ("error", KeyboardInterrupt()),
        ("interrupt", RuntimeError("secondary retire failure")),
        ("interrupt", KeyboardInterrupt()),
    ),
)
def test_retirement_failure_preserves_primary_through_process_boundary(
    tmp_path, monkeypatch, primary_kind, retire_failure
):
    primary: BaseException = (
        RuntimeError("primary discovery failure")
        if primary_kind == "error"
        else KeyboardInterrupt()
    )
    clock = [0.0]
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events, clock=clock)
    gate = _install_gate(
        monkeypatch, clock, events, retire_failure=retire_failure
    )
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])

    def failing_discover(source, *, on_progress=None):
        raise primary

    monkeypatch.setattr(cli, "discover_files", failing_discover)

    status = cli._console_main()

    assert gate.retire_calls == 1
    assert stdout.value == ""
    if primary_kind == "error":
        assert status == 1
        assert (
            stderr.value
            == "afyna: inspection failed: RuntimeError: primary discovery failure\n"
        )
    else:
        assert status == 130
        assert stderr.value == ""


def test_standalone_retirement_failure_at_process_boundary(tmp_path, monkeypatch):
    stdout, stderr = _install_streams(monkeypatch)
    clock = [0.0]
    events: list[tuple] = []
    gate = _install_gate(
        monkeypatch, clock, events, retire_failure=RuntimeError("late teardown fault")
    )
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])

    assert cli._console_main() == 1
    assert gate.retire_calls == 1
    assert stdout.value == ""
    assert stderr.value == "afyna: inspection failed: RuntimeError: late teardown fault\n"


def _make_source_scenario(tmp_path: Path, scenario: str) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    if scenario == "clean":
        shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "good.flac")
    elif scenario == "metadata-failure":
        shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "good.flac")
        (source / "bad.flac").write_bytes(b"not flac")
    elif scenario == "discovery-error":
        (source / "broken.flac").symlink_to(source / "missing.flac")
    elif scenario == "mixed":
        shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "good.flac")
        (source / "bad.flac").write_bytes(b"not flac")
        (source / "broken.flac").symlink_to(source / "missing.flac")
        (source / "notes.txt").write_text("unattempted")
    else:
        raise AssertionError(scenario)
    return source


@pytest.mark.parametrize(
    ("scenario", "expected_status"),
    (
        ("clean", 0),
        ("metadata-failure", 0),
        ("discovery-error", 1),
        ("mixed", 1),
    ),
)
@pytest.mark.parametrize("elapsed_target", (0.0, 59.5, 3661.5))
@pytest.mark.parametrize(
    ("isatty", "no_color"),
    ((False, False), (True, False), (True, True)),
)
def test_permanent_output_matches_static_at_controlled_elapsed(
    tmp_path, monkeypatch, scenario, expected_status, elapsed_target, isatty, no_color
):
    source = _make_source_scenario(tmp_path, scenario)
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    extended_args = ["--extended"] if scenario == "mixed" else []
    original_prepare = cli._prepare_inspection_stderr

    results = []
    setup_counts = []
    for live in (False, True):
        clock = [500.0]
        started: list[float] = []
        events: list[tuple] = []
        stdout, stderr = _install_streams(
            monkeypatch,
            stdout_isatty=isatty,
            stderr_isatty=isatty,
            events=events,
        )
        _install_gate(monkeypatch, clock, events)

        def fake_monotonic() -> float:
            if not started:
                started.append(clock[0])
            return clock[0]

        monkeypatch.setattr(cli.time, "monotonic", fake_monotonic)

        def prepare_at_target(inventory, source_dir, *, color=False, _c=clock):
            prepared = original_prepare(inventory, source_dir, color=color)
            _c[0] = started[0] + elapsed_target
            return prepared

        monkeypatch.setattr(cli, "_prepare_inspection_stderr", prepare_at_target)
        status = cli._run_inspection(
            ["inspect", *extended_args, str(source)], live_progress=live
        )
        results.append((status, stdout.value, stderr.value))
        setup_counts.append(sum(1 for event in events if event[0] == "setup"))

    assert setup_counts == [0, 1]
    assert results[0][0] == results[1][0] == expected_status
    assert results[0] == results[1]
    expected_elapsed = cli._format_duration(elapsed_target)
    assert f"Elapsed: {expected_elapsed}" in ANSI_SGR.sub("", results[1][2])


@pytest.mark.parametrize("action", ("main", "console"))
def test_direct_main_does_not_inherit_handoff_but_console_entry_does(
    tmp_path, monkeypatch, action
):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(source)])
    with PtyTerminal(columns=50, rows=10) as terminal:
        monkeypatch.setattr(sys, "stderr", terminal.stream)
        monkeypatch.setattr(sys, "__stderr__", terminal.stream)
        monkeypatch.setattr(
            _progress_display,
            "_STANDARD_STDERR_DESCRIPTOR",
            terminal.stream.fileno(),
        )
        monkeypatch.setattr(sys, "stdout", io.StringIO())

        status = cli.main() if action == "main" else cli._console_main()
        output = terminal.read()

    assert status == 0
    assert "Files discovered: 1" in output
    if action == "main":
        assert "Discovering files" not in output
        assert "\x1b[2K" not in output
    else:
        assert "Discovering files" in output
        assert "\x1b[2K" in output
        assert output.rindex("\x1b[2K") < output.index("Files discovered:")


def _ordinary_parser_output(args: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with pytest.raises(SystemExit) as exit_info:
            cli._parse_arguments(args)
    code = exit_info.value.code
    assert isinstance(code, int)
    return code, out.getvalue(), err.getvalue()


@contextmanager
def _process_pty(*, columns: int = 80, rows: int = 12) -> Iterator[tuple[int, int]]:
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


def _read_pty_until(descriptor: int, needle: bytes, timeout: float = 10.0) -> bytes:
    chunks: list[bytes] = []
    deadline = time.monotonic() + timeout
    while needle not in b"".join(chunks):
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"timed out waiting for {needle!r}"
        ready, _, _ = select.select([descriptor], [], [], remaining)
        assert ready, f"timed out waiting for {needle!r}"
        try:
            chunk = os.read(descriptor, 65536)
        except OSError as error:
            if error.errno == errno.EIO:
                break
            raise
        assert chunk, f"pty closed while waiting for {needle!r}"
        chunks.append(chunk)
    return b"".join(chunks)


def _read_pty_all(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    while True:
        try:
            chunk = os.read(descriptor, 65536)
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


def _process_env(*, no_color: bool = False) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("NO_COLOR", "TTY_INTERACTIVE")
    }
    env["TERM"] = "xterm-256color"
    env["PYTHONIOENCODING"] = "utf-8"
    if no_color:
        env["NO_COLOR"] = "1"
    return env


CONSOLE_LAUNCH = (
    "import sys\nfrom afyna.cli import _console_main\nsys.exit(_console_main())\n"
)


def _run_with_stderr_pty(
    code: str,
    *args: str,
    env: dict[str, str] | None = None,
) -> tuple[int, bytes, bytes]:
    with _process_pty() as (master, slave):
        proc = subprocess.Popen(
            [sys.executable, "-c", code, *args],
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=slave,
            env=env or _process_env(),
        )
        try:
            out, _ = proc.communicate(timeout=20)
            err = _read_pty_all(master)
            returncode = proc.returncode
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
    assert isinstance(out, bytes)
    assert returncode is not None
    return returncode, out, err


@pytest.mark.parametrize("args", (["--help"], ["inspect", "--help"]))
def test_console_handoff_help_emits_no_progress(args):
    expected_status, expected_out, expected_err = _ordinary_parser_output(args)
    code, out, err = _run_with_stderr_pty(CONSOLE_LAUNCH, *args)
    assert code == expected_status == 0
    assert out.decode() == expected_out
    assert err == expected_err.encode() == b""


@pytest.mark.parametrize("args", (["inspect"], ["inspect", ""], ["inspect", "--bogus", "x"]))
def test_console_handoff_usage_errors_emit_no_progress(args):
    exp_code, exp_out, exp_err = _ordinary_parser_output(args)
    code, out, err = _run_with_stderr_pty(CONSOLE_LAUNCH, *args)
    assert code == exp_code == 2
    assert out.decode() == exp_out == ""
    assert err.decode() == exp_err
    assert b"\x1b[" not in err and b"Discovering" not in err


@pytest.mark.parametrize("no_color", (False, True))
def test_console_pty_live_frames_retire_before_permanent_output(tmp_path, no_color):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")

    code, out, err = _run_with_stderr_pty(
        CONSOLE_LAUNCH,
        "inspect",
        str(source),
        env=_process_env(no_color=no_color),
    )

    assert code == 0
    assert b"Files discovered: 1" not in out
    assert out.startswith(b"Album grouping\n")
    text = err.decode("utf-8")
    assert "Discovering files..." in text
    assert "\x1b[2K" in text
    coverage_index = text.index("─" * 10)
    assert text.rindex("\x1b[2K") < coverage_index
    plain_tail = ANSI_SGR.sub("", text[coverage_index:])
    assert "Files discovered: 1   Metadata observed: 1" in plain_tail
    assert "Traceback" not in text and "Exception ignored" not in text
    if no_color:
        assert "\x1b[38;2;" not in text
    else:
        assert "\x1b[38;2;" in text


def test_console_redirected_stderr_matches_static_output(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")
    stderr_file = tmp_path / "stderr.log"
    with stderr_file.open("wb") as handle:
        result = subprocess.run(
            [sys.executable, "-c", CONSOLE_LAUNCH, "inspect", str(source)],
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=handle,
            env=_process_env(),
            timeout=20,
        )
    err = stderr_file.read_bytes()
    static_code = "import sys; from afyna.cli import main; sys.exit(main())"
    static = subprocess.run(
        [sys.executable, "-c", static_code, "inspect", str(source)],
        cwd=PROJECT_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_process_env(),
        timeout=20,
    )
    assert result.returncode == static.returncode == 0
    assert b"\x1b" not in err and b"Discovering files" not in err
    assert re.sub(rb"Elapsed: [0-9:]+", b"Elapsed: T", err) == re.sub(
        rb"Elapsed: [0-9:]+", b"Elapsed: T", static.stderr
    )
    assert result.stdout == static.stdout


# Inject a failure on the second optional raw submission, after one real frame
# has already reached the PTY. Python buffered writes do not call os.write.
_OPTIONAL_FAILURE_SETUP = r"""
import errno, json, os, sys
from pathlib import Path
import afyna._progress_display as progress_display
from afyna import cli

real_os_write = os.write
optional_attempts = []

def controlled_optional_write(descriptor, payload):
    if descriptor != 2:
        return real_os_write(descriptor, payload)
    optional_attempts.append(len(payload))
    if len(optional_attempts) == 2:
        raise BlockingIOError(errno.EAGAIN, "simulated optional terminal full")
    return real_os_write(descriptor, payload)

progress_display.os.write = controlled_optional_write
"""


def _run_optional_failure_process(
    tmp_path: Path, *, stdout_target, redirect_stderr_to_full: bool = False
):
    marker = tmp_path / "optional-proof.json"
    env = _process_env()
    env["AFYNA_PROOF_PATH"] = str(marker)
    redirect_lines = (
        [
            'full_fd = os.open("/dev/full", os.O_WRONLY)',
            "os.dup2(full_fd, 2)",
            "if full_fd != 2:",
            "    os.close(full_fd)",
        ]
        if redirect_stderr_to_full
        else ["pass"]
    )
    lines = [
        _OPTIONAL_FAILURE_SETUP.rstrip(),
        "delivery_wrappers = []",
        "original_init = cli._DeliveryStream.__init__",
        "def tracking_init(self, stream):",
        "    original_init(self, stream)",
        "    delivery_wrappers.append(self)",
        "cli._DeliveryStream.__init__ = tracking_init",
        "original_prepare = cli._prepare_inspection_stderr",
        "def prepare_then_redirect(*args, **kwargs):",
        "    prepared = original_prepare(*args, **kwargs)",
        *(f"    {line}" for line in redirect_lines),
        "    return prepared",
        "cli._prepare_inspection_stderr = prepare_then_redirect",
        "status = cli._console_main()",
        "progress_display.os.write = real_os_write",
        "proof = {",
        '    "status": status,',
        '    "attempt_count": len(optional_attempts),',
        '    "first_payload_bytes": optional_attempts[0] if optional_attempts else 0,',
        '    "stdout_failures": len(delivery_wrappers[0].failures),',
        '    "stderr_failures": len(delivery_wrappers[1].failures),',
        "}",
        'Path(os.environ["AFYNA_PROOF_PATH"]).write_text(json.dumps(proof), encoding="utf-8")',
        "sys.exit(status)",
    ]
    code = "\n".join(lines) + "\n"
    with _process_pty() as (master, slave):
        proc = subprocess.Popen(
            [sys.executable, "-c", code, "inspect", str(tmp_path / "source")],
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=stdout_target,
            stderr=slave,
            env=env,
        )
        try:
            out, _ = proc.communicate(timeout=20)
            pty_bytes = _read_pty_all(master)
            returncode = proc.returncode
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
    proof = json.loads(marker.read_text(encoding="utf-8"))
    assert returncode is not None
    return returncode, out or b"", pty_bytes, proof


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /dev/full")
def test_optional_failure_attempted_in_process_then_required_success(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")

    code, out, err, proof = _run_optional_failure_process(
        tmp_path, stdout_target=subprocess.PIPE
    )
    # first frame succeeded, second optional submission failed once, no retry/erase
    assert proof["attempt_count"] == 2 and proof["first_payload_bytes"] > 0
    assert proof["status"] == code == 0
    assert proof["stdout_failures"] == 0 and proof["stderr_failures"] == 0
    assert b"Discovering files..." in err
    # only the acquisition cleared each row; no repaint or retirement erase
    assert err.count(b"\x1b[2K") == 4
    assert b"\x1b[1A" not in err
    plain = re.sub(rb"\x1b\[[0-9;]*m", b"", err)
    assert plain.index(b"Discovering files...") < plain.index(b"Files discovered: 1")
    assert b"Files discovered: 1   Metadata observed: 1" in plain
    assert b"inspection failed" not in plain and b"could not write" not in plain
    assert b"Traceback" not in plain and b"Exception ignored" not in plain
    assert out.startswith(b"Album grouping\n")


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /dev/full")
def test_optional_failure_then_genuine_required_stdout_failure(tmp_path):
    (tmp_path / "source").mkdir()
    full_fd = os.open("/dev/full", os.O_WRONLY)
    try:
        code, out, err, proof = _run_optional_failure_process(
            tmp_path, stdout_target=full_fd
        )
    finally:
        os.close(full_fd)

    plain = re.sub(rb"\x1b\[[0-9;]*m", b"", err)
    assert proof["attempt_count"] == 2
    assert proof["status"] == code == 1
    assert proof["stdout_failures"] >= 1 and proof["stderr_failures"] == 0
    assert b"Files discovered:" in plain
    assert err.count(b"could not write standard output") == 1
    assert b"No space left on device" in err
    assert b"simulated optional" not in err
    assert b"Resource temporarily unavailable" not in err
    assert b"Traceback" not in err and b"Exception ignored" not in err


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /dev/full")
def test_optional_failure_then_genuine_required_stderr_failure(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")

    code, out, err, proof = _run_optional_failure_process(
        tmp_path, stdout_target=subprocess.PIPE, redirect_stderr_to_full=True
    )

    assert proof["attempt_count"] == 2
    assert proof["status"] == code == 1
    assert proof["stderr_failures"] >= 1 and proof["stdout_failures"] == 0
    assert out == b""  # coverage stderr flush failed before grouping stdout
    assert b"Traceback" not in err and b"Exception ignored" not in err


def test_failure_after_nn_clears_frame_before_error_report_on_pty(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    code = r"""
from afyna import cli
from afyna.metadata_inventory import MetadataInventoryProgress

def failing_observe(inventory, *, on_progress=None):
    on_progress(MetadataInventoryProgress(1, 1))
    raise RuntimeError("post-NN boom")

cli.observe_metadata_inventory = failing_observe
"""
    code += CONSOLE_LAUNCH
    status, out, err = _run_with_stderr_pty(code, "inspect", str(source))

    assert status == 1 and out == b""
    text = err.decode("utf-8")
    assert "Reading metadata..." in text
    assert "\x1b[2K" in text
    message = "afyna: inspection failed: RuntimeError: post-NN boom\n"
    assert text.endswith(message)
    assert text.rindex("\x1b[2K") < text.index("afyna: inspection failed:")
    assert "Grouping..." not in text
    assert "Files discovered:" not in text and "Album grouping" not in text


def test_real_sigint_while_frame_visible_retires_and_exits_130(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    code = r"""
import time
from afyna import cli

real_discover = cli.discover_files
def blocking_discover(source, *, on_progress=None):
    def wrapped(progress):
        on_progress(progress)
        time.sleep(30)
    return real_discover(source, on_progress=wrapped)

cli.discover_files = blocking_discover
"""
    code += CONSOLE_LAUNCH
    with _process_pty() as (master, slave):
        proc = subprocess.Popen(
            [sys.executable, "-c", code, "inspect", str(source)],
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=slave,
            env=_process_env(),
        )
        try:
            visible = _read_pty_until(master, b"Discovering files...")
            assert b"Discovering files..." in visible
            proc.send_signal(signal.SIGINT)
            out, _ = proc.communicate(timeout=10)
            rest = _read_pty_all(master)
            returncode = proc.returncode
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    assert returncode == 130
    assert out == b""
    assert b"\x1b[2K" in rest
    assert b"Files discovered:" not in rest
    assert b"afyna: inspection failed" not in rest
    assert b"Traceback" not in rest and b"Exception ignored" not in rest

