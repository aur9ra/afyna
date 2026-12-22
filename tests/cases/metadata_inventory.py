# SPDX-License-Identifier: MPL-2.0

"""Collection-level metadata observation inventory tests."""

import errno
import os
import shutil
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import NoReturn
from unittest.mock import Mock

import pytest

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    AudioFileObservationFailure,
    DiscoveryError,
    FileDiscoveryInventory,
    observe_metadata_inventory,
)

FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def _success(path):
    """Build a synthetic success with the filename as its title."""
    return AudioFileObservation(
        path, (AudioFileMetadataEntry("EXAMPLE TEST TITLE", path.name),)
    )


def _failure(path, error=None):
    """Build a failure with a supplied error."""
    if error is None:
        error = OSError(errno.EIO, "injected observation failure", str(path))
    return AudioFileObservationFailure(path, error)


def _unexpected_observation(path: Path) -> NoReturn:
    """Fail immediately if an unattempted path is passed to the observer."""
    raise AssertionError(f"unexpected observation of {path}")


def test_mixed_outcomes_continue_after_returned_failure_and_stay_distinct(
    tmp_path,
):
    """Retain distinct outcomes and continue after returned failures."""

    failure_path = tmp_path / "bad.flac"
    unattempted_path = tmp_path / "notes.txt"
    absent_path = tmp_path / "absent.flac"
    empty_path = tmp_path / "empty.flac"
    diagnostic_path = tmp_path / "blocked.flac"
    diagnostic_error = PermissionError(
        errno.EACCES, "injected denial", str(diagnostic_path)
    )

    returned_failure = _failure(failure_path)
    absent_success = AudioFileObservation(absent_path, None)
    empty_success = AudioFileObservation(empty_path, ())
    outcomes = {
        failure_path: returned_failure,
        absent_path: absent_success,
        empty_path: empty_success,
    }
    calls = []

    def fake_observer(path: Path):
        calls.append(path)
        return outcomes[path]

    discovery_inventory = FileDiscoveryInventory(
        files=[failure_path, unattempted_path, absent_path, empty_path],
        errors=[DiscoveryError(diagnostic_path, diagnostic_error)],
    )
    original_files = list(discovery_inventory.files)
    original_errors = list(discovery_inventory.errors)

    inventory = observe_metadata_inventory(
        discovery_inventory, flac_observer=fake_observer
    )

    assert calls == [failure_path, absent_path, empty_path]
    assert [occurrence.path for occurrence in inventory.occurrences] == [
        failure_path,
        unattempted_path,
        absent_path,
        empty_path,
    ]
    assert inventory.occurrences[0].outcome is returned_failure
    assert inventory.occurrences[1].outcome is None
    assert inventory.occurrences[2].outcome is absent_success
    assert inventory.occurrences[3].outcome is empty_success
    assert len(inventory.discovery_errors) == 1
    assert inventory.discovery_errors[0].path == diagnostic_path
    assert inventory.discovery_errors[0].error is diagnostic_error
    assert discovery_inventory.files == original_files
    assert discovery_inventory.errors == original_errors


def test_none_observer_result_is_not_unattempted(tmp_path):
    """Reject None from an attempted observation rather than recording a skip."""

    path = tmp_path / "attempted.flac"
    observer = Mock(return_value=None)

    with pytest.raises(TypeError):
        observe_metadata_inventory(
            FileDiscoveryInventory(files=[path]), flac_observer=observer
        )

    observer.assert_called_once_with(path)


def test_empty_discovery_produces_empty_inventory():
    """Return no occurrences or diagnostics and make no observer calls."""

    inventory = observe_metadata_inventory(
        FileDiscoveryInventory(), flac_observer=_unexpected_observation
    )

    assert inventory.occurrences == ()
    assert inventory.discovery_errors == ()


