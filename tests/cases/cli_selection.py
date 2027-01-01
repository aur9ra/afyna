# SPDX-License-Identifier: MPL-2.0

"""Read-only selection command composition, outcomes, and handoff tests."""

import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    DiscoveryDiagnostic,
    FileDiscoveryInventory,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
    cli,
)
from afyna._progress_display import (
    _DestinationObservation,
    _ProgressDisplay,
    _ProgressGate,
)
from afyna.album_grouping_picker import (
    AlbumGroupingPickerCancelled,
    AlbumGroupingPickerFailure,
    AlbumGroupingPickerFailureCause,
    AlbumGroupingPickerNoAvailableChoices,
    AlbumGroupingPickerNoMatchSubmitted,
    AlbumGroupingPickerOutcome,
    AlbumGroupingPickerSelected,
)
from afyna.album_grouping_proposals import AlbumCandidateWithoutProposal
from afyna.album_grouping_selection import (
    AlbumGroupingChoice,
    prepare_album_grouping_choices,
    selectable_album_groupings,
)
from afyna.discovery import FileDiscoveryProgress
from afyna.inventory_grouping import VorbisCommentInventoryGroupingResult
from afyna.metadata_inventory import MetadataInventoryProgress

FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")

_COMPACT_FIXTURE_REPORT = (
    "Selected: 1 grouping, 1 file occurrence\n"
    "\n"
    "+ Fixture Artist One — Fixture Album One (1)\n"
    "\n"
    "These groupings are suggestions and may not represent complete albums.\n"
    "No filesystem changes have been made.\n"
)
_EXTENDED_FIXTURE_REPORT = (
    "Selected: 1 grouping, 1 file occurrence\n"
    "\n"
    "+ Fixture Album One (1)\n"
    "  Album artist: Fixture Artist One\n"
    "    song.flac\n"
    "\n"
    "These groupings are suggestions and may not represent complete albums.\n"
    "No filesystem changes have been made.\n"
)
_DISCOVERY_DIAGNOSTIC = (
    "Discovery errors\n│ broken.flac\n│   No such file or directory (errno 2)\n"
)
_ARTIST_ALBUM_REPORT = (
    "Selected: 1 grouping, 1 file occurrence\n"
    "\n"
    "+ Artist — Album (1)\n"
    "\n"
    "These groupings are suggestions and may not represent complete albums.\n"
    "No filesystem changes have been made.\n"
)


class _Stream:
    def __init__(
        self,
        *,
        isatty: bool = False,
        name: str = "",
        events: list[tuple] | None = None,
        write_failures: dict[int, BaseException] | None = None,
        flush_failures: list[BaseException] | None = None,
    ) -> None:
        self._isatty = isatty
        self._name = name
        self._events = events
        self._write_failures = dict(write_failures or {})
        self._flush_failures = list(flush_failures or [])
        self.value = ""
        self.writes: list[str] = []
        self.write_attempts = 0
        self.flushes = 0

    def isatty(self) -> bool:
        return self._isatty

    def write(self, text: str) -> int:
        self.write_attempts += 1
        if self._events is not None:
            self._events.append(("write", self._name))
        failure = self._write_failures.get(self.write_attempts)
        if failure is not None:
            raise failure
        self.writes.append(text)
        self.value += text
        return len(text)

    def flush(self) -> None:
        self.flushes += 1
        if self._events is not None:
            self._events.append(("flush", self._name))
        if self._flush_failures:
            failure = self._flush_failures.pop(0)
            if failure is not None:
                raise failure


class _Gate:
    def __init__(
        self,
        events: list[tuple],
        *,
        retire_failure: BaseException | None = None,
    ) -> None:
        self._events = events
        self._retire_failure = retire_failure
        self.updates: list[tuple[object, float]] = []
        self.retire_calls = 0
        self._retired = False

    def update(self, progress: object, *, elapsed_seconds: float) -> None:
        self.updates.append((progress, elapsed_seconds))
        self._events.append(("update", progress))

    def retire(self) -> None:
        if self._retired:
            return
        self._retired = True
        self.retire_calls += 1
        self._events.append(("retire",))
        if self._retire_failure is not None:
            raise self._retire_failure


