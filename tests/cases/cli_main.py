# SPDX-License-Identifier: MPL-2.0

"""Process-boundary entry point and output-delivery tests."""

import contextlib
import io
import os
import re
import select
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from afyna import cli

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"
LAUNCHER = "import sys; from afyna.cli import main; sys.exit(main())"


class _Stream:
    def __init__(
        self,
        *,
        write_failures: dict[int, BaseException] | None = None,
        flush_failures: list[BaseException] | None = None,
    ):
        self.write_failures = dict(write_failures or {})
        self.flush_failures = list(flush_failures or [])
        self.write_attempts: list[str] = []
        self.flush_attempts = 0
        self.value = ""

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        self.write_attempts.append(text)
        failure = self.write_failures.get(len(self.write_attempts))
        if failure is not None:
            raise failure
        self.value += text
        return len(text)

    def flush(self) -> None:
        self.flush_attempts += 1
        if self.flush_failures:
            failure = self.flush_failures.pop(0)
            if failure is not None:
                raise failure


def _completed_cli(
    args: list[str],
    *,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    unbuffered: bool = False,
    code: str = LAUNCHER,
):
    command = [sys.executable]
    if unbuffered:
        command.append("-u")
    command.extend(("-c", code, *args))
    return subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        timeout=20,
    )


def _ordinary_parser_output(args: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with pytest.raises(SystemExit) as exit_info:
            cli._parse_arguments(args)
    code = exit_info.value.code
    assert isinstance(code, int)
    return code, out.getvalue(), err.getvalue()


def _assert_no_shutdown_noise(stderr: bytes) -> None:
    assert b"Exception ignored" not in stderr
    assert b"Traceback" not in stderr


def test_main_uses_process_argv_and_completes_delivery_beyond_ordering_flushes(
    tmp_path, monkeypatch
):
    (tmp_path / "notes.txt").write_text("notes")
    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 0

    assert stderr.value.startswith("─")
    assert "Not attempted: 1" in stderr.value
    assert re.search(r"(?m)^Elapsed: (?:\d{2}:\d{2}|\d+:\d{2}:\d{2})$", stderr.value)
    assert stdout.value.startswith("Album grouping\n")
    assert "Elapsed:" not in stdout.value
    # clean _run_inspection flushes stderr once and leaves stdout unflushed
    assert stderr.flush_attempts == 2
    assert stdout.flush_attempts == 1


def test_main_with_diagnostics_completes_final_stderr_flush(tmp_path, monkeypatch):
    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path / "gone")])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1

    assert "Discovery errors" in stderr.value
    assert re.search(r"(?m)^Elapsed: (?:\d{2}:\d{2}|\d+:\d{2}:\d{2})$", stderr.value)
    assert stdout.value.startswith("Album grouping\n")
    assert "Elapsed:" not in stdout.value
    assert stderr.flush_attempts == 2
    assert stdout.flush_attempts == 2


def test_unexpected_exception_reports_one_bounded_safe_stderr_line(monkeypatch):
    message = "bad\n\x1b[2J\x9b31m\u2028" + "x" * 20_000

    def fail(source):
        raise RuntimeError(message)

    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(cli, "discover_files", fail)
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", "/work"])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1

    assert stdout.value == ""
    assert stderr.flush_attempts >= 1
    assert stderr.value.startswith("afyna: inspection failed: RuntimeError:")
    assert stderr.value.endswith("\n") and stderr.value.count("\n") == 1
    assert "\x1b" not in stderr.value and "\u2028" not in stderr.value
    assert "Traceback" not in stderr.value
    assert "Files discovered" not in stderr.value
    assert "Album grouping" not in stderr.value
    assert len(stderr.value) < 2_000


def test_unexpected_exception_with_broken_str_still_reports_type(monkeypatch):
    class UnprintableError(RuntimeError):
        def __str__(self):
            raise ValueError("no text")

    def fail(source):
        raise UnprintableError()

    stderr = _Stream()
    monkeypatch.setattr(cli, "discover_files", fail)
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", "/work"])
    monkeypatch.setattr(sys, "stdout", _Stream())
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1
    assert stderr.value == "afyna: inspection failed: UnprintableError\n"


