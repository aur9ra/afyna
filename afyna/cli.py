# SPDX-License-Identifier: MPL-2.0

"""Interpret inspection arguments, format reports, and run inspection.

Formatting returns text without emitting it; inspection execution writes the
prepared reports to stderr and stdout after retiring transient progress.
"""

import argparse
import errno
import os
import sys
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO, cast

from ._duration import _format_duration
from ._progress_display import (
    _OptionalStderrDestination,
    _ProgressActivity,
    _ProgressDisplay,
    _ProgressGate,
)
from .album_grouping_picker import (
    AlbumGroupingPickerCancelled,
    AlbumGroupingPickerFailure,
    AlbumGroupingPickerFailureCause,
    AlbumGroupingPickerNoAvailableChoices,
    AlbumGroupingPickerNoMatchSubmitted,
    AlbumGroupingPickerSelected,
    pick_album_grouping_choices,
)
from .album_grouping_report import format_album_grouping_report
from .album_grouping_selection import (
    AlbumGroupingChoice,
    prepare_album_grouping_choices,
    selectable_album_groupings,
)
from .audio.observation import AudioFileObservationFailure
from .discovery import discover_files
from .inventory_grouping import propose_album_groupings_from_vorbis_comment_inventory
from .metadata_inventory import (
    MetadataObservationInventory,
    observe_metadata_inventory,
)
from .selected_album_grouping_report import format_selected_album_grouping_report

if TYPE_CHECKING:
    from _typeshed import SupportsWrite


class _ArgumentParser(argparse.ArgumentParser):
    def _print_message(
        self, message: str, file: "SupportsWrite[str] | None" = None
    ) -> None:
        target = sys.stderr if file is None else file
        if not isinstance(target, _DeliveryStream):
            super()._print_message(message, file)
            return
        if message:
            try:
                target.write(message)
            except Exception:
                # delivery wrappers retain write failures while process exit
                # intent survives errors stock argparse does not catch
                pass


def _parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    """Interpret command arguments and anchor the source path."""
    parser = _ArgumentParser(prog="afyna", allow_abbrev=False)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_parser = subparsers.add_parser(
        "inspect", allow_abbrev=False, help="Inspect a source directory"
    )
    select_parser = subparsers.add_parser(
        "select",
        allow_abbrev=False,
        help="Select proposed album groupings from a source directory",
        description=(
            "Select proposed album groupings without modifying the collection. "
            "Selection is read-only and requires native fzf 0.60.2 or later only "
            "when proposals are available."
        ),
    )
    for command_parser, subject in (
        (inspect_parser, "inspection report"),
        (select_parser, "selected grouping report"),
    ):
        report_mode = command_parser.add_mutually_exclusive_group()
        report_mode.add_argument(
            "-c",
            "--compact",
            dest="report_mode",
            action="store_const",
            const="compact",
            help=f"Show {subject} in a compact format",
        )
        report_mode.add_argument(
            "-e",
            "--extended",
            dest="report_mode",
            action="store_const",
            const="extended",
            help=f"Show {subject} in an extended format",
        )
        command_parser.set_defaults(report_mode="compact")
        command_parser.add_argument("source", metavar="SOURCE_DIRECTORY")

    namespace = parser.parse_args(argv)
    raw_source: str = namespace.source
    if not raw_source:
        parser_by_command = {
            "inspect": inspect_parser,
            "select": select_parser,
        }
        parser_by_command[namespace.command].error("source directory must not be empty")
    source = Path(raw_source)
    if not source.is_absolute():
        source = Path.cwd() / source
    namespace.source = source
    return namespace


def _protect_literal(value: str) -> str:
    start = len(value) - len(value.lstrip())
    end = len(value.rstrip())
    readable = [
        character.isprintable()
        or (start <= index < end and unicodedata.category(character) == "Zs")
        for index, character in enumerate(value)
    ]
    if (
        value
        and start == 0
        and end == len(value)
        and "\\" not in value
        and not value.startswith('"')
        and all(readable)
    ):
        return value

    # reserve the outer double quotes for protection, not literal evidence
    escaped = []
    for character, is_readable in zip(value, readable, strict=True):
        if character in ('"', "\\"):
            escaped.append("\\" + character)
        elif is_readable:
            escaped.append(character)
        else:
            escaped.append(repr(character)[1:-1])
    return '"' + "".join(escaped) + '"'


