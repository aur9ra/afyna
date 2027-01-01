# SPDX-License-Identifier: MPL-2.0

"""Selected grouping reports over prepared choices and source context."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import re

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
    form_exact_title_album_candidates,
    propose_album_groupings,
)
from afyna.album_grouping_selection import (
    prepare_album_grouping_choices,
    selectable_album_groupings,
)
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from afyna.selected_album_grouping_report import (
    format_selected_album_grouping_report,
)

_FOOTER = (
    "These groupings are suggestions and may not represent complete albums.\n"
    "No filesystem changes have been made."
)
_SOURCE = Path("/incoming")


def _characterization(
    path: str | Path,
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


def _album_proposal(
    title: str, paths: tuple[str | Path, ...], credits: tuple[str, ...]
) -> AlbumArtistCreditSetGroupingProposal:
    return AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate(
            title,
            tuple(_characterization(path, title=title) for path in paths),
        ),
        frozenset(credits),
    )


def _track_proposal(
    title: str, paths: tuple[str | Path, ...], credit: str
) -> TrackArtistCreditGroupingProposal:
    return TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate(
            title,
            tuple(_characterization(path, title=title) for path in paths),
        ),
        credit,
    )


def _choices(*proposals):
    return prepare_album_grouping_choices(tuple(proposals))


def _target_choices():
    return _choices(
        _album_proposal(
            "A Shared Record",
            (
                "/incoming/Shared/01 - Opening.flac",
                "/incoming/Shared/02 - Closing.flac",
            ),
            ("Alice", "Bob"),
        ),
        _album_proposal(
            "Vespertine",
            (
                "/incoming/Vespertine/01 - Hidden Place.flac",
                "/incoming/Vespertine/02 - Cocoon.flac",
                "/incoming/Vespertine/03 - It's Not Up to You.flac",
            ),
            ("Björk",),
        ),
        _track_proposal(
            "Early Recordings",
            ("/incoming/Recordings/01.flac", "/incoming/Recordings/02.flac"),
            "The Example Band",
        ),
    )


def test_representative_compact_and_extended_output():
    choices = _target_choices()
    assert [choice.description for choice in choices] == [
        "Alice, Bob — A Shared Record",
        "Björk — Vespertine",
        "The Example Band — Early Recordings",
    ]

    assert format_selected_album_grouping_report(choices, source_directory=_SOURCE) == (
        "Selected: 3 groupings, 7 file occurrences\n"
        "\n"
        "+ Alice, Bob — A Shared Record (2)\n"
        "+ Björk — Vespertine (3)\n"
        "+ The Example Band — Early Recordings (2)\n"
        "\n"
        f"{_FOOTER}"
    )
    assert format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    ) == (
        "Selected: 3 groupings, 7 file occurrences\n"
        "\n"
        "+ A Shared Record (2)\n"
        "  Album artist credits: Alice, Bob\n"
        "    Shared/01 - Opening.flac\n"
        "    Shared/02 - Closing.flac\n"
        "\n"
        "+ Vespertine (3)\n"
        "  Album artist: Björk\n"
        "    Vespertine/01 - Hidden Place.flac\n"
        "    Vespertine/02 - Cocoon.flac\n"
        "    Vespertine/03 - It's Not Up to You.flac\n"
        "\n"
        "+ Early Recordings (2)\n"
        "  Track artist: The Example Band\n"
        "    Recordings/01.flac\n"
        "    Recordings/02.flac\n"
        "\n"
        f"{_FOOTER}"
    )


def test_singular_and_plural_summary_forms():
    single = _choices(_album_proposal("Only", ("/incoming/Only/01.flac",), ("Solo",)))
    assert format_selected_album_grouping_report(
        single, source_directory=_SOURCE
    ).startswith("Selected: 1 grouping, 1 file occurrence\n")

    multiple = _choices(
        _album_proposal("First", ("/incoming/A/01.flac",), ("Alpha",)),
        _track_proposal(
            "Second", ("/incoming/B/01.flac", "/incoming/B/02.flac"), "Beta"
        ),
    )
    assert format_selected_album_grouping_report(
        multiple, source_directory=_SOURCE
    ).startswith("Selected: 2 groupings, 3 file occurrences\n")


def test_empty_selection_returns_empty_text_without_validating_source():
    assert (
        format_selected_album_grouping_report(
            (),
            source_directory=Path("relative/source"),
            extended=True,
            color=True,
        )
        == ""
    )


def test_evidence_labels_credit_order_and_compact_absence():
    singleton = _choices(
        _album_proposal("One", ("/incoming/A.flac",), ("Alpha, Beta",))
    )
    multiple = _choices(
        _album_proposal(
            "Two",
            ("/incoming/B.flac",),
            ("Zeta", "Alpha, Beta", "Alpha"),
        )
    )
    track = _choices(_track_proposal("Three", ("/incoming/C.flac",), "Track Literal"))

    singleton_extended = format_selected_album_grouping_report(
        singleton, source_directory=_SOURCE, extended=True
    )
    assert "  Album artist: Alpha, Beta\n" in singleton_extended
    multiple_extended = format_selected_album_grouping_report(
        multiple, source_directory=_SOURCE, extended=True
    )
    assert '  Album artist credits: Alpha, "Alpha, Beta", Zeta\n' in multiple_extended
    track_extended = format_selected_album_grouping_report(
        track, source_directory=_SOURCE, extended=True
    )
    assert "  Track artist: Track Literal\n" in track_extended

    compact = "\n".join(
        format_selected_album_grouping_report(choices, source_directory=_SOURCE)
        for choices in (singleton, multiple, track)
    )
    assert "Album artist" not in compact
    assert "Track artist:" not in compact
    assert '+ "Alpha, Beta" — One (1)' in compact
    assert '+ Alpha, "Alpha, Beta", Zeta — Two (1)' in compact


def test_supplied_track_proposal_does_not_infer_album_artist():
    occurrence = _characterization(
        "/incoming/Mismatch/01.flac",
        title="Mismatched Album",
        album_artists=("Eligible Album Artist",),
        track_artists=("Stored Track Artist",),
    )
    proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Mismatched Album", (occurrence,)),
        "Supplied Track Literal",
    )
    choices = _choices(proposal)

    compact = format_selected_album_grouping_report(choices, source_directory=_SOURCE)
    assert "+ Supplied Track Literal — Mismatched Album (1)" in compact
    assert "Eligible Album Artist" not in compact
    assert "Album artist" not in compact

    extended = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )
    assert (
        "+ Mismatched Album (1)\n"
        "  Track artist: Supplied Track Literal\n"
        "    Mismatch/01.flac\n"
    ) in extended
    assert "Eligible Album Artist" not in extended
    assert "Album artist:" not in extended


def test_compact_delimiter_literals_and_extended_credit_lists_are_distinct():
    choices = _choices(
        _album_proposal(
            "Example — Live",
            ("/incoming/A/01.flac",),
            ("Band — Live",),
        ),
        _album_proposal(
            "Another — Album",
            ("/incoming/B/01.flac",),
            ("A — B", "C"),
        ),
    )

    compact = format_selected_album_grouping_report(choices, source_directory=_SOURCE)
    assert '+ "Band — Live" — "Example — Live" (1)' in compact
    assert '+ "A — B", C — "Another — Album" (1)' in compact

    extended = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )
    assert (
        "+ Example — Live (1)\n  Album artist: Band — Live\n    A/01.flac\n"
    ) in extended
    assert (
        "+ Another — Album (1)\n  Album artist credits: A — B, C\n    B/01.flac\n"
    ) in extended


def test_supplied_orders_multiplicity_and_occurrence_repetition_are_preserved():
    proposals = (
        _album_proposal(
            "Zeta",
            (
                "/incoming/Z/03.flac",
                "/incoming/A/01.flac",
                "/incoming/Z/03.flac",
            ),
            ("Alpha",),
        ),
        _track_proposal("Alpha", ("/incoming/M/02.flac",), "Zeta"),
        _album_proposal("Middle", ("/incoming/B/04.flac",), ("Middle",)),
    )
    prepared = _choices(*proposals)
    assert [choice.description for choice in prepared] == [
        "Alpha — Zeta",
        "Middle — Middle",
        "Zeta — Alpha",
    ]
    # Non-alphabetical grouping order, a repeated selection, and repeated paths.
    choices = (prepared[2], prepared[1], prepared[0], prepared[1])

    compact = format_selected_album_grouping_report(choices, source_directory=_SOURCE)
    assert compact.splitlines()[:6] == [
        "Selected: 4 groupings, 6 file occurrences",
        "",
        "+ Zeta — Alpha (1)",
        "+ Middle — Middle (1)",
        "+ Alpha — Zeta (3)",
        "+ Middle — Middle (1)",
    ]

    extended = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )
    assert extended.splitlines()[:8] == [
        "Selected: 4 groupings, 6 file occurrences",
        "",
        "+ Alpha (1)",
        "  Track artist: Zeta",
        "    M/02.flac",
        "",
        "+ Middle (1)",
        "  Album artist: Middle",
    ]
    assert extended.count("+ Middle (1)\n  Album artist: Middle\n    B/04.flac\n") == 2
    assert (
        "+ Zeta (3)\n"
        "  Album artist: Alpha\n"
        "    Z/03.flac\n"
        "    A/01.flac\n"
        "    Z/03.flac\n"
    ) in extended


def test_equal_pathnames_and_equivalent_descriptions_stay_separate():
    first = _album_proposal("Same", ("/incoming/Shared/01.flac",), ("Artist",))
    second = _album_proposal("Same", ("/incoming/Shared/01.flac",), ("Artist",))
    choices = _choices(first, second)
    assert [choice.description for choice in choices] == [
        "Artist — Same",
        "Artist — Same",
    ]
    assert choices[0].proposal is first
    assert choices[1].proposal is second
    assert choices[0].proposal is not choices[1].proposal

    compact = format_selected_album_grouping_report(choices, source_directory=_SOURCE)
    assert compact.splitlines()[:5] == [
        "Selected: 2 groupings, 2 file occurrences",
        "",
        "+ Artist — Same (1)",
        "+ Artist — Same (1)",
        "",
    ]
    extended = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )
    assert (
        extended.count("+ Same (1)\n  Album artist: Artist\n    Shared/01.flac\n") == 2
    )


@pytest.mark.parametrize(
    ("source", "observed", "display"),
    [
        ("/incoming", "/incoming/Album/01.flac", "Album/01.flac"),
        ("/incoming", "/incoming/Other/01.flac", "Other/01.flac"),
        ("/incoming", "/incoming/alias/01.flac", "alias/01.flac"),
        (
            "/incoming/../collection",
            "/incoming/../collection/A/01.flac",
            "A/01.flac",
        ),
        (
            "/incoming",
            "/incoming/../elsewhere/01.flac",
            "../elsewhere/01.flac",
        ),
        (
            "/incoming",
            "/incoming/Album/Disc 2/01.flac",
            "Album/Disc 2/01.flac",
        ),
    ],
)
def test_extended_paths_use_exact_lexical_source_prefix(source, observed, display):
    choices = _choices(_album_proposal("Album", (observed,), ("Artist",)))

    extended = format_selected_album_grouping_report(
        choices, source_directory=Path(source), extended=True
    )

    assert f"    {display}\n" in extended


def test_nested_directories_and_repeated_filenames_keep_their_directories():
    choices = _choices(
        _album_proposal(
            "Repeated Names",
            (
                "/incoming/Album/01.flac",
                "/incoming/Other/01.flac",
                "/incoming/Album/Disc 2/01.flac",
            ),
            ("Artist",),
        )
    )

    lines = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    ).splitlines()

    assert [line for line in lines if line.startswith("    ")] == [
        "    Album/01.flac",
        "    Other/01.flac",
        "    Album/Disc 2/01.flac",
    ]


@pytest.mark.parametrize(
    "observed",
    [
        "/incoming-other/01.flac",
        "/incoming",
        "relative/01.flac",
    ],
)
def test_extended_rejects_occurrences_outside_source_context(observed):
    choices = _choices(_album_proposal("Album", (observed,), ("Artist",)))

    with pytest.raises(ValueError):
        format_selected_album_grouping_report(
            choices, source_directory=_SOURCE, extended=True
        )


def test_extended_rejects_whole_report_when_any_occurrence_is_incompatible():
    choices = _choices(
        _album_proposal(
            "Album",
            ("/incoming/Album/01.flac", "/incoming-other/02.flac"),
            ("Artist",),
        )
    )

    with pytest.raises(ValueError):
        format_selected_album_grouping_report(
            choices, source_directory=_SOURCE, extended=True
        )


def test_compact_does_not_traverse_or_relativize_occurrence_paths():
    choices = _choices(
        _album_proposal(
            "Album",
            ("/incoming-other/02.flac", "relative/01.flac"),
            ("Artist",),
        )
    )

    assert format_selected_album_grouping_report(choices, source_directory=_SOURCE) == (
        f"Selected: 1 grouping, 2 file occurrences\n\n+ Artist — Album (2)\n\n{_FOOTER}"
    )


@pytest.mark.parametrize("extended", [False, True])
def test_nonabsolute_source_is_rejected_for_nonempty_selection(extended):
    choices = _choices(
        _album_proposal("Album", ("/incoming/Album/01.flac",), ("Artist",))
    )

    with pytest.raises(ValueError):
        format_selected_album_grouping_report(
            choices,
            source_directory=Path("incoming"),
            extended=extended,
        )


def test_extended_report_does_not_depend_on_source_files_existing(tmp_path):
    source = tmp_path / "source"
    occurrence = source / "Album" / "01.flac"
    occurrence.parent.mkdir(parents=True)
    occurrence.write_bytes(b"")
    choices = _choices(_album_proposal("Album", (occurrence,), ("Artist",)))
    occurrence.unlink()
    occurrence.parent.rmdir()

    extended = format_selected_album_grouping_report(
        choices, source_directory=source, extended=True
    )

    assert "    Album/01.flac\n" in extended


def test_hazardous_metadata_and_pathnames_cannot_forge_rows_or_styles():
    unsafe_metadata = 'Fake"\x1b[31m\n? Forged\r\x00\u202e\u2028\\'
    unsafe_path = f"/incoming/Unsafe/{unsafe_metadata}.flac"
    unsafe_credit = 'Album\n? Forged\x1b[31m"\\'
    occurrence = _characterization(
        unsafe_path,
        title=unsafe_metadata,
        album_artists=(unsafe_credit,),
    )
    choices = _choices(
        AlbumArtistCreditSetGroupingProposal(
            ExactTitleAlbumCandidate(unsafe_metadata, (occurrence,)),
            frozenset({unsafe_credit}),
        )
    )

    for extended in (False, True):
        plain = format_selected_album_grouping_report(
            choices, source_directory=_SOURCE, extended=extended
        )
        assert "\x1b" not in plain
        assert all(character == "\n" or character.isprintable() for character in plain)
        assert r"Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\" in plain
        assert r"Album\n? Forged\x1b[31m\"\\" in plain
        assert plain.count('+ "') == 1
        assert not any(line.startswith("? ") for line in plain.splitlines())
        assert "\r" not in plain

        colored = format_selected_album_grouping_report(
            choices, source_directory=_SOURCE, extended=extended, color=True
        )
        assert re.sub(r"\x1b\[(?:32|2|0)m", "", colored) == plain
        assert "\x1b[32m+\x1b[0m" in colored

    extended = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )
    path_lines = [line for line in extended.splitlines() if line.startswith("    ")]
    assert path_lines == [
        r'    "Unsafe/Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\.flac"'
    ]
    assert len(extended.splitlines()) == 8
    colored = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True, color=True
    )
    assert path_lines[0] in colored


def test_colored_output_styles_only_structure_counts_labels_and_footer():
    choices = _target_choices()

    plain = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )
    colored = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True, color=True
    )

    assert re.sub(r"\x1b\[(?:32|2|0)m", "", colored) == plain
    assert "\x1b[32m+\x1b[0m A Shared Record\x1b[2m (2)\x1b[0m" in colored
    assert (
        "  \x1b[2mAlbum artist credits:\x1b[0m Alice, Bob\n"
        "    Shared/01 - Opening.flac\n"
        "    Shared/02 - Closing.flac"
    ) in colored
    assert (
        f"\x1b[2m{_FOOTER.splitlines()[0]}\x1b[0m\n"
        f"\x1b[2m{_FOOTER.splitlines()[1]}\x1b[0m"
    ) in colored
    for line in colored.splitlines():
        if line.startswith("    "):
            assert "\x1b" not in line


def test_path_newline_and_literal_backslash_n_are_distinguishable():
    choices = _choices(
        _album_proposal(
            "Control",
            (
                "/incoming/Line\nBreak.flac",
                "/incoming/Line\\nBreak.flac",
            ),
            ("Artist",),
        )
    )

    lines = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    ).splitlines()

    assert [line for line in lines if line.startswith("    ")] == [
        r'    "Line\nBreak.flac"',
        r'    "Line\\nBreak.flac"',
    ]


def test_readable_unicode_and_whitespace_are_preserved():
    title = "American Idiot (20th\u00a0Anniversary Deluxe Edition)"
    credit = "Café\u00a0Artist"
    choices = _choices(
        _album_proposal(
            title,
            ("/incoming/Archive  Vol/café/東京/01 - Track.flac",),
            (credit,),
        )
    )

    extended = format_selected_album_grouping_report(
        choices, source_directory=_SOURCE, extended=True
    )

    assert f"+ {title} (1)\n" in extended
    assert f"  Album artist: {credit}\n" in extended
    assert "    Archive  Vol/café/東京/01 - Track.flac\n" in extended
    assert '"' not in extended
    assert "\\xa0" not in extended


@pytest.mark.parametrize("extended", [False, True])
def test_report_composes_with_real_prepared_choices_and_selected_subset(extended):
    occurrences = (
        _characterization(
            "/incoming/One/01.flac",
            title="Selected One",
            album_artists=("Artist One",),
        ),
        _characterization(
            "/incoming/Two/02.flac",
            title="Selected Two",
            track_artists=("Artist Two",),
        ),
        _characterization(
            "/incoming/Three/03.flac",
            title="Unselected Three",
            album_artists=("Artist Three",),
        ),
        _characterization(
            "/incoming/Four/04.flac",
            title="Unresolved Four",
            album_artists=("Unresolved Alpha",),
        ),
        _characterization(
            "/incoming/Four/05.flac",
            title="Unresolved Four",
            album_artists=("Unresolved Beta",),
        ),
        _characterization(
            "/incoming/Five/06.flac",
            title="",
            album_artists=("Unplaced Artist",),
        ),
    )
    result = propose_album_groupings(form_exact_title_album_candidates(occurrences))
    choices = prepare_album_grouping_choices(selectable_album_groupings(result))
    by_title = {choice.proposal.candidate.album_title: choice for choice in choices}
    selected = (by_title["Selected Two"], by_title["Selected One"])

    text = format_selected_album_grouping_report(
        selected, source_directory=_SOURCE, extended=extended
    )

    assert text.startswith("Selected: 2 groupings, 2 file occurrences\n")
    assert "Selected Two" in text
    assert "Artist Two" in text
    assert "Selected One" in text
    assert "Artist One" in text
    for absent in (
        "Unselected Three",
        "Artist Three",
        "Unresolved Four",
        "Unresolved Alpha",
        "Unresolved Beta",
        "Unplaced Artist",
        "Three/03.flac",
        "Four/04.flac",
        "Four/05.flac",
        "Five/06.flac",
    ):
        assert absent not in text
    if extended:
        assert text.index("Selected Two") < text.index("Selected One")
        assert text.index("Two/02.flac") < text.index("One/01.flac")
        assert "  Track artist: Artist Two\n" in text
        assert "  Album artist: Artist One\n" in text
    else:
        assert text.index("Artist Two — Selected Two") < text.index(
            "Artist One — Selected One"
        )


def test_report_does_not_emit_output():
    output, errors = StringIO(), StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        text = format_selected_album_grouping_report(
            _target_choices(), source_directory=_SOURCE, extended=True
        )
    assert output.getvalue() == errors.getvalue() == ""
    assert "+ A Shared Record (2)" in text