def test_execution_broken_pipe_exception_is_not_mistaken_for_stream_failure(
    monkeypatch,
):
    def fail(source):
        raise BrokenPipeError(32, "execution broke a pipe")

    stdout = _Stream()
    stderr = _Stream()
    monkeypatch.setattr(cli, "discover_files", fail)
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", "/work"])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1
    assert stdout.value == ""
    assert "afyna: inspection failed: BrokenPipeError:" in stderr.value
    assert "execution broke a pipe" in stderr.value


@pytest.mark.parametrize("mode", ("direct write", "boundary flush"))
def test_broken_stdout_pipe_stream_failure_is_silent(tmp_path, monkeypatch, mode):
    failure = BrokenPipeError(32, "Broken pipe")
    stdout = (
        _Stream(write_failures={1: failure})
        if mode == "direct write"
        else _Stream(flush_failures=[failure])
    )
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1

    assert len(stderr.write_attempts) == 1
    assert "could not write standard output" not in stderr.value
    assert "Broken pipe" not in stderr.value
    assert "Traceback" not in stderr.value


@pytest.mark.parametrize("mode", ("direct write", "boundary flush"))
def test_non_pipe_stdout_failure_reports_once_on_stderr(tmp_path, monkeypatch, mode):
    failure = OSError(28, "No space left on device")
    stdout = (
        _Stream(write_failures={1: failure})
        if mode == "direct write"
        else _Stream(flush_failures=[failure])
    )
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1

    lines = stderr.value.splitlines()
    assert (
        sum(
            line.startswith("afyna: could not write standard output:") for line in lines
        )
        == 1
    )
    assert lines[-1].startswith("afyna: could not write standard output:")
    assert stderr.value.count("No space left on device") == 1
    assert "Traceback" not in stderr.value
    assert "could not write" not in stdout.value


def test_stderr_stream_failure_does_not_fall_back_to_stdout(tmp_path, monkeypatch):
    stdout = _Stream()
    stderr = _Stream(write_failures={1: OSError(28, "stderr full")})
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1
    assert stderr.value == ""
    assert stdout.write_attempts == [] and stdout.value == ""


def test_stdout_failure_report_failing_on_stderr_does_not_recurse(
    tmp_path, monkeypatch
):
    stdout = _Stream(write_failures={1: OSError(28, "stdout full")})
    # coverage write succeeds (1); the single failure report fails (2)
    stderr = _Stream(write_failures={2: OSError(28, "stderr also full")})
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", str(tmp_path)])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1

    assert len(stderr.write_attempts) == 2
    assert stderr.value.count("could not write standard output") == 0
    assert "could not write standard output" not in stdout.value
    assert len(stdout.write_attempts) == 1  # only the failed grouping write


def test_unexpected_error_report_failing_does_not_retry_or_use_stdout(
    monkeypatch,
):
    def fail(source):
        raise RuntimeError("inspection exploded")

    stdout = _Stream()
    stderr = _Stream(write_failures={1: BrokenPipeError(32, "Broken pipe")})
    monkeypatch.setattr(cli, "discover_files", fail)
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", "/work"])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1
    assert len(stderr.write_attempts) == 1
    assert stderr.value == ""
    assert stdout.write_attempts == []


@pytest.mark.parametrize(
    ("stage", "expected_stderr_attempts"),
    (
        ("execution", 0),
        ("stdout completion", 0),
        ("stderr completion", 0),
        ("execution error report", 1),
        ("delivery error report", 2),
    ),
)
def test_keyboard_interrupt_at_process_stages_returns_130_without_reporting(
    tmp_path, monkeypatch, stage, expected_stderr_attempts
):
    interrupt = KeyboardInterrupt()
    stdout = _Stream()
    stderr = _Stream()

    if stage == "execution":

        def interrupting_discover(source):
            raise interrupt

        monkeypatch.setattr(cli, "discover_files", interrupting_discover)
        argv = ["afyna", "inspect", str(tmp_path)]
    elif stage in ("stdout completion", "stderr completion"):
        monkeypatch.setattr(cli, "_run_inspection", lambda argv: 0)
        argv = ["afyna"]
        if stage == "stdout completion":
            stdout = _Stream(flush_failures=[interrupt])
        else:
            stderr = _Stream(flush_failures=[interrupt])
    elif stage == "execution error report":

        def failing_discover(source):
            raise RuntimeError("failure before interrupt")

        monkeypatch.setattr(cli, "discover_files", failing_discover)
        stderr = _Stream(write_failures={1: interrupt})
        argv = ["afyna", "inspect", str(tmp_path)]
    else:
        stdout = _Stream(write_failures={1: OSError(28, "stdout full")})
        stderr = _Stream(write_failures={2: interrupt})
        argv = ["afyna", "inspect", str(tmp_path)]

    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 130
    assert len(stderr.write_attempts) == expected_stderr_attempts
    assert "Traceback" not in stderr.value


