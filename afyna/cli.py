# SPDX-License-Identifier: MPL-2.0

"""Format captured inspection coverage and diagnostics without emitting them."""

import unicodedata
from pathlib import Path

from .audio.observation import AudioFileObservationFailure
from .metadata_inventory import MetadataObservationInventory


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


def _format_diagnostic(path: Path, error: Exception) -> str:
    pathname = str(path)
    lines = [f"  {_protect_literal(pathname)}"]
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
        lines.append(f"    {explanation}")
        if error.filename is not None and (filename := str(error.filename)) != pathname:
            lines.append(f"    Error filename: {_protect_literal(filename)}")
    else:
        explanation = _protect_literal(type(error).__name__)
        message = str(error) if custom_message is None else custom_message
        if message:
            explanation += f": {_protect_literal(message)}"
        lines.append(f"    {explanation}")
    if isinstance(error, OSError) and error.filename2 is not None:
        lines.append(f"    Second error filename: {_protect_literal(str(error.filename2))}")
    return "\n".join(lines)


def _format_inspection_coverage(inventory: MetadataObservationInventory) -> str:
    """Present occurrence coverage and retained diagnostics as plain text."""
    discovery_diagnostics = [
        _format_diagnostic(diagnostic.path, diagnostic.error)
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
                _format_diagnostic(occurrence.path, outcome.error)
            )
        else:
            observed += 1

    lines = [
        f"Files discovered: {len(inventory.occurrences):,}"
        f"   Metadata observed: {observed:,}"
    ]
    supplementary = [
        f"{label}: {count:,}"
        for label, count in (
            ("Metadata failures", failures),
            ("Not attempted", not_attempted),
            ("Discovery errors", len(inventory.discovery_errors)),
        )
        if count
    ]
    if supplementary:
        lines.append("   ".join(supplementary))
    for heading, diagnostics in (
        ("Discovery errors", discovery_diagnostics),
        ("Metadata failures", metadata_diagnostics),
    ):
        if diagnostics:
            lines.extend(("", "", heading, "", "\n\n".join(diagnostics)))
    return "\n".join(lines)
