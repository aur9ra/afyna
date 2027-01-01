# SPDX-License-Identifier: MPL-2.0

"""Command-line argument interpretation tests."""

from pathlib import Path

import pytest

from afyna.cli import _parse_arguments


@pytest.mark.parametrize("command", ("inspect", "select"))
@pytest.mark.parametrize(
    ("mode_args", "expected"),
    (
        ((), "compact"),
        (("-c",), "compact"),
        (("--compact",), "compact"),
        (("-e",), "extended"),
        (("--extended",), "extended"),
    ),
)
def test_report_mode_selection(tmp_path, command, mode_args, expected):
    source = tmp_path / "music"

    namespace = _parse_arguments([command, *mode_args, str(source)])

    assert namespace.command == command
    assert namespace.source == source
    assert namespace.report_mode == expected


@pytest.mark.parametrize(
    "argv",
    (
        (),
        ("unknown",),
        ("--bogus", "inspect", "source"),
        ("--bogus", "select", "source"),
        ("inspect",),
        ("inspect", "--bogus", "source"),
        ("inspect", "source", "extra"),
        ("inspect", "-c", "-e", "source"),
        ("inspect", "--compact", "--extended", "source"),
        ("inspect", "--comp", "source"),
        ("inspect", "--exte", "source"),
        ("inspect", "-source"),
        ("inspect", ""),
        ("inspect", "--", ""),
        ("inspect", "--compact"),
        ("select",),
        ("select", "--bogus", "source"),
        ("select", "source", "extra"),
        ("select", "-c", "-e", "source"),
        ("select", "--compact", "--extended", "source"),
        ("select", "--comp", "source"),
        ("select", "--exte", "source"),
        ("select", "-source"),
        ("select", ""),
        ("select", "--", ""),
        ("select", "--compact"),
    ),
)
def test_invalid_invocations_report_usage_errors(argv, capsys):
    with pytest.raises(SystemExit) as exit_info:
        _parse_arguments(list(argv))

    captured = capsys.readouterr()
    assert exit_info.value.code == 2
    assert captured.out == ""
    assert captured.err


def test_help_at_both_scopes_uses_stdout_and_success(capsys):
    scope_outputs = []
    for scope in ((), ("inspect",), ("select",)):
        outputs = []
        for flag in ("-h", "--help"):
            with pytest.raises(SystemExit) as exit_info:
                _parse_arguments([*scope, flag])

            captured = capsys.readouterr()
            assert exit_info.value.code == 0
            assert captured.err == ""
            assert captured.out
            outputs.append(captured.out)
        assert outputs[0] == outputs[1]
        scope_outputs.append(outputs[0])

    assert len(set(scope_outputs)) == len(scope_outputs)


def test_select_help_describes_read_only_and_conditional_fzf(capsys):
    with pytest.raises(SystemExit) as exit_info:
        _parse_arguments(["select", "--help"])

    captured = capsys.readouterr()
    assert exit_info.value.code == 0
    assert captured.err == ""
    help_text = " ".join(captured.out.split())
    assert "Selection is read-only" in help_text
    assert (
        "requires native fzf 0.60.2 or later only when proposals are available"
        in help_text
    )


@pytest.mark.parametrize("command", ("inspect", "select"))
def test_double_dash_accepts_hyphen_leading_source(tmp_path, monkeypatch, command):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)

    namespace = _parse_arguments([command, "--extended", "--", "-incoming"])

    assert namespace.source == work / "-incoming"
    assert namespace.report_mode == "extended"


@pytest.mark.parametrize("command", ("inspect", "select"))
def test_relative_source_and_explicit_dot_anchor_at_working_directory(
    tmp_path, monkeypatch, command
):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)

    relative = _parse_arguments([command, "library"])
    current = _parse_arguments([command, "."])

    assert relative.source == work / "library"
    assert current.source == work


@pytest.mark.parametrize("command", ("inspect", "select"))
def test_nonexistent_source_is_accepted_without_preflight(
    tmp_path, monkeypatch, command
):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)

    namespace = _parse_arguments([command, "missing/library"])

    assert namespace.source == work / "missing" / "library"
    assert not namespace.source.exists()


@pytest.mark.parametrize("command", ("inspect", "select"))
def test_source_path_preserves_symlink_spelling_and_meaningful_parent_dotdot(
    tmp_path, monkeypatch, command
):
    work = tmp_path / "work"
    work.mkdir()
    target = tmp_path / "target" / "nested"
    target.mkdir(parents=True)
    (work / "incoming").mkdir()
    (tmp_path / "target" / "incoming").mkdir()
    (work / "link").symlink_to(target, target_is_directory=True)
    monkeypatch.chdir(work)

    expected = f"{work}/link/../incoming"
    relative = _parse_arguments([command, "link/../incoming"])
    absolute = _parse_arguments([command, expected])

    assert str(relative.source) == expected
    assert str(absolute.source) == expected
    assert absolute.source == Path(expected)
