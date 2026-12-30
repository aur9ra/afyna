# SPDX-License-Identifier: MPL-2.0

"""Static inspection coverage and retained diagnostic tests."""

import re
from pathlib import Path

import pytest

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    AudioFileObservationFailure,
    DiscoveryDiagnostic,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
)
from afyna.cli import (
    _assemble_inspection_stderr,
    _format_elapsed,
    _prepare_inspection_stderr,
)

ANSI_SGR = re.compile(r"\x1b\[[0-9;]*m")


def _format(inventory, source, elapsed=0.0, *, color=False):
    prepared = _prepare_inspection_stderr(inventory, source, color=color)
    return _assemble_inspection_stderr(prepared, elapsed, color=color)


def _framed(*coverage_lines: str) -> str:
    rule = "─" * max(len(line) for line in coverage_lines)
    return "\n".join((rule, *coverage_lines, rule))


def _diagnostic_block(*lines: str) -> str:
    return "\n".join(lines)


def test_empty_inventory_shows_both_primary_zero_counts():
    inventory = MetadataObservationInventory((), ())

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 0   Metadata observed: 0", "Elapsed: 00:00"
    )
    assert report.diagnostics is None


def test_all_success_counts_populated_absent_and_empty_metadata():
    populated = Path("/music/populated.flac")
    absent = Path("/music/absent.flac")
    empty = Path("/music/empty.flac")
    inventory = MetadataObservationInventory(
        (
            MetadataObservationOccurrence(
                populated,
                AudioFileObservation(
                    populated, (AudioFileMetadataEntry("ALBUM", "Example"),)
                ),
            ),
            MetadataObservationOccurrence(absent, AudioFileObservation(absent, None)),
            MetadataObservationOccurrence(empty, AudioFileObservation(empty, ())),
        ),
        (),
    )

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 3   Metadata observed: 3", "Elapsed: 00:00"
    )
    assert report.diagnostics is None


def test_unattempted_occurrence_needs_no_diagnostic_or_separator():
    occurrence = MetadataObservationOccurrence(Path("/music/skipped.flac"), None)
    inventory = MetadataObservationInventory((occurrence,), ())

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 1   Metadata observed: 0",
        "Not attempted: 1",
        "Elapsed: 00:00",
    )
    assert report.diagnostics is None


def test_metadata_failure_alone_shows_its_count_and_diagnostic():
    path = Path('/music/Björk/It\'s "Oh So Quiet".flac')
    failure = MetadataObservationOccurrence(
        path, AudioFileObservationFailure(path, ValueError('Invalid "álbum" comment'))
    )
    inventory = MetadataObservationInventory((failure,), ())

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 1   Metadata observed: 0",
        "Metadata failures: 1",
        "Elapsed: 00:00",
    )
    rule = "─" * len("Files discovered: 1   Metadata observed: 0")
    assert report.diagnostics == (
        f"{rule}\n"
        "Metadata failures\n"
        '│ Björk/It\'s "Oh So Quiet".flac\n'
        '│   ValueError: Invalid "álbum" comment'
    )


def test_discovery_error_alone_does_not_add_a_discovered_occurrence():
    path = Path("/music/blocked")
    inventory = MetadataObservationInventory(
        (), (DiscoveryDiagnostic(path, PermissionError("access denied")),)
    )

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 0   Metadata observed: 0",
        "Discovery errors: 1",
        "Elapsed: 00:00",
    )
    rule = "─" * len("Files discovered: 0   Metadata observed: 0")
    assert report.diagnostics == (
        f"{rule}\nDiscovery errors\n│ blocked\n│   PermissionError: access denied"
    )


