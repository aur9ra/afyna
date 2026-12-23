# SPDX-License-Identifier: MPL-2.0

"""Static inspection coverage and retained diagnostic tests."""

from pathlib import Path

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    AudioFileObservationFailure,
    DiscoveryDiagnostic,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
)
from afyna.cli import _format_inspection_coverage


def _framed(*coverage_lines: str) -> str:
    rule = "─" * max(len(line) for line in coverage_lines)
    return "\n".join((rule, *coverage_lines, rule))


def test_empty_inventory_shows_both_primary_zero_counts():
    inventory = MetadataObservationInventory((), ())

    assert _format_inspection_coverage(inventory, Path("/music")) == _framed(
        "Files discovered: 0   Metadata observed: 0"
    )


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

    assert _format_inspection_coverage(inventory, Path("/music")) == _framed(
        "Files discovered: 3   Metadata observed: 3"
    )


def test_unattempted_occurrence_needs_no_diagnostic():
    occurrence = MetadataObservationOccurrence(Path("/music/skipped.flac"), None)
    inventory = MetadataObservationInventory((occurrence,), ())

    assert _format_inspection_coverage(inventory, Path("/music")) == _framed(
        "Files discovered: 1   Metadata observed: 0",
        "Not attempted: 1",
    )


def test_metadata_failure_alone_shows_its_count_and_diagnostic():
    path = Path('/music/Björk/It\'s "Oh So Quiet".flac')
    failure = MetadataObservationOccurrence(
        path, AudioFileObservationFailure(path, ValueError('Invalid "álbum" comment'))
    )
    inventory = MetadataObservationInventory((failure,), ())

    assert _format_inspection_coverage(inventory, Path("/music")) == (
        _framed(
            "Files discovered: 1   Metadata observed: 0",
            "Metadata failures: 1",
        )
        + "\nMetadata failures\n\n"
        "  Björk/It's \"Oh So Quiet\".flac\n"
        '    ValueError: Invalid "álbum" comment'
    )


def test_discovery_error_alone_does_not_add_a_discovered_occurrence():
    path = Path("/music/blocked")
    inventory = MetadataObservationInventory(
        (), (DiscoveryDiagnostic(path, PermissionError("access denied")),)
    )

    assert _format_inspection_coverage(inventory, Path("/music")) == (
        _framed(
            "Files discovered: 0   Metadata observed: 0",
            "Discovery errors: 1",
        )
        + "\nDiscovery errors\n\n"
        "  blocked\n"
        "    PermissionError: access denied"
    )


