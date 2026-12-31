# SPDX-License-Identifier: MPL-2.0

"""Selectable album grouping tests using constructed evidence."""

from pathlib import Path

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
)
from afyna.album_grouping_selection import (
    prepare_album_grouping_choices,
    selectable_album_groupings,
)
from afyna.audio.characterization import AudioFileMetadataCharacterization
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)


def _characterization(
    path: str,
    *,
    title: str = "Album",
    album_artist_values: tuple[str, ...] = (),
    track_artist_values: tuple[str, ...] = (),
) -> AudioFileMetadataCharacterization:
    entries = [AudioFileMetadataEntry("ALBUM", title)]
    entries.extend(
        AudioFileMetadataEntry("ALBUMARTIST", value) for value in album_artist_values
    )
    entries.extend(
        AudioFileMetadataEntry("ARTIST", value) for value in track_artist_values
    )
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def test_selectable_groupings_keep_both_proposal_types_in_source_order():
    set_occurrence = _characterization("set.flac", album_artist_values=("Zeta Artist",))
    track_occurrence = _characterization(
        "track.flac", track_artist_values=("Track Artist",)
    )
    unresolved_first = _characterization(
        "first.flac", album_artist_values=("First Artist",)
    )
    unresolved_second = _characterization(
        "second.flac", album_artist_values=("Second Artist",)
    )
    unplaced_occurrence = _characterization(
        "unplaced.flac", title="", album_artist_values=("Zeta Artist",)
    )
    # display order sorts by credit and title, source order intentionally differs
    set_proposal = AlbumArtistCreditSetGroupingProposal(
        candidate=ExactTitleAlbumCandidate("Zeta", (set_occurrence,)),
        stated_album_artist_credits=frozenset({"Zeta Artist"}),
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        candidate=ExactTitleAlbumCandidate("Alpha", (track_occurrence,)),
        stated_track_artist_credit="Alpha Track Artist",
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Middle", (unresolved_first, unresolved_second))
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(set_proposal, unresolved, track_proposal),
        unplaced=(unplaced_occurrence,),
    )

    selected = selectable_album_groupings(result)

    assert selected == (set_proposal, track_proposal)
    assert selected[0] is set_proposal
    assert selected[1] is track_proposal


def test_selectable_groupings_retain_value_equal_objects_and_repeated_references():
    occurrence = _characterization(
        "occurrence.flac", track_artist_values=("Track Artist",)
    )
    candidate = ExactTitleAlbumCandidate("Album", (occurrence, occurrence))
    equal_candidate = ExactTitleAlbumCandidate("Album", (occurrence, occurrence))
    repeated = TrackArtistCreditGroupingProposal(
        candidate=candidate, stated_track_artist_credit="Track Artist"
    )
    value_equal = TrackArtistCreditGroupingProposal(
        candidate=equal_candidate, stated_track_artist_credit="Track Artist"
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(repeated, value_equal, repeated),
        unplaced=(),
    )

    selected = selectable_album_groupings(result)

    assert selected == (repeated, value_equal, repeated)
    assert selected[0] is repeated
    assert selected[1] is value_equal
    assert selected[2] is repeated
    assert selected[0].candidate.characterizations == (occurrence, occurrence)
    assert selected[0].candidate.characterizations[0] is occurrence
    assert selected[0].candidate.characterizations[1] is occurrence


def test_selectable_groupings_are_empty_for_empty_result():
    result = AlbumGroupingProposalResult(candidate_outcomes=(), unplaced=())

    assert selectable_album_groupings(result) == ()


def test_selectable_groupings_are_empty_for_unresolved_only_result():
    occurrence = _characterization(
        "unresolved.flac",
        album_artist_values=("Album Artist",),
        track_artist_values=("Track Artist",),
    )
    candidate = ExactTitleAlbumCandidate("Album", (occurrence,))
    unresolved = AlbumCandidateWithoutProposal(candidate)
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(unresolved,), unplaced=(occurrence,)
    )

    assert selectable_album_groupings(result) == ()


def _album_proposal(title: str, credits: tuple[str, ...], occurrence_count: int = 1):
    return AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate(
            title,
            tuple(
                _characterization(f"{index}.flac", title=title)
                for index in range(occurrence_count)
            ),
        ),
        frozenset(credits),
    )


def _track_proposal(title: str, credit: str, occurrence_count: int = 1):
    return TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate(
            title,
            tuple(
                _characterization(f"{index}.flac", title=title)
                for index in range(occurrence_count)
            ),
        ),
        credit,
    )