def test_diagnostic_only_discovery_retains_errors(tmp_path):
    """Keep the diagnostic path and original error without observing it."""

    blocked_path = tmp_path / "blocked"
    failure = PermissionError(errno.EACCES, "injected denial", str(blocked_path))
    inventory = observe_metadata_inventory(
        FileDiscoveryInventory(errors=[DiscoveryError(blocked_path, failure)]),
        flac_observer=_unexpected_observation,
    )

    assert inventory.occurrences == ()
    assert len(inventory.discovery_errors) == 1
    assert inventory.discovery_errors[0].path == blocked_path
    assert inventory.discovery_errors[0].error is failure


def test_baseline_and_diagnostics_are_independent_of_caller_mutation(tmp_path):
    first = tmp_path / "first.flac"
    second = tmp_path / "second.flac"
    diagnostic_path = tmp_path / "blocked"
    error = PermissionError(errno.EACCES, "injected denial", str(diagnostic_path))
    rebound_error = OSError(errno.EIO, "rebound failure")
    source_error = DiscoveryError(diagnostic_path, error)
    discovery_inventory = FileDiscoveryInventory(
        files=[first, second], errors=[source_error]
    )

    calls = []

    def fake_observer(path: Path):
        calls.append(path)
        if path == first:
            # mutate at the first call to detect deferred capture
            discovery_inventory.files[:] = [tmp_path / "injected.flac"]
            discovery_inventory.errors[:] = [
                DiscoveryError(tmp_path / "later", rebound_error)
            ]
            # rebind fields on the shared diagnostic to expose a shallow copy
            source_error.path = tmp_path / "rebound"
            source_error.error = rebound_error
        return _success(path)

    inventory = observe_metadata_inventory(
        discovery_inventory, flac_observer=fake_observer
    )

    assert calls == [first, second]
    assert calls[0] is first
    assert calls[1] is second
    assert [occurrence.path for occurrence in inventory.occurrences] == [
        first,
        second,
    ]
    assert inventory.discovery_errors[0].path is diagnostic_path
    assert inventory.discovery_errors[0].error is error

    discovery_inventory.files.append(tmp_path / "after.flac")
    discovery_inventory.errors.append(DiscoveryError(tmp_path / "after", rebound_error))
    source_error.path = tmp_path / "after"
    source_error.error = OSError(errno.EIO, "after return")

    assert [occurrence.path for occurrence in inventory.occurrences] == [
        first,
        second,
    ]
    assert len(inventory.discovery_errors) == 1
    assert inventory.discovery_errors[0].path is diagnostic_path
    assert inventory.discovery_errors[0].error is error


def test_returned_structures_reject_ordinary_mutation(tmp_path):
    path = tmp_path / "song.flac"
    blocked_path = tmp_path / "blocked"
    discovery_failure = PermissionError(
        errno.EACCES, "injected denial", str(blocked_path)
    )

    inventory = observe_metadata_inventory(
        FileDiscoveryInventory(
            files=[path], errors=[DiscoveryError(blocked_path, discovery_failure)]
        ),
        flac_observer=lambda observed_path: _failure(observed_path),
    )

    assert isinstance(inventory.occurrences, tuple)
    assert isinstance(inventory.discovery_errors, tuple)

    # use setattr to test invalid writes at runtime without Pyright diagnostics
    with pytest.raises(FrozenInstanceError):
        setattr(inventory, "occurrences", ())
    with pytest.raises(FrozenInstanceError):
        setattr(inventory.occurrences[0], "path", blocked_path)
    with pytest.raises(FrozenInstanceError):
        setattr(inventory.discovery_errors[0], "path", path)


@pytest.mark.parametrize("exception_type", [OSError, RuntimeError, KeyboardInterrupt])
def test_unexpected_exceptions_and_interrupts_propagate(tmp_path, exception_type):
    """Propagate a raised error or interrupt unchanged and stop observing."""

    first = tmp_path / "first.flac"
    second = tmp_path / "second.flac"
    failure = exception_type("injected")
    calls = []

    def fake_observer(path: Path):
        calls.append(path)
        raise failure

    with pytest.raises(exception_type) as caught:
        observe_metadata_inventory(
            FileDiscoveryInventory(files=[first, second]), flac_observer=fake_observer
        )

    assert caught.value is failure
    assert calls == [first]