class _FailingDestination:
    def __init__(self) -> None:
        self.submit_attempts = 0

    def observe(self) -> _DestinationObservation | None:
        return _DestinationObservation(
            descriptor=2,
            geometry=(40, 10),
            encoding="utf-8",
            identity=object(),
        )

    def submit(self, operation: str, observation: _DestinationObservation, /) -> bool:
        self.submit_attempts += 1
        raise OSError(5, "terminal unavailable")


class _InspectionCalls:
    def __init__(self) -> None:
        self.discover_count = 0
        self.observe_count = 0
        self.grouping_count = 0
        self.discovery_sources: list[Path] = []
        self.discover_live: list[bool] = []
        self.observe_inventories: list[FileDiscoveryInventory] = []
        self.grouping_inventories: list[MetadataObservationInventory] = []
        self.grouping_result: VorbisCommentInventoryGroupingResult | None = None


def _install_streams(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout_isatty: bool = False,
    stderr_isatty: bool = False,
    events: list[tuple] | None = None,
) -> tuple[_Stream, _Stream]:
    stdout = _Stream(isatty=stdout_isatty, name="stdout", events=events)
    stderr = _Stream(isatty=stderr_isatty, name="stderr", events=events)
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    return stdout, stderr


def _observation(
    path: Path,
    *,
    title: str | None = "Album",
    album_artist: str | None = None,
    track_artist: str | None = None,
) -> AudioFileObservation:
    entries: list[AudioFileMetadataEntry] = []
    if title is not None:
        entries.append(AudioFileMetadataEntry("ALBUM", title))
    if album_artist is not None:
        entries.append(AudioFileMetadataEntry("ALBUMARTIST", album_artist))
    if track_artist is not None:
        entries.append(AudioFileMetadataEntry("ARTIST", track_artist))
    return AudioFileObservation(path, tuple(entries))


def _install_inventory(
    monkeypatch: pytest.MonkeyPatch,
    source: Path,
    occurrences: tuple[MetadataObservationOccurrence, ...],
    *,
    discovery_errors: tuple[DiscoveryDiagnostic, ...] = (),
) -> tuple[MetadataObservationInventory, _InspectionCalls]:
    metadata_inventory = MetadataObservationInventory(occurrences, discovery_errors)
    discovery_inventory = FileDiscoveryInventory(
        files=[occurrence.path for occurrence in occurrences]
    )
    calls = _InspectionCalls()

    def fake_discover(
        source_directory: Path,
        *,
        on_progress: Callable[[FileDiscoveryProgress], None] | None = None,
    ) -> FileDiscoveryInventory:
        calls.discover_count += 1
        calls.discovery_sources.append(source_directory)
        calls.discover_live.append(on_progress is not None)
        if on_progress is not None:
            on_progress(FileDiscoveryProgress(0))
        return discovery_inventory

    def fake_observe(
        inventory: FileDiscoveryInventory,
        *,
        on_progress: Callable[[MetadataInventoryProgress], None] | None = None,
    ) -> MetadataObservationInventory:
        calls.observe_count += 1
        calls.observe_inventories.append(inventory)
        if on_progress is not None:
            on_progress(MetadataInventoryProgress(0, len(occurrences)))
        return metadata_inventory

    original_grouping = cli.propose_album_groupings_from_vorbis_comment_inventory

    def tracked_grouping(
        inventory: MetadataObservationInventory,
    ) -> VorbisCommentInventoryGroupingResult:
        calls.grouping_count += 1
        calls.grouping_inventories.append(inventory)
        result = original_grouping(inventory)
        calls.grouping_result = result
        return result

    monkeypatch.setattr(cli, "discover_files", fake_discover)
    monkeypatch.setattr(cli, "observe_metadata_inventory", fake_observe)
    monkeypatch.setattr(
        cli, "propose_album_groupings_from_vorbis_comment_inventory", tracked_grouping
    )
    return metadata_inventory, calls