@pytest.mark.parametrize("failure", (OSError(28, "disk full"), ValueError("closed")))
def test_failed_help_direct_write_returns_1(monkeypatch, failure):
    stdout = _Stream(write_failures={1: failure})
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "--help"])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1
    assert stderr.value.count("could not write standard output") == 1
    assert "Traceback" not in stderr.value


def test_failed_help_direct_broken_pipe_is_silent_status_1(monkeypatch):
    stdout = _Stream(write_failures={1: BrokenPipeError(32, "Broken pipe")})
    stderr = _Stream()
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect", "--help"])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 1
    assert stderr.write_attempts == []


@pytest.mark.parametrize("argv", (["--help"], ["inspect", "--help"]))
def test_direct_run_inspection_preserves_parser_value_error(monkeypatch, argv):
    failure = ValueError("parser write failed")
    stdout = _Stream(write_failures={1: failure})
    monkeypatch.setattr(sys, "stdout", stdout)

    with pytest.raises(ValueError) as raised:
        cli._run_inspection(list(argv))

    assert raised.value is failure


def test_direct_run_inspection_keeps_stock_oserror_suppression(monkeypatch):
    stdout = _Stream(write_failures={1: OSError(28, "No space left on device")})
    monkeypatch.setattr(sys, "stdout", stdout)

    with pytest.raises(SystemExit) as exit_info:
        cli._run_inspection(["inspect", "--help"])

    assert exit_info.value.code == 0


@pytest.mark.parametrize(
    "failure", (OSError(28, "disk full"), ValueError("closed"), RuntimeError("x"))
)
def test_undeliverable_usage_keeps_status_2(monkeypatch, failure):
    stdout = _Stream()
    stderr = _Stream(write_failures={1: failure})
    monkeypatch.setattr(sys, "argv", ["afyna", "inspect"])
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    assert cli.main() == 2
    assert stdout.write_attempts == [] and stdout.value == ""
    # usage and parser error message attempts only; no report on failure
    assert len(stderr.write_attempts) == 2