def test_preserves_alias_and_noncanonical_path_spellings(tmp_path):
    """Keep alias and noncanonical spellings in the observed order."""

    # target/real.flac is shared by two symlinks and a noncanonical .. path
    target_directory = tmp_path / "target"
    target_directory.mkdir()
    target_file = target_directory / "real.flac"
    target_file.touch()

    alias_a = tmp_path / "alias-a.flac"
    alias_b = tmp_path / "alias-b.flac"
    alias_a.symlink_to(target_file)
    alias_b.symlink_to(target_file)

    alias_directory = tmp_path / "alias-dir"
    alias_directory.mkdir()
    noncanonical = alias_directory / ".." / "target" / "real.flac"

    # nonlexical order distinguishes retention from sorting
    alias_paths = [noncanonical, alias_a, alias_b]
    alias_calls = []
    alias_outcomes = []

    def alias_observer(path: Path):
        alias_calls.append(path)
        outcome = _success(path)
        alias_outcomes.append(outcome)
        return outcome

    alias_inventory = observe_metadata_inventory(
        FileDiscoveryInventory(files=list(alias_paths)), flac_observer=alias_observer
    )

    assert alias_calls == alias_paths
    assert [
        occurrence.path for occurrence in alias_inventory.occurrences
    ] == alias_paths
    for occurrence, outcome in zip(
        alias_inventory.occurrences, alias_outcomes, strict=True
    ):
        assert occurrence.outcome is outcome


def test_preserves_exact_repeated_occurrences(tmp_path):
    """Observe and retain each occurrence of the same Path object."""

    repeated = tmp_path / "repeat.flac"
    repeat_paths = [repeated, repeated]
    repeat_outcomes = [_success(repeated), _failure(repeated)]
    pending_repeat_outcomes = iter(repeat_outcomes)
    repeat_calls = []

    def repeat_observer(path: Path):
        repeat_calls.append(path)
        return next(pending_repeat_outcomes)

    repeat_inventory = observe_metadata_inventory(
        FileDiscoveryInventory(files=list(repeat_paths)), flac_observer=repeat_observer
    )

    assert len(repeat_calls) == len(repeat_paths)
    assert repeat_calls[0] is repeated
    assert repeat_calls[1] is repeated
    assert [occurrence.path for occurrence in repeat_inventory.occurrences] == (
        repeat_paths
    )
    assert repeat_inventory.occurrences[0].outcome is repeat_outcomes[0]
    assert repeat_inventory.occurrences[1].outcome is repeat_outcomes[1]


def test_routing_uses_observed_suffix_without_resolving(tmp_path):
    """Select by the case-insensitive suffix of the observed path."""

    flac_target = tmp_path / "actual.flac"
    nonflac_target = tmp_path / "payload.bin"
    flac_target.touch()
    nonflac_target.touch()

    lower = tmp_path / "lower.flac"
    upper = tmp_path / "upper.FLAC"
    mixed = tmp_path / "mixed.FlAc"
    # opposite-suffix symlinks and an exact .flac dotfile distinguish
    # observed-suffix selection from target resolution and endswith matching
    flac_alias = tmp_path / "alias.flac"
    nonflac_alias = tmp_path / "alias.m4a"
    dot_flac = tmp_path / ".flac"
    for path in (lower, upper, mixed, nonflac_alias, dot_flac):
        path.symlink_to(flac_target)
    flac_alias.symlink_to(nonflac_target)

    calls = []

    def recording_observer(path: Path):
        calls.append(path)
        return _success(path)

    baseline = [mixed, nonflac_alias, upper, dot_flac, flac_alias, lower]
    selected = [mixed, upper, flac_alias, lower]
    inventory = observe_metadata_inventory(
        FileDiscoveryInventory(files=baseline), flac_observer=recording_observer
    )

    assert calls == selected
    assert all(called is expected for called, expected in zip(calls, selected))
    assert [occurrence.path for occurrence in inventory.occurrences] == baseline
    outcomes = {
        occurrence.path: occurrence.outcome for occurrence in inventory.occurrences
    }
    assert outcomes[nonflac_alias] is None
    assert outcomes[dot_flac] is None


