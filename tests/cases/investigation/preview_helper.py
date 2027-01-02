# SPDX-License-Identifier: MPL-2.0

"""Private installed presentation helper process tests."""

import os
from pathlib import Path
import subprocess
import sys
from typing import cast

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
)
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from afyna.investigation import _preview_helper as preview_helper
from afyna.investigation._presentation_snapshot import build_presentation_snapshot
from afyna.investigation._preview_helper import (
    PreviewHelperInvocationError,
    grouping_preview_invocation,
    occurrence_details_invocation,
)
from afyna.investigation.collection import prepare_album_grouping_investigation
from afyna.investigation.occurrence import format_occurrence_investigation_details
from afyna.investigation.preview import (
    format_album_grouping_preview,
    prepare_album_grouping_previews,
)

_SOURCE = Path("/incoming")
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_HELPER_MODULE = "afyna.investigation._preview_helper"


def _characterization(
    path: str,
    *,
    title: str = "Album",
    album_artists: tuple[str, ...] = (),
    track_artists: tuple[str, ...] = (),
):
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artists
    )
    entries.extend(AudioFileMetadataEntry("ARTIST", value) for value in track_artists)
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def _preparation():
    unicode_occurrence = _characterization(
        "/incoming/Unicode/01.flac",
        title="Björk – 星",
        album_artists=("Björk Guðmundsdóttir",),
        track_artists=("Björk",),
    )
    unresolved_first = _characterization(
        "/incoming/Middle/01.flac",
        title="Middle",
        album_artists=("First Artist",),
    )
    unresolved_second = _characterization(
        "/incoming/Middle/02.flac",
        title="Middle",
        album_artists=("Second Artist",),
    )
    shared = _characterization(
        "/incoming/Shared/01.flac",
        title="Shared",
        track_artists=("Track Artist",),
    )
    shared_guest = _characterization(
        "/incoming/Shared/01.flac",
        title="Shared",
        track_artists=("Guest",),
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(
            AlbumArtistCreditSetGroupingProposal(
                ExactTitleAlbumCandidate("Björk – 星", (unicode_occurrence,)),
                frozenset({"Björk Guðmundsdóttir"}),
            ),
            AlbumCandidateWithoutProposal(
                ExactTitleAlbumCandidate(
                    "Middle", (unresolved_first, unresolved_second)
                )
            ),
            TrackArtistCreditGroupingProposal(
                ExactTitleAlbumCandidate("Shared", (shared, shared_guest)),
                "Track Artist",
            ),
        ),
        unplaced=(),
    )
    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)
    previews = prepare_album_grouping_previews(entries)
    return entries, previews


def _completed_helper(
    arguments: list[str],
    *,
    pass_fds: tuple[int, ...] = (),
    stdout: int | None = subprocess.PIPE,
    stderr: int | None = subprocess.PIPE,
    cwd: Path = _PROJECT_ROOT,
    env: dict[str, str] | None = None,
):
    return subprocess.run(
        [sys.executable, "-I", "-m", _HELPER_MODULE, *arguments],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        env=env,
        close_fds=True,
        pass_fds=pass_fds,
        timeout=30,
    )


def _assert_generic_failure(stderr: bytes) -> None:
    assert stderr.startswith(b"afyna presentation helper:")
    assert stderr.count(b"\n") == 1
    assert len(stderr) < 200
    assert b"\x1b" not in stderr
    assert b"Traceback" not in stderr
    assert b"Exception ignored" not in stderr


def test_production_invocations_preserve_interpreter_path_isolation_and_addresses(
    monkeypatch, tmp_path
):
    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        original = sys.executable
        assert os.path.isabs(original)
        link = tmp_path / "environment-python"
        link.symlink_to(original)
        monkeypatch.setattr(sys, "executable", str(link))
        before = os.get_inheritable(owner.descriptor)

        grouping = grouping_preview_invocation(owner, 0)
        occurrence = occurrence_details_invocation(owner, 2, 1)

        assert before is False
        assert os.get_inheritable(owner.descriptor) is False
        assert os.path.realpath(str(link)) != str(link)
        assert grouping == (
            str(link),
            "-I",
            "-m",
            _HELPER_MODULE,
            "grouping",
            str(owner.descriptor),
            "0",
        )
        assert occurrence == (
            str(link),
            "-I",
            "-m",
            _HELPER_MODULE,
            "occurrence",
            str(owner.descriptor),
            "2",
            "1",
        )


