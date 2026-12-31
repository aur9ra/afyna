# SPDX-License-Identifier: MPL-2.0

"""Album grouping reports for the terminal."""

import re

from .album_candidate_artist_evidence import (
    AlbumCandidateArtistEvidence,
    ArtistCreditEvidenceCount,
    summarize_album_candidate_artist_evidence,
)
from .album_grouping_presentation import (
    compact_proposal_description,
    has_comma_list_collision,
    literal,
    proposal_credits,
    proposal_order_key,
)
from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    TrackArtistCreditGroupingProposal,
)


_EVIDENCE_STRUCTURAL_LITERALS = frozenset({"absent", "blank", "blank only"})
_EVIDENCE_COUNT = re.compile(r"\(\d+\)")


def _has_evidence_collision(value: str) -> bool:
    return (
        value in _EVIDENCE_STRUCTURAL_LITERALS
        or has_comma_list_collision(value)
        or any(character in value for character in "[];")
        or _EVIDENCE_COUNT.search(value) is not None
    )


def _evidence_credit(value: str) -> str:
    return literal(value, quote=_has_evidence_collision(value))


def _style(text: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if color else text


def _summary(result: AlbumGroupingProposalResult) -> list[str]:
    outcomes = result.candidate_outcomes
    proposed = sum(
        not isinstance(item, AlbumCandidateWithoutProposal) for item in outcomes
    )
    ungrouped = len(result.unplaced)
    # Count contributing occurrences, not unique paths.
    files = ungrouped + sum(len(item.candidate.characterizations) for item in outcomes)
    candidate_noun = "candidate" if len(outcomes) == 1 else "candidates"
    file_noun = "file" if files == 1 else "files"
    return [
        "Album grouping",
        f"{len(outcomes)} {candidate_noun} - {proposed} proposed, {len(outcomes) - proposed} unresolved",
        f"{files} {file_noun} considered - {ungrouped} ungrouped",
    ]


def _evidence_pattern(pattern: ArtistCreditEvidenceCount, *, color: bool) -> str:
    credits = sorted(pattern.nonblank_credits)
    if not credits:
        body = _style("blank only" if pattern.has_blank_entry else "absent", "2", color)
    else:
        rendered_credits = ", ".join(_evidence_credit(credit) for credit in credits)
        if pattern.has_blank_entry:
            body = f"[{rendered_credits}{_style('; blank', '2', color)}]"
        elif len(credits) > 1:
            body = f"[{rendered_credits}]"
        else:
            body = rendered_credits
    return body + _style(f" ({pattern.occurrence_count})", "2", color)


def _evidence_patterns(
    patterns: tuple[ArtistCreditEvidenceCount, ...], *, color: bool
) -> str:
    ordered = sorted(patterns, key=lambda pattern: -pattern.occurrence_count)
    return ", ".join(_evidence_pattern(pattern, color=color) for pattern in ordered)


def _evidence_lines(
    evidence: AlbumCandidateArtistEvidence, *, color: bool
) -> list[str]:
    fields = (
        ("Album artist:", evidence.album_artist),
        ("Track artist:", evidence.track_artist),
    )
    return [
        f"  {_style(label, '2', color)} {_evidence_patterns(patterns, color=color)}"
        for label, patterns in fields
    ]


def _unresolved_rows(
    outcome: AlbumCandidateWithoutProposal, *, extended: bool, color: bool
) -> list[str]:
    title = literal(outcome.candidate.album_title)
    count = _style(f" ({len(outcome.candidate.characterizations)})", "2", color)
    heading = f"{_style('?', '33', color)} {title}{count}"
    if not extended:
        return [heading]
    evidence = summarize_album_candidate_artist_evidence(outcome.candidate)
    if not outcome.candidate.characterizations:
        return [heading]
    return [heading, *_evidence_lines(evidence, color=color)]


def _proposal_label_and_credits(
    outcome: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
) -> tuple[str, tuple[str, ...]]:
    credits = proposal_credits(outcome)
    if isinstance(outcome, AlbumArtistCreditSetGroupingProposal):
        label = "Album artist" if len(credits) == 1 else "Album artist credits"
        return label, credits
    return "Track artist", credits


def _proposal_rows(
    outcome: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
    *,
    extended: bool,
    color: bool,
) -> list[str]:
    label, credits = _proposal_label_and_credits(outcome)
    count = _style(f" ({len(outcome.candidate.characterizations)})", "2", color)
    marker = _style("+", "32", color)
    if extended:
        title = literal(outcome.candidate.album_title)
        protect_comma = len(credits) > 1
        credit = ", ".join(
            literal(
                value,
                quote=protect_comma and has_comma_list_collision(value),
            )
            for value in credits
        )
        return [
            f"{marker} {title}{count}",
            f"  {_style(label + ':', '2', color)} {credit}",
        ]
    return [f"{marker} {compact_proposal_description(outcome)}{count}"]


def _candidate_rows(
    result: AlbumGroupingProposalResult, *, extended: bool, color: bool
) -> list[str]:
    proposals: list[
        AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal
    ] = []
    unresolved: list[AlbumCandidateWithoutProposal] = []
    for outcome in result.candidate_outcomes:
        if isinstance(outcome, AlbumCandidateWithoutProposal):
            unresolved.append(outcome)
        else:
            proposals.append(outcome)
    proposals.sort(key=proposal_order_key)
    unresolved.sort(key=lambda outcome: outcome.candidate.album_title.casefold())

    lines = []
    for index, outcome in enumerate(proposals):
        if extended and index:
            lines.append("")
        lines.extend(_proposal_rows(outcome, extended=extended, color=color))
    if proposals and unresolved:
        lines.append("")
    if unresolved:
        lines.append("Unresolved")
        for index, outcome in enumerate(unresolved):
            if extended and index:
                lines.append("")
            lines.extend(_unresolved_rows(outcome, extended=extended, color=color))
    return lines


def _footer(ungrouped: int, *, has_proposals: bool, color: bool) -> list[str]:
    lines = []
    if ungrouped:
        noun = "file" if ungrouped == 1 else "files"
        lines.append(f"{ungrouped} {noun} without a clear album title.")
        if has_proposals:
            lines.append("")
    if has_proposals:
        lines.append(
            _style(
                "Groups marked with + are proposed album groupings based on agreement "
                "in file metadata. These are suggestions and may not represent "
                "complete albums.",
                "2",
                color,
            )
        )
    return lines


def format_album_grouping_report(
    result: AlbumGroupingProposalResult, *, extended: bool = False, color: bool = False
) -> str:
    """Format album grouping results for display."""
    lines = _summary(result)
    candidate_lines = _candidate_rows(result, extended=extended, color=color)
    if candidate_lines:
        lines.extend(["", *candidate_lines])
    has_proposals = any(
        not isinstance(item, AlbumCandidateWithoutProposal)
        for item in result.candidate_outcomes
    )
    footer_lines = _footer(
        len(result.unplaced), has_proposals=has_proposals, color=color
    )
    if footer_lines:
        lines.extend(["", *footer_lines])
    return "\n".join(lines)