def _display_pathname(path: Path, source: Path) -> str:
    source_parts = source.parts
    path_parts = path.parts
    if path_parts == source_parts:
        return "."
    if path_parts[: len(source_parts)] == source_parts:
        return str(Path(*path_parts[len(source_parts) :]))
    return str(path)


def _style(text: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if color else text


def _format_diagnostic(
    path: Path, error: Exception, source: Path, *, color: bool = False
) -> str:
    retained_pathname = str(path)
    display_pathname = _display_pathname(path, source)
    glyph = _style("│", "91", color)
    lines = [f"{glyph} {_protect_literal(display_pathname)}"]
    custom_message = None
    if isinstance(error, OSError) and type(error).__str__ is not OSError.__str__:
        custom_message = str(error)

    if (
        isinstance(error, OSError)
        and isinstance(error.strerror, str)
        and error.strerror
        and (custom_message is None or custom_message == OSError.__str__(error))
    ):
        explanation = _protect_literal(error.strerror)
        if isinstance(error.errno, int):
            explanation += f" (errno {error.errno:d})"
        lines.append(f"{glyph}   {_style(explanation, '2', color)}")
        if (
            error.filename is not None
            and (filename := str(error.filename)) != retained_pathname
        ):
            label = _style("Error filename:", "2", color)
            lines.append(f"{glyph}   {label} {_protect_literal(filename)}")
    else:
        explanation = _protect_literal(type(error).__name__)
        message = str(error) if custom_message is None else custom_message
        if message:
            explanation += f": {_protect_literal(message)}"
        lines.append(f"{glyph}   {_style(explanation, '2', color)}")
    if isinstance(error, OSError) and error.filename2 is not None:
        label = _style("Second error filename:", "2", color)
        lines.append(f"{glyph}   {label} {_protect_literal(str(error.filename2))}")
    return "\n".join(lines)


@dataclass(frozen=True)
class _InspectionStderr:
    coverage: str
    diagnostics: str | None


def _format_count_fields(
    fields: Sequence[tuple[str, int, str | None]], *, color: bool
) -> str:
    rendered = []
    for label, count, code in fields:
        value = f"{count:,}"
        if color and count and code is not None:
            value = _style(value, code, True)
        rendered.append(f"{label}: {value}")
    return "   ".join(rendered)


@dataclass(frozen=True)
class _PreparedInspectionStderr:
    plain_count_lines: tuple[str, ...]
    count_lines: tuple[str, ...]
    diagnostic_sections: tuple[tuple[str, tuple[str, ...]], ...]


def _prepare_inspection_stderr(
    inventory: MetadataObservationInventory, source: Path, *, color: bool = False
) -> _PreparedInspectionStderr:
    """Prepare count lines and diagnostic sections without final coverage rules."""
    discovery_diagnostics = tuple(
        _format_diagnostic(diagnostic.path, diagnostic.error, source, color=color)
        for diagnostic in inventory.discovery_errors
    )
    metadata_diagnostics = []
    observed = failures = not_attempted = 0
    for occurrence in inventory.occurrences:
        outcome = occurrence.outcome
        if outcome is None:
            not_attempted += 1
        elif isinstance(outcome, AudioFileObservationFailure):
            failures += 1
            metadata_diagnostics.append(
                _format_diagnostic(occurrence.path, outcome.error, source, color=color)
            )
        else:
            observed += 1

    primary_fields = (
        ("Files discovered", len(inventory.occurrences), None),
        ("Metadata observed", observed, "32"),
    )
    supplementary_fields = tuple(
        (label, count, code)
        for label, count, code in (
            ("Metadata failures", failures, "91"),
            ("Not attempted", not_attempted, "33"),
            ("Discovery errors", len(inventory.discovery_errors), "91"),
        )
        if count
    )
    plain_count_lines = [_format_count_fields(primary_fields, color=False)]
    count_lines = [_format_count_fields(primary_fields, color=color)]
    if supplementary_fields:
        plain_count_lines.append(
            _format_count_fields(supplementary_fields, color=False)
        )
        count_lines.append(_format_count_fields(supplementary_fields, color=color))

    sections = tuple(
        (_style(heading, "1;91", color), diagnostics)
        for heading, diagnostics in (
            ("Discovery errors", discovery_diagnostics),
            ("Metadata failures", tuple(metadata_diagnostics)),
        )
        if diagnostics
    )
    return _PreparedInspectionStderr(
        plain_count_lines=tuple(plain_count_lines),
        count_lines=tuple(count_lines),
        diagnostic_sections=sections,
    )


def _format_elapsed(duration_seconds: float, *, color: bool = False) -> str:
    """Format elapsed inspection time with a dim rounded duration."""
    return f"Elapsed: {_style(_format_duration(duration_seconds), '2', color)}"


def _format_diagnostic_sections(
    sections: tuple[tuple[str, tuple[str, ...]], ...],
) -> str | None:
    """Render prepared diagnostic sections without coverage framing."""
    if not sections:
        return None
    lines: list[str] = []
    for index, (heading, diagnostics) in enumerate(sections):
        if index:
            lines.append("")
        lines.append(heading)
        for diagnostic in diagnostics:
            lines.extend(diagnostic.split("\n"))
    return "\n".join(lines)


def _assemble_inspection_stderr(
    prepared: _PreparedInspectionStderr,
    elapsed_seconds: float,
    *,
    color: bool = False,
) -> _InspectionStderr:
    """Assemble ruled coverage with elapsed time and optional diagnostics."""
    plain_elapsed = _format_elapsed(elapsed_seconds, color=False)
    rule_width = max(len(line) for line in (*prepared.plain_count_lines, plain_elapsed))
    rule = _style("─" * rule_width, "2", color)
    coverage = "\n".join(
        (
            rule,
            *prepared.count_lines,
            _format_elapsed(elapsed_seconds, color=color),
            rule,
        )
    )

    diagnostics = _format_diagnostic_sections(prepared.diagnostic_sections)
    if diagnostics is None:
        return _InspectionStderr(coverage=coverage, diagnostics=None)
    return _InspectionStderr(
        coverage=coverage,
        diagnostics=f"{rule}\n{diagnostics}",
    )


def _make_progress_gate() -> _ProgressGate:
    return _ProgressGate(_ProgressDisplay(_OptionalStderrDestination()))


def _picker_failure_diagnostic(failure: AlbumGroupingPickerFailure) -> str:
    cause = failure.cause
    if cause is AlbumGroupingPickerFailureCause.INPUT_REJECTED:
        return "afyna: album grouping choices could not be presented to the picker."
    if cause is AlbumGroupingPickerFailureCause.LAUNCH_OR_COMMUNICATION_FAILED:
        return "afyna: could not launch or communicate with the album grouping picker."
    if cause is AlbumGroupingPickerFailureCause.UNEXPECTED_EXIT:
        headline = "afyna: album grouping picker exited unexpectedly"
    else:
        headline = "afyna: album grouping picker returned invalid selection data"
    if failure.status is None:
        return f"{headline}."
    return f"{headline} (exit status {failure.status})."


def _present_selection(
    choices: tuple[AlbumGroupingChoice, ...],
    diagnostics: str | None,
    *,
    source: Path,
    extended: bool,
    stdout_color: bool,
    base_status: int,
) -> int:
    """Deliver retained diagnostics, interact natively, and report the outcome."""
    if diagnostics is not None:
        # required delivery must complete before terminal ownership passes
        sys.stderr.write(diagnostics + "\n")
        sys.stderr.flush()
    outcome = pick_album_grouping_choices(choices)
    if isinstance(outcome, AlbumGroupingPickerSelected):
        report = format_selected_album_grouping_report(
            outcome.choices,
            source_directory=source,
            extended=extended,
            color=stdout_color,
        )
        sys.stdout.write(report + "\n")
        return base_status
    if isinstance(outcome, AlbumGroupingPickerCancelled):
        return base_status
    if isinstance(outcome, AlbumGroupingPickerNoAvailableChoices):
        sys.stderr.write("No proposed album groupings available.\n")
        return base_status
    if isinstance(outcome, AlbumGroupingPickerNoMatchSubmitted):
        sys.stderr.write("No matching album groupings selected.\n")
        return base_status
    if isinstance(outcome, AlbumGroupingPickerFailure):
        sys.stderr.write(_picker_failure_diagnostic(outcome) + "\n")
        return 1
    raise AssertionError("unhandled picker outcome")


def _run_inspection(argv: Sequence[str], *, live_progress: bool = False) -> int:
    """Run one read-only inspection or selection and return its status.

    Live progress requires an explicit console ownership handoff; terminal
    eligibility alone never selects it.
    """
    arguments = _parse_arguments(argv)
    source: Path = arguments.source
    extended = arguments.report_mode == "extended"
    selecting = arguments.command == "select"
    stderr_color = sys.stderr.isatty() and not os.environ.get("NO_COLOR")
    stdout_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    gate = _make_progress_gate() if live_progress else None
    started_at = time.monotonic()

    def forward(progress: _ProgressActivity) -> None:
        if gate is not None:
            gate.update(progress, elapsed_seconds=time.monotonic() - started_at)

    choices: tuple[AlbumGroupingChoice, ...] | None = None
    grouping_report: str | None = None
    elapsed_seconds: float | None = None
    try:
        if gate is None:
            discovery_inventory = discover_files(source)
            metadata_inventory = observe_metadata_inventory(discovery_inventory)
        else:
            discovery_inventory = discover_files(source, on_progress=forward)
            metadata_inventory = observe_metadata_inventory(
                discovery_inventory, on_progress=forward
            )
            # entered only after inventory return, never inferred from N/N or 0/0
            forward("grouping")
        grouping = propose_album_groupings_from_vorbis_comment_inventory(
            metadata_inventory
        )
        if selecting:
            choices = prepare_album_grouping_choices(
                selectable_album_groupings(grouping.grouping_result)
            )
            prepared_stderr = _prepare_inspection_stderr(
                metadata_inventory,
                source,
                color=stderr_color,
            )
        else:
            grouping_report = format_album_grouping_report(
                grouping.grouping_result,
                extended=extended,
                color=stdout_color,
            )
            prepared_stderr = _prepare_inspection_stderr(
                metadata_inventory,
                source,
                color=stderr_color,
            )
            elapsed_seconds = time.monotonic() - started_at
        # retire outside the measured interval and before assembly/output or
        # diagnostics/interaction; a repeat retire does no further display work
        if gate is not None:
            gate.retire()
    except BaseException:
        if gate is not None:
            try:
                gate.retire()
            except BaseException:
                # a cleanup failure must not replace the primary failure
                pass
        raise

    base_status = 1 if metadata_inventory.discovery_errors else 0
    if selecting:
        assert choices is not None
        return _present_selection(
            choices,
            _format_diagnostic_sections(prepared_stderr.diagnostic_sections),
            source=source,
            extended=extended,
            stdout_color=stdout_color,
            base_status=base_status,
        )

    assert grouping_report is not None and elapsed_seconds is not None
    stderr_report = _assemble_inspection_stderr(
        prepared_stderr,
        elapsed_seconds,
        color=stderr_color,
    )
    sys.stderr.write(stderr_report.coverage + "\n")
    sys.stderr.flush()
    sys.stdout.write(grouping_report + "\n")
    if stderr_report.diagnostics is not None:
        sys.stdout.flush()
        sys.stderr.write(stderr_report.diagnostics + "\n")
    return base_status


class _DeliveryStream:
    """Record failures raised by stream I/O before propagating them."""

    def __init__(self, stream: TextIO):
        self.stream = stream
        self.failures: list[Exception] = []

    def write(self, text: str) -> int:
        try:
            return self.stream.write(text)
        except Exception as error:
            self.failures.append(error)
            raise

    def flush(self) -> None:
        try:
            self.stream.flush()
        except Exception as error:
            self.failures.append(error)
            raise

    def isatty(self) -> bool:
        return self.stream.isatty()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.stream, name)


