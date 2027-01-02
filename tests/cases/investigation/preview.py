# SPDX-License-Identifier: MPL-2.0

"""Focused grouping preview composition and semantics over prepared entries."""

from pathlib import Path
import re

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    AudioFileMetadataEntry,
    AudioFileObservation,
    ExactTitleAlbumCandidate,
    TrackArtistCreditGroupingProposal,
)
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from afyna.investigation.collection import prepare_album_grouping_investigation
from afyna.investigation.preview import (
    AlbumGroupingPreviewBasis,
    format_album_grouping_preview,
    prepare_album_grouping_previews,
)

_SOURCE = Path("/incoming")


def _characterization(
    path: str,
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


def _previews(result: AlbumGroupingProposalResult):
    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)
    return entries, prepare_album_grouping_previews(entries)


def _result(*outcomes):
    return AlbumGroupingProposalResult(tuple(outcomes), ())


def test_previews_preserve_entry_order_identity_titles_kinds_and_counts():
    album_occurrence = _characterization(
        "/incoming/Set/01.flac", title="Set Album", album_artists=("Alpha",)
    )
    album_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Set Album", (album_occurrence,)),
        frozenset({"Alpha"}),
    )
    unresolved_occurrences = (
        _characterization("/incoming/Open/01.flac", title="Open Album"),
        _characterization("/incoming/Open/02.flac", title="Open Album"),
        _characterization("/incoming/Open/03.flac", title="Open Album"),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Open Album", unresolved_occurrences)
    )
    track_occurrence = _characterization(
        "/incoming/Track/01.flac",
        title="Track Album",
        track_artists=("Track Artist",),
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Track Album", (track_occurrence,)),
        "Track Artist",
    )
    empty = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate('Empty "Quoted"', ())
    )

    entries, previews = _previews(
        _result(album_proposal, unresolved, track_proposal, album_proposal, empty)
    )

    assert len(entries) == len(previews) == 5
    assert [preview.entry for preview in previews] == list(entries)
    assert all(
        preview.entry is entry for preview, entry in zip(previews, entries, strict=True)
    )
    assert [preview.entry.outcome for preview in previews] == [
        album_proposal,
        unresolved,
        track_proposal,
        album_proposal,
        empty,
    ]
    assert [preview.title for preview in previews] == [
        "Set Album",
        "Open Album",
        "Track Album",
        "Set Album",
        '"Empty \\"Quoted\\""',
    ]
    assert [preview.entry.kind for preview in previews] == [
        "proposal",
        "unresolved",
        "proposal",
        "proposal",
        "unresolved",
    ]
    assert [preview.entry.occurrence_count for preview in previews] == [1, 3, 1, 1, 0]
    assert [preview.basis for preview in previews] == [
        AlbumGroupingPreviewBasis("album_artist_credit_set", ("Alpha",)),
        None,
        AlbumGroupingPreviewBasis("track_artist_credit", ("Track Artist",)),
        AlbumGroupingPreviewBasis("album_artist_credit_set", ("Alpha",)),
        None,
    ]
    assert [
        format_album_grouping_preview(preview).splitlines()[0] for preview in previews
    ] == [
        "Proposed: Set Album (1)",
        "Unresolved: Open Album (3)",
        "Proposed: Track Album (1)",
        "Proposed: Set Album (1)",
        'Unresolved: "Empty \\"Quoted\\"" (0)',
    ]


def test_album_proposal_shows_basis_and_both_distributions_even_when_repeated():
    first = _characterization(
        "/incoming/Set/01.flac",
        title="Set Album",
        album_artists=("Beta", "Alpha"),
        track_artists=("Singer One",),
    )
    second = _characterization(
        "/incoming/Set/02.flac",
        title="Set Album",
        album_artists=("Alpha", "Beta"),
        track_artists=("Singer Two",),
    )
    proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Set Album", (first, second)),
        frozenset({"Beta", "Alpha"}),
    )
    _, previews = _previews(_result(proposal))

    preview = previews[0]
    assert preview.basis == AlbumGroupingPreviewBasis(
        "album_artist_credit_set", ("Alpha", "Beta")
    )
    assert format_album_grouping_preview(preview) == (
        "Proposed: Set Album (2)\n"
        "  Basis: album-artist credit set\n"
        "  Album artist credits: Alpha, Beta\n"
        "  Album artist: [Alpha, Beta] (2)\n"
        "  Track artist: Singer One (1), Singer Two (1)"
    )