def _install_picker(
    monkeypatch: pytest.MonkeyPatch,
    outcome_for_choices: Callable[
        [tuple[AlbumGroupingChoice, ...]], AlbumGroupingPickerOutcome
    ],
    *,
    events: list[tuple] | None = None,
) -> list[tuple[AlbumGroupingChoice, ...]]:
    calls: list[tuple[AlbumGroupingChoice, ...]] = []

    def fake_picker(
        choices: tuple[AlbumGroupingChoice, ...],
    ) -> AlbumGroupingPickerOutcome:
        calls.append(choices)
        if events is not None:
            events.append(("picker",))
        return outcome_for_choices(choices)

    monkeypatch.setattr(cli, "pick_album_grouping_choices", fake_picker)
    return calls


def _fixture_source(
    tmp_path: Path,
    *,
    bad: bool = False,
    broken: bool = False,
    notes: bool = False,
) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", source / "song.flac")
    if bad:
        (source / "bad.flac").write_bytes(b"not a FLAC file")
    if broken:
        (source / "broken.flac").symlink_to(source / "missing.flac")
    if notes:
        (source / "notes.txt").write_text("notes")
    return source


@pytest.mark.parametrize(
    ("mode_args", "expected_report"),
    (
        ((), _COMPACT_FIXTURE_REPORT),
        (("-c",), _COMPACT_FIXTURE_REPORT),
        (("--compact",), _COMPACT_FIXTURE_REPORT),
        (("-e",), _EXTENDED_FIXTURE_REPORT),
        (("--extended",), _EXTENDED_FIXTURE_REPORT),
    ),
)
def test_select_emits_only_selected_report_for_density_modes(
    tmp_path, monkeypatch, mode_args, expected_report
):
    source = _fixture_source(tmp_path)
    stdout, stderr = _install_streams(monkeypatch)
    picker_calls = _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )

    status = cli._run_inspection(["select", *mode_args, str(source)])

    assert status == 0
    assert len(picker_calls) == 1
    assert [choice.description for choice in picker_calls[0]] == [
        "Fixture Artist One — Fixture Album One"
    ]
    assert stdout.value == expected_report
    assert stderr.value == ""
    combined = stdout.value + stderr.value
    assert "Files discovered" not in combined
    assert "Elapsed:" not in combined
    assert "Album grouping" not in combined


def test_inspection_command_remains_noninteractive(tmp_path, monkeypatch):
    source = _fixture_source(tmp_path)
    stdout, stderr = _install_streams(monkeypatch)

    def forbidden_picker(choices):
        raise AssertionError("inspection entered picker")

    monkeypatch.setattr(cli, "pick_album_grouping_choices", forbidden_picker)

    status = cli._run_inspection(["inspect", str(source)])

    assert status == 0
    assert stdout.value.startswith("Album grouping\n")
    assert "Files discovered: 1   Metadata observed: 1" in stderr.value
    assert "Elapsed:" in stderr.value


def test_selection_retained_diagnostics_precede_picker_without_coverage(
    tmp_path, monkeypatch
):
    source = _fixture_source(tmp_path, bad=True, broken=True, notes=True)
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events)

    def picker_outcome(choices):
        assert stderr.value.startswith(_DISCOVERY_DIAGNOSTIC)
        assert "\n\nMetadata failures\n│ bad.flac\n" in stderr.value
        assert stderr.flushes == 1
        assert stdout.value == ""
        return AlbumGroupingPickerSelected(choices[:1])

    _install_picker(monkeypatch, picker_outcome, events=events)

    status = cli._run_inspection(["select", str(source)])

    assert status == 1
    assert stdout.value == _COMPACT_FIXTURE_REPORT
    assert stderr.value.startswith(_DISCOVERY_DIAGNOSTIC)
    assert "\n\nMetadata failures\n│ bad.flac\n" in stderr.value
    assert stderr.value.endswith("\n") and not stderr.value.endswith("\n\n")
    assert "Files discovered" not in stderr.value
    assert "Metadata observed" not in stderr.value
    assert "Not attempted" not in stderr.value
    assert "Elapsed:" not in stderr.value
    assert "Album grouping" not in stderr.value
    assert "─" not in stderr.value
    assert events == [
        ("write", "stderr"),
        ("flush", "stderr"),
        ("picker",),
        ("write", "stdout"),
    ]