def test_mixed_coverage_preserves_order_multiplicity_and_dense_layout():
    failed = Path("/music/z.flac")
    observed = Path("/music/observed.flac")
    other_failed = Path("/music/a.flac")
    failure = MetadataObservationOccurrence(
        failed,
        AudioFileObservationFailure(
            failed, OSError(5, "cannot read metadata for /music/z.flac", str(failed))
        ),
    )
    success = MetadataObservationOccurrence(
        observed, AudioFileObservation(observed, ())
    )
    blocked = DiscoveryDiagnostic(
        Path("/music/z-blocked"),
        PermissionError(13, "Permission denied", "/music/z-blocked"),
    )
    inventory = MetadataObservationInventory(
        (
            failure,
            success,
            MetadataObservationOccurrence(Path("/music/notes.txt"), None),
            MetadataObservationOccurrence(
                other_failed,
                AudioFileObservationFailure(other_failed, EOFError()),
            ),
            success,
            failure,
        ),
        (
            blocked,
            DiscoveryDiagnostic(
                Path("/music/a-file"),
                NotADirectoryError(20, "source is not a directory", "/music/a-file"),
            ),
            blocked,
        ),
    )

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 6   Metadata observed: 2",
        "Metadata failures: 3   Not attempted: 1   Discovery errors: 3",
        "Elapsed: 00:00",
    )
    rule = "─" * max(
        len("Files discovered: 6   Metadata observed: 2"),
        len("Metadata failures: 3   Not attempted: 1   Discovery errors: 3"),
    )
    assert report.diagnostics == _diagnostic_block(
        rule,
        "Discovery errors",
        "│ z-blocked",
        "│   Permission denied (errno 13)",
        "│ a-file",
        "│   source is not a directory (errno 20)",
        "│ z-blocked",
        "│   Permission denied (errno 13)",
        "",
        "Metadata failures",
        "│ z.flac",
        "│   cannot read metadata for /music/z.flac (errno 5)",
        "│ a.flac",
        "│   EOFError",
        "│ z.flac",
        "│   cannot read metadata for /music/z.flac (errno 5)",
    )


def test_distinct_filesystem_filenames_preserve_spelling_and_position():
    path = Path("/music/link.flac")
    error = PermissionError(
        13,
        "Permission denied",
        "/music/./link.flac",
        None,
        "/storage/archive\ntrack.flac",
    )
    inventory = MetadataObservationInventory((), (DiscoveryDiagnostic(path, error),))

    report = _format(inventory, Path("/music"))

    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        "│ link.flac\n"
        "│   Permission denied (errno 13)\n"
        "│   Error filename: /music/./link.flac\n"
        '│   Second error filename: "/storage/archive\\ntrack.flac"'
    )


def test_filesystem_error_keeps_second_operand_matching_observed_path():
    path = Path("/music/link.flac")
    error = PermissionError(
        13, "Permission denied", "/music/source.flac", None, str(path)
    )
    inventory = MetadataObservationInventory((), (DiscoveryDiagnostic(path, error),))

    report = _format(inventory, Path("/music"))

    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        "│ link.flac\n"
        "│   Permission denied (errno 13)\n"
        "│   Error filename: /music/source.flac\n"
        "│   Second error filename: /music/link.flac"
    )


def test_primary_filename_redundancy_compares_retained_observed_pathname():
    observed = Path("/music/link.flac")
    inventory = MetadataObservationInventory(
        (),
        (
            DiscoveryDiagnostic(
                observed,
                PermissionError(13, "Permission denied", str(observed)),
            ),
            DiscoveryDiagnostic(
                observed,
                PermissionError(13, "Permission denied", "link.flac"),
            ),
        ),
    )

    report = _format(inventory, Path("/music"))

    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        "│ link.flac\n"
        "│   Permission denied (errno 13)\n"
        "│ link.flac\n"
        "│   Permission denied (errno 13)\n"
        "│   Error filename: link.flac"
    )