def test_invocation_rejects_unavailable_interpreter_identity(monkeypatch, tmp_path):
    entries, previews = _preparation()
    non_executable = tmp_path / "python-without-execute"
    non_executable.write_text("")
    non_executable.chmod(0o644)
    with build_presentation_snapshot(entries, previews) as owner:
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
                grouping_preview_invocation(owner, 0)
            with pytest.raises(PreviewHelperInvocationError):
                occurrence_details_invocation(owner, 0, 0)


@pytest.mark.parametrize("position", (-1, True, False, 1.0, "0", None))
def test_invocation_rejects_invalid_positions(position):
    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        with pytest.raises(PreviewHelperInvocationError):
            grouping_preview_invocation(owner, cast(int, position))
        with pytest.raises(PreviewHelperInvocationError):
            occurrence_details_invocation(owner, 0, cast(int, position))
        with pytest.raises(PreviewHelperInvocationError):
            occurrence_details_invocation(owner, cast(int, position), 0)


def test_helper_delivers_exact_styled_utf8_presentations_and_routes_positions():
    entries, previews = _preparation()
    owner = build_presentation_snapshot(entries, previews, color=True)
    try:
        assert {entry.kind for entry in entries} == {"proposal", "unresolved"}
        for collection_position, (entry, preview) in enumerate(
            zip(entries, previews, strict=True)
        ):
            expected_text = format_album_grouping_preview(preview, color=True)
            result = subprocess.run(
                list(grouping_preview_invocation(owner, collection_position)),
                cwd=_PROJECT_ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                close_fds=True,
                pass_fds=(owner.descriptor,),
                timeout=30,
            )
            assert result.returncode == 0, result.stderr
            assert result.stderr == b""
            assert result.stdout == expected_text.encode("utf-8")
            assert not result.stdout.endswith(b"\n")
            assert "\x1b[" in expected_text
            expected_label = "Proposed" if entry.kind == "proposal" else "Unresolved"
            assert expected_label in expected_text
            if collection_position == 0:
                assert "Björk" in expected_text
                assert "星" in expected_text

        expected_details = {
            (collection_position, occurrence_position): (
                format_occurrence_investigation_details(occurrence).encode("utf-8")
            )
            for collection_position, entry in enumerate(entries)
            for occurrence_position, occurrence in enumerate(entry.occurrences)
        }
        assert expected_details[(2, 0)] != expected_details[(2, 1)]
        for (
            collection_position,
            occurrence_position,
        ), expected in expected_details.items():
            result = subprocess.run(
                list(
                    occurrence_details_invocation(
                        owner, collection_position, occurrence_position
                    )
                ),
                cwd=_PROJECT_ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                close_fds=True,
                pass_fds=(owner.descriptor,),
                timeout=30,
            )
            assert result.returncode == 0, result.stderr
            assert result.stderr == b""
            assert result.stdout == expected
            assert not result.stdout.endswith(b"\n")
            if collection_position == 0:
                assert "Björk".encode("utf-8") in result.stdout
                assert "星".encode("utf-8") in result.stdout
    finally:
        owner.close()


