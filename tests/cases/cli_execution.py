# SPDX-License-Identifier: MPL-2.0

"""Private read-only inspection invocation tests."""

import io
import os
import re
import shutil
from pathlib import Path

import pytest

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    DiscoveryDiagnostic,
    DiscoveryError,
    FileDiscoveryInventory,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
    cli,
)

FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")


class _Stream:
    def __init__(
        self,
        *,
        isatty: bool = False,
        name: str = "",
        log: list[tuple[str, str]] | None = None,
    ):
        self._isatty = isatty
        self._name = name
        self._log = log
        self.value = ""
        self.writes: list[str] = []
        self.flushes = 0

    def isatty(self) -> bool:
        return self._isatty

    def write(self, text: str) -> int:
        if self._log is not None:
            self._log.append(("write", self._name))
        self.writes.append(text)
        self.value += text
        return len(text)

    def flush(self) -> None:
        self.flushes += 1
        if self._log is not None:
            self._log.append(("flush", self._name))


def _assert_clean_stderr_and_grouping(coverage: str, grouping: str) -> None:
    assert coverage.endswith("\n") and not coverage.endswith("\n\n")
    assert grouping.endswith("\n") and not grouping.endswith("\n\n")


def test_real_mixed_source_emits_coverage_and_compact_grouping(tmp_path, capsys):
    source = tmp_path / "source"
    album_a = source / "album-a"
    album_b = source / "album-b"
    album_a.mkdir(parents=True)
    album_b.mkdir()
    first_path = album_a / "blackbird.flac"
    second_path = album_b / "flamenco-road.flac"
    invalid_path = source / "bad.flac"
    notes_path = source / "notes.txt"
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", first_path)
    shutil.copyfile(FIXTURE_AUDIO / "flamenco-road.flac", second_path)
    invalid_path.write_bytes(b"not a FLAC file")
    notes_path.write_text("notes")
    input_paths = (first_path, second_path, invalid_path, notes_path)
    before_bytes = {path: path.read_bytes() for path in input_paths}

    status = cli._run_inspection(["inspect", str(source)])

    captured = capsys.readouterr()
    for path in input_paths:
        assert path.read_bytes() == before_bytes[path]
    assert status == 0
    assert captured.err.startswith("─")
    assert "Files discovered: 4   Metadata observed: 2" in captured.err
    assert "Metadata failures: 1   Not attempted: 1" in captured.err
    assert re.search(r"(?m)^Elapsed: (?:\d{2}:\d{2}|\d+:\d{2}:\d{2})$", captured.err)
    assert "Elapsed:" not in captured.out
    assert "\nMetadata failures\n│ bad.flac\n" in captured.err
    assert captured.out.startswith("Album grouping\n")
    assert "1 candidate - 1 proposed, 0 unresolved" in captured.out
    assert "2 files considered - 0 ungrouped" in captured.out
    assert "+ Fixture Artist One — Fixture Album One (2)" in captured.out
    assert "  Album artist:" not in captured.out
    assert "Files discovered" not in captured.out
    assert "Album grouping" not in captured.err
    assert "\x1b[" not in captured.out
    _assert_clean_stderr_and_grouping(captured.err, captured.out)


def test_partial_discovery_retains_work_emits_both_and_returns_one(tmp_path, capsys):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")
    (source / "broken.flac").symlink_to(source / "missing.flac")

    status = cli._run_inspection(["inspect", str(source)])

    captured = capsys.readouterr()
    assert status == 1
    assert "Files discovered: 1   Metadata observed: 1" in captured.err
    assert "Discovery errors: 1" in captured.err
    assert "\nDiscovery errors\n│ broken.flac\n" in captured.err
    assert "No such file or directory (errno 2)" in captured.err
    assert "1 candidate - 1 proposed, 0 unresolved" in captured.out
    assert "1 file considered - 0 ungrouped" in captured.out
    assert "+ Fixture Artist One — Fixture Album One (1)" in captured.out
    assert captured.out.endswith(
        "Groups marked with + are proposed album groupings based on agreement "
        "in file metadata. These are suggestions and may not represent "
        "complete albums.\n"
    )
    assert "+ Proposed, ? Unresolved" not in captured.out
    assert "Files discovered" not in captured.out
    assert "Album grouping" not in captured.err


