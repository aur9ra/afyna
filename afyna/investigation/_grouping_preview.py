# SPDX-License-Identifier: MPL-2.0

"""Private native grouping-preview invocation configuration for investigation."""

from dataclasses import dataclass
import os

from ._presentation_snapshot import PresentationSnapshot
from ._preview_invocation import (
    HELPER_MODULE,
    format_snapshot_descriptor,
    interpreter_invocation_path,
)

INTERMEDIARY_SHELL = "/bin/sh -c"
PREVIEW_PYTHON_VARIABLE = "AFYNA_PREVIEW_PYTHON"
PREVIEW_DESCRIPTOR_VARIABLE = "AFYNA_PREVIEW_DESCRIPTOR"

_PREVIEW_COMMAND = (
    f'"${PREVIEW_PYTHON_VARIABLE}" -I -m {HELPER_MODULE} '
    f'grouping "${PREVIEW_DESCRIPTOR_VARIABLE}" {{n}} 2>/dev/null || '
    "(exit_status=$?; printf '%s\\n' 'Preview unavailable.'; "
    'exit "$exit_status")'
)
_ISOLATED_ENVIRONMENT_VARIABLES = (
    "FZF_DEFAULT_OPTS",
    "FZF_DEFAULT_OPTS_FILE",
    "FZF_DEFAULT_COMMAND",
    "ENV",
    "BASH_ENV",
)


@dataclass(frozen=True)
class GroupingPreviewConfiguration:
    """Native preview configuration for one open sealed snapshot.

    The caller launches fzf with the designated intermediary shell and preview
    command, supplies the prepared child environment, and passes
    ``snapshot_descriptor`` explicitly to the child while retaining ownership.
    """

    intermediary_shell: str
    preview_command: str
    child_environment: dict[str, str]
    snapshot_descriptor: int


def _preview_environment() -> dict[str, str]:
    environment = dict(os.environ)
    for name in _ISOLATED_ENVIRONMENT_VARIABLES:
        environment.pop(name, None)
    return environment


def grouping_preview_configuration(
    snapshot: PresentationSnapshot,
) -> GroupingPreviewConfiguration:
    """Prepare the controlled native grouping-preview invocation data."""
    descriptor = snapshot.descriptor
    descriptor_text = format_snapshot_descriptor(descriptor)
    interpreter = interpreter_invocation_path()
    environment = _preview_environment()
    environment[PREVIEW_PYTHON_VARIABLE] = interpreter
    environment[PREVIEW_DESCRIPTOR_VARIABLE] = descriptor_text
    return GroupingPreviewConfiguration(
        intermediary_shell=INTERMEDIARY_SHELL,
        preview_command=_PREVIEW_COMMAND,
        child_environment=environment,
        snapshot_descriptor=descriptor,
    )