def test_helper_ignores_conflicting_working_directory_and_python_import_path(
    tmp_path,
):
    entries, previews = _preparation()
    owner = build_presentation_snapshot(entries, previews)
    try:
        conflicting_cwd = tmp_path / "working"
        conflicting_import = tmp_path / "imported"
        (conflicting_cwd / "afyna").mkdir(parents=True)
        (conflicting_cwd / "afyna" / "__init__.py").write_text(
            "raise SystemExit('conflicting local package loaded')\n"
        )
        conflicting_module = conflicting_cwd.joinpath(
            *_HELPER_MODULE.split(".")
        ).with_suffix(".py")
        conflicting_module.parent.mkdir(parents=True)
        conflicting_module.write_text(
            "raise SystemExit('conflicting local module loaded')\n"
        )
        (conflicting_import / "afyna").mkdir(parents=True)
        (conflicting_import / "afyna" / "__init__.py").write_text(
            "raise SystemExit('conflicting imported package loaded')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(conflicting_import)
        result = subprocess.run(
            list(grouping_preview_invocation(owner, 0)),
            cwd=conflicting_cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            pass_fds=(owner.descriptor,),
            timeout=30,
        )
    finally:
        owner.close()
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    assert result.stdout == format_album_grouping_preview(
        previews[0], color=False
    ).encode("utf-8")


def test_helper_delivers_without_reading_standard_input():
    entries, previews = _preparation()
    owner = build_presentation_snapshot(entries, previews)
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, b"unconsumed standard input")
        os.close(write_fd)
        write_fd = -1
        process = subprocess.Popen(
            list(grouping_preview_invocation(owner, 0)),
            cwd=_PROJECT_ROOT,
            stdin=read_fd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            pass_fds=(owner.descriptor,),
        )
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, stderr
        assert stderr == b""
        assert stdout == format_album_grouping_preview(previews[0], color=False).encode(
            "utf-8"
        )
        assert os.read(read_fd, 64) == b"unconsumed standard input"
    finally:
        if write_fd >= 0:
            os.close(write_fd)
        os.close(read_fd)
        owner.close()


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["grouping"],
        ["grouping", "{fd}"],
        ["grouping", "{fd}", "0", "extra"],
        ["occurrence", "{fd}", "0"],
        ["occurrence", "{fd}", "0", "0", "extra"],
        ["grouping", "{fd}", "-1"],
        ["grouping", "{fd}", "+0"],
        ["grouping", "{fd}", "00"],
        ["grouping", "{fd}", "01"],
        ["grouping", "{fd}", "1.0"],
        ["grouping", "{fd}", " 0"],
        ["grouping", "{fd}", "٠"],
        ["grouping", "{fd}", "9" * 21],
        ["grouping", "{fd}", "9" * 5000],
        ["grouping", "{fd}", "library/secret.flac"],
        ["grouping", "0", "0"],
        ["grouping", "1", "0"],
        ["grouping", "2", "0"],
        ["grouping", "abc", "0"],
        ["grouping", "-3", "0"],
        ["grouping", "9" * 20, "0"],
        ["proposed-title", "{fd}", "0"],
        ["grouping", "{fd}", "3"],
        ["grouping", "{fd}", "9" * 20],
        ["occurrence", "{fd}", "0", "1"],
        ["occurrence", "{fd}", "2", "2"],
        ["occurrence", "{fd}", "3", "0"],
    ],
)
def test_helper_rejects_invalid_requests_and_positions_without_echoing_them(
    arguments,
):
    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        descriptor = owner.descriptor
        assert descriptor not in (0, 1, 2)
        command_arguments = [value.format(fd=descriptor) for value in arguments]
        result = _completed_helper(command_arguments, pass_fds=(descriptor,))
    assert result.returncode == 2
    assert result.stdout == b""
    _assert_generic_failure(result.stderr)
    assert b"secret" not in result.stderr
    assert b"proposed" not in result.stderr


def test_helper_separates_invalid_descriptor_syntax_from_inaccessible_descriptor():
    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:
        invalid = _completed_helper(
            ["grouping", "01", "0"], pass_fds=(owner.descriptor,)
        )
        inaccessible = _completed_helper(
            ["grouping", "999", "0"], pass_fds=(owner.descriptor,)
        )
    assert invalid.returncode == 2
    assert invalid.stdout == b""
    _assert_generic_failure(invalid.stderr)
    assert inaccessible.returncode == 1
    assert inaccessible.stdout == b""
    _assert_generic_failure(inaccessible.stderr)
    assert invalid.stderr != inaccessible.stderr