def test_mixed_coverage_preserves_occurrence_and_diagnostic_order_and_multiplicity():
    failed = Path("/music/z.flac")
    observed = Path("/music/observed.flac")
    other_failed = Path("/music/a.flac")
    failure = MetadataObservationOccurrence(
        failed,
        AudioFileObservationFailure(
            failed, OSError(5, "cannot read metadata for /music/z.flac", str(failed))
        ),
    )
    success = MetadataObservationOccurrence(observed, AudioFileObservation(observed, ()))
    blocked = DiscoveryDiagnostic(
        Path("/music/z-blocked"), PermissionError(13, "Permission denied", "/music/z-blocked")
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

    assert _format_inspection_coverage(inventory, Path("/music")) == (
        _framed(
            "Files discovered: 6   Metadata observed: 2",
            "Metadata failures: 3   Not attempted: 1   Discovery errors: 3",
        )
        + "\nDiscovery errors\n\n"
        "  z-blocked\n"
        "    Permission denied (errno 13)\n\n"
        "  a-file\n"
        "    source is not a directory (errno 20)\n\n"
        "  z-blocked\n"
        "    Permission denied (errno 13)\n\n"
        "Metadata failures\n\n"
        "  z.flac\n"
        "    cannot read metadata for /music/z.flac (errno 5)\n\n"
        "  a.flac\n"
        "    EOFError\n\n"
        "  z.flac\n"
        "    cannot read metadata for /music/z.flac (errno 5)"
    )


def test_distinct_filesystem_filenames_preserve_spelling_and_position():
    path = Path("/music/link.flac")
    error = PermissionError(
        13, "Permission denied", "/music/./link.flac", None, "/storage/archive\ntrack.flac"
    )
    inventory = MetadataObservationInventory(
        (), (DiscoveryDiagnostic(path, error),)
    )

    assert _format_inspection_coverage(inventory, Path("/music")).endswith(
        "  link.flac\n"
        "    Permission denied (errno 13)\n"
        "    Error filename: /music/./link.flac\n"
        '    Second error filename: "/storage/archive\\ntrack.flac"'
    )


def test_filesystem_error_keeps_second_operand_matching_observed_path():
    path = Path("/music/link.flac")
    error = PermissionError(13, "Permission denied", "/music/source.flac", None, str(path))
    inventory = MetadataObservationInventory((), (DiscoveryDiagnostic(path, error),))

    assert _format_inspection_coverage(inventory, Path("/music")).endswith(
        "  link.flac\n"
        "    Permission denied (errno 13)\n"
        "    Error filename: /music/source.flac\n"
        "    Second error filename: /music/link.flac"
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

    assert _format_inspection_coverage(inventory, Path("/music")).endswith(
        "  link.flac\n"
        "    Permission denied (errno 13)\n\n"
        "  link.flac\n"
        "    Permission denied (errno 13)\n"
        "    Error filename: link.flac"
    )


def test_structured_filesystem_error_preserves_custom_string_details():
    class ArchiveError(OSError):
        def __str__(self) -> str:
            return super().__str__() + "\nArchive member: track.flac"

    path = Path("/music/archive")
    error = ArchiveError(5, "cannot read archive", str(path))
    inventory = MetadataObservationInventory((), (DiscoveryDiagnostic(path, error),))

    assert _format_inspection_coverage(inventory, Path("/music")).endswith(
        "  archive\n"
        '    ArchiveError: "[Errno 5] cannot read archive: \'/music/archive\'\\n'
        'Archive member: track.flac"'
    )


def test_unsafe_content_is_escaped_and_distinguished_from_literal_escapes():
    unsafe_path = Path("/music/bad\nname.flac")
    literal_path = Path(r"/music/bad\nname.flac")
    unsafe_error_type = type("Decode\nError", (ValueError,), {})
    inventory = MetadataObservationInventory(
        tuple(
            MetadataObservationOccurrence(path, AudioFileObservationFailure(path, error))
            for path, error in (
                (unsafe_path, unsafe_error_type("bad\r\u2028\x1b[2J\x9b2J")),
                (literal_path, ValueError(r"bad\r\u2028\x1b[2J\x9b2J")),
            )
        ),
        (),
    )

    assert _format_inspection_coverage(inventory, Path("/music")).endswith(
        '  "bad\\nname.flac"\n'
        '    "Decode\\nError": "bad\\r\\u2028\\x1b[2J\\x9b2J"\n\n'
        '  "bad\\\\nname.flac"\n'
        '    ValueError: "bad\\\\r\\\\u2028\\\\x1b[2J\\\\x9b2J"'
    )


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

    assert _format_inspection_coverage(inventory, Path("/music")).endswith(
        '  "track.flac "\n'
        '    " cannot access " (errno 5)\n\n'
        '  "\\"track.flac \\""\n'
        '    "\\" cannot access \\"" (errno 5)'
    )


def test_larger_counts_use_comma_separators():
    path = Path("/music/observed.flac")
    occurrence = MetadataObservationOccurrence(path, AudioFileObservation(path, ()))
    unattempted = MetadataObservationOccurrence(Path("/music/notes.txt"), None)
    inventory = MetadataObservationInventory(
        (occurrence,) * 10_932 + (unattempted,) * 1_548, ()
    )

    assert _format_inspection_coverage(inventory, Path("/music")) == _framed(
        "Files discovered: 12,480   Metadata observed: 10,932",
        "Not attempted: 1,548",
    )


def test_rule_width_ignores_longer_diagnostic_lines():
    source = Path("/music")
    inventory = MetadataObservationInventory(
        (),
        (
            DiscoveryDiagnostic(
                Path("/music/track.flac"),
                OSError("a diagnostic explanation much longer than the coverage lines"),
            ),
        ),
    )

    assert _format_inspection_coverage(inventory, source) == (
        _framed(
            "Files discovered: 0   Metadata observed: 0",
            "Discovery errors: 1",
        )
        + "\nDiscovery errors\n\n"
        "  track.flac\n"
        "    OSError: a diagnostic explanation much longer than the coverage lines"
    )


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

    assert _format_inspection_coverage(inventory, source) == (
        _framed(
            "Files discovered: 0   Metadata observed: 0",
            "Discovery errors: 2",
        )
        + "\nDiscovery errors\n\n"
        "  .\n"
        "    Permission denied (errno 13)\n\n"
        "  /music-other/file.flac\n"
        "    Permission denied (errno 13)"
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

    assert _format_inspection_coverage(inventory, source).endswith(
        "  ../incoming/track.flac\n    ValueError: failed"
    )

    noncanonical_source = Path(f"{work}/link/../incoming")
    canonical_observed = Path(f"{work}/incoming/track.flac")
    inventory = MetadataObservationInventory(
        (),
        (
            DiscoveryDiagnostic(canonical_observed, OSError("prefix differs")),
        ),
    )

    assert _format_inspection_coverage(inventory, noncanonical_source).endswith(
        f"  {canonical_observed}\n    OSError: prefix differs"
    )
