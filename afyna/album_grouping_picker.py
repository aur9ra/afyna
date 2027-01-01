# SPDX-License-Identifier: MPL-2.0

"""Native fzf interaction for prepared album grouping choices.

Requires fzf 0.60.2 or later for zero-based original ordinals through
``--accept-nth={n}``. Development builds are not version-probed or rejected.
Selection remains nonbinding. Each choice is sent as one NUL-terminated record
with trusted dim styling around its occurrence count, and fzf returns only the
original zero-based prepared positions of accepted rows.
"""

import os
import subprocess
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from .album_grouping_selection import AlbumGroupingChoice

_INVOCATION = (
    "fzf",
    "--sync",
    "--multi",
    "--read0",
    "--print0",
    "--ansi",
    "--accept-nth={n}",
)
_ISOLATED_ENVIRONMENT_VARIABLES = (
    "FZF_DEFAULT_OPTS",
    "FZF_DEFAULT_OPTS_FILE",
    "FZF_DEFAULT_COMMAND",
)
_DIM = b"\x1b[2m"
_RESET = b"\x1b[0m"
_RECORD_TERMINATOR = b"\x00"


@dataclass(frozen=True)
class AlbumGroupingPickerSelected:
    """Accepted original prepared choices in ascending prepared position."""

    choices: tuple[AlbumGroupingChoice, ...]


@dataclass(frozen=True)
class AlbumGroupingPickerNoAvailableChoices:
    """No choices were supplied, so fzf was not looked up or launched."""


@dataclass(frozen=True)
class AlbumGroupingPickerCancelled:
    """fzf was cancelled without accepting any row."""


@dataclass(frozen=True)
class AlbumGroupingPickerNoMatchSubmitted:
    """Enter was pressed with no matching row to submit."""


class AlbumGroupingPickerFailureCause(StrEnum):
    """Structured reason a picker attempt failed."""

    INPUT_REJECTED = "input_rejected"
    LAUNCH_OR_COMMUNICATION_FAILED = "launch_or_communication_failed"
    UNEXPECTED_EXIT = "unexpected_exit"
    INVALID_RETURNED_DATA = "invalid_returned_data"


@dataclass(frozen=True)
class AlbumGroupingPickerFailure:
    """Picker failure with a structured cause and child status when known."""

    cause: AlbumGroupingPickerFailureCause
    status: int | None


type AlbumGroupingPickerOutcome = (
    AlbumGroupingPickerSelected
    | AlbumGroupingPickerNoAvailableChoices
    | AlbumGroupingPickerCancelled
    | AlbumGroupingPickerNoMatchSubmitted
    | AlbumGroupingPickerFailure
)


def _is_safe_description(description: str) -> bool:
    return all(
        character.isprintable() or unicodedata.category(character) == "Zs"
        for character in description
    )


def _encode_choice_record(choice: AlbumGroupingChoice) -> bytes:
    count = _DIM + b"(" + str(choice.occurrence_count).encode("ascii") + b")" + _RESET
    return choice.description.encode("utf-8") + b" " + count + _RECORD_TERMINATOR


def _encode_choices(choices: tuple[AlbumGroupingChoice, ...]) -> bytes | None:
    if any(not _is_safe_description(choice.description) for choice in choices):
        return None
    return b"".join(_encode_choice_record(choice) for choice in choices)


def _child_environment() -> dict[str, str]:
    environment = dict(os.environ)
    for name in _ISOLATED_ENVIRONMENT_VARIABLES:
        environment.pop(name, None)
    return environment


def _selected_positions(stdout: bytes, choice_count: int) -> tuple[int, ...] | None:
    if not stdout or not stdout.endswith(_RECORD_TERMINATOR):
        return None
    positions: list[int] = []
    seen: set[int] = set()
    for record in stdout[:-1].split(_RECORD_TERMINATOR):
        if not record.isdigit() or (len(record) > 1 and record.startswith(b"0")):
            return None
        try:
            position = int(record)
        except ValueError:
            # reject impractically long decimal records without partial recovery
            return None
        if position >= choice_count or position in seen:
            return None
        seen.add(position)
        positions.append(position)
    return tuple(sorted(positions))


def pick_album_grouping_choices(
    choices: tuple[AlbumGroupingChoice, ...],
) -> AlbumGroupingPickerOutcome:
    """Run native fzf once against prepared choices and classify its outcome.

    Unsafe description data returns an input-rejection failure before launch.
    Parent-level ``KeyboardInterrupt`` is not suppressed.
    """
    if not choices:
        return AlbumGroupingPickerNoAvailableChoices()
    input_bytes = _encode_choices(choices)
    if input_bytes is None:
        return AlbumGroupingPickerFailure(
            AlbumGroupingPickerFailureCause.INPUT_REJECTED,
            None,
        )
    try:
        completed = subprocess.run(
            _INVOCATION,
            input=input_bytes,
            stdout=subprocess.PIPE,
            env=_child_environment(),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return AlbumGroupingPickerFailure(
            AlbumGroupingPickerFailureCause.LAUNCH_OR_COMMUNICATION_FAILED,
            None,
        )

    stdout = completed.stdout
    if completed.returncode == 0:
        positions = _selected_positions(stdout, len(choices))
        if positions is None:
            return AlbumGroupingPickerFailure(
                AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA,
                completed.returncode,
            )
        return AlbumGroupingPickerSelected(
            tuple(choices[position] for position in positions)
        )
    if completed.returncode == 130 and not stdout:
        return AlbumGroupingPickerCancelled()
    if completed.returncode == 1 and not stdout:
        return AlbumGroupingPickerNoMatchSubmitted()
    if completed.returncode in (1, 130):
        return AlbumGroupingPickerFailure(
            AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA,
            completed.returncode,
        )
    return AlbumGroupingPickerFailure(
        AlbumGroupingPickerFailureCause.UNEXPECTED_EXIT,
        completed.returncode,
    )