def test_supplied_album_basis_is_not_inferred_from_observed_distributions():
    occurrence = _characterization(
        "/incoming/Album/01.flac",
        title="Observed Album",
        album_artists=("Observed Artist",),
        track_artists=("Observed Track",),
    )
    proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Observed Album", (occurrence,)),
        frozenset({"Supplied Zeta", "Supplied Alpha"}),
    )
    _, previews = _previews(_result(proposal))

    assert previews[0].basis == AlbumGroupingPreviewBasis(
        "album_artist_credit_set", ("Supplied Alpha", "Supplied Zeta")
    )
    assert format_album_grouping_preview(previews[0]) == (
        "Proposed: Observed Album (1)\n"
        "  Basis: album-artist credit set\n"
        "  Album artist credits: Supplied Alpha, Supplied Zeta\n"
        "  Album artist: Observed Artist (1)\n"
        "  Track artist: Observed Track (1)"
    )


def test_track_proposal_never_presents_track_credit_as_album_attribution():
    occurrence = _characterization(
        "/incoming/Track/01.flac",
        title="Track Album",
        album_artists=("Observed Album Artist",),
        track_artists=("Observed Track Artist",),
    )
    proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Track Album", (occurrence,)),
        "Supplied Track Literal",
    )
    _, previews = _previews(_result(proposal))

    preview = previews[0]
    assert preview.basis == AlbumGroupingPreviewBasis(
        "track_artist_credit", ("Supplied Track Literal",)
    )
    text = format_album_grouping_preview(preview)
    assert text == (
        "Proposed: Track Album (1)\n"
        "  Basis: track-artist credit\n"
        "  Track artist: Supplied Track Literal\n"
        "  Album artist: Observed Album Artist (1)\n"
        "  Track artist: Observed Track Artist (1)"
    )
    assert "Album artist: Supplied" not in text
    assert "Album artist credit" not in text


def test_unresolved_outcome_omits_basis_without_rerunning_grouping():
    occurrence = _characterization(
        "/incoming/Eligible/01.flac",
        title="Eligible Album",
        album_artists=("Uniform Artist",),
    )
    other = _characterization(
        "/incoming/Eligible/02.flac",
        title="Eligible Album",
        album_artists=("Uniform Artist",),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Eligible Album", (occurrence, other))
    )
    _, previews = _previews(_result(unresolved))

    preview = previews[0]
    assert preview.basis is None
    text = format_album_grouping_preview(preview)
    assert text == (
        "Unresolved: Eligible Album (2)\n"
        "  Album artist: Uniform Artist (2)\n"
        "  Track artist: absent (2)"
    )
    assert "Basis:" not in text


def test_empty_supplied_candidates_keep_kind_title_and_count_without_distributions():
    empty_unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Empty Album", ())
    )
    empty_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Empty Proposed", ()), "Supplied Track"
    )
    _, previews = _previews(_result(empty_unresolved, empty_proposal))

    unresolved_preview, proposal_preview = previews
    assert unresolved_preview.artist_evidence.album_artist == ()
    assert unresolved_preview.artist_evidence.track_artist == ()
    assert format_album_grouping_preview(unresolved_preview) == (
        "Unresolved: Empty Album (0)"
    )
    assert proposal_preview.artist_evidence.album_artist == ()
    assert proposal_preview.artist_evidence.track_artist == ()
    assert proposal_preview.basis == AlbumGroupingPreviewBasis(
        "track_artist_credit", ("Supplied Track",)
    )
    assert format_album_grouping_preview(proposal_preview) == (
        "Proposed: Empty Proposed (0)\n"
        "  Basis: track-artist credit\n"
        "  Track artist: Supplied Track"
    )


def test_repeated_positions_are_retained_without_deduplication():
    repeated = _characterization(
        "/incoming/Repeated/01.flac",
        title="Repeated",
        track_artists=("Repeat",),
    )
    other = _characterization(
        "/incoming/Repeated/02.flac",
        title="Repeated",
        track_artists=("Other",),
    )
    unresolved = AlbumCandidateWithoutProposal(
        ExactTitleAlbumCandidate("Repeated", (repeated, repeated, other))
    )
    _, previews = _previews(_result(unresolved))

    preview = previews[0]
    assert preview.entry.occurrence_count == 3
    assert [
        (pattern.nonblank_credits, pattern.has_blank_entry, pattern.occurrence_count)
        for pattern in preview.artist_evidence.track_artist
    ] == [
        (frozenset({"Repeat"}), False, 2),
        (frozenset({"Other"}), False, 1),
    ]
    assert format_album_grouping_preview(preview) == (
        "Unresolved: Repeated (3)\n"
        "  Album artist: absent (3)\n"
        "  Track artist: Repeat (2), Other (1)"
    )


