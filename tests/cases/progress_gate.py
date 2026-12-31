# SPDX-License-Identifier: MPL-2.0

"""Private synchronous progress admission gate tests."""

from typing import Literal

import pytest

from afyna._progress import _format_progress_frame
from afyna._progress_display import _ProgressDisplay, _ProgressGate
from afyna.discovery import FileDiscoveryProgress
from afyna.metadata_inventory import MetadataInventoryProgress
from tests.support.terminal import ControlledDestination, PtyTerminal

_ProgressActivity = (
    FileDiscoveryProgress | MetadataInventoryProgress | Literal["grouping"]
)
_INTERVAL_SECONDS = 0.1


class ControlledClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def set(self, now: float) -> None:
        self.now = now


class RecordingDisplay:
    def __init__(self) -> None:
        self.updates: list[tuple[_ProgressActivity, float]] = []
        self.retire_calls = 0

    def update(self, progress: _ProgressActivity, *, elapsed_seconds: float) -> None:
        self.updates.append((progress, elapsed_seconds))

    def retire(self) -> None:
        self.retire_calls += 1


CLEAR_REGION = "\r\x1b[2K" + "\x1b[1A\x1b[2K" * 3


def _frame(progress: _ProgressActivity, *, columns: int, elapsed_seconds: float) -> str:
    frame = _format_progress_frame(
        progress,
        elapsed_seconds=elapsed_seconds,
        width=columns - 1,
        color=False,
    )
    assert frame is not None
    return frame


def _acquire(frame: str) -> str:
    rows = frame.split("\n")
    assert len(rows) == 4
    return "\r\n".join("\r\x1b[2K" + row for row in rows)


def _repaint(frame: str) -> str:
    rows = frame.split("\n")
    assert len(rows) == 4
    return CLEAR_REGION + "\r\n".join(rows)


@pytest.mark.parametrize(
    "progress",
    [
        FileDiscoveryProgress(0),
        MetadataInventoryProgress(0, 100),
        "grouping",
    ],
)
def test_first_scheduling_opportunity_is_admitted_immediately(progress):
    clock = ControlledClock(123.0)
    display = RecordingDisplay()
    gate = _ProgressGate(display, clock=clock)

    gate.update(progress, elapsed_seconds=1.25)

    assert display.updates == [(progress, 1.25)]


def test_same_activity_updates_wait_for_the_interval_boundary():
    clock = ControlledClock(10.0)
    display = RecordingDisplay()
    gate = _ProgressGate(display, clock=clock)
    first = FileDiscoveryProgress(1)
    gate.update(first, elapsed_seconds=1.0)

    clock.set(10.0 + 0.099)
    gate.update(FileDiscoveryProgress(2), elapsed_seconds=1.1)
    assert display.updates == [(first, 1.0)]

    clock.set(10.0 + _INTERVAL_SECONDS)
    at_boundary = FileDiscoveryProgress(3)
    gate.update(at_boundary, elapsed_seconds=1.2)
    assert display.updates == [(first, 1.0), (at_boundary, 1.2)]

    gate.update(FileDiscoveryProgress(4), elapsed_seconds=1.3)
    assert display.updates == [(first, 1.0), (at_boundary, 1.2)]


def test_bursts_are_dropped_and_long_gaps_forward_only_the_current_observation():
    clock = ControlledClock(0.0)
    display = RecordingDisplay()
    gate = _ProgressGate(display, clock=clock)
    first = FileDiscoveryProgress(1)
    gate.update(first, elapsed_seconds=0.5)

    burst_offsets = (0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08)
    for index, offset in enumerate(burst_offsets):
        clock.set(offset)
        gate.update(FileDiscoveryProgress(2 + index), elapsed_seconds=offset)
    assert display.updates == [(first, 0.5)]

    clock.set(0.1)
    current = FileDiscoveryProgress(10)
    gate.update(current, elapsed_seconds=0.75)
    assert display.updates == [(first, 0.5), (current, 0.75)]
    assert display.updates[1][0] is current

    clock.set(10.0)
    after_gap = FileDiscoveryProgress(11)
    gate.update(after_gap, elapsed_seconds=10.0)
    clock.set(10.05)
    gate.update(FileDiscoveryProgress(12), elapsed_seconds=10.05)
    assert display.updates == [
        (first, 0.5),
        (current, 0.75),
        (after_gap, 10.0),
    ]
    assert display.updates[2][0] is after_gap

    clock.set(10.0 + _INTERVAL_SECONDS)
    at_boundary = FileDiscoveryProgress(13)
    gate.update(at_boundary, elapsed_seconds=10.1)
    assert display.updates[-1] == (at_boundary, 10.1)


