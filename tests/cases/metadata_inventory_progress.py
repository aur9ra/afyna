# SPDX-License-Identifier: MPL-2.0

"""Progress notifications over a captured metadata inventory baseline."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from afyna import (
    AudioFileObservation,
    AudioFileObservationFailure,
    DiscoveryError,
    FileDiscoveryInventory,
    MetadataInventoryProgress,
    metadata_inventory,
    observe_metadata_inventory,
)


def test_progress_interleaves_with_observation_for_each_occurrence(tmp_path):
    repeated = tmp_path / "repeat.flac"
    unattempted = tmp_path / "notes.txt"
    outcomes = iter(
        (
            AudioFileObservationFailure(repeated, OSError("injected failure")),
            AudioFileObservation(repeated, ()),
        )
    )
    events: list[Path | MetadataInventoryProgress] = []

    def observe(path: Path):
        events.append(path)
        return next(outcomes)

    def report(update: MetadataInventoryProgress, /) -> None:
        events.append(update)

    observe_metadata_inventory(
        FileDiscoveryInventory(files=[repeated, unattempted, repeated]),
        flac_observer=observe,
        on_progress=report,
    )

    # compare the records themselves after all notifications and return
    assert events == [
        MetadataInventoryProgress(0, 3),
        repeated,
        MetadataInventoryProgress(1, 3),
        MetadataInventoryProgress(2, 3),
        repeated,
        MetadataInventoryProgress(3, 3),
    ]


@pytest.mark.parametrize("with_diagnostic", [False, True], ids=["empty", "diagnostic-only"])
def test_no_occurrences_reports_only_zero_of_zero(tmp_path, with_diagnostic):
    discovery = FileDiscoveryInventory()
    if with_diagnostic:
        discovery.errors.append(
            DiscoveryError(tmp_path / "blocked.flac", PermissionError("injected denial"))
        )
    progress = []

    def unexpected_observer(path: Path):
        raise AssertionError(f"unexpected observation of {path}")

    observe_metadata_inventory(
        discovery, flac_observer=unexpected_observer, on_progress=progress.append
    )

    assert progress == [MetadataInventoryProgress(0, 0)]


def test_baseline_and_diagnostic_bindings_are_captured_before_initial_progress(tmp_path):
    first = tmp_path / "first.flac"
    second = tmp_path / "second.flac"
    blocked = tmp_path / "blocked"
    error = PermissionError("injected denial")
    diagnostic = DiscoveryError(blocked, error)
    discovery = FileDiscoveryInventory(files=[first, second], errors=[diagnostic])
    calls = []
    progress = []

    def observe(path: Path):
        calls.append(path)
        return AudioFileObservation(path, ())

    def report(update: MetadataInventoryProgress) -> None:
        if not progress:
            assert calls == []
            replacement = tmp_path / "replacement.flac"
            discovery.files[:] = [replacement]
            discovery.errors.clear()
            diagnostic.path = replacement
            diagnostic.error = OSError("rebound failure")
        progress.append(update)

    inventory = observe_metadata_inventory(
        discovery, flac_observer=observe, on_progress=report
    )

    assert progress == [
        MetadataInventoryProgress(0, 2),
        MetadataInventoryProgress(1, 2),
        MetadataInventoryProgress(2, 2),
    ]
    assert calls == [first, second]
    assert calls[0] is first
    assert calls[1] is second
    assert [occurrence.path for occurrence in inventory.occurrences] == [first, second]
    assert len(inventory.discovery_errors) == 1
    assert inventory.discovery_errors[0].path is blocked
    assert inventory.discovery_errors[0].error is error


@pytest.mark.parametrize("exception_type", [OSError, RuntimeError, KeyboardInterrupt])
def test_raised_observer_error_does_not_advance_progress(tmp_path, exception_type):
    first = tmp_path / "first.flac"
    second = tmp_path / "second.flac"
    third = tmp_path / "third.flac"
    error = exception_type("injected observer error")
    calls = []
    progress = []

    def observe(path: Path):
        calls.append(path)
        if path == second:
            raise error
        return AudioFileObservation(path, ())

    with pytest.raises(exception_type) as caught:
        observe_metadata_inventory(
            FileDiscoveryInventory(files=[first, second, third]),
            flac_observer=observe,
            on_progress=progress.append,
        )

    assert caught.value is error
    assert calls == [first, second]
    assert progress == [
        MetadataInventoryProgress(0, 3),
        MetadataInventoryProgress(1, 3),
    ]


def test_invalid_none_observer_result_does_not_advance_progress(tmp_path):
    path = tmp_path / "attempted.flac"
    observer = Mock(return_value=None)
    progress = []

    with pytest.raises(TypeError):
        observe_metadata_inventory(
            FileDiscoveryInventory(files=[path]),
            flac_observer=observer,
            on_progress=progress.append,
        )

    observer.assert_called_once_with(path)
    assert progress == [MetadataInventoryProgress(0, 1)]


@pytest.mark.parametrize(
    ("stop_after", "exception_type"),
    [(0, RuntimeError), (1, KeyboardInterrupt), (2, RuntimeError)],
    ids=["initial", "intermediate", "final"],
)
def test_progress_callback_failure_prevents_return(tmp_path, stop_after, exception_type):
    paths = [tmp_path / "first.flac", tmp_path / "second.flac"]
    error = exception_type("injected progress callback failure")
    calls = []
    progress = []

    def observe(path: Path):
        calls.append(path)
        return AudioFileObservation(path, ())

    def report(update: MetadataInventoryProgress) -> None:
        progress.append(update)
        if update.processed_occurrences == stop_after:
            raise error

    with pytest.raises(exception_type) as caught:
        observe_metadata_inventory(
            FileDiscoveryInventory(files=paths),
            flac_observer=observe,
            on_progress=report,
        )

    assert caught.value is error
    assert calls == paths[:stop_after]
    assert progress == [
        MetadataInventoryProgress(completed, 2) for completed in range(stop_after + 1)
    ]


def test_disabled_progress_does_not_construct_records(tmp_path, monkeypatch):
    unexpected_progress = Mock(side_effect=AssertionError("unexpected progress record"))
    monkeypatch.setattr(
        metadata_inventory, "MetadataInventoryProgress", unexpected_progress
    )
    path = tmp_path / "song.flac"
    discovery = FileDiscoveryInventory(files=[path])
    outcome = AudioFileObservation(path, ())
    observer = Mock(return_value=outcome)

    omitted = observe_metadata_inventory(discovery, flac_observer=observer)
    explicit_none = observe_metadata_inventory(
        discovery, flac_observer=observer, on_progress=None
    )

    assert omitted.occurrences[0].outcome is outcome
    assert explicit_none.occurrences[0].outcome is outcome
