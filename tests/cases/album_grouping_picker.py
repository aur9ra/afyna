# SPDX-License-Identifier: MPL-2.0

"""Headless tests for the native fzf album grouping picker boundary."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
)
import afyna.album_grouping_picker as picker
from afyna.album_grouping_picker import (
    AlbumGroupingPickerCancelled,
    AlbumGroupingPickerFailure,
    AlbumGroupingPickerFailureCause,
    AlbumGroupingPickerNoAvailableChoices,
    AlbumGroupingPickerNoMatchSubmitted,
    AlbumGroupingPickerSelected,
    pick_album_grouping_choices,
)
from afyna.album_grouping_selection import (
    AlbumGroupingChoice,
    prepare_album_grouping_choices,
)
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)


_FZF_ARGUMENTS = {
    "--sync",
    "--multi",
    "--read0",
    "--print0",
    "--ansi",
    "--accept-nth={n}",
}


def _characterization(path: str, title: str, credit: str):
    entries = (
        AudioFileMetadataEntry("ALBUM", title),
        AudioFileMetadataEntry("ARTIST", credit),
    )
    return characterize_vorbis_comment(AudioFileObservation(Path(path), entries))


def _track_proposal(
    title: str = "Album", credit: str = "Track Artist"
) -> TrackArtistCreditGroupingProposal:
    return TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate(
            title, (_characterization("occurrence.flac", title, credit),)
        ),
        credit,
    )


def _choice(
    description: str = "Track Artist — Album",
    occurrence_count: int = 1,
    proposal: TrackArtistCreditGroupingProposal | None = None,
) -> AlbumGroupingChoice:
    return AlbumGroupingChoice(
        proposal=_track_proposal() if proposal is None else proposal,
        description=description,
        occurrence_count=occurrence_count,
    )


def _install_fake_fzf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout: bytes = b"",
    stderr: bytes = b"",
    returncode: int = 0,
    read_stdin: bool = True,
) -> Path:
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    capture_directory = tmp_path / "capture"
    capture_directory.mkdir()
    read_stdin_line = (
        "(capture / 'stdin.bin').write_bytes(sys.stdin.buffer.read())\n"
        if read_stdin
        else ""
    )
    stderr_line = (
        f"sys.stderr.buffer.write({stderr!r})\nsys.stderr.buffer.flush()\n"
        if stderr
        else ""
    )
    script = bin_directory / "fzf"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        f"capture = Path({str(capture_directory)!r})\n"
        "(capture / 'argv.json').write_text(json.dumps(sys.argv))\n"
        "(capture / 'env.json').write_text(json.dumps(dict(os.environ)))\n"
        f"{read_stdin_line}"
        f"{stderr_line}"
        f"sys.stdout.buffer.write({stdout!r})\n"
        "sys.stdout.buffer.flush()\n"
        f"raise SystemExit({returncode})\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    inherited_path = os.environ.get("PATH", "")
    monkeypatch.setenv("PATH", f"{bin_directory}{os.pathsep}{inherited_path}")
    return capture_directory


def _captured_json(capture_directory: Path, name: str):
    return json.loads((capture_directory / name).read_text(encoding="utf-8"))


def test_picker_frames_records_with_count_only_dim_styling(tmp_path, monkeypatch):
    capture = _install_fake_fzf(tmp_path, monkeypatch, stdout=b"0\x00")
    descriptions = (
        "Alpha, Beta — Set Album",
        r'"Fake\"\x1b[31m" — Escaped Album',
        "Green\u00a0Day — Album",
    )
    counts = (2, 12, 3)
    choices = tuple(
        _choice(description=description, occurrence_count=count)
        for description, count in zip(descriptions, counts, strict=True)
    )

    outcome = pick_album_grouping_choices(choices)

    assert isinstance(outcome, AlbumGroupingPickerSelected)
    assert outcome.choices == (choices[0],)
    assert outcome.choices[0] is choices[0]
    expected_input = b"".join(
        description.encode("utf-8")
        + b" "
        + b"\x1b[2m("
        + str(count).encode("ascii")
        + b")\x1b[0m\x00"
        for description, count in zip(descriptions, counts, strict=True)
    )
    sent = (capture / "stdin.bin").read_bytes()
    assert sent == expected_input
    records = sent[:-1].split(b"\x00")
    assert len(records) == len(choices)
    assert all(record.endswith(b"\x1b[0m") for record in records)
    assert all(
        description.encode("utf-8") + b" " in record
        for description, record in zip(descriptions, records, strict=True)
    )
    argv = _captured_json(capture, "argv.json")
    assert len(argv) == 1 + len(_FZF_ARGUMENTS)
    assert set(argv[1:]) == _FZF_ARGUMENTS


@pytest.mark.parametrize(
    "description",
    [
        pytest.param("bad\x1b[31m", id="escape"),
        pytest.param("bad\x00rest", id="nul"),
        pytest.param("bad\nrest", id="newline"),
        pytest.param("bad\rrest", id="carriage-return"),
        pytest.param("bad\trest", id="tab"),
        pytest.param("bad\u202erest", id="bidi-control"),
        pytest.param("bad\u2028rest", id="line-separator"),
        pytest.param("bad\ud800rest", id="lone-surrogate"),
    ],
)
def test_picker_rejects_unsafe_description_before_launch(
    tmp_path, monkeypatch, description
):
    capture = _install_fake_fzf(tmp_path, monkeypatch)

    outcome = pick_album_grouping_choices((_choice(description=description),))

    assert isinstance(outcome, AlbumGroupingPickerFailure)
    assert outcome.cause is AlbumGroupingPickerFailureCause.INPUT_REJECTED
    assert outcome.status is None
    assert not any(capture.iterdir())


def test_picker_isolates_fzf_configuration_in_child_only(tmp_path, monkeypatch):
    capture = _install_fake_fzf(tmp_path, monkeypatch, returncode=130)
    monkeypatch.setenv("FZF_DEFAULT_OPTS", "--height=20")
    monkeypatch.setenv("FZF_DEFAULT_OPTS_FILE", "/tmp/fzf-options")
    monkeypatch.setenv("FZF_DEFAULT_COMMAND", "find .")
    preserved = {
        "TERM": "xterm-picker-test",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "NO_COLOR": "1",
        "AFYNA_PICKER_CHILD_TEST": "preserved",
    }
    for name, value in preserved.items():
        monkeypatch.setenv(name, value)

    outcome = pick_album_grouping_choices((_choice(),))

    assert isinstance(outcome, AlbumGroupingPickerCancelled)
    child_environment = _captured_json(capture, "env.json")
    for name in (
        "FZF_DEFAULT_OPTS",
        "FZF_DEFAULT_OPTS_FILE",
        "FZF_DEFAULT_COMMAND",
    ):
        assert name not in child_environment
    for name, value in preserved.items():
        assert child_environment[name] == value
    assert child_environment["PATH"].startswith(str(tmp_path / "bin"))
    assert os.environ["FZF_DEFAULT_OPTS"] == "--height=20"
    assert os.environ["FZF_DEFAULT_OPTS_FILE"] == "/tmp/fzf-options"
    assert os.environ["FZF_DEFAULT_COMMAND"] == "find ."


def test_picker_returns_no_available_choices_without_lookup(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "missing"))

    outcome = pick_album_grouping_choices(())

    assert isinstance(outcome, AlbumGroupingPickerNoAvailableChoices)


@pytest.mark.parametrize(
    ("returncode", "stdout", "expected_type", "expected_failure"),
    [
        pytest.param(
            0,
            b"0\x00",
            AlbumGroupingPickerSelected,
            None,
            id="selected",
        ),
        pytest.param(
            130,
            b"",
            AlbumGroupingPickerCancelled,
            None,
            id="cancelled",
        ),
        pytest.param(
            1,
            b"",
            AlbumGroupingPickerNoMatchSubmitted,
            None,
            id="no-match",
        ),
        pytest.param(
            0,
            b"",
            AlbumGroupingPickerFailure,
            (AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA, 0),
            id="success-without-output",
        ),
        pytest.param(
            1,
            b"0\x00",
            AlbumGroupingPickerFailure,
            (AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA, 1),
            id="no-match-with-output",
        ),
        pytest.param(
            130,
            b"0\x00",
            AlbumGroupingPickerFailure,
            (AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA, 130),
            id="cancelled-with-output",
        ),
        pytest.param(
            2,
            b"",
            AlbumGroupingPickerFailure,
            (AlbumGroupingPickerFailureCause.UNEXPECTED_EXIT, 2),
            id="unexpected-exit",
        ),
        pytest.param(
            2,
            b"0\x00",
            AlbumGroupingPickerFailure,
            (AlbumGroupingPickerFailureCause.UNEXPECTED_EXIT, 2),
            id="unexpected-exit-with-output",
        ),
    ],
)
def test_picker_classifies_status_and_output_pairs(
    tmp_path,
    monkeypatch,
    returncode,
    stdout,
    expected_type,
    expected_failure,
):
    _install_fake_fzf(
        tmp_path,
        monkeypatch,
        stdout=stdout,
        returncode=returncode,
    )
    choices = (_choice(),)

    outcome = pick_album_grouping_choices(choices)

    assert isinstance(outcome, expected_type)
    if isinstance(outcome, AlbumGroupingPickerSelected):
        assert outcome.choices == choices
    if expected_failure is not None:
        assert isinstance(outcome, AlbumGroupingPickerFailure)
        assert (outcome.cause, outcome.status) == expected_failure


def test_picker_reports_missing_executable_as_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "missing"))

    outcome = pick_album_grouping_choices((_choice(),))

    assert isinstance(outcome, AlbumGroupingPickerFailure)
    assert outcome.cause is (
        AlbumGroupingPickerFailureCause.LAUNCH_OR_COMMUNICATION_FAILED
    )
    assert outcome.status is None


def test_picker_reports_transport_subprocess_error_as_failure(monkeypatch):
    def fail(*args, **kwargs):
        raise subprocess.SubprocessError("transport failure")

    monkeypatch.setattr(picker.subprocess, "run", fail)

    outcome = pick_album_grouping_choices((_choice(),))

    assert isinstance(outcome, AlbumGroupingPickerFailure)
    assert outcome.cause is (
        AlbumGroupingPickerFailureCause.LAUNCH_OR_COMMUNICATION_FAILED
    )
    assert outcome.status is None


def test_picker_preserves_parent_keyboard_interrupt(monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(picker.subprocess, "run", interrupt)

    with pytest.raises(KeyboardInterrupt):
        pick_album_grouping_choices((_choice(),))


@pytest.mark.parametrize(
    ("returncode", "expected_type"),
    [
        pytest.param(130, AlbumGroupingPickerCancelled, id="cancelled"),
        pytest.param(1, AlbumGroupingPickerNoMatchSubmitted, id="no-match"),
    ],
)
def test_picker_keeps_child_outcome_when_stdin_closes_early(
    tmp_path, monkeypatch, returncode, expected_type
):
    capture = _install_fake_fzf(
        tmp_path,
        monkeypatch,
        returncode=returncode,
        read_stdin=False,
    )
    proposal = _track_proposal()
    description = "Choice " + "x" * 240
    choices = tuple(
        _choice(description=description, proposal=proposal) for _ in range(500)
    )
    # far more than a Linux pipe buffer, so the parent cannot finish writing
    # before the child closes its input and exits
    assert len(description.encode("utf-8")) * len(choices) > 100_000

    outcome = pick_album_grouping_choices(choices)

    assert isinstance(outcome, expected_type)
    assert not (capture / "stdin.bin").exists()


@pytest.mark.parametrize(
    "stdout",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"0", id="missing-nul"),
        pytest.param(b"0\x00\x00", id="empty-record"),
        pytest.param(b"\x00", id="only-empty-record"),
        pytest.param(b"00\x00", id="leading-zero"),
        pytest.param(b"01\x00", id="leading-zero-two-digits"),
        pytest.param(b"+1\x00", id="plus-sign"),
        pytest.param(b"-0\x00", id="negative-zero"),
        pytest.param(b" 1\x00", id="leading-space"),
        pytest.param(b"1 \x00", id="trailing-space"),
        pytest.param(b"1\n\x00", id="newline"),
        pytest.param(b"1.0\x00", id="decimal"),
        pytest.param("١".encode() + b"\x00", id="non-ascii-digit"),
        pytest.param("１".encode() + b"\x00", id="fullwidth-digit"),
        pytest.param(b"3\x00", id="out-of-range"),
        pytest.param(b"0\x000\x00", id="duplicate"),
        pytest.param(b"0\x00bad\x00", id="valid-then-malformed"),
        pytest.param(b"0\x001", id="valid-then-unterminated"),
        pytest.param(b"1" * 5000 + b"\x00", id="impractically-long-ordinal"),
    ],
)
def test_picker_rejects_entire_malformed_ordinal_output(tmp_path, monkeypatch, stdout):
    _install_fake_fzf(tmp_path, monkeypatch, stdout=stdout)
    choices = tuple(_choice() for _ in range(3))

    outcome = pick_album_grouping_choices(choices)

    assert isinstance(outcome, AlbumGroupingPickerFailure)
    assert outcome.cause is (AlbumGroupingPickerFailureCause.INVALID_RETURNED_DATA)
    assert outcome.status == 0


def _identical_choices() -> tuple[AlbumGroupingChoice, ...]:
    proposals = tuple(_track_proposal() for _ in range(3))
    assert proposals[0] == proposals[1] and proposals[0] is not proposals[1]
    choices = prepare_album_grouping_choices(proposals)
    assert [choice.description for choice in choices] == ["Track Artist — Album"] * 3
    assert [choice.occurrence_count for choice in choices] == [1, 1, 1]
    return choices


@pytest.mark.parametrize(
    ("stdout", "positions"),
    [
        pytest.param(b"2\x000\x00", (0, 2), id="two-out-of-order"),
        pytest.param(b"2\x001\x000\x00", (0, 1, 2), id="all-reversed"),
    ],
)
def test_picker_recovers_original_choices_by_ordinal_identity_in_order(
    tmp_path, monkeypatch, stdout, positions
):
    _install_fake_fzf(tmp_path, monkeypatch, stdout=stdout)
    choices = _identical_choices()

    outcome = pick_album_grouping_choices(choices)

    assert isinstance(outcome, AlbumGroupingPickerSelected)
    assert len(outcome.choices) == len(positions)
    for returned, position in zip(outcome.choices, positions, strict=True):
        assert returned is choices[position]
        assert returned.proposal is choices[position].proposal


def test_picker_leaves_child_stderr_native(tmp_path, monkeypatch, capfd):
    _install_fake_fzf(
        tmp_path,
        monkeypatch,
        stderr=b"fzf-native-stderr-marker\n",
        returncode=130,
    )

    outcome = pick_album_grouping_choices((_choice(),))

    assert isinstance(outcome, AlbumGroupingPickerCancelled)
    captured = capfd.readouterr()
    assert "fzf-native-stderr-marker" in captured.err
    assert captured.out == ""


def test_picker_recovers_multi_digit_ordinals_in_prepared_order(tmp_path, monkeypatch):
    _install_fake_fzf(tmp_path, monkeypatch, stdout=b"10\x000\x00")
    choices = tuple(_choice() for _ in range(11))

    outcome = pick_album_grouping_choices(choices)

    assert isinstance(outcome, AlbumGroupingPickerSelected)
    assert outcome.choices == (choices[0], choices[10])
    assert outcome.choices[0] is choices[0]
    assert outcome.choices[1] is choices[10]