def test_structured_filesystem_error_preserves_custom_string_details():
    class ArchiveError(OSError):
        def __str__(self) -> str:
            return super().__str__() + "\nArchive member: track.flac"

    path = Path("/music/archive")
    error = ArchiveError(5, "cannot read archive", str(path))
    inventory = MetadataObservationInventory((), (DiscoveryDiagnostic(path, error),))

    report = _format(inventory, Path("/music"))

    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        "│ archive\n"
        "│   ArchiveError: \"[Errno 5] cannot read archive: '/music/archive'\\n"
        'Archive member: track.flac"'
    )


def test_unsafe_content_is_escaped_and_distinguished_from_literal_escapes():
    unsafe_path = Path("/music/bad\nname.flac")
    literal_path = Path(r"/music/bad\nname.flac")
    unsafe_error_type = type("Decode\nError", (ValueError,), {})
    inventory = MetadataObservationInventory(
        tuple(
            MetadataObservationOccurrence(
                path, AudioFileObservationFailure(path, error)
            )
            for path, error in (
                (unsafe_path, unsafe_error_type("bad\r\u2028\x1b[2J\x9b2J")),
                (literal_path, ValueError(r"bad\r\u2028\x1b[2J\x9b2J")),
            )
        ),
        (),
    )
    expected_tail = (
        '│ "bad\\nname.flac"\n'
        '│   "Decode\\nError": "bad\\r\\u2028\\x1b[2J\\x9b2J"\n'
        '│ "bad\\\\nname.flac"\n'
        '│   ValueError: "bad\\\\r\\\\u2028\\\\x1b[2J\\\\x9b2J"'
    )

    plain = _format(inventory, Path("/music"))
    colored = _format(inventory, Path("/music"), color=True)

    assert plain.diagnostics is not None and plain.diagnostics.endswith(expected_tail)
    assert colored.diagnostics is not None
    assert ANSI_SGR.sub("", colored.diagnostics).endswith(expected_tail)
    assert "\x1b[2J" not in colored.diagnostics


def test_boundary_whitespace_and_literal_quotes_do_not_collide():
    whitespace = Path("/music/track.flac ")
    quoted = Path('/music/"track.flac "')
    inventory = MetadataObservationInventory(
        (),
        (
            DiscoveryDiagnostic(whitespace, OSError(5, " cannot access ")),
            DiscoveryDiagnostic(quoted, OSError(5, '" cannot access "')),
        ),
    )

    report = _format(inventory, Path("/music"))

    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        '│ "track.flac "\n'
        '│   " cannot access " (errno 5)\n'
        '│ "\\"track.flac \\""\n'
        '│   "\\" cannot access \\"" (errno 5)'
    )


def test_larger_counts_use_comma_separators():
    path = Path("/music/observed.flac")
    occurrence = MetadataObservationOccurrence(path, AudioFileObservation(path, ()))
    unattempted = MetadataObservationOccurrence(Path("/music/notes.txt"), None)
    inventory = MetadataObservationInventory(
        (occurrence,) * 10_932 + (unattempted,) * 1_548, ()
    )

    report = _format(inventory, Path("/music"))

    assert report.coverage == _framed(
        "Files discovered: 12,480   Metadata observed: 10,932",
        "Not attempted: 1,548",
        "Elapsed: 00:00",
    )

    colored = _format(inventory, Path("/music"), color=True)
    rule = "─" * len("Files discovered: 12,480   Metadata observed: 10,932")
    assert colored.coverage == (
        f"\x1b[2m{rule}\x1b[0m\n"
        "Files discovered: 12,480   Metadata observed: \x1b[32m10,932\x1b[0m\n"
        "Not attempted: \x1b[33m1,548\x1b[0m\n"
        "Elapsed: \x1b[2m00:00\x1b[0m\n"
        f"\x1b[2m{rule}\x1b[0m"
    )
    assert ANSI_SGR.sub("", colored.coverage) == report.coverage