@pytest.mark.parametrize("color", (False, True))
def test_selection_diagnostics_styling_follows_stderr_color(
    tmp_path, monkeypatch, color
):
    source = _fixture_source(tmp_path, broken=True)
    stdout, stderr = _install_streams(monkeypatch, stderr_isatty=True)
    if color:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", "1")
    _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )

    status = cli._run_inspection(["select", str(source)])

    assert status == 1
    assert stdout.value == _COMPACT_FIXTURE_REPORT
    if color:
        assert "\x1b[1;91mDiscovery errors\x1b[0m" in stderr.value
        assert "\x1b[91m│\x1b[0m broken.flac" in stderr.value
        assert ANSI_SGR.sub("", stderr.value) == _DISCOVERY_DIAGNOSTIC
    else:
        assert "\x1b[" not in stderr.value
        assert stderr.value == _DISCOVERY_DIAGNOSTIC


@pytest.mark.parametrize(
    ("bad", "notes", "expected_stderr"),
    (
        (True, False, "metadata"),
        (False, True, ""),
    ),
    ids=("metadata-failure", "unattempted"),
)
def test_metadata_failure_and_unattempted_alone_keep_success_status(
    tmp_path, monkeypatch, bad, notes, expected_stderr
):
    source = _fixture_source(tmp_path, bad=bad, notes=notes)
    stdout, stderr = _install_streams(monkeypatch)
    _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )

    status = cli._run_inspection(["select", str(source)])

    assert status == 0
    assert stdout.value == _COMPACT_FIXTURE_REPORT
    if expected_stderr == "metadata":
        assert stderr.value.startswith("Metadata failures\n│ bad.flac\n│   ")
        assert "Discovery errors" not in stderr.value
        assert stderr.value.endswith("\n") and not stderr.value.endswith("\n\n")
    else:
        assert stderr.value == ""
    assert "Files discovered" not in stderr.value
    assert "Elapsed:" not in stderr.value
    assert "Not attempted" not in stderr.value


@pytest.mark.parametrize(
    ("outcome", "expected_stderr", "expected_status"),
    (
        pytest.param(
            AlbumGroupingPickerCancelled(),
            "",
            0,
            id="cancelled",
        ),
        pytest.param(
            AlbumGroupingPickerNoMatchSubmitted(),
            "No matching album groupings selected.\n",
            0,
            id="no-match",
        ),
        pytest.param(
            AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.INPUT_REJECTED, None
            ),
            "afyna: album grouping choices could not be presented to the picker.\n",
            1,
            id="input-rejected",
        ),
        pytest.param(
            AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.LAUNCH_OR_COMMUNICATION_FAILED, None
            ),
            "afyna: could not launch or communicate with the album grouping picker.\n",
            1,
            id="launch-or-communication",
        ),
        pytest.param(
            AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.UNEXPECTED_EXIT, 7
            ),
            "afyna: album grouping picker exited unexpectedly (exit status 7).\n",
            1,
            id="unexpected-exit",
        ),
        pytest.param(
            AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.UNEXPECTED_EXIT, None
            ),
            "afyna: album grouping picker exited unexpectedly.\n",
            1,
            id="unexpected-exit-without-status",
        ),
        pytest.param(
            AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA, 130
            ),
            "afyna: album grouping picker returned invalid selection data "
            "(exit status 130).\n",
            1,
            id="invalid-returned-data",
        ),
        pytest.param(
            AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA, None
            ),
            "afyna: album grouping picker returned invalid selection data.\n",
            1,
            id="invalid-returned-data-without-status",
        ),
    ),
)
def test_nonselection_outcomes_are_distinct_without_selected_report(
    tmp_path, monkeypatch, outcome, expected_stderr, expected_status
):
    source = _fixture_source(tmp_path)
    stdout, stderr = _install_streams(monkeypatch)
    _install_picker(monkeypatch, lambda choices: outcome)

    status = cli._run_inspection(["select", str(source)])

    assert status == expected_status
    assert stdout.value == ""
    assert stderr.value == expected_stderr
    assert "Selected:" not in stderr.value
    assert "These groupings are suggestions" not in stderr.value
    assert "No filesystem changes" not in stderr.value