def test_unsafe_title_and_basis_literals_cannot_inject_display_structure():
    hostile = 'Fake"\x1b[31m\n? Forged\r\x00\u202e\u2028\\'
    escaped_hostile = r'"Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\"'
    occurrence = _characterization(
        "/incoming/Unsafe/01.flac",
        title=hostile,
        album_artists=("Observed Artist",),
        track_artists=("Observed Track",),
    )
    proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate(hostile, (occurrence,)),
        frozenset({hostile}),
    )
    _, previews = _previews(_result(proposal))

    plain = format_album_grouping_preview(previews[0])
    assert plain == (
        f"Proposed: {escaped_hostile} (1)\n"
        "  Basis: album-artist credit set\n"
        f"  Album artist: {escaped_hostile}\n"
        "  Album artist: Observed Artist (1)\n"
        "  Track artist: Observed Track (1)"
    )
    assert all(character == "\n" or character.isprintable() for character in plain)
    assert "\x1b" not in plain
    assert "\r" not in plain
    assert "\x00" not in plain

    colored = format_album_grouping_preview(previews[0], color=True)
    assert re.sub(r"\x1b\[(?:32|33|2|0)m", "", colored) == plain
    assert escaped_hostile in colored


def test_basis_literals_cannot_forge_distribution_rows():
    track_occurrence = _characterization(
        "/incoming/Forge/01.flac",
        title="Forge Album",
        track_artists=("Observed",),
    )
    track_proposal = TrackArtistCreditGroupingProposal(
        ExactTitleAlbumCandidate("Forge Album", (track_occurrence,)),
        "Observed (1)",
    )
    album_occurrence = _characterization(
        "/incoming/Forge/02.flac",
        title="Structural Album",
        album_artists=("absent",),
    )
    album_proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Structural Album", (album_occurrence,)),
        frozenset({"absent"}),
    )
    _, previews = _previews(_result(track_proposal, album_proposal))

    track_text = format_album_grouping_preview(previews[0])
    assert track_text == (
        "Proposed: Forge Album (1)\n"
        "  Basis: track-artist credit\n"
        '  Track artist: "Observed (1)"\n'
        "  Album artist: absent (1)\n"
        "  Track artist: Observed (1)"
    )
    assert track_text.splitlines()[2] not in track_text.splitlines()[3:]

    album_text = format_album_grouping_preview(previews[1])
    assert album_text == (
        "Proposed: Structural Album (1)\n"
        "  Basis: album-artist credit set\n"
        '  Album artist: "absent"\n'
        '  Album artist: "absent" (1)\n'
        "  Track artist: absent (1)"
    )
    assert album_text.splitlines()[2] not in album_text.splitlines()[3:]


def test_preview_preparation_aggregates_once_and_formatting_reuses_it(monkeypatch):
    from afyna.investigation import preview as preview_module

    album_occurrence = _characterization(
        "/incoming/A/01.flac",
        title="Album",
        album_artists=("Artist",),
        track_artists=("Track",),
    )
    proposal = AlbumArtistCreditSetGroupingProposal(
        ExactTitleAlbumCandidate("Album", (album_occurrence,)),
        frozenset({"Artist"}),
    )
    unresolved = AlbumCandidateWithoutProposal(ExactTitleAlbumCandidate("Open", ()))
    result = _result(proposal, unresolved)
    entries = prepare_album_grouping_investigation(result, source_directory=_SOURCE)
    calls = []
    original = preview_module.summarize_album_candidate_artist_evidence

    def record(candidate):
        calls.append(candidate)
        return original(candidate)

    monkeypatch.setattr(
        preview_module, "summarize_album_candidate_artist_evidence", record
    )

    previews = prepare_album_grouping_previews(entries)

    expected_candidates = (proposal.candidate, unresolved.candidate)
    assert len(calls) == len(expected_candidates)
    assert all(
        actual is expected
        for actual, expected in zip(calls, expected_candidates, strict=True)
    )
    for preview in previews:
        for _ in range(2):
            format_album_grouping_preview(preview)
            format_album_grouping_preview(preview, color=True)
    assert len(calls) == len(expected_candidates)