def test_every_rule_uses_longest_unstyled_coverage_line_width():
    failed = Path("/music/failed.flac")
    failure = MetadataObservationOccurrence(
        failed, AudioFileObservationFailure(failed, ValueError("x"))
    )
    unattempted = MetadataObservationOccurrence(Path("/music/notes.txt"), None)
    # supplementary line is wider than the primary line and much narrower
    # than the diagnostic explanations
    inventory = MetadataObservationInventory(
        (failure,) * 12 + (unattempted,) * 3,
        tuple(
            DiscoveryDiagnostic(
                Path(f"/music/blocked-{index}"),
                OSError(
                    "a diagnostic explanation much longer than every coverage line"
                ),
            )
            for index in range(4)
        ),
    )

    plain = _format(inventory, Path("/music"), 3661.4)
    colored = _format(inventory, Path("/music"), 3661.4, color=True)

    supplementary = "Metadata failures: 12   Not attempted: 3   Discovery errors: 4"
    width = len(supplementary)
    rule = "─" * width
    assert plain.coverage == _framed(
        "Files discovered: 15   Metadata observed: 0",
        supplementary,
        "Elapsed: 1:01:01",
    )
    assert plain.diagnostics is not None
    assert plain.diagnostics.startswith(f"{rule}\nDiscovery errors\n│ blocked-0\n")
    assert colored.coverage.split("\n")[0] == f"\x1b[2m{rule}\x1b[0m"
    assert colored.diagnostics is not None
    assert colored.diagnostics.split("\n")[0] == f"\x1b[2m{rule}\x1b[0m"
    assert ANSI_SGR.sub("", colored.coverage) == plain.coverage


def test_source_display_uses_dot_and_falls_back_at_component_boundary():
    source = Path("/music")
    inventory = MetadataObservationInventory(
        (),
        (
            DiscoveryDiagnostic(source, PermissionError(13, "Permission denied")),
            DiscoveryDiagnostic(
                Path("/music-other/file.flac"),
                PermissionError(13, "Permission denied"),
            ),
        ),
    )

    report = _format(inventory, source)

    assert report.coverage == _framed(
        "Files discovered: 0   Metadata observed: 0",
        "Discovery errors: 2",
        "Elapsed: 00:00",
    )
    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        "│ .\n"
        "│   Permission denied (errno 13)\n"
        "│ /music-other/file.flac\n"
        "│   Permission denied (errno 13)"
    )


def test_noncanonical_paths_preserve_parent_dotdot_and_symlink_spelling(
    tmp_path,
):
    work = tmp_path / "work"
    work.mkdir()
    incoming = work / "incoming"
    incoming.mkdir()
    (work / "link").symlink_to(incoming, target_is_directory=True)

    source = work / "link"
    observed = Path(f"{work}/link/../incoming/track.flac")
    inventory = MetadataObservationInventory(
        (
            MetadataObservationOccurrence(
                observed,
                AudioFileObservationFailure(observed, ValueError("failed")),
            ),
        ),
        (),
    )

    report = _format(inventory, source)
    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        "│ ../incoming/track.flac\n│   ValueError: failed"
    )

    noncanonical_source = Path(f"{work}/link/../incoming")
    canonical_observed = Path(f"{work}/incoming/track.flac")
    inventory = MetadataObservationInventory(
        (),
        (DiscoveryDiagnostic(canonical_observed, OSError("prefix differs")),),
    )

    report = _format(inventory, noncanonical_source)
    assert report.diagnostics is not None
    assert report.diagnostics.endswith(
        f"│ {canonical_observed}\n│   OSError: prefix differs"
    )