def test_subprocess_ordinary_inspection_preserves_reports_and_statuses(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _completed_cli(["inspect", str(empty)])
    assert result.returncode == 0
    assert re.search(
        r"Files discovered: 0   Metadata observed: 0\n"
        r"Elapsed: (?:\d{2}:\d{2}|\d+:\d{2}:\d{2})\n"
        r"─+\n",
        result.stderr.decode(),
    )
    assert result.stdout.startswith(b"Album grouping\n")
    assert b"Elapsed:" not in result.stdout
    _assert_no_shutdown_noise(result.stderr)

    partial = tmp_path / "partial"
    partial.mkdir()
    (partial / "broken.flac").symlink_to(partial / "missing.flac")
    result = _completed_cli(["inspect", str(partial)])
    assert result.returncode == 1
    assert b"Discovery errors: 1" in result.stderr
    assert b"Elapsed: " in result.stderr
    assert b"Discovery errors\n" in result.stderr
    assert result.stdout.startswith(b"Album grouping\n")
    _assert_no_shutdown_noise(result.stderr)

    metadata_only = tmp_path / "metadata-only"
    metadata_only.mkdir()
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", metadata_only / "good.flac")
    (metadata_only / "bad.flac").write_bytes(b"not a FLAC file")
    result = _completed_cli(["inspect", str(metadata_only)])
    assert result.returncode == 0
    assert b"Metadata failures: 1" in result.stderr
    assert b"Elapsed: " in result.stderr
    assert b"Discovery errors" not in result.stderr
    assert b"Album grouping\n" in result.stdout
    _assert_no_shutdown_noise(result.stderr)


def test_subprocess_help_and_usage_match_ordinary_parser_output():
    for args in (["--help"], ["inspect", "--help"]):
        expected_status, expected_out, expected_err = _ordinary_parser_output(args)
        result = _completed_cli(list(args))
        assert result.returncode == expected_status == 0
        assert result.stdout.decode() == expected_out
        assert result.stderr.decode() == expected_err == ""
        assert b"Elapsed:" not in result.stdout
        _assert_no_shutdown_noise(result.stderr)

    for args in (["inspect"], ["inspect", "--bogus", "source"], ["inspect", ""]):
        expected_status, expected_out, expected_err = _ordinary_parser_output(args)
        result = _completed_cli(list(args))
        assert result.returncode == expected_status == 2
        assert result.stdout.decode() == expected_out == ""
        assert result.stderr.decode() == expected_err
        assert "error:" in result.stderr.decode()
        assert b"Elapsed:" not in result.stderr


@pytest.mark.parametrize("unbuffered", (False, True), ids=("buffered", "direct"))
@pytest.mark.parametrize("invocation", ("ordinary", "help"))
def test_subprocess_closed_stdout_pipe(unbuffered, invocation, tmp_path):
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    args = ["--help"] if invocation == "help" else ["inspect", str(tmp_path)]
    try:
        result = _completed_cli(args, stdout=write_fd, unbuffered=unbuffered)
    finally:
        os.close(write_fd)

    assert result.returncode == 1
    _assert_no_shutdown_noise(result.stderr)
    assert b"Broken pipe" not in result.stderr
    assert b"could not write" not in result.stderr
    if invocation == "help":
        assert result.stderr == b""


@pytest.mark.parametrize("invocation", ("ordinary", "usage", "help"))
def test_subprocess_closed_stderr_pipe(invocation, tmp_path):
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    args = {
        "ordinary": ["inspect", str(tmp_path)],
        "usage": ["inspect"],
        "help": ["--help"],
    }[invocation]
    try:
        result = _completed_cli(args, stderr=write_fd)
    finally:
        os.close(write_fd)

    if invocation == "help":
        assert result.returncode == 0
        assert b"usage: afyna" in result.stdout
    elif invocation == "usage":
        assert result.returncode == 2
        assert result.stdout == b""
    else:
        assert result.returncode == 1
        assert result.stdout == b""


@pytest.mark.parametrize("args", (["--help"], ["inspect", "--help"]))
def test_subprocess_help_succeeds_with_stderr_fd_closed_before_startup(args):
    launcher = repr(LAUNCHER)
    target_args = repr(args)
    # close fd 2 in a parent shim, then exec Python so sys.stderr is absent
    shim = (
        "import os, sys; os.close(2); "
        f"os.execv(sys.executable, [sys.executable, '-c', {launcher}, *{target_args}])"
    )
    expected_status, expected_out, expected_err = _ordinary_parser_output(args)

    result = subprocess.run(
        [sys.executable, "-c", shim],
        cwd=PROJECT_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=20,
    )

    assert expected_status == 0 and expected_err == ""
    assert result.returncode == 0
    assert result.stdout.decode() == expected_out
    assert result.stderr == b""


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux /dev/full")
@pytest.mark.parametrize(
    ("kind", "unbuffered", "expected_status"),
    (
        ("ordinary stdout", False, 1),
        ("help stdout", False, 1),
        ("help stdout direct", True, 1),
        ("usage stderr", False, 2),
        ("ordinary stderr", False, 1),
    ),
)
def test_subprocess_dev_full_delivery_failures(
    kind, unbuffered, expected_status, tmp_path
):
    full_fd = os.open("/dev/full", os.O_WRONLY)
    try:
        if kind == "ordinary stdout":
            result = _completed_cli(["inspect", str(tmp_path)], stdout=full_fd)
        elif kind == "help stdout":
            result = _completed_cli(["--help"], stdout=full_fd)
        elif kind == "help stdout direct":
            result = _completed_cli(["--help"], stdout=full_fd, unbuffered=True)
        elif kind == "usage stderr":
            result = _completed_cli(["inspect"], stderr=full_fd)
        else:
            result = _completed_cli(["inspect", str(tmp_path)], stderr=full_fd)
    finally:
        os.close(full_fd)

    assert result.returncode == expected_status
    if result.stderr is not None:
        _assert_no_shutdown_noise(result.stderr)
    if "stdout" in kind:
        assert result.stderr is not None
        assert result.stderr.count(b"could not write standard output") == 1
        assert result.stderr.count(b"No space left on device") == 1
        assert b"Exception ignored" not in result.stderr
    elif kind == "ordinary stderr":
        assert result.stdout == b""


@pytest.mark.parametrize(
    ("kind", "expected_status"),
    (
        ("help stdout closed", 1),
        ("usage stderr closed", 2),
        ("ordinary stderr closed", 1),
        ("help full stdout with stderr closed", 1),
    ),
)
def test_subprocess_descriptor_closed_after_startup_has_clean_exit(
    kind, expected_status, tmp_path
):
    if "full" in kind and sys.platform != "linux":
        pytest.skip("requires Linux /dev/full")
    closed_fd = 1 if kind == "help stdout closed" else 2
    args = {
        "help stdout closed": ["--help"],
        "usage stderr closed": ["inspect"],
        "ordinary stderr closed": ["inspect", str(tmp_path)],
        "help full stdout with stderr closed": ["--help"],
    }[kind]
    code = (
        f"import os, sys\nos.close({closed_fd})\n"
        "from afyna.cli import main\nsys.exit(main())\n"
    )
    full_fd = os.open("/dev/full", os.O_WRONLY) if "full" in kind else None
    try:
        result = subprocess.run(
            [sys.executable, "-c", code, *args],
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            stdout=full_fd if full_fd is not None else subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
        )
    finally:
        if full_fd is not None:
            os.close(full_fd)

    assert result.returncode == expected_status
    _assert_no_shutdown_noise(result.stderr)
    if kind == "help stdout closed":
        assert result.stderr.count(b"could not write standard output") == 1
    if full_fd is None:
        assert result.stdout == b""


def test_subprocess_unexpected_exception_has_no_traceback():
    code = (
        "import sys\n"
        "from afyna import cli\n"
        "def fail(source):\n"
        "    raise RuntimeError('bad\\n\\x1b[31m' + 'z' * 5000)\n"
        "cli.discover_files = fail\n"
        "sys.exit(cli.main())\n"
    )
    result = _completed_cli(["inspect", "/unused"], code=code)

    assert result.returncode == 1
    assert result.stdout == b""
    _assert_no_shutdown_noise(result.stderr)
    assert b"\x1b" not in result.stderr
    assert result.stderr.startswith(b"afyna: inspection failed: RuntimeError:")
    assert result.stderr.count(b"\n") == 1
    assert len(result.stderr) < 2_000


def test_subprocess_real_sigint_interrupt_is_silent_status_130(tmp_path):
    read_fd, write_fd = os.pipe()
    code = (
        "import os, sys, time\n"
        "from afyna import cli\n"
        "ready_fd = int(sys.argv.pop(1))\n"
        "def blocking_discover(source):\n"
        "    os.write(ready_fd, b'1')\n"
        "    os.close(ready_fd)\n"
        "    time.sleep(30)\n"
        "cli.discover_files = blocking_discover\n"
        "sys.exit(cli.main())\n"
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            code,
            str(write_fd),
            "inspect",
            str(tmp_path),
        ],
        cwd=PROJECT_ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        pass_fds=(write_fd,),
    )
    os.close(write_fd)
    try:
        ready, _, _ = select.select([read_fd], [], [], 10)
        assert ready
        assert os.read(read_fd, 1) == b"1"
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=10)
    finally:
        os.close(read_fd)
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    assert proc.returncode == 130
    assert out == b""
    assert err == b""