def test_empty_and_missing_sources_emit_grouping_and_differ_in_status(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli.time, "monotonic", iter([10.0, 10.0, 20.0, 23.5]).__next__)
    empty = tmp_path / "empty"
    empty.mkdir()

    empty_status = cli._run_inspection(["inspect", str(empty)])
    empty_captured = capsys.readouterr()

    rule = "─" * len("Files discovered: 0   Metadata observed: 0")
    assert empty_status == 0
    assert empty_captured.err == (
        f"{rule}\nFiles discovered: 0   Metadata observed: 0\nElapsed: 00:00\n{rule}\n"
    )
    assert empty_captured.out == (
        "Album grouping\n"
        "0 candidates - 0 proposed, 0 unresolved\n"
        "0 files considered - 0 ungrouped\n"
    )

    missing = tmp_path / "missing"
    missing_status = cli._run_inspection(["inspect", str(missing)])
    missing_captured = capsys.readouterr()

    assert missing_status == 1
    assert missing_captured.err == (
        f"{rule}\n"
        "Files discovered: 0   Metadata observed: 0\n"
        "Discovery errors: 1\n"
        "Elapsed: 00:04\n"
        f"{rule}\n"
        f"{rule}\n"
        "Discovery errors\n"
        "│ .\n"
        "│   No such file or directory (errno 2)\n"
    )
    assert missing_captured.out == empty_captured.out