def test_colored_spans_apply_after_protection_and_strip_to_plain_output():
    failed = Path("/music/disc.flac")
    discovery_error = OSError(
        5,
        "input/output error while reading sectors",
        "/music/./disc.flac",
        None,
        "/storage/backup/disc.flac",
    )
    metadata_error = ValueError("bad\nvalue \x1b[31m")
    inventory = MetadataObservationInventory(
        (
            MetadataObservationOccurrence(
                failed, AudioFileObservationFailure(failed, metadata_error)
            ),
        ),
        (DiscoveryDiagnostic(Path("/music/disc.flac"), discovery_error),),
    )
    source = Path("/music")

    plain = _format(inventory, source)
    colored = _format(inventory, source, color=True)

    assert colored.coverage != plain.coverage
    assert colored.diagnostics is not None and plain.diagnostics is not None
    assert ANSI_SGR.sub("", colored.coverage) == plain.coverage
    assert ANSI_SGR.sub("", colored.diagnostics) == plain.diagnostics

    # labels and indentation stay unstyled; glyphs, values, explanations and
    # headings each carry their own attribute with an individual reset
    assert "\nFiles discovered: 1   Metadata observed: 0\n" in colored.coverage
    assert "\x1b[1m" not in colored.coverage
    assert (
        "\x1b[1;91mDiscovery errors\x1b[0m\n\x1b[91m│\x1b[0m disc.flac\n"
        in colored.diagnostics
    )
    assert (
        "\x1b[1;91mMetadata failures\x1b[0m\n\x1b[91m│\x1b[0m disc.flac\n"
        in colored.diagnostics
    )
    assert (
        "\x1b[91m│\x1b[0m disc.flac\n"
        "\x1b[91m│\x1b[0m   \x1b[2minput/output error while reading sectors (errno 5)\x1b[0m\n"
        "\x1b[91m│\x1b[0m   \x1b[2mError filename:\x1b[0m /music/./disc.flac\n"
        "\x1b[91m│\x1b[0m   \x1b[2mSecond error filename:\x1b[0m /storage/backup/disc.flac"
        in colored.diagnostics
    )
    assert (
        '\x1b[91m│\x1b[0m   \x1b[2mValueError: "bad\\nvalue \\x1b[31m"\x1b[0m'
        in colored.diagnostics
    )
    assert "\x1b[31m" not in colored.diagnostics

    # every generated escape is either an opening SGR attribute or one reset
    # belonging to exactly one styled span
    tokens = re.findall(r"\x1b\[[0-9;]*m", colored.coverage + colored.diagnostics)
    openings = [token for token in tokens if token != "\x1b[0m"]
    resets = [token for token in tokens if token == "\x1b[0m"]
    assert set(openings) <= {"\x1b[2m", "\x1b[91m", "\x1b[1;91m"}
    assert len(openings) == len(resets)
    assert (
        re.sub(r"\x1b\[[0-9;]+m[^\x1b]*\x1b\[0m", "SPAN", colored.diagnostics).find(
            "\x1b"
        )
        == -1
    )


def test_colored_coverage_assigns_foregrounds_to_nonzero_counts_only():
    observed_path = Path("/music/observed.flac")
    observed = MetadataObservationOccurrence(
        observed_path, AudioFileObservation(observed_path, ())
    )
    failed_path = Path("/music/failed.flac")
    failed = MetadataObservationOccurrence(
        failed_path, AudioFileObservationFailure(failed_path, ValueError("bad"))
    )
    unattempted = MetadataObservationOccurrence(Path("/music/notes.txt"), None)
    inventory = MetadataObservationInventory(
        (observed, failed, failed, unattempted),
        tuple(
            DiscoveryDiagnostic(Path(f"/music/blocked-{index}"), OSError("denied"))
            for index in range(3)
        ),
    )
    source = Path("/music")

    plain = _format(inventory, source)
    colored = _format(inventory, source, color=True)

    rule = "─" * len("Metadata failures: 2   Not attempted: 1   Discovery errors: 3")
    assert plain.coverage == (
        f"{rule}\n"
        "Files discovered: 4   Metadata observed: 1\n"
        "Metadata failures: 2   Not attempted: 1   Discovery errors: 3\n"
        "Elapsed: 00:00\n"
        f"{rule}"
    )
    assert colored.coverage == (
        f"\x1b[2m{rule}\x1b[0m\n"
        "Files discovered: 4   Metadata observed: \x1b[32m1\x1b[0m\n"
        "Metadata failures: \x1b[91m2\x1b[0m   "
        "Not attempted: \x1b[33m1\x1b[0m   "
        "Discovery errors: \x1b[91m3\x1b[0m\n"
        "Elapsed: \x1b[2m00:00\x1b[0m\n"
        f"\x1b[2m{rule}\x1b[0m"
    )
    assert ANSI_SGR.sub("", colored.coverage) == plain.coverage
    assert "\x1b[1m" not in colored.coverage