def _descriptions(proposals) -> tuple[str, ...]:
    return tuple(
        choice.description for choice in prepare_album_grouping_choices(proposals)
    )


def test_prepare_choices_renders_both_proposal_types_without_labels():
    album_proposal = _album_proposal(
        "Set Album", ("Beta", "Alpha"), occurrence_count=2
    )
    track_candidate = ExactTitleAlbumCandidate(
        "Track Album",
        (
            _characterization(
                "track.flac",
                title="Track Album",
                album_artist_values=("Eligible Album Artist",),
                track_artist_values=("Track Literal",),
            ),
        ),
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        track_candidate, "Supplied Track Literal"
    )

    choices = prepare_album_grouping_choices((album_proposal, track_proposal))

    assert [choice.description for choice in choices] == [
        "Alpha, Beta — Set Album",
        "Supplied Track Literal — Track Album",
    ]
    assert [choice.occurrence_count for choice in choices] == [2, 1]
    assert [choice.proposal for choice in choices] == [album_proposal, track_proposal]
    assert choices[0].proposal is album_proposal
    assert choices[1].proposal is track_proposal
    assert "Eligible Album Artist" not in choices[1].description
    assert all(
        marker not in choice.description
        for choice in choices
        for marker in ("+ ", "Album artist:", "Track artist:")
    )


def test_prepare_choices_preserve_comma_and_delimiter_distinctions():
    cases = (
        (
            _album_proposal("Album", ("Alpha, Beta",)),
            '"Alpha, Beta" — Album',
        ),
        (
            _album_proposal("Album", ("Beta", "Alpha")),
            "Alpha, Beta — Album",
        ),
        (
            _track_proposal("B", "A —"),
            '"A —" — B',
        ),
        (
            _track_proposal("— B", "A"),
            'A — "— B"',
        ),
        (
            AlbumArtistCreditSetGroupingProposal(
                ExactTitleAlbumCandidate(
                    "Title — Part",
                    (_characterization("multi.flac", title="Title — Part"),),
                ),
                frozenset({"Zeta", "Alpha, Beta", "Alpha"}),
            ),
            'Alpha, "Alpha, Beta", Zeta — "Title — Part"',
        ),
    )
    for proposal, expected in cases:
        assert _descriptions((proposal,)) == (expected,)


def test_prepare_choices_escape_hostile_metadata_on_one_line_without_ansi():
    title = 'Fake"\x1b[31m\n? Forged\r\x00\u202e\u2028\\'
    album_credit = 'Album\n? Forged\x1b[31m"\\'
    track_credit = "Track\r? Forged\x00\u202e\u2028"
    cases = (
        (
            _album_proposal("Album", (album_credit,)),
            r'"Album\n? Forged\x1b[31m\"\\" — Album',
        ),
        (
            _track_proposal("Track", track_credit),
            r'"Track\r? Forged\x00\u202e\u2028" — Track',
        ),
        (
            _album_proposal(title, ("Safe Credit",)),
            r'Safe Credit — "Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\"',
        ),
    )
    for proposal, expected in cases:
        description = _descriptions((proposal,))[0]
        assert description == expected
        assert "\x1b" not in description
        assert all(character.isprintable() for character in description)


def test_prepare_choices_distinguish_newlines_from_literal_backslash_n():
    actual_newline = _track_proposal("Album", "Line\nBreak")
    literal_backslash_n = _track_proposal("Album", "Line\\nBreak")

    assert _descriptions((actual_newline,)) == (r'"Line\nBreak" — Album',)
    assert _descriptions((literal_backslash_n,)) == (r'"Line\\nBreak" — Album',)


def test_prepare_choices_preserve_readable_unicode_and_boundary_whitespace():
    readable_title = "American Idiot (20th\u00a0Anniversary Deluxe Edition)"
    readable_credit = "Green\u00a0Day"
    readable = _album_proposal(readable_title, (readable_credit,))

    assert _descriptions((readable,)) == (
        f"{readable_credit} — {readable_title}",
    )
    assert '"' not in _descriptions((readable,))[0]
    assert "\\xa0" not in _descriptions((readable,))[0]
    assert _descriptions(
        (_track_proposal("  Padded  ", "  Artist  "),)
    ) == ('"  Artist  " — "  Padded  "',)
    assert _descriptions(
        (_track_proposal("\u00a0Boundary\u00a0", "Artist"),)
    ) == (r'Artist — "\xa0Boundary\xa0"',)