def test_default_observer_reports_fixture_alias_and_invalid_file(tmp_path):
    """Observe a fixture copy, its symlink, and invalid contents by default."""

    copied = tmp_path / "song.flac"
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", copied)
    alias = tmp_path / "alias.flac"
    alias.symlink_to(copied)
    invalid = tmp_path / "invalid.flac"
    invalid.write_bytes(b"not a FLAC file")

    before_bytes = {
        copied: copied.read_bytes(),
        invalid: invalid.read_bytes(),
    }
    before_entries = sorted(os.listdir(tmp_path))
    before_link_target = os.readlink(alias)

    inventory = observe_metadata_inventory(
        FileDiscoveryInventory(files=[copied, alias, invalid])
    )

    assert [occurrence.path for occurrence in inventory.occurrences] == [
        copied,
        alias,
        invalid,
    ]

    copied_outcome = inventory.occurrences[0].outcome
    assert isinstance(copied_outcome, AudioFileObservation)
    assert copied_outcome.path == copied
    assert copied_outcome.metadata_entries == (
        AudioFileMetadataEntry("ALBUM", "Fixture Album One"),
        AudioFileMetadataEntry("ALBUMARTIST", "Fixture Artist One"),
        AudioFileMetadataEntry("ARTIST", "Fixture Artist One"),
        AudioFileMetadataEntry("TITLE", "Blackbird"),
        AudioFileMetadataEntry("TRACKNUMBER", "2"),
    )

    alias_outcome = inventory.occurrences[1].outcome
    assert isinstance(alias_outcome, AudioFileObservation)
    assert alias_outcome.path == alias

    invalid_outcome = inventory.occurrences[2].outcome
    assert isinstance(invalid_outcome, AudioFileObservationFailure)
    assert invalid_outcome.path == invalid

    assert copied.read_bytes() == before_bytes[copied]
    assert invalid.read_bytes() == before_bytes[invalid]
    assert sorted(os.listdir(tmp_path)) == before_entries
    assert os.readlink(alias) == before_link_target


def test_inventory_remains_unchanged_after_source_changes(tmp_path):
    path = tmp_path / "song.flac"
    shutil.copyfile(FIXTURE_AUDIO / "flamenco-road.flac", path)

    inventory = observe_metadata_inventory(FileDiscoveryInventory(files=[path]))
    expected_outcome = inventory.occurrences[0].outcome
    assert isinstance(expected_outcome, AudioFileObservation)

    path.write_bytes(b"changed after observation")
    assert [occurrence.path for occurrence in inventory.occurrences] == [path]
    assert inventory.occurrences[0].outcome is expected_outcome

    path.unlink()
    assert [occurrence.path for occurrence in inventory.occurrences] == [path]
    assert inventory.occurrences[0].outcome is expected_outcome


def test_consumes_only_the_supplied_baseline(tmp_path):
    """Use only supplied occurrences rather than discovering nearby files."""

    supplied = tmp_path / "supplied.flac"
    undiscovered = tmp_path / "undiscovered.flac"
    undiscovered.touch()

    calls = []

    # use a stub so the supplied path need not exist to test baseline selection
    def fake_observer(path: Path):
        calls.append(path)
        return _success(path)

    inventory = observe_metadata_inventory(
        FileDiscoveryInventory(files=[supplied]), flac_observer=fake_observer
    )

    assert calls == [supplied]
    assert [occurrence.path for occurrence in inventory.occurrences] == [supplied]