def test_colored_coverage_leaves_zero_counts_and_discovered_count_unstyled():
    empty = _format(MetadataObservationInventory((), ()), Path("/music"), color=True)
    rule = "─" * len("Files discovered: 0   Metadata observed: 0")
    assert empty.coverage == (
        f"\x1b[2m{rule}\x1b[0m\n"
        "Files discovered: 0   Metadata observed: 0\n"
        "Elapsed: \x1b[2m00:00\x1b[0m\n"
        f"\x1b[2m{rule}\x1b[0m"
    )
    assert empty.diagnostics is None

    unattempted = MetadataObservationOccurrence(Path("/music/notes.txt"), None)
    skipped = _format(
        MetadataObservationInventory((unattempted,), ()),
        Path("/music"),
        color=True,
    )
    assert skipped.coverage == (
        f"\x1b[2m{rule}\x1b[0m\n"
        "Files discovered: 1   Metadata observed: 0\n"
        "Not attempted: \x1b[33m1\x1b[0m\n"
        "Elapsed: \x1b[2m00:00\x1b[0m\n"
        f"\x1b[2m{rule}\x1b[0m"
    )
    assert ANSI_SGR.sub("", skipped.coverage) == (
        f"{rule}\nFiles discovered: 1   Metadata observed: 0\n"
        f"Not attempted: 1\nElapsed: 00:00\n{rule}"
    )


@pytest.mark.parametrize(
    ("duration", "expected"),
    (
        (0.0, "00:00"),
        (0.49, "00:00"),
        (0.5, "00:01"),
        (0.49999999999999994, "00:00"),
        (2.5, "00:03"),
        (59.4, "00:59"),
        (59.5, "01:00"),
        (200.0, "03:20"),
        (3599.4, "59:59"),
        (3600.0, "1:00:00"),
        (3599.5, "1:00:00"),
        (3852.0, "1:04:12"),
        (86399.4, "23:59:59"),
        (86399.5, "24:00:00"),
        (25 * 3600 + 1, "25:00:01"),
        (12345 * 3600 + 12 * 60 + 34, "12345:12:34"),
    ),
)
def test_format_elapsed_rounds_half_up_with_unbounded_hours(duration, expected):
    assert _format_elapsed(duration) == f"Elapsed: {expected}"
    assert _format_elapsed(duration, color=True) == f"Elapsed: \x1b[2m{expected}\x1b[0m"


def test_elapsed_line_sits_inside_rules_after_counts_even_when_widest():
    inventory = MetadataObservationInventory((), ())
    prepared = _prepare_inspection_stderr(inventory, Path("/music"))

    # 28-digit hour field makes the elapsed line wider than the primary count line
    hours = 10**27
    huge_hours = _assemble_inspection_stderr(prepared, hours * 3600)
    huge_elapsed = f"Elapsed: {hours}:00:00"
    huge_rule = "─" * len(huge_elapsed)
    assert huge_hours.coverage == (
        f"{huge_rule}\n"
        "Files discovered: 0   Metadata observed: 0\n"
        f"{huge_elapsed}\n"
        f"{huge_rule}"
    )

    colored = _assemble_inspection_stderr(prepared, 3661.5, color=True)
    plain = _assemble_inspection_stderr(prepared, 3661.5)
    assert plain.coverage == _framed(
        "Files discovered: 0   Metadata observed: 0", "Elapsed: 1:01:02"
    )
    assert ANSI_SGR.sub("", colored.coverage) == plain.coverage