def test_prepare_choices_report_occurrence_counts_separately():
    repeated_occurrence = _characterization(
        "repeat.flac", title="Counted", track_artist_values=("Track Artist",)
    )
    repeated_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate(
            "Counted", (repeated_occurrence, repeated_occurrence)
        ),
        "Track Artist",
    )
    suffix_proposal = _album_proposal("Album (7)", ("Artist",))

    choices = prepare_album_grouping_choices((repeated_proposal, suffix_proposal))

    assert [
        (choice.description, choice.occurrence_count) for choice in choices
    ] == [
        ("Artist — Album (7)", 1),
        ("Track Artist — Counted", 2),
    ]
    assert "(2)" not in choices[1].description


def test_prepare_choices_order_by_casefolded_original_literals_with_stable_ties():
    proposals = (
        _album_proposal("Alpha Comma", ("Alpha, Beta",)),
        _track_proposal("Zeta", "Beta"),
        _album_proposal("Same", ("A",)),
        _album_proposal("Alpha Short", ("Alpha",)),
        _album_proposal("Same", ("a",)),
        _track_proposal("zeta", "Beta"),
    )

    assert _descriptions(proposals) == (
        "A — Same",
        "a — Same",
        "Alpha — Alpha Short",
        '"Alpha, Beta" — Alpha Comma',
        "Beta — Zeta",
        "Beta — zeta",
    )


def test_prepare_choices_order_by_casefold_not_original_case():
    proposals = (
        _track_proposal("Same", "B"),
        _track_proposal("Same", "a"),
        _album_proposal("Beta", ("Credit",)),
        _album_proposal("alpha", ("Credit",)),
    )

    assert _descriptions(proposals) == (
        "a — Same",
        "B — Same",
        "Credit — alpha",
        "Credit — Beta",
    )


def test_prepare_choices_preserve_identity_value_equality_and_multiplicity():
    occurrence = _characterization(
        "occurrence.flac", track_artist_values=("Track Artist",)
    )
    candidate = ExactTitleAlbumCandidate("Album", (occurrence, occurrence))
    equal_candidate = ExactTitleAlbumCandidate("Album", (occurrence, occurrence))
    repeated = TrackArtistCreditGroupingProposal(candidate, "Track Artist")
    value_equal = TrackArtistCreditGroupingProposal(equal_candidate, "Track Artist")
    album_same = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Album", (occurrence, occurrence)),
        frozenset({"Track Artist"}),
    )

    choices = prepare_album_grouping_choices(
        (repeated, value_equal, repeated, album_same)
    )

    expected_proposals = (repeated, value_equal, repeated, album_same)
    assert len(choices) == len(expected_proposals)
    assert repeated == value_equal
    assert repeated is not value_equal
    assert [choice.description for choice in choices] == ["Track Artist — Album"] * 4
    assert [choice.occurrence_count for choice in choices] == [2, 2, 2, 2]
    for choice, expected in zip(choices, expected_proposals, strict=True):
        assert choice.proposal is expected
    assert choices[0].proposal is choices[2].proposal
    assert choices[1].proposal is not choices[0].proposal
    characterizations = choices[0].proposal.candidate.characterizations
    assert characterizations == (occurrence, occurrence)
    assert characterizations[0] is occurrence
    assert characterizations[1] is occurrence


def test_prepared_choices_use_selectable_tuple_and_retain_proposals():
    album_occurrence = _characterization(
        "album.flac",
        title="Zeta",
        album_artist_values=("Zeta Artist",),
    )
    track_occurrence = _characterization(
        "track.flac",
        title="Alpha",
        track_artist_values=("Alpha Track Artist",),
    )
    unresolved_occurrence = _characterization(
        "unresolved.flac",
        title="Middle",
        album_artist_values=("A", "B"),
    )
    zeta_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Zeta", (album_occurrence,)),
        frozenset({"Zeta Artist"}),
    )
    alpha_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Alpha", (track_occurrence,)),
        "Alpha Track Artist",
    )
    result = AlbumGroupingProposalResult(
        candidate_outcomes=(
            zeta_proposal,
            AlbumCandidateWithoutProposal(
                ExactTitleAlbumCandidate("Middle", (unresolved_occurrence,))
            ),
            alpha_proposal,
        ),
        unplaced=(),
    )

    choices = prepare_album_grouping_choices(selectable_album_groupings(result))

    assert [choice.proposal for choice in choices] == [
        alpha_proposal,
        zeta_proposal,
    ]
    assert choices[0].proposal is alpha_proposal
    assert choices[1].proposal is zeta_proposal
    assert [choice.description for choice in choices] == [
        "Alpha Track Artist — Alpha",
        "Zeta Artist — Zeta",
    ]


def test_prepare_choices_empty_input_yields_empty_tuple():
    assert prepare_album_grouping_choices(()) == ()