def _is_broken_pipe(error: BaseException) -> bool:
    return isinstance(error, BrokenPipeError) or (
        isinstance(error, OSError) and error.errno == errno.EPIPE
    )


def _is_recorded_failure(delivery: _DeliveryStream, error: BaseException) -> bool:
    return any(error is failure for failure in delivery.failures)


def _silence_delivery(delivery: _DeliveryStream) -> None:
    """Keep failed buffered bytes from being retried at interpreter shutdown."""
    stream = delivery.stream
    try:
        fileno = stream.fileno()
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
    except Exception:
        return
    try:
        os.dup2(devnull_fd, fileno)
    except Exception:
        pass
    finally:
        # os.open may have reused the closed target descriptor itself
        if devnull_fd != fileno:
            try:
                os.close(devnull_fd)
            except OSError:
                pass


def _error_summary(error: BaseException) -> str:
    type_name = _protect_literal(type(error).__name__)
    try:
        message = str(error)[:200]
    except Exception:
        message = ""
    if message:
        return f"{type_name}: {_protect_literal(message)}"
    return type_name


def _report_stderr_once(stderr: _DeliveryStream, text: str) -> None:
    if stderr.failures:
        _silence_delivery(stderr)
        return
    try:
        stderr.write(text)
        stderr.flush()
    except Exception:
        _silence_delivery(stderr)