def test_no_available_choices_reports_without_launching_picker(tmp_path, monkeypatch):
    source = tmp_path / "empty"
    source.mkdir()
    marker = tmp_path / "fzf-launched"
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    fzf = bin_directory / "fzf"
    fzf.write_text(
        f"#!/bin/sh\ncat >/dev/null\ntouch {shlex.quote(str(marker))}\n",
        encoding="utf-8",
    )
    fzf.chmod(0o755)
    monkeypatch.setenv(
        "PATH",
        f"{bin_directory}{os.pathsep}{os.environ.get('PATH', '')}",
    )
    stdout, stderr = _install_streams(monkeypatch)

    status = cli._run_inspection(["select", str(source)])

    assert status == 0
    assert not marker.exists()
    assert stdout.value == ""
    assert stderr.value == "No proposed album groupings available.\n"


def test_no_available_choices_with_discovery_error_returns_one(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "broken.flac").symlink_to(source / "missing.flac")
    stdout, stderr = _install_streams(monkeypatch)
    picker_calls = _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerNoAvailableChoices()
    )

    status = cli._run_inspection(["select", str(source)])

    assert status == 1
    assert picker_calls == [()]
    assert stdout.value == ""
    assert stderr.value == (
        _DISCOVERY_DIAGNOSTIC + "No proposed album groupings available.\n"
    )


@pytest.mark.parametrize(
    ("outcome", "expected_suffix"),
    (
        (AlbumGroupingPickerCancelled(), ""),
        (
            AlbumGroupingPickerNoMatchSubmitted(),
            "No matching album groupings selected.\n",
        ),
    ),
    ids=("cancelled", "no-match"),
)
def test_cancelled_and_no_match_status_follow_discovery_diagnostics(
    tmp_path, monkeypatch, outcome, expected_suffix
):
    source = _fixture_source(tmp_path, broken=True)
    stdout, stderr = _install_streams(monkeypatch)
    _install_picker(monkeypatch, lambda choices: outcome)

    status = cli._run_inspection(["select", str(source)])

    assert status == 1
    assert stdout.value == ""
    assert stderr.value == _DISCOVERY_DIAGNOSTIC + expected_suffix