def test_unattempted_only_source_emits_no_diagnostic_block(tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("notes")

    status = cli._run_inspection(["inspect", str(tmp_path)])

    captured = capsys.readouterr()
    assert status == 0
    assert "Not attempted: 1" in captured.err
    assert "Metadata failures" not in captured.err
    assert "Discovery errors" not in captured.err
    # coverage framing only: two rules, no diagnostic separator
    assert captured.err.count("─") == 2 * len(
        "Files discovered: 1   Metadata observed: 0"
    )
    assert re.search(r"\nElapsed: (?:\d{2}:\d{2}|\d+:\d{2}:\d{2})\n", captured.err)


def test_execution_hands_off_original_evidence_and_preserves_multiplicity(
    monkeypatch, capsys
):
    source = Path("/work/link/../incoming")
    observed = Path("/work/link/../incoming/track.flac")
    discovery_inventory = FileDiscoveryInventory(files=[observed, observed])
    observation = AudioFileObservation(
        observed,
        (
            AudioFileMetadataEntry("ALBUM", "Album"),
            AudioFileMetadataEntry("ALBUMARTIST", "Artist"),
        ),
    )
    occurrence = MetadataObservationOccurrence(observed, observation)
    metadata_inventory = MetadataObservationInventory(
        occurrences=(occurrence, occurrence),
        discovery_errors=(),
    )
    calls = {}
    original_grouping = cli.propose_album_groupings_from_vorbis_comment_inventory

    def fake_discover(source_directory, **kwargs):
        calls["source"] = source_directory
        calls["discover_kwargs"] = kwargs
        return discovery_inventory

    def fake_observe(inventory, **kwargs):
        calls["discovery_inventory"] = inventory
        calls["observe_kwargs"] = kwargs
        return metadata_inventory

    def grouping(inventory):
        calls["grouping_inventory"] = inventory
        return original_grouping(inventory)

    monkeypatch.setattr(cli, "discover_files", fake_discover)
    monkeypatch.setattr(cli, "observe_metadata_inventory", fake_observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", grouping
    )

    status = cli._run_inspection(["inspect", str(source)])

    captured = capsys.readouterr()
    assert status == 0
    assert calls["source"] == source
    assert str(calls["source"]) == "/work/link/../incoming"
    assert calls["discover_kwargs"] == {}
    assert calls["discovery_inventory"] is discovery_inventory
    assert calls["observe_kwargs"] == {}
    assert calls["grouping_inventory"] is metadata_inventory
    assert "Files discovered: 2   Metadata observed: 2" in captured.err
    assert "1 candidate - 1 proposed, 0 unresolved" in captured.out
    assert "2 files considered - 0 ungrouped" in captured.out
    assert "+ Artist — Album (2)" in captured.out


def test_execution_uses_retained_inventory_for_coverage_and_status(monkeypatch, capsys):
    source = Path("/work/source")
    observed = source / "track.flac"
    blocked = source / "blocked"
    observation = AudioFileObservation(
        observed,
        (
            AudioFileMetadataEntry("ALBUM", "Album"),
            AudioFileMetadataEntry("ALBUMARTIST", "Artist"),
        ),
    )
    discovery_inventory = FileDiscoveryInventory(
        files=[observed],
        errors=[
            DiscoveryError(blocked, PermissionError(13, "Permission denied")),
        ],
    )
    original_grouping = cli.propose_album_groupings_from_vorbis_comment_inventory
    retained_inventories = []
    seen = []

    monkeypatch.setattr(
        cli, "discover_files", lambda source_directory: discovery_inventory
    )

    def observe(inventory):
        retained = MetadataObservationInventory(
            occurrences=tuple(
                MetadataObservationOccurrence(path, observation)
                for path in inventory.files
            ),
            discovery_errors=tuple(
                DiscoveryDiagnostic(diagnostic.path, diagnostic.error)
                for diagnostic in inventory.errors
            ),
        )
        retained_inventories.append(retained)
        inventory.files.clear()
        inventory.errors.clear()
        return retained

    def grouping(inventory):
        seen.append(inventory)
        result = original_grouping(inventory)
        assert result.inventory is inventory
        return result

    monkeypatch.setattr(cli, "observe_metadata_inventory", observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", grouping
    )

    status = cli._run_inspection(["inspect", str(source)])

    captured = capsys.readouterr()
    assert status == 1
    assert len(retained_inventories) == 1
    assert len(seen) == 1
    assert seen[0] is retained_inventories[0]
    assert discovery_inventory.files == []
    assert discovery_inventory.errors == []
    assert "Files discovered: 1   Metadata observed: 1" in captured.err
    assert "Discovery errors: 1" in captured.err
    assert "\nDiscovery errors\n│ blocked\n" in captured.err
    assert "+ Artist — Album (1)" in captured.out


@pytest.mark.parametrize("isatty", (False, True))
def test_clean_writes_and_flushes_cover_stderr_then_stdout_without_final_flush(
    tmp_path, monkeypatch, isatty
):
    (tmp_path / "notes.txt").write_text("notes")  # unattempted only
    log: list[tuple[str, str]] = []
    stdout = _Stream(isatty=isatty, name="stdout", log=log)
    stderr = _Stream(isatty=isatty, name="stderr", log=log)
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(cli.time, "monotonic", iter([0.0, 0.0]).__next__)

    status = cli._run_inspection(["inspect", str(tmp_path)])

    rule = "─" * len("Files discovered: 1   Metadata observed: 0")
    assert status == 0
    assert log == [
        ("write", "stderr"),
        ("flush", "stderr"),
        ("write", "stdout"),
    ]
    assert stderr.flushes == 1 and stdout.flushes == 0
    assert stderr.writes == [
        f"{rule}\n"
        "Files discovered: 1   Metadata observed: 0\n"
        "Not attempted: 1\n"
        "Elapsed: 00:00\n"
        f"{rule}\n"
    ]
    assert len(stdout.writes) == 1
    assert stdout.value.startswith("Album grouping\n")
    assert "Not attempted" not in stdout.value
    assert "Files discovered" not in stdout.value
    assert "Album grouping" not in stderr.value


@pytest.mark.parametrize("isatty", (False, True))
def test_diagnostics_flush_stdout_before_final_stderr_write(
    tmp_path, monkeypatch, isatty
):
    log: list[tuple[str, str]] = []
    stdout = _Stream(isatty=isatty, name="stdout", log=log)
    stderr = _Stream(isatty=isatty, name="stderr", log=log)
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(cli.time, "monotonic", iter([0.0, 59.5]).__next__)

    status = cli._run_inspection(["inspect", str(tmp_path / "missing")])

    rule = "─" * len("Files discovered: 0   Metadata observed: 0")
    assert status == 1
    assert log == [
        ("write", "stderr"),
        ("flush", "stderr"),
        ("write", "stdout"),
        ("flush", "stdout"),
        ("write", "stderr"),
    ]
    assert stderr.flushes == 1 and stdout.flushes == 1
    assert len(stderr.writes) == 2 and len(stdout.writes) == 1
    assert stderr.writes[0] == (
        f"{rule}\n"
        "Files discovered: 0   Metadata observed: 0\n"
        "Discovery errors: 1\n"
        "Elapsed: 01:00\n"
        f"{rule}\n"
    )
    assert stderr.writes[1] == (
        f"{rule}\nDiscovery errors\n│ .\n│   No such file or directory (errno 2)\n"
    )
    assert stdout.value == (
        "Album grouping\n"
        "0 candidates - 0 proposed, 0 unresolved\n"
        "0 files considered - 0 ungrouped\n"
    )


def test_shared_buffered_pipe_receives_coverage_grouping_diagnostics_order(
    tmp_path, monkeypatch
):
    read_fd, write_fd = os.pipe()
    stdout_fd = os.dup(write_fd)
    stderr_fd = os.dup(write_fd)
    os.close(write_fd)
    stdout = io.TextIOWrapper(
        io.BufferedWriter(io.FileIO(stdout_fd, "w")),
        encoding="utf-8",
        line_buffering=False,
    )
    # like python's real stderr, flush line writes even when piped
    stderr = io.TextIOWrapper(
        io.BufferedWriter(io.FileIO(stderr_fd, "w")),
        encoding="utf-8",
        line_buffering=True,
    )
    try:
        monkeypatch.setattr(cli.sys, "stdout", stdout)
        monkeypatch.setattr(cli.sys, "stderr", stderr)
        monkeypatch.setattr(cli.time, "monotonic", iter([0.0, 0.0]).__next__)

        status = cli._run_inspection(["inspect", str(tmp_path / "missing")])
    finally:
        stdout.close()
        stderr.close()

    received = b""
    while chunk := os.read(read_fd, 65_536):
        received += chunk
    os.close(read_fd)

    rule = "─" * len("Files discovered: 0   Metadata observed: 0")
    expected = (
        f"{rule}\n"
        "Files discovered: 0   Metadata observed: 0\n"
        "Discovery errors: 1\n"
        "Elapsed: 00:00\n"
        f"{rule}\n"
        "Album grouping\n"
        "0 candidates - 0 proposed, 0 unresolved\n"
        "0 files considered - 0 ungrouped\n"
        f"{rule}\n"
        "Discovery errors\n"
        "│ .\n"
        "│   No such file or directory (errno 2)\n"
    ).encode()
    assert status == 1
    assert received == expected


@pytest.mark.parametrize(
    ("mode_args", "expected_extended"),
    (
        ((), False),
        (("-c",), False),
        (("--compact",), False),
        (("-e",), True),
        (("--extended",), True),
    ),
)
def test_grouping_density_follows_parsed_mode(
    tmp_path, monkeypatch, mode_args, expected_extended
):
    calls = []

    def fake_format(result, *, extended=False, color=False):
        calls.append((result, extended, color))
        return "grouping report"

    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    monkeypatch.setattr(cli, "format_album_grouping_report", fake_format)

    status = cli._run_inspection(["inspect", *mode_args, str(tmp_path)])

    assert status == 0
    assert len(calls) == 1
    result, extended, color = calls[0]
    assert result.candidate_outcomes == ()
    assert result.unplaced == ()
    assert extended is expected_extended
    assert color is False
    assert stdout.value == "grouping report\n"
    assert stderr.value.startswith("─")


@pytest.mark.parametrize(
    ("stdout_isatty", "stderr_isatty", "no_color", "stdout_color", "stderr_color"),
    (
        (True, False, None, True, False),
        (False, True, None, False, True),
        (True, True, "", True, True),
        (True, True, "1", False, False),
        (True, True, "0", False, False),
        (False, True, "no", False, False),
        (False, False, None, False, False),
    ),
)
def test_stream_colors_follow_their_own_terminal_and_no_color(
    tmp_path,
    monkeypatch,
    stdout_isatty,
    stderr_isatty,
    no_color,
    stdout_color,
    stderr_color,
):
    stdout = _Stream(isatty=stdout_isatty)
    stderr = _Stream(isatty=stderr_isatty)
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    if no_color is None:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", no_color)
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")

    status = cli._run_inspection(["inspect", str(source)])

    assert status == 0
    assert ("\x1b[" in stdout.value) is stdout_color
    assert ("\x1b[" in stderr.value) is stderr_color
    assert "Elapsed:" not in stdout.value
    if stderr_color:
        assert re.search(
            r"(?m)^Elapsed: \x1b\[2m(?:\d{2}:\d{2}|\d+:\d{2}:\d{2})\x1b\[0m$",
            stderr.value,
        )
    else:
        assert re.search(
            r"(?m)^Elapsed: (?:\d{2}:\d{2}|\d+:\d{2}:\d{2})$", stderr.value
        )


def test_colored_streams_strip_to_exact_plain_stream_output(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(
        cli.time, "monotonic", iter([100.0, 100.25, 200.0, 200.25]).__next__
    )

    plain_out = _Stream(isatty=False)
    plain_err = _Stream(isatty=False)
    monkeypatch.setattr(cli.sys, "stdout", plain_out)
    monkeypatch.setattr(cli.sys, "stderr", plain_err)
    plain_status = cli._run_inspection(["inspect", str(source)])

    color_out = _Stream(isatty=True)
    color_err = _Stream(isatty=True)
    monkeypatch.setattr(cli.sys, "stdout", color_out)
    monkeypatch.setattr(cli.sys, "stderr", color_err)
    color_status = cli._run_inspection(["inspect", str(source)])

    assert plain_status == color_status == 0
    assert ANSI_SGR.sub("", color_out.value) == plain_out.value
    assert ANSI_SGR.sub("", color_err.value) == plain_err.value
    assert "\x1b[" in color_out.value and "\x1b[" in color_err.value


@pytest.mark.parametrize(
    ("failing_stage", "target"),
    (
        ("stderr", "_prepare_inspection_stderr"),
        ("grouping", "format_album_grouping_report"),
        ("observation", "observe_metadata_inventory"),
        ("grouping_inventory", "propose_album_groupings_from_vorbis_comment_inventory"),
    ),
)
def test_report_preparation_failure_propagates_without_emission(
    tmp_path, monkeypatch, failing_stage, target
):
    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    failure = RuntimeError(f"{failing_stage} preparation failed")

    def failing_format(*args, **kwargs):
        raise failure

    def forbidden_assembly(*args, **kwargs):
        raise AssertionError("elapsed formatting or coverage assembly ran")

    monkeypatch.setattr(cli, target, failing_format)
    monkeypatch.setattr(cli, "_assemble_inspection_stderr", forbidden_assembly)
    monkeypatch.setattr(cli, "_format_elapsed", forbidden_assembly)

    with pytest.raises(RuntimeError) as raised:
        cli._run_inspection(["inspect", str(tmp_path)])

    assert raised.value is failure
    assert stdout.writes == [] and stderr.writes == []
    assert stdout.flushes == 0 and stderr.flushes == 0
    assert stdout.value == stderr.value == ""


@pytest.mark.parametrize(
    "failure",
    (RuntimeError("discovery failed"), KeyboardInterrupt()),
)
def test_discovery_failures_and_interruptions_propagate_without_emission(
    monkeypatch, failure
):
    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)

    def failing_discover(source_directory):
        raise failure

    monkeypatch.setattr(cli, "discover_files", failing_discover)

    with pytest.raises(type(failure)):
        cli._run_inspection(["inspect", "/work/source"])

    assert stdout.writes == []
    assert stderr.writes == []
    assert stdout.flushes == 0 and stderr.flushes == 0
    assert stdout.value == stderr.value == ""


def test_monotonic_interval_boundaries_cover_work_and_preparation_only(monkeypatch):
    path = Path("/work/source/track.flac")
    discovery_inventory = FileDiscoveryInventory(files=[path])
    observation = AudioFileObservation(path, ())
    occurrence = MetadataObservationOccurrence(path, observation)
    metadata_inventory = MetadataObservationInventory((occurrence,), ())

    now = 1000.0
    read_stages: list[tuple[str, float]] = []
    stage = "pre_discovery"
    events: list[str] = []

    def fake_monotonic() -> float:
        read_stages.append((stage, now))
        return now

    class TimingStream(_Stream):
        def isatty(self) -> bool:
            nonlocal now
            now += 50.0  # setup time must not leak into the measured interval
            events.append(f"isatty:{self._name}")
            return super().isatty()

        def write(self, text: str) -> int:
            events.append(f"write:{self._name}")
            assert stage == "emit"
            return super().write(text)

        def flush(self) -> None:
            events.append(f"flush:{self._name}")
            assert stage == "emit"
            super().flush()

    source = Path("/work/source")
    stdout = TimingStream(isatty=False, name="stdout")
    stderr = TimingStream(isatty=True, name="stderr")
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(cli.time, "monotonic", fake_monotonic)

    real_parse = cli._parse_arguments

    def tracked_parse(argv):
        nonlocal now
        assert read_stages == []
        parsed = real_parse(argv)
        assert parsed.source == source
        now += 30.0  # argument and source interpretation before clock start
        events.append("parse")
        return parsed

    monkeypatch.setattr(cli, "_parse_arguments", tracked_parse)

    def fake_discover(source_directory):
        nonlocal now, stage
        assert source_directory == source
        assert len(read_stages) == 1
        assert events == ["parse", "isatty:stderr", "isatty:stdout"]
        stage = "discover"
        now += 10.0
        return discovery_inventory

    def fake_observe(inventory):
        nonlocal now, stage
        assert inventory is discovery_inventory
        assert len(read_stages) == 1 and stage == "discover"
        stage = "observe"
        now += 20.0
        return metadata_inventory

    original_grouping = cli.propose_album_groupings_from_vorbis_comment_inventory

    def tracked_grouping(inventory):
        nonlocal now, stage
        assert inventory is metadata_inventory
        assert len(read_stages) == 1 and stage == "observe"
        stage = "grouping"
        result = original_grouping(inventory)
        now += 30.0
        return result

    original_grouping_format = cli.format_album_grouping_report
    grouping_outputs: list[str] = []

    def tracked_grouping_format(result, *, extended=False, color=False):
        nonlocal now, stage
        assert len(read_stages) == 1 and stage == "grouping"
        assert extended is False and color is False
        stage = "grouping_report"
        formatted = original_grouping_format(result, extended=extended, color=color)
        now += 40.0
        grouping_outputs.append(formatted)
        return formatted

    original_prepare = cli._prepare_inspection_stderr

    def tracked_prepare(inventory, source_dir, *, color=False):
        nonlocal now, stage
        assert inventory is metadata_inventory and source_dir == source
        assert len(read_stages) == 1 and stage == "grouping_report"
        assert color is True  # stderr is a tty and NO_COLOR is absent
        stage = "stderr_prepare"
        prepared = original_prepare(inventory, source_dir, color=color)
        now += 50.0
        return prepared

    original_assemble = cli._assemble_inspection_stderr

    def tracked_assemble(prepared, elapsed_seconds, *, color=False):
        nonlocal stage
        # clock must already be stopped before elapsed/coverage assembly
        assert len(read_stages) == 2 and stage == "stderr_prepare"
        assert elapsed_seconds == 150.0 and color is True
        stage = "emit"
        return original_assemble(prepared, elapsed_seconds, color=color)

    original_format_elapsed = cli._format_elapsed

    def tracked_format_elapsed(duration_seconds, *, color=False):
        assert len(read_stages) == 2
        return original_format_elapsed(duration_seconds, color=color)

    monkeypatch.setattr(cli, "discover_files", fake_discover)
    monkeypatch.setattr(cli, "observe_metadata_inventory", fake_observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", tracked_grouping
    )
    monkeypatch.setattr(cli, "format_album_grouping_report", tracked_grouping_format)
    monkeypatch.setattr(cli, "_prepare_inspection_stderr", tracked_prepare)
    monkeypatch.setattr(cli, "_assemble_inspection_stderr", tracked_assemble)
    monkeypatch.setattr(cli, "_format_elapsed", tracked_format_elapsed)

    status = cli._run_inspection(["inspect", str(source)])

    assert status == 0
    assert read_stages == [("pre_discovery", 1130.0), ("stderr_prepare", 1280.0)]
    assert events[:3] == ["parse", "isatty:stderr", "isatty:stdout"]
    assert events[3:] == [
        "write:stderr",
        "flush:stderr",
        "write:stdout",
    ]
    assert "\nElapsed: \x1b[2m02:30\x1b[0m\n" in stderr.value
    assert stdout.value == grouping_outputs[0] + "\n"