def _handle_delivery_failure(
    source: str,
    error: Exception,
    stdout: _DeliveryStream,
    stderr: _DeliveryStream,
) -> int:
    if source == "stdout":
        _silence_delivery(stdout)
        if not _is_broken_pipe(error):
            _report_stderr_once(
                stderr,
                f"afyna: could not write standard output: {_error_summary(error)}\n",
            )
        return 1

    _silence_delivery(stderr)
    return 1


def _handle_run_exception(
    error: Exception,
    stdout: _DeliveryStream,
    stderr: _DeliveryStream,
) -> int:
    if _is_recorded_failure(stdout, error):
        return _handle_delivery_failure("stdout", error, stdout, stderr)
    if _is_recorded_failure(stderr, error):
        return _handle_delivery_failure("stderr", error, stdout, stderr)

    # a failed output buffer must not replace the exit status during shutdown
    try:
        stdout.flush()
    except Exception:
        _silence_delivery(stdout)
    _report_stderr_once(stderr, f"afyna: inspection failed: {_error_summary(error)}\n")
    return 1


def _process_main(
    stdout: _DeliveryStream,
    stderr: _DeliveryStream,
    *,
    live_progress: bool = False,
) -> int:
    parser_exit = False
    try:
        if live_progress:
            status = _run_inspection(sys.argv[1:], live_progress=True)
        else:
            status = _run_inspection(sys.argv[1:])
    except SystemExit as exit_signal:
        parser_exit = True
        code = exit_signal.code
        status = code if isinstance(code, int) else (0 if code is None else 1)
    except Exception as error:
        return _handle_run_exception(error, stdout, stderr)

    # complete required buffered delivery beyond ordering flushes; help does
    # not require stderr and must not depend on its availability
    boundary_streams = (stdout,) if parser_exit and status == 0 else (stdout, stderr)
    for delivery in boundary_streams:
        try:
            delivery.flush()
        except Exception:
            pass

    if parser_exit and status == 2:
        for delivery in (stdout, stderr):
            if delivery.failures:
                _silence_delivery(delivery)
        return 2

    if parser_exit and status == 0:
        if not stdout.failures:
            return 0
        return _handle_delivery_failure("stdout", stdout.failures[0], stdout, stderr)

    if not stdout.failures and not stderr.failures:
        return status

    if stdout.failures:
        return _handle_delivery_failure("stdout", stdout.failures[0], stdout, stderr)
    return _handle_delivery_failure("stderr", stderr.failures[0], stdout, stderr)


def _main(*, live_progress: bool) -> int:
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    stdout = _DeliveryStream(original_stdout)
    stderr = _DeliveryStream(original_stderr)
    sys.stdout = cast(TextIO, stdout)
    sys.stderr = cast(TextIO, stderr)
    try:
        try:
            return _process_main(stdout, stderr, live_progress=live_progress)
        except KeyboardInterrupt:
            # suppress late buffered output and diagnostics after interruption
            _silence_delivery(stdout)
            _silence_delivery(stderr)
            return 130
    finally:
        sys.stdout = original_stdout
        sys.stderr = original_stderr


def main() -> int:
    """Run inspection without console handoff and complete stream delivery."""
    return _main(live_progress=False)


def _console_main() -> int:
    """Installed console-script entry point carrying launch ownership handoff."""
    return _main(live_progress=True)