def test_helper_reports_uninherited_and_unusable_snapshot_descriptors():
    entries, previews = _preparation()
    owner = build_presentation_snapshot(entries, previews)
    descriptor = owner.descriptor
    try:
        assert os.get_inheritable(descriptor) is False
        omitted = _completed_helper(["grouping", str(descriptor), "0"], pass_fds=())
        assert omitted.returncode == 1
        assert omitted.stdout == b""
        _assert_generic_failure(omitted.stderr)
        assert os.get_inheritable(descriptor) is False
        assert owner.collection(0) == owner.borrow_reader().collection(0)

        probe = os.open(os.devnull, os.O_RDONLY)
        try:
            unusable = _completed_helper(
                ["grouping", str(probe), "0"], pass_fds=(probe,)
            )
        finally:
            os.close(probe)
        assert unusable.returncode == 1
        assert unusable.stdout == b""
        _assert_generic_failure(unusable.stderr)
    finally:
        owner.close()


def test_helper_reports_delivery_failure_and_unwritable_stderr():
    entries, previews = _preparation()
    owner = build_presentation_snapshot(entries, previews)
    try:
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            closed_pipe = subprocess.run(
                list(grouping_preview_invocation(owner, 0)),
                cwd=_PROJECT_ROOT,
                stdin=subprocess.DEVNULL,
                stdout=write_fd,
                stderr=subprocess.PIPE,
                close_fds=True,
                pass_fds=(owner.descriptor,),
                timeout=30,
            )
        finally:
            os.close(write_fd)
        assert closed_pipe.returncode == 1
        _assert_generic_failure(closed_pipe.stderr)

        if sys.platform == "linux":
            full_fd = os.open("/dev/full", os.O_WRONLY)
            try:
                full = subprocess.run(
                    list(grouping_preview_invocation(owner, 0)),
                    cwd=_PROJECT_ROOT,
                    stdin=subprocess.DEVNULL,
                    stdout=full_fd,
                    stderr=subprocess.PIPE,
                    close_fds=True,
                    pass_fds=(owner.descriptor,),
                    timeout=30,
                )
            finally:
                os.close(full_fd)
            assert full.returncode == 1
            _assert_generic_failure(full.stderr)

        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            invalid = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    _HELPER_MODULE,
                    "grouping",
                    "not-an-address",
                    "0",
                ],
                cwd=_PROJECT_ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=write_fd,
                close_fds=True,
                timeout=30,
            )
        finally:
            os.close(write_fd)
        assert invalid.returncode == 2
        assert invalid.stdout == b""

        expected = format_album_grouping_preview(previews[0], color=False).encode(
            "utf-8"
        )
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            delivered = subprocess.run(
                list(grouping_preview_invocation(owner, 0)),
                cwd=_PROJECT_ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=write_fd,
                close_fds=True,
                pass_fds=(owner.descriptor,),
                timeout=30,
            )
        finally:
            os.close(write_fd)
        assert delivered.returncode == 0
        assert delivered.stdout == expected
    finally:
        owner.close()


def test_helper_preserves_interruptions_during_retrieval_and_delivery(
    monkeypatch,
):
    entries, previews = _preparation()
    with build_presentation_snapshot(entries, previews) as owner:

        def interrupt_retrieval(request):
            raise KeyboardInterrupt

        monkeypatch.setattr(
            preview_helper, "_retrieve_presentation", interrupt_retrieval
        )
        with pytest.raises(KeyboardInterrupt):
            preview_helper.main(["grouping", str(owner.descriptor), "0"])

        monkeypatch.setattr(
            preview_helper,
            "_retrieve_presentation",
            lambda request: "prepared presentation",
        )

        def interrupt_delivery(descriptor, data):
            raise KeyboardInterrupt

        monkeypatch.setattr(preview_helper, "_write_all", interrupt_delivery)
        with pytest.raises(KeyboardInterrupt):
            preview_helper.main(["grouping", str(owner.descriptor), "0"])
