# SPDX-License-Identifier: MPL-2.0

"""Presentation of grouping proposals as deterministic text."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import re

import pytest

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
    album_grouping_report,
    form_exact_title_album_candidates,
    propose_album_groupings,
)
from afyna.album_grouping_report import format_album_grouping_report
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)


_PROPOSAL_CAVEAT = (
    "Groups marked with + are proposed album groupings based on agreement "
    "in file metadata. These are suggestions and may not represent complete albums."
)


def _characterization(path, title, album_artists=(), track_artists=()):
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artists
    )
    entries.extend(AudioFileMetadataEntry("ARTIST", value) for value in track_artists)
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def _candidate(title, occurrences=1, album_artists=()):
    return ExactTitleAlbumCandidate(
        title,
        tuple(
            _characterization(f"{index}.flac", title, album_artists)
            for index in range(occurrences)
        ),
    )


def _album_proposal(title, credits):
    return AlbumArtistCreditSetGroupingProposal(_candidate(title), frozenset(credits))


def _track_proposal(title, credit):
    return TrackArtistCreditGroupingProposal(_candidate(title), credit)


def _unresolved(title):
    return AlbumCandidateWithoutProposal(_candidate(title))


def _result():
    first = _characterization("first.flac", "Set Album", ("Beta", "Alpha"))
    second = _characterization("second.flac", "Set Album", ("Alpha", "Beta"))
    track = _characterization(
        "track.flac", "Track Album", track_artists=("Track Literal",)
    )
    unresolved = _characterization("unresolved.flac", "Unresolved Album")
    untitled = _characterization("untitled.flac", "")
    # The same occurrence is deliberately supplied twice, not a unique file count.
    return propose_album_groupings(
        form_exact_title_album_candidates(
            (first, track, unresolved, untitled, second, first)
        )
    )


def _report_for(characterizations, *, extended=False, color=False):
    return format_album_grouping_report(
        propose_album_groupings(
            form_exact_title_album_candidates(tuple(characterizations))
        ),
        extended=extended,
        color=color,
    )


@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize("color", [False, True])
def test_accounting_and_candidate_credit_association(extended, color):
    rendered = format_album_grouping_report(_result(), extended=extended, color=color)
    text = re.sub(r"\x1b\[(?:32|33|2|0)m", "", rendered)
    assert "3 candidates - 2 proposed, 1 unresolved" in text
    assert "6 files considered - 1 ungrouped" in text
    assert "1 file without a clear album title." in text
    assert _PROPOSAL_CAVEAT in text
    assert "+ Proposed, ? Unresolved" not in text
    assert "Groups are suggestions and may be incomplete." not in text
    assert "\nUnresolved\n? Unresolved Album (1)" in text
    if extended:
        assert "+ Set Album (3)\n  Album artist credits: Alpha, Beta" in text
        assert "+ Track Album (1)\n  Track artist: Track Literal" in text
        assert "? Unresolved Album (1)" in text
    else:
        assert "+ Alpha, Beta — Set Album (3)" in text
        assert "+ Track Literal — Track Album (1)" in text
        assert "? Unresolved Album (1)" in text
        assert "Album artist" not in text and "Track artist:" not in text


@pytest.mark.parametrize("extended", [False, True])
def test_supplied_track_outcome_is_not_reinterpreted(extended):
    # The evidence would produce an album-artist proposal if rules were rerun.
    candidate = _candidate("Mismatched Album", album_artists=("Eligible Album Artist",))
    result = AlbumGroupingProposalResult(
        (TrackArtistCreditGroupingProposal(candidate, "Supplied Track Literal"),), ()
    )
    text = format_album_grouping_report(result, extended=extended)
    assert "Eligible Album Artist" not in text
    assert (
        "+ Mismatched Album (1)\n  Track artist: Supplied Track Literal"
        if extended
        else "+ Supplied Track Literal — Mismatched Album (1)"
    ) in text
    assert "Album artist:" not in text


@pytest.mark.parametrize("extended", [False, True])
def test_supplied_order_and_repeated_positions(extended):
    proposal = AlbumArtistCreditSetGroupingProposal(
        _candidate("Zeta", 2), frozenset({"Artist"})
    )
    unresolved = AlbumCandidateWithoutProposal(_candidate("Alpha"))
    result = AlbumGroupingProposalResult(
        (proposal, unresolved, proposal, unresolved), ()
    )
    text = format_album_grouping_report(result, extended=extended)
    assert "4 candidates - 2 proposed, 2 unresolved" in text
    assert "6 files considered - 0 ungrouped" in text
    assert "without a clear album title" not in text
    rows = [line for line in text.splitlines() if line.startswith(("+ ", "? "))]
    proposed_row = "+ Zeta (2)" if extended else "+ Artist — Zeta (2)"
    assert rows == [proposed_row, proposed_row, "? Alpha (1)", "? Alpha (1)"]
    if extended:
        block = "? Alpha (1)\n  Album artist: absent (1)\n  Track artist: absent (1)"
        assert f"\nUnresolved\n{block}\n\n{block}" in text
        assert text.count("  Album artist: Artist") == 2
    else:
        assert "\nUnresolved\n? Alpha (1)\n? Alpha (1)" in text


@pytest.mark.parametrize("extended", [False, True])
def test_proposal_and_unresolved_ordering_is_explicit(extended):
    result = AlbumGroupingProposalResult(
        (
            _track_proposal("Track Beta", "Beta"),
            _album_proposal("Zeta Second", ("Alpha", "Zeta")),
            _album_proposal("Duplicate Fold", ("A", "a")),
            _unresolved("Zeta"),
            _album_proposal("album beta", ("Beta",)),
            _track_proposal("Same", "Same Credit"),
            _unresolved("alpha"),
            _album_proposal("Beta Second", ("Alpha", "Beta")),
            _album_proposal("Single Fold", ("A",)),
            _album_proposal("same", ("Same Credit",)),
            _unresolved("Alpha"),
            _unresolved("Beta"),
        ),
        (),
    )

    text = format_album_grouping_report(result, extended=extended)
    rows = [line for line in text.splitlines() if line.startswith(("+ ", "? "))]
    if extended:
        assert rows == [
            "+ Single Fold (1)",
            "+ Duplicate Fold (1)",
            "+ Beta Second (1)",
            "+ Zeta Second (1)",
            "+ album beta (1)",
            "+ Track Beta (1)",
            "+ Same (1)",
            "+ same (1)",
            "? alpha (1)",
            "? Alpha (1)",
            "? Beta (1)",
            "? Zeta (1)",
        ]

    else:
        assert rows == [
            "+ A — Single Fold (1)",
            "+ A, a — Duplicate Fold (1)",
            "+ Alpha, Beta — Beta Second (1)",
            "+ Alpha, Zeta — Zeta Second (1)",
            "+ Beta — album beta (1)",
            "+ Beta — Track Beta (1)",
            "+ Same Credit — Same (1)",
            "+ Same Credit — same (1)",
            "? alpha (1)",
            "? Alpha (1)",
            "? Beta (1)",
            "? Zeta (1)",
        ]

    assert "\n\nUnresolved\n? alpha (1)" in text


@pytest.mark.parametrize("count", [0, 3])
def test_empty_and_unplaced_only_results(count):
    unplaced = _characterization("untitled.flac", "")
    text = format_album_grouping_report(
        AlbumGroupingProposalResult((), (unplaced,) * count)
    )
    assert "0 candidates - 0 proposed, 0 unresolved" in text
    assert f"{count} files considered - {count} ungrouped" in text
    assert ("3 files without a clear album title." in text) == (count == 3)
    assert "+ Proposed, ? Unresolved" not in text
    assert _PROPOSAL_CAVEAT not in text
    assert "\nUnresolved\n" not in text
    expected = (
        "Album grouping\n"
        "0 candidates - 0 proposed, 0 unresolved\n"
        f"{count} files considered - {count} ungrouped"
    )
    if count:
        expected += "\n\n3 files without a clear album title."
    assert text == expected


def test_proposal_caveat_shows_only_with_a_proposal_row():
    untitled = _characterization("untitled.flac", "")
    proposal_only = AlbumGroupingProposalResult(
        (_album_proposal("Album", ("Artist",)),), ()
    )
    assert format_album_grouping_report(proposal_only) == (
        "Album grouping\n"
        "1 candidate - 1 proposed, 0 unresolved\n"
        "1 file considered - 0 ungrouped\n"
        "\n"
        "+ Artist — Album (1)\n"
        "\n"
        f"{_PROPOSAL_CAVEAT}"
    )
    assert format_album_grouping_report(
        AlbumGroupingProposalResult(
            (_album_proposal("Album", ("Artist",)), _unresolved("Other")),
            (untitled,),
        )
    ) == (
        "Album grouping\n"
        "2 candidates - 1 proposed, 1 unresolved\n"
        "3 files considered - 1 ungrouped\n"
        "\n"
        "+ Artist — Album (1)\n"
        "\n"
        "Unresolved\n"
        "? Other (1)\n"
        "\n"
        "1 file without a clear album title.\n"
        "\n"
        f"{_PROPOSAL_CAVEAT}"
    )
    assert format_album_grouping_report(
        AlbumGroupingProposalResult((_unresolved("Album"),), ())
    ) == (
        "Album grouping\n"
        "1 candidate - 0 proposed, 1 unresolved\n"
        "1 file considered - 0 ungrouped\n"
        "\n"
        "Unresolved\n"
        "? Album (1)"
    )
    assert format_album_grouping_report(
        AlbumGroupingProposalResult((_unresolved("Album"),), (untitled,))
    ) == (
        "Album grouping\n"
        "1 candidate - 0 proposed, 1 unresolved\n"
        "2 files considered - 1 ungrouped\n"
        "\n"
        "Unresolved\n"
        "? Album (1)\n"
        "\n"
        "1 file without a clear album title."
    )


def test_proposal_caveat_is_dim_when_color_is_enabled():
    result = AlbumGroupingProposalResult((_album_proposal("Album", ("Artist",)),), ())
    colored = format_album_grouping_report(result, color=True)
    lines = colored.splitlines()
    assert lines[-2:] == ["", f"\x1b[2m{_PROPOSAL_CAVEAT}\x1b[0m"]
    assert "+ Proposed, ? Unresolved" not in re.sub(r"\x1b\[[0-9;]+m", "", colored)


def test_singular_summary_counts():
    result = AlbumGroupingProposalResult(
        (AlbumCandidateWithoutProposal(_candidate("Album")),), ()
    )
    text = format_album_grouping_report(result)
    assert "1 candidate - 0 proposed, 1 unresolved" in text
    assert "1 file considered - 0 ungrouped" in text


def test_literal_boundaries_and_deterministic_credit_order():
    result = AlbumGroupingProposalResult(
        (
            AlbumArtistCreditSetGroupingProposal(
                _candidate("Title — Part"), frozenset({"Zeta", "Alpha, Beta", "Alpha"})
            ),
        ),
        (),
    )
    assert (
        '+ Alpha, "Alpha, Beta", Zeta — "Title — Part" (1)'
        in format_album_grouping_report(result)
    )
    assert (
        '  Album artist credits: Alpha, "Alpha, Beta", Zeta'
        in format_album_grouping_report(result, extended=True)
    )


@pytest.mark.parametrize("extended", [False, True])
def test_comma_title_is_unquoted_while_credit_list_comma_is_quoted(extended):
    result = AlbumGroupingProposalResult(
        (_album_proposal("10,000 Days", ("Alpha, Beta", "Gamma")),), ()
    )
    text = format_album_grouping_report(result, extended=extended)
    if extended:
        assert "+ 10,000 Days (1)" in text
        assert '  Album artist credits: "Alpha, Beta", Gamma' in text
    else:
        assert '+ "Alpha, Beta", Gamma — 10,000 Days (1)' in text
    assert '"10,000 Days"' not in text


@pytest.mark.parametrize("extended", [False, True])
def test_dash_delimiter_quoting_follows_display_context(extended):
    result = AlbumGroupingProposalResult(
        (
            _album_proposal("Example — Live", ("Band — Live",)),
            _album_proposal("Another — Album", ("A — B", "C")),
            _unresolved("Unresolved — Title"),
        ),
        (),
    )
    text = format_album_grouping_report(result, extended=extended)
    if extended:
        assert "+ Example — Live (1)\n  Album artist: Band — Live" in text
        assert "+ Another — Album (1)\n  Album artist credits: A — B, C" in text
    else:
        assert '+ "Band — Live" — "Example — Live" (1)' in text
        assert '+ "A — B", C — "Another — Album" (1)' in text
    assert "? Unresolved — Title (1)" in text
    assert '"Unresolved — Title"' not in text


def test_numeric_comma_in_compact_credit_is_not_quoted():
    result = AlbumGroupingProposalResult(
        (
            _track_proposal("Numeric", "10,000 Days"),
            _track_proposal("Listlike", "Alpha, Beta"),
        ),
        (),
    )
    text = format_album_grouping_report(result)
    assert "+ 10,000 Days — Numeric (1)" in text
    assert '+ "Alpha, Beta" — Listlike (1)' in text


def test_single_credit_comma_quoting_depends_on_display_context():
    result = AlbumGroupingProposalResult(
        (
            _album_proposal("Album", ("Alpha, Beta",)),
            _track_proposal("Track", "One, Two"),
        ),
        (),
    )
    compact = format_album_grouping_report(result)
    assert '+ "Alpha, Beta" — Album (1)' in compact
    assert '+ "One, Two" — Track (1)' in compact
    extended = format_album_grouping_report(result, extended=True)
    assert "+ Album (1)\n  Album artist: Alpha, Beta" in extended
    assert "+ Track (1)\n  Track artist: One, Two" in extended


@pytest.mark.parametrize("extended", [False, True])
def test_internal_typographic_spaces_render_naturally(extended):
    title = "American Idiot (20th\u00a0Anniversary Deluxe Edition)"
    credit = "Green\u00a0Day"
    result = AlbumGroupingProposalResult((_album_proposal(title, (credit,)),), ())
    text = format_album_grouping_report(result, extended=extended)
    if extended:
        assert f"+ {title} (1)" in text
        assert f"  Album artist: {credit}" in text
    else:
        assert f"+ {credit} — {title} (1)" in text
    assert '"' not in text
    assert "\\xa0" not in text


@pytest.mark.parametrize("extended", [False, True])
def test_surrounding_typographic_space_is_bounded(extended):
    result = AlbumGroupingProposalResult(
        (_track_proposal("\u00a0Boundary\u00a0", "Artist"),), ()
    )
    text = format_album_grouping_report(result, extended=extended)
    assert r'"\xa0Boundary\xa0"' in text


@pytest.mark.parametrize("extended", [False, True])
def test_compact_dash_delimiter_collision_is_distinguishable(extended):
    result = AlbumGroupingProposalResult(
        (
            _track_proposal("B", "A —"),
            _track_proposal("— B", "A"),
        ),
        (),
    )
    text = format_album_grouping_report(result, extended=extended)
    if extended:
        assert "+ B (1)\n  Track artist: A —" in text
        assert "+ — B (1)\n  Track artist: A" in text
    else:
        assert '+ "A —" — B (1)' in text
        assert '+ A — "— B" (1)' in text
    rows = [line for line in text.splitlines() if line.startswith("+ ")]
    assert len(rows) == len(set(rows)) == 2


def test_unicode_whitespace_and_long_literals_are_preserved():
    title = "  " + "x" * 300 + "  "
    credit = "Cafe\u0301 東京"
    result = AlbumGroupingProposalResult(
        (TrackArtistCreditGroupingProposal(_candidate(title), credit),), ()
    )
    assert f'+ {credit} — "{title}" (1)' in format_album_grouping_report(result)


def test_newline_and_literal_backslash_n_are_distinct():
    result = AlbumGroupingProposalResult(
        tuple(
            AlbumCandidateWithoutProposal(_candidate(title))
            for title in ("Line\nBreak", "Line\\nBreak")
        ),
        (),
    )
    text = format_album_grouping_report(result)
    assert r'? "Line\nBreak" (1)' in text
    assert r'? "Line\\nBreak" (1)' in text


@pytest.mark.parametrize("extended", [False, True])
def test_unsafe_title_and_both_credit_paths_cannot_forge_rows_or_style(extended):
    title = 'Fake"\x1b[31m\n? Forged\r\x00\u202e\u2028\\'
    album_credit = 'Album\n? Forged\x1b[31m"\\'
    track_credit = "Track\r? Forged\x00\u202e\u2028"
    result = AlbumGroupingProposalResult(
        (
            AlbumCandidateWithoutProposal(_candidate(title)),
            AlbumArtistCreditSetGroupingProposal(
                _candidate("Album"), frozenset({album_credit})
            ),
            TrackArtistCreditGroupingProposal(_candidate("Track"), track_credit),
        ),
        (),
    )
    text = format_album_grouping_report(result, extended=extended)
    assert r"Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\" in text
    assert r"Album\n? Forged\x1b[31m\"\\" in text
    assert r"Track\r? Forged\x00\u202e\u2028" in text
    assert all(character == "\n" or character.isprintable() for character in text)
    colored = format_album_grouping_report(result, extended=extended, color=True)
    # Only the formatter's three known styling sequences may be stripped.
    assert re.sub(r"\x1b\[(?:32|33|2|0)m", "", colored) == text
    assert "\x1b[32m+\x1b[0m" in colored
    assert "\x1b[33m?\x1b[0m" in colored


def test_extended_unresolved_artist_evidence_uses_real_aggregation():
    occurrences = [
        _characterization("first.flac", "Collaboration", ("A",), ("A", "B")),
        *[
            _characterization(
                f"paired-{index}.flac", "Collaboration", ("A", "B"), ("A", "B")
            )
            for index in range(8)
        ],
        *[
            _characterization(
                f"padded-{index}.flac",
                "Collaboration",
                ("A", "B", ""),
                ("A", "B"),
            )
            for index in range(2)
        ],
        *[
            _characterization(
                f"single-{index}.flac", "Collaboration", ("A",), ("A", "B")
            )
            for index in range(2)
        ],
        _characterization("absent.flac", "Collaboration", (), ("A", "B")),
    ]

    text = _report_for(occurrences, extended=True)

    assert (
        "Unresolved\n"
        "? Collaboration (14)\n"
        "  Album artist: [A, B] (8), A (3), [A, B; blank] (2), absent (1)\n"
        "  Track artist: [A, B] (14)"
    ) in text
    compact = _report_for(occurrences)
    assert "? Collaboration (14)" in compact
    assert "Album artist:" not in compact
    assert "Track artist:" not in compact


def test_extended_unresolved_evidence_orders_by_frequency_and_first_observed_ties():
    occurrences = (
        _characterization("one.flac", "Tied", ("B",), ("T2",)),
        _characterization("two.flac", "Tied", ("A",), ("T1",)),
        _characterization("three.flac", "Tied", ("A",), ("T1",)),
        _characterization("four.flac", "Tied", ("B",), ("T2",)),
        _characterization("five.flac", "Tied", ("C",), ("T1",)),
    )

    text = _report_for(occurrences, extended=True)

    assert (
        "  Album artist: B (2), A (2), C (1)\n  Track artist: T1 (3), T2 (2)"
    ) in text


def test_extended_unresolved_evidence_literals_are_escaped_only_when_needed():
    occurrences = [
        _characterization("1.flac", "Literal", ("absent",), ("blank",)),
        _characterization("2.flac", "Literal", ("blank only",), ("blank only",)),
        _characterization("3.flac", "Literal", ("Alpha, Beta",), ("Trailing,",)),
        _characterization("4.flac", "Literal", ("[A]",), ("A; blank",)),
        _characterization("5.flac", "Literal", ("Artist (12)",), ("Artist (Live)",)),
        _characterization("6.flac", "Literal", ("10,000 Maniacs",), ("Band — Live",)),
        _characterization("7.flac", "Literal", ("Zeta", "Alpha"), ("Beta", "A", "a")),
        _characterization("8.flac", "Literal", ("Solo", "   "), ("",)),
        _characterization("9.flac", "Literal", ("",), ("Solo", "  ")),
        _characterization("10.flac", "Literal", ("Artist (٢)",), ("Final",)),
    ]

    text = _report_for(occurrences, extended=True)

    assert (
        '  Album artist: "absent" (1), "blank only" (1), "Alpha, Beta" (1), '
        '"[A]" (1), "Artist (12)" (1), 10,000 Maniacs (1), [Alpha, Zeta] (1), '
        '[Solo; blank] (1), blank only (1), "Artist (٢)" (1)'
    ) in text
    assert (
        '  Track artist: "blank" (1), "blank only" (1), "Trailing," (1), '
        '"A; blank" (1), Artist (Live) (1), Band — Live (1), '
        "[A, Beta, a] (1), blank only (1), [Solo; blank] (1), Final (1)"
    ) in text


def test_extended_unresolved_evidence_styles_only_structure_and_counts():
    result = propose_album_groupings(
        form_exact_title_album_candidates(
            (
                _characterization("1.flac", "Style", track_artists=("",)),
                _characterization("2.flac", "Style", track_artists=("blank",)),
                _characterization("3.flac", "Style", track_artists=("blank only",)),
                _characterization("4.flac", "Style", track_artists=("Solo", "  ")),
                _characterization("5.flac", "Style", track_artists=("A", "B")),
            )
        )
    )

    plain = format_album_grouping_report(result, extended=True)
    colored = format_album_grouping_report(result, extended=True, color=True)

    assert re.sub(r"\x1b\[(?:32|33|2|0)m", "", colored) == plain
    assert "  Album artist: absent (5)" in plain
    assert (
        "  \x1b[2mAlbum artist:\x1b[0m \x1b[2mabsent\x1b[0m\x1b[2m (5)\x1b[0m"
    ) in colored
    assert (
        "  \x1b[2mTrack artist:\x1b[0m "
        "\x1b[2mblank only\x1b[0m\x1b[2m (1)\x1b[0m, "
        '"blank"\x1b[2m (1)\x1b[0m, '
        '"blank only"\x1b[2m (1)\x1b[0m, '
        "[Solo\x1b[2m; blank\x1b[0m]\x1b[2m (1)\x1b[0m, "
        "[A, B]\x1b[2m (1)\x1b[0m"
    ) in colored
    for line in colored.splitlines():
        if line.startswith("  "):
            assert set(re.findall(r"\x1b\[([0-9;]+)m", line)) <= {"2", "0"}


def test_extended_unresolved_evidence_escapes_unsafe_literals():
    unsafe_credit = 'A"\x1b[31m\nB\\'
    occurrences = (
        _characterization("1.flac", "Unsafe", (unsafe_credit,), ("ok",)),
        _characterization("2.flac", "Unsafe", ("Other",), ("ok",)),
    )

    text = _report_for(occurrences, extended=True)

    assert r'  Album artist: "A\"\x1b[31m\nB\\" (1), Other (1)' in text
    assert "  Track artist: ok (2)" in text
    assert all(character == "\n" or character.isprintable() for character in text)
    colored = _report_for(occurrences, extended=True, color=True)
    assert re.sub(r"\x1b\[(?:32|33|2|0)m", "", colored) == text


def test_evidence_is_summarized_only_for_extended_unresolved_outcomes(monkeypatch):
    proposed = AlbumArtistCreditSetGroupingProposal(
        _candidate("Proposed", album_artists=("Artist",)), frozenset({"Artist"})
    )
    track_proposed = TrackArtistCreditGroupingProposal(
        _candidate("Track Proposed"), "Track Artist"
    )
    empty = AlbumCandidateWithoutProposal(ExactTitleAlbumCandidate("Empty", ()))
    unresolved = AlbumCandidateWithoutProposal(
        _candidate("Needs Evidence", 2, album_artists=("Eligible Artist",))
    )
    result = AlbumGroupingProposalResult(
        (proposed, track_proposed, unresolved, empty, unresolved), ()
    )
    calls = []
    original = album_grouping_report.summarize_album_candidate_artist_evidence

    def record(candidate):
        calls.append(candidate)
        return original(candidate)

    monkeypatch.setattr(
        album_grouping_report, "summarize_album_candidate_artist_evidence", record
    )

    compact = format_album_grouping_report(result)
    assert calls == []
    assert "  Album artist:" not in compact
    text = format_album_grouping_report(result, extended=True)

    expected_calls = (empty.candidate, unresolved.candidate, unresolved.candidate)
    assert len(calls) == len(expected_calls) and all(
        actual is expected
        for actual, expected in zip(calls, expected_calls, strict=True)
    )
    assert (
        "Unresolved\n"
        "? Empty (0)\n"
        "\n"
        "? Needs Evidence (2)\n"
        "  Album artist: Eligible Artist (2)\n"
        "  Track artist: absent (2)\n"
        "\n"
        "? Needs Evidence (2)\n"
        "  Album artist: Eligible Artist (2)\n"
        "  Track artist: absent (2)"
    ) in text


def test_report_does_not_emit_output():
    output, errors = StringIO(), StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        text = format_album_grouping_report(_result())
    assert output.getvalue() == errors.getvalue() == ""
    assert "+ Alpha, Beta — Set Album (3)" in text