def test_single_execution_preserves_selection_order_evidence_and_source(
    monkeypatch,
):
    source = Path("/work/link/../incoming")
    zeta_path = source / "zeta" / "01.flac"
    alpha_path = source / "alpha" / "01.flac"
    mystery_path = source / "mystery" / "01.flac"
    occurrences = (
        MetadataObservationOccurrence(
            zeta_path,
            _observation(zeta_path, title="Zeta", album_artist="Beta"),
        ),
        MetadataObservationOccurrence(
            alpha_path,
            _observation(alpha_path, title="Alpha", album_artist="Alpha Artist"),
        ),
        MetadataObservationOccurrence(
            zeta_path,
            _observation(zeta_path, title="Zeta", album_artist="Beta"),
        ),
        MetadataObservationOccurrence(
            mystery_path, _observation(mystery_path, title="Mystery")
        ),
    )
    metadata_inventory, calls = _install_inventory(monkeypatch, source, occurrences)
    stdout, stderr = _install_streams(monkeypatch)
    picker_calls = _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices)
    )
    format_calls: list[tuple[tuple[AlbumGroupingChoice, ...], Path, bool, bool]] = []
    original_format = cli.format_selected_album_grouping_report

    def tracked_format(
        choices: tuple[AlbumGroupingChoice, ...],
        *,
        source_directory: Path,
        extended: bool = False,
        color: bool = False,
    ) -> str:
        format_calls.append((choices, source_directory, extended, color))
        return original_format(
            choices,
            source_directory=source_directory,
            extended=extended,
            color=color,
        )

    monkeypatch.setattr(cli, "format_selected_album_grouping_report", tracked_format)

    status = cli._run_inspection(["select", "--extended", str(source)])

    assert status == 0
    assert calls.discover_count == 1
    assert calls.observe_count == 1
    assert calls.grouping_count == 1
    assert calls.discovery_sources == [source]
    assert str(calls.discovery_sources[0]) == "/work/link/../incoming"
    assert calls.discover_live == [False]
    assert calls.observe_inventories == [
        FileDiscoveryInventory(files=[occurrence.path for occurrence in occurrences])
    ]
    assert calls.grouping_inventories == [metadata_inventory]
    assert calls.grouping_result is not None
    outcomes = calls.grouping_result.grouping_result.candidate_outcomes
    assert (
        sum(isinstance(outcome, AlbumCandidateWithoutProposal) for outcome in outcomes)
        == 1
    )
    expected_proposals = selectable_album_groupings(
        calls.grouping_result.grouping_result
    )
    expected_choices = prepare_album_grouping_choices(expected_proposals)
    assert len(expected_choices) == 2
    assert [choice.description for choice in expected_choices] == [
        "Alpha Artist — Alpha",
        "Beta — Zeta",
    ]
    assert [choice.occurrence_count for choice in expected_choices] == [1, 2]

    assert len(picker_calls) == 1
    picker_choices = picker_calls[0]
    assert len(picker_choices) == len(expected_choices)
    for actual, expected in zip(picker_choices, expected_choices, strict=True):
        assert actual.description == expected.description
        assert actual.occurrence_count == expected.occurrence_count
        assert actual.proposal is expected.proposal

    assert len(format_calls) == 1
    format_choices, format_source, format_extended, format_color = format_calls[0]
    assert len(format_choices) == len(picker_choices)
    for formatted, recovered in zip(format_choices, picker_choices, strict=True):
        assert formatted is recovered
    assert format_source == source
    assert str(format_source) == "/work/link/../incoming"
    assert format_extended is True
    assert format_color is False

    assert stderr.value == ""
    text = stdout.value
    assert text.startswith("Selected: 2 groupings, 3 file occurrences\n\n")
    assert text.index("+ Alpha (1)") < text.index("+ Zeta (2)")
    assert "  Album artist: Alpha Artist\n" in text
    assert "  Album artist: Beta\n" in text
    assert text.count("    alpha/01.flac") == 1
    assert text.count("    zeta/01.flac") == 2
    assert "    zeta/01.flac\n    zeta/01.flac" in text
    assert "Mystery" not in text
    assert "/work/link" not in text
    assert text.endswith("No filesystem changes have been made.\n")


def test_selected_subset_formats_only_returned_choices_in_order(monkeypatch):
    source = Path("/work/source")
    zeta_path = source / "zeta" / "01.flac"
    alpha_path = source / "alpha" / "01.flac"
    occurrences = (
        MetadataObservationOccurrence(
            zeta_path,
            _observation(zeta_path, title="Zeta", album_artist="Beta"),
        ),
        MetadataObservationOccurrence(
            alpha_path,
            _observation(alpha_path, title="Alpha", album_artist="Alpha Artist"),
        ),
        MetadataObservationOccurrence(
            zeta_path,
            _observation(zeta_path, title="Zeta", album_artist="Beta"),
        ),
    )
    _install_inventory(monkeypatch, source, occurrences)
    stdout, stderr = _install_streams(monkeypatch)
    picker_calls = _install_picker(
        monkeypatch,
        lambda choices: AlbumGroupingPickerSelected((choices[1],)),
    )

    status = cli._run_inspection(["select", str(source)])

    assert status == 0
    assert len(picker_calls) == 1
    assert [choice.description for choice in picker_calls[0]] == [
        "Alpha Artist — Alpha",
        "Beta — Zeta",
    ]
    assert stderr.value == ""
    text = stdout.value
    assert text.startswith("Selected: 1 grouping, 2 file occurrences\n\n")
    assert "+ Beta — Zeta (2)\n" in text
    assert "Alpha" not in text
    assert text.endswith(
        "These groupings are suggestions and may not represent complete albums.\n"
        "No filesystem changes have been made.\n"
    )