def test_explicit_activity_transitions_are_admitted_and_restart_the_interval():
    clock = ControlledClock(0.0)
    display = RecordingDisplay()
    gate = _ProgressGate(display, clock=clock)
    gate.update(FileDiscoveryProgress(1), elapsed_seconds=1.0)

    metadata_at = 0.02
    metadata = MetadataInventoryProgress(1, 5)
    clock.set(metadata_at)
    gate.update(metadata, elapsed_seconds=1.02)
    assert display.updates[-1] == (metadata, 1.02)

    clock.set(metadata_at + 0.05)
    gate.update(MetadataInventoryProgress(2, 999), elapsed_seconds=1.07)
    assert len(display.updates) == 2

    clock.set(metadata_at + 0.09)
    gate.update(MetadataInventoryProgress(3, 5), elapsed_seconds=1.11)
    assert len(display.updates) == 2

    clock.set(metadata_at + _INTERVAL_SECONDS)
    metadata_boundary = MetadataInventoryProgress(4, 5)
    gate.update(metadata_boundary, elapsed_seconds=1.12)
    assert display.updates[-1] == (metadata_boundary, 1.12)

    grouping_at = metadata_at + _INTERVAL_SECONDS + 0.01
    clock.set(grouping_at)
    grouping = "grouping"
    gate.update(grouping, elapsed_seconds=1.13)
    assert display.updates[-1] == (grouping, 1.13)

    clock.set(grouping_at + 0.01)
    gate.update("grouping", elapsed_seconds=1.14)
    assert len(display.updates) == 4

    discovery_at = grouping_at + 0.02
    clock.set(discovery_at)
    discovery = FileDiscoveryProgress(2)
    gate.update(discovery, elapsed_seconds=1.15)
    assert display.updates[-1] == (discovery, 1.15)

    clock.set(discovery_at + 0.01)
    gate.update(FileDiscoveryProgress(3), elapsed_seconds=1.16)
    assert len(display.updates) == 5

    clock.set(discovery_at + _INTERVAL_SECONDS)
    discovery_boundary = FileDiscoveryProgress(4)
    gate.update(discovery_boundary, elapsed_seconds=1.24)
    assert display.updates[-1] == (discovery_boundary, 1.24)


def test_metadata_completion_remains_ordinary_metadata_without_grouping():
    clock = ControlledClock(0.0)
    display = RecordingDisplay()
    gate = _ProgressGate(display, clock=clock)
    in_progress = MetadataInventoryProgress(999, 1000)
    gate.update(in_progress, elapsed_seconds=2.0)

    clock.set(0.05)
    completed = MetadataInventoryProgress(1000, 1000)
    gate.update(completed, elapsed_seconds=2.05)
    assert display.updates == [(in_progress, 2.0)]

    clock.set(0.08)
    gate.update(MetadataInventoryProgress(1000, 1000), elapsed_seconds=2.08)
    assert display.updates == [(in_progress, 2.0)]

    clock.set(_INTERVAL_SECONDS)
    next_metadata = MetadataInventoryProgress(2000, 2000)
    gate.update(next_metadata, elapsed_seconds=2.1)
    assert display.updates == [(in_progress, 2.0), (next_metadata, 2.1)]
    assert all(
        isinstance(progress, MetadataInventoryProgress)
        for progress, _ in display.updates
    )


def test_retirement_is_immediate_after_a_declined_update():
    clock = ControlledClock(4.0)
    display = RecordingDisplay()
    gate = _ProgressGate(display, clock=clock)
    gate.update(FileDiscoveryProgress(1), elapsed_seconds=1.0)

    clock.set(4.01)
    gate.update(FileDiscoveryProgress(2), elapsed_seconds=1.01)
    assert len(display.updates) == 1
    assert display.retire_calls == 0

    gate.retire()
    assert display.retire_calls == 1
    assert len(display.updates) == 1


def test_identical_suppressed_frame_still_blocks_next_ordinary_attempt(
    monkeypatch,
):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TTY_INTERACTIVE", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    first = FileDiscoveryProgress(1284)
    first_elapsed = 3.5
    first_frame = _frame(first, columns=32, elapsed_seconds=first_elapsed)
    changed = FileDiscoveryProgress(1285)
    changed_elapsed = 3.6
    changed_frame = _frame(changed, columns=32, elapsed_seconds=changed_elapsed)
    assert changed_frame != first_frame
    first_operation = _acquire(first_frame)

    with PtyTerminal(columns=32, rows=10) as terminal:
        destination = ControlledDestination(terminal.stream)
        display = _ProgressDisplay(destination)
        clock = ControlledClock(5.0)
        gate = _ProgressGate(display, clock=clock)

        gate.update(first, elapsed_seconds=first_elapsed)
        assert terminal.read() == first_operation
        assert destination.write_calls == [first_operation]
        assert destination.flush_calls == 1

        identical_at = 5.0 + _INTERVAL_SECONDS
        clock.set(identical_at)
        gate.update(first, elapsed_seconds=first_elapsed)
        assert terminal.read() == ""
        assert destination.write_calls == [first_operation]
        assert destination.flush_calls == 1

        clock.set(identical_at + 0.05)
        gate.update(changed, elapsed_seconds=changed_elapsed)
        assert terminal.read() == ""
        assert destination.write_calls == [first_operation]
        assert destination.flush_calls == 1

        clock.set(identical_at + _INTERVAL_SECONDS)
        gate.update(changed, elapsed_seconds=changed_elapsed)
        replacement = _repaint(changed_frame)
        assert terminal.read() == replacement
        assert destination.write_calls == [first_operation, replacement]
        assert destination.flush_calls == 2
