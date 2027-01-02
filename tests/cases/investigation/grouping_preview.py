# SPDX-License-Identifier: MPL-2.0

"""Private native grouping-preview invocation configuration tests."""

import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from types import SimpleNamespace
from typing import cast

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    ExactTitleAlbumCandidate,
)
from afyna.investigation._grouping_preview import (
    GroupingPreviewConfiguration,
    PREVIEW_DESCRIPTOR_VARIABLE,
    PREVIEW_PYTHON_VARIABLE,
    grouping_preview_configuration,
)
from afyna.investigation._presentation_snapshot import (
    PresentationSnapshot,
    PresentationSnapshotClosedError,
    build_presentation_snapshot,
)
from afyna.investigation._preview_helper import PreviewHelperInvocationError
from afyna.investigation.collection import prepare_album_grouping_investigation
from afyna.investigation.preview import (
    format_album_grouping_preview,
    prepare_album_grouping_previews,
)

_SOURCE = Path("/incoming")


def _preparation():
    outcomes = (
        AlbumArtistCreditSetGroupingProposal(
            ExactTitleAlbumCandidate("Proposed", ()), frozenset({"Artist"})
        ),
        AlbumCandidateWithoutProposal(ExactTitleAlbumCandidate("Unresolved", ())),
    )
    result = AlbumGroupingProposalResult(candidate_outcomes=outcomes, unplaced=())
    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)
    return entries, prepare_album_grouping_previews(entries)


def _run_preview(
    config: GroupingPreviewConfiguration,
    position: int,
    *,
    include_descriptor: bool = True,
    environment: dict[str, str] | None = None,
):
    pass_fds = (config.snapshot_descriptor,) if include_descriptor else ()
    return subprocess.run(
        [
            *shlex.split(config.intermediary_shell),
            config.preview_command.replace("{n}", str(position)),
        ],
        env=config.child_environment if environment is None else environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        pass_fds=pass_fds,
        timeout=30,
    )


def test_preview_configuration_designates_shell_command_environment_and_descriptor(
    monkeypatch, tmp_path
):
    entries, previews = _preparation()
    original = sys.executable
    assert os.path.isabs(original)
    install_directory = tmp_path / "install dir {n} $cash & ;"
    install_directory.mkdir()
    interpreter = install_directory / "python path 'single' \"double\""
    interpreter.symlink_to(original)
    monkeypatch.setattr(sys, "executable", str(interpreter))

    with build_presentation_snapshot(entries, previews) as owner:
        before = os.get_inheritable(owner.descriptor)
        config = grouping_preview_configuration(owner)

        assert before is False
        assert os.get_inheritable(owner.descriptor) is False
        assert owner.collection(0).focused_preview
        assert config.intermediary_shell == "/bin/sh -c"
        assert config.snapshot_descriptor == owner.descriptor
        assert config.child_environment[PREVIEW_PYTHON_VARIABLE] == str(interpreter)
        assert config.child_environment[PREVIEW_DESCRIPTOR_VARIABLE] == (
            str(owner.descriptor)
        )
        assert config.preview_command.startswith(
            f'"${PREVIEW_PYTHON_VARIABLE}" -I -m afyna.investigation._preview_helper '
            "grouping "
        )
        assert f'"${PREVIEW_DESCRIPTOR_VARIABLE}"' in config.preview_command
        assert re.findall(r"\{[^}]*\}", config.preview_command) == ["{n}"]
        assert str(interpreter) not in config.preview_command
        assert all(entry.description not in config.preview_command for entry in entries)
        assert "Preview unavailable." in config.preview_command


def test_preview_configuration_isolates_child_environment_without_mutating_parent(
    monkeypatch,
):
    conflicts = {
        "FZF_DEFAULT_OPTS": "--preview=printf-conflict",
        "FZF_DEFAULT_OPTS_FILE": "/tmp/conflicting-fzf-options",
        "FZF_DEFAULT_COMMAND": "printf conflict",
        "ENV": "/tmp/conflicting-env",
        "BASH_ENV": "/tmp/conflicting-bash-env",
        PREVIEW_PYTHON_VARIABLE: "/bin/false",
        PREVIEW_DESCRIPTOR_VARIABLE: "999",
    }
    for name, value in conflicts.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("TERM", "xterm-verification")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("AFYNA_TEST_PRESERVED", "preserved")
    before = dict(os.environ)

    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        config = grouping_preview_configuration(owner)

        assert dict(os.environ) == before
        for name in conflicts:
            if name in (PREVIEW_PYTHON_VARIABLE, PREVIEW_DESCRIPTOR_VARIABLE):
                continue
            assert name not in config.child_environment
        assert config.child_environment["TERM"] == "xterm-verification"
        assert config.child_environment["LANG"] == "C.UTF-8"
        assert config.child_environment["LC_ALL"] == "C.UTF-8"
        assert config.child_environment["AFYNA_TEST_PRESERVED"] == "preserved"
        assert config.child_environment[PREVIEW_PYTHON_VARIABLE] == sys.executable
        assert config.child_environment[PREVIEW_DESCRIPTOR_VARIABLE] == (
            str(owner.descriptor)
        )


def test_preview_configuration_rejects_invalid_interpreter_and_closed_snapshot(
    monkeypatch, tmp_path
):
    entries, previews = _preparation()
    non_executable = tmp_path / "python-without-execute"
    non_executable.write_text("")
    non_executable.chmod(0o644)
    with build_presentation_snapshot(entries, previews) as owner:
        original = sys.executable
        for value in (
            None,
            "",
            "python3",
            str(tmp_path / "missing-python"),
            str(tmp_path),
            str(non_executable),
        ):
            monkeypatch.setattr(sys, "executable", value)
            with pytest.raises(PreviewHelperInvocationError):
                grouping_preview_configuration(owner)
            assert os.get_inheritable(owner.descriptor) is False
        monkeypatch.setattr(sys, "executable", original)
        for descriptor in (0, 1, 2):
            probe = cast(
                PresentationSnapshot,
                SimpleNamespace(descriptor=descriptor),
            )
            with pytest.raises(PreviewHelperInvocationError):
                grouping_preview_configuration(probe)

    with pytest.raises(PresentationSnapshotClosedError):
        grouping_preview_configuration(owner)


def test_preview_command_delivers_exact_positions_and_controlled_failures(tmp_path):
    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        config = grouping_preview_configuration(owner)

        for position, preview in enumerate(previews):
            completed = _run_preview(config, position)
            assert completed.returncode == 0, completed.stderr
            assert completed.stderr == b""
            assert completed.stdout == format_album_grouping_preview(preview).encode(
                "utf-8"
            )

        omitted = _run_preview(config, 0, include_descriptor=False)
        invalid = _run_preview(config, len(previews))
        failing_environment = dict(config.child_environment)
        failing_environment[PREVIEW_PYTHON_VARIABLE] = str(tmp_path / "missing-python")
        startup_failure = _run_preview(config, 0, environment=failing_environment)

        assert (omitted.returncode, omitted.stdout, omitted.stderr) == (
            1,
            b"Preview unavailable.\n",
            b"",
        )
        assert (invalid.returncode, invalid.stdout, invalid.stderr) == (
            2,
            b"Preview unavailable.\n",
            b"",
        )
        assert (
            startup_failure.returncode,
            startup_failure.stdout,
            startup_failure.stderr,
        ) == (
            127,
            b"Preview unavailable.\n",
            b"",
        )