@pytest.mark.parametrize(
    ("stdout_isatty", "no_color", "expected_color"),
    (
        (True, None, True),
        (True, "1", False),
        (False, None, False),
    ),
    ids=("colored-tty", "no-color", "plain-pipe"),
)
def test_selected_report_color_follows_stdout_stream(
    tmp_path, monkeypatch, stdout_isatty, no_color, expected_color
):
    source = _fixture_source(tmp_path)
    stdout, stderr = _install_streams(monkeypatch, stdout_isatty=stdout_isatty)
    if no_color is None:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", no_color)
    _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )

    status = cli._run_inspection(["select", str(source)])

    assert status == 0
    assert ("\x1b[" in stdout.value) is expected_color
    assert ANSI_SGR.sub("", stdout.value) == _COMPACT_FIXTURE_REPORT
    assert stderr.value == ""


def test_selection_progress_retires_before_diagnostics_and_picker(
    monkeypatch,
):
    source = Path("/work/source")
    path = source / "track.flac"
    occurrence = MetadataObservationOccurrence(
        path, _observation(path, title="Album", album_artist="Artist")
    )
    discovery_errors = (
        DiscoveryDiagnostic(
            source / "broken", PermissionError(13, "Permission denied")
        ),
    )
    _install_inventory(
        monkeypatch, source, (occurrence,), discovery_errors=discovery_errors
    )
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events)
    gate = _Gate(events)
    monkeypatch.setattr(cli, "_make_progress_gate", lambda: gate)
    monkeypatch.setattr(cli.time, "monotonic", lambda: 100.0)
    picker_calls = _install_picker(
        monkeypatch,
        lambda choices: AlbumGroupingPickerSelected(choices[:1]),
        events=events,
    )

    status = cli._run_inspection(["select", str(source)], live_progress=True)

    assert status == 1
    assert gate.retire_calls == 1
    assert picker_calls and len(picker_calls[0]) == 1
    retire_index = events.index(("retire",))
    update_indices = [
        index for index, event in enumerate(events) if event[0] == "update"
    ]
    assert update_indices and max(update_indices) < retire_index
    assert events[:retire_index].count(("update", "grouping")) == 1
    diagnostic_write = events.index(("write", "stderr"))
    diagnostic_flush = events.index(("flush", "stderr"))
    picker_index = events.index(("picker",))
    stdout_write = events.index(("write", "stdout"))
    assert (
        retire_index < diagnostic_write < diagnostic_flush < picker_index < stdout_write
    )
    assert stdout.value == _ARTIST_ALBUM_REPORT
    assert stderr.value == (
        "Discovery errors\n│ broken\n│   Permission denied (errno 13)\n"
    )
    assert "Files discovered" not in stderr.value
    assert "Elapsed:" not in stderr.value
    assert "─" not in stderr.value


def test_selection_optional_progress_failure_does_not_prevent_selection(
    monkeypatch,
):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TTY_INTERACTIVE", raising=False)
    source = Path("/work/source")
    path = source / "track.flac"
    occurrence = MetadataObservationOccurrence(
        path, _observation(path, title="Album", album_artist="Artist")
    )
    _install_inventory(monkeypatch, source, (occurrence,))
    stdout, stderr = _install_streams(monkeypatch)
    destination = _FailingDestination()
    monkeypatch.setattr(
        cli,
        "_make_progress_gate",
        lambda: _ProgressGate(_ProgressDisplay(destination)),
    )
    picker_calls = _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )

    status = cli._run_inspection(["select", str(source)], live_progress=True)

    assert status == 0
    assert destination.submit_attempts == 1
    assert len(picker_calls) == 1
    assert stdout.value == _ARTIST_ALBUM_REPORT
    assert stderr.value == ""


