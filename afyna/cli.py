# SPDX-License-Identifier: MPL-2.0

"""Interpret inspection arguments, format reports, and run static inspection.

Formatting returns text without emitting it; inspection execution writes the
prepared reports to stderr and stdout.
"""

import argparse
import os
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .album_grouping_report import format_album_grouping_report
from .audio.observation import AudioFileObservationFailure
from .discovery import discover_files
from .inventory_grouping import propose_album_groupings_from_vorbis_comment_inventory
from .metadata_inventory import (
    MetadataObservationInventory,
    observe_metadata_inventory,
)


def _parse_arguments(argv: Sequence[str]) -> argparse.Namespace:
    """Interpret command arguments and anchor the source path."""
    parser = argparse.ArgumentParser(prog="afyna", allow_abbrev=False)
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect_parser = subparsers.add_parser(
        "inspect", allow_abbrev=False, help="Inspect a source directory"
    )
    report_mode = inspect_parser.add_mutually_exclusive_group()
    report_mode.add_argument(
        "-c",
        "--compact",
        dest="report_mode",
        action="store_const",
        const="compact",
        help="Show inspection report in a compact format",
    )
    report_mode.add_argument(
        "-e",
        "--extended",
        dest="report_mode",
        action="store_const",
        const="extended",
        help="Show inspection report in an extended format",
    )
    inspect_parser.set_defaults(report_mode="compact")
    inspect_parser.add_argument("source", metavar="SOURCE_DIRECTORY")

    namespace = parser.parse_args(argv)
    raw_source: str = namespace.source
    if not raw_source:
        inspect_parser.error("source directory must not be empty")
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


def _format_inspection_stderr(
    inventory: MetadataObservationInventory, source: Path, *, color: bool = False
) -> _InspectionStderr:
    """Format ruled coverage and optional diagnostics without emitting them."""
    discovery_diagnostics = [
        _format_diagnostic(diagnostic.path, diagnostic.error, source, color=color)
        for diagnostic in inventory.discovery_errors
    ]
    metadata_diagnostics = []
    observed = failures = not_attempted = 0
    for occurrence in inventory.occurrences:
        outcome = occurrence.outcome
        if outcome is None:
            not_attempted += 1
        elif isinstance(outcome, AudioFileObservationFailure):
            failures += 1
            metadata_diagnostics.append(
                _format_diagnostic(
                    occurrence.path, outcome.error, source, color=color
                )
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
    plain_coverage_lines = [_format_count_fields(primary_fields, color=False)]
    coverage_lines = [_format_count_fields(primary_fields, color=color)]
    if supplementary_fields:
        plain_coverage_lines.append(
            _format_count_fields(supplementary_fields, color=False)
        )
        coverage_lines.append(
            _format_count_fields(supplementary_fields, color=color)
        )
    rule = _style(
        "─" * max(len(line) for line in plain_coverage_lines), "2", color
    )
    coverage = "\n".join((rule, *coverage_lines, rule))

    sections = [
        (heading, diagnostics)
        for heading, diagnostics in (
            ("Discovery errors", discovery_diagnostics),
            ("Metadata failures", metadata_diagnostics),
        )
        if diagnostics
    ]
    if not sections:
        return _InspectionStderr(coverage=coverage, diagnostics=None)

    diagnostic_lines = [rule]
    for index, (heading, diagnostics) in enumerate(sections):
        if index:
            diagnostic_lines.append("")
        diagnostic_lines.extend(
            (_style(heading, "1;91", color), _style("│", "91", color))
        )
        for diagnostic in diagnostics:
            diagnostic_lines.extend(diagnostic.split("\n"))
    return _InspectionStderr(
        coverage=coverage, diagnostics="\n".join(diagnostic_lines)
    )


def _run_inspection(argv: Sequence[str]) -> int:
    """Run one read-only static inspection and return its status."""
    arguments = _parse_arguments(argv)
    source: Path = arguments.source
    discovery_inventory = discover_files(source)
    metadata_inventory = observe_metadata_inventory(discovery_inventory)
    grouping = propose_album_groupings_from_vorbis_comment_inventory(
        metadata_inventory
    )
    stderr_report = _format_inspection_stderr(
        metadata_inventory,
        source,
        color=sys.stderr.isatty() and not os.environ.get("NO_COLOR"),
    )
    grouping_report = format_album_grouping_report(
        grouping.grouping_result,
        extended=arguments.report_mode == "extended",
        color=sys.stdout.isatty() and not os.environ.get("NO_COLOR"),
    )
    sys.stderr.write(stderr_report.coverage + "\n")
    sys.stderr.flush()
    sys.stdout.write(grouping_report + "\n")
    if stderr_report.diagnostics is not None:
        sys.stdout.flush()
        sys.stderr.write(stderr_report.diagnostics + "\n")
    return 1 if metadata_inventory.discovery_errors else 0