@pytest.mark.parametrize(
    "retire_failure",
    (RuntimeError("retire boom"), KeyboardInterrupt()),
    ids=("error", "interrupt"),
)
def test_selection_retirement_failure_prevents_diagnostics_and_picker(
    monkeypatch, retire_failure
):
    source = Path("/work/source")
    path = source / "track.flac"
    occurrence = MetadataObservationOccurrence(
        path, _observation(path, title="Album", album_artist="Artist")
    )
    discovery_errors = (
        DiscoveryDiagnostic(
            source / "broken", PermissionError(13, "Permission denied")
        ),
    )
    _install_inventory(
        monkeypatch, source, (occurrence,), discovery_errors=discovery_errors
    )
    events: list[tuple] = []
    stdout, stderr = _install_streams(monkeypatch, events=events)
    gate = _Gate(events, retire_failure=retire_failure)
    monkeypatch.setattr(cli, "_make_progress_gate", lambda: gate)
    picker_calls = _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )

    with pytest.raises(BaseException) as raised:
        cli._run_inspection(["select", str(source)], live_progress=True)

    assert raised.value is retire_failure
    assert gate.retire_calls == 1
    assert picker_calls == []
    assert stdout.writes == [] and stderr.writes == []
    assert not any(event[0] in ("write", "flush", "picker") for event in events)


@pytest.mark.parametrize("failure_point", ("write", "flush"))
def test_required_pre_picker_diagnostic_failure_prevents_interaction(
    tmp_path, monkeypatch, failure_point
):
    source = _fixture_source(tmp_path, broken=True)
    failure = OSError(28, "No space left on device")
    stdout = _Stream()
    stderr = (
        _Stream(write_failures={1: failure})
        if failure_point == "write"
        else _Stream(flush_failures=[failure])
    )
    picker_calls: list[object] = []

    def forbidden_picker(choices):
        picker_calls.append(choices)
        raise AssertionError("picker entered after failed diagnostic delivery")

    monkeypatch.setattr(cli, "pick_album_grouping_choices", forbidden_picker)
    monkeypatch.setattr(sys, "argv", ["afyna", "select", str(source)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    status = cli.main()

    assert status == 1
    assert picker_calls == []
    assert stdout.value == ""
    if failure_point == "write":
        assert stderr.value == ""
        assert stderr.write_attempts == 1
    else:
        assert stderr.value == _DISCOVERY_DIAGNOSTIC
        assert stderr.flushes == 1


@pytest.mark.parametrize(
    ("interrupted", "expected_status"),
    ((False, 0), (True, 130)),
    ids=("cancelled", "parent-interrupt"),
)
def test_selection_process_cancellation_distinct_from_parent_interrupt(
    tmp_path, monkeypatch, interrupted, expected_status
):
    source = _fixture_source(tmp_path)
    stdout, stderr = _install_streams(monkeypatch)

    def picker_outcome(choices):
        if interrupted:
            raise KeyboardInterrupt
        return AlbumGroupingPickerCancelled()

    _install_picker(monkeypatch, picker_outcome)
    monkeypatch.setattr(sys, "argv", ["afyna", "select", str(source)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    status = cli.main()

    assert status == expected_status
    assert stdout.value == ""
    assert stderr.value == ""
    assert "Traceback" not in stderr.value


def test_selected_report_required_output_failure_returns_one(tmp_path, monkeypatch):
    source = _fixture_source(tmp_path)
    _install_picker(
        monkeypatch, lambda choices: AlbumGroupingPickerSelected(choices[:1])
    )
    stdout = _Stream(write_failures={1: OSError(28, "No space left on device")})
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "select", str(source)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    status = cli.main()

    assert status == 1
    assert stdout.value == ""
    assert stderr.value.count("afyna: could not write standard output:") == 1
    assert "No space left on device" in stderr.value
    assert "Selected:" not in stderr.value
    assert "Traceback" not in stderr.value


def test_missing_picker_executable_returns_one_with_generic_cause(
    tmp_path, monkeypatch
):
    source = _fixture_source(tmp_path)
    stdout, stderr = _install_streams(monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "missing"))

    status = cli._run_inspection(["select", str(source)])

    assert status == 1
    assert stdout.value == ""
    assert stderr.value == (
        "afyna: could not launch or communicate with the album grouping picker.\n"
    )
