# SPDX-License-Identifier: MPL-2.0

"""Album grouping reports for the terminal."""

import re
import unicodedata

from .album_candidate_artist_evidence import (
    AlbumCandidateArtistEvidence,
    ArtistCreditEvidenceCount,
    summarize_album_candidate_artist_evidence,
)
from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    TrackArtistCreditGroupingProposal,
)


def _literal(
    value: str,
    *,
    quote_comma: bool = False,
    quote_evidence: bool = False,
    protect_dash_delimiter: bool = False,
    preceded_by_dash_delimiter: bool = False,
    followed_by_dash_delimiter: bool = False,
) -> str:
    """Quote and escape metadata when needed for display."""
    leading_whitespace_end = len(value) - len(value.lstrip())
    trailing_whitespace_start = len(value.rstrip())
    natural_characters = [
        character.isprintable()
        or (
            unicodedata.category(character) == "Zs"
            and leading_whitespace_end <= index < trailing_whitespace_start
        )
        for index, character in enumerate(value)
    ]
    if (
        not value
        or value != value.strip()
        or any(character in value for character in ("\\", '"'))
        or (protect_dash_delimiter and " — " in value)
        or (quote_comma and (", " in value or value.endswith(",")))
        or (
            quote_evidence
            and (
                value in {"absent", "blank", "blank only"}
                or ", " in value
                or value.endswith(",")
                or any(character in value for character in "[];")
                or re.search(r"\(\d+\)", value) is not None
            )
        )
        or (preceded_by_dash_delimiter and value.startswith("— "))
        or (followed_by_dash_delimiter and value.endswith(" —"))
        or not all(natural_characters)
    ):
        # repr chooses its own quote style; force double quotes for stable boundaries
        escaped = []
        for index, character in enumerate(value):
            if character == '"':
                escaped.append('\\"')
            elif character == "\\":
                escaped.append("\\\\")
            elif natural_characters[index]:
                escaped.append(character)
            else:
                escaped.append(ascii(character)[1:-1])
        return '"' + "".join(escaped) + '"'
    return value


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
        "",
    ]


def _proposal_credit_key(
    outcome: AlbumArtistCreditSetGroupingProposal
    | TrackArtistCreditGroupingProposal,
) -> tuple[tuple[str, ...], str]:
    if isinstance(outcome, AlbumArtistCreditSetGroupingProposal):
        credits = tuple(
            sorted(credit.casefold() for credit in outcome.stated_album_artist_credits)
        )
    else:
        credits = (outcome.stated_track_artist_credit.casefold(),)
    return credits, outcome.candidate.album_title.casefold()


def _evidence_pattern(pattern: ArtistCreditEvidenceCount, *, color: bool) -> str:
    credits = sorted(pattern.nonblank_credits)
    if not credits:
        body = _style(
            "blank only" if pattern.has_blank_entry else "absent", "2", color
        )
    else:
        rendered_credits = ", ".join(
            _literal(credit, quote_evidence=True) for credit in credits
        )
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


def _evidence_lines(evidence: AlbumCandidateArtistEvidence, *, color: bool) -> list[str]:
    return [
        "  "
        + _style("Album artist:", "2", color)
        + " "
        + _evidence_patterns(evidence.album_artist, color=color),
        "  "
        + _style("Track artist:", "2", color)
        + " "
        + _evidence_patterns(evidence.track_artist, color=color),
    ]


def _candidate_row(
    outcome: AlbumArtistCreditSetGroupingProposal
    | TrackArtistCreditGroupingProposal
    | AlbumCandidateWithoutProposal,
    *,
    extended: bool,
    color: bool,
) -> list[str]:
    is_unresolved = isinstance(outcome, AlbumCandidateWithoutProposal)
    compact_proposal = not extended and not is_unresolved
    title = _literal(
        outcome.candidate.album_title,
        protect_dash_delimiter=compact_proposal,
        preceded_by_dash_delimiter=compact_proposal,
    )
    count = _style(f" ({len(outcome.candidate.characterizations)})", "2", color)
    if is_unresolved:
        heading = f"{_style('?', '33', color)} {title}{count}"
        if not extended:
            return [heading]
        evidence = summarize_album_candidate_artist_evidence(outcome.candidate)
        if not outcome.candidate.characterizations:
            return [heading]
        return [heading, *_evidence_lines(evidence, color=color)]
    if isinstance(outcome, AlbumArtistCreditSetGroupingProposal):
        credits = sorted(outcome.stated_album_artist_credits)
        label = "Album artist" if len(credits) == 1 else "Album artist credits"
        if extended:
            credit = ", ".join(
                _literal(item, quote_comma=len(credits) > 1) for item in credits
            )
        else:
            credit = ", ".join(
                _literal(
                    item,
                    quote_comma=True,
                    protect_dash_delimiter=True,
                    followed_by_dash_delimiter=index == len(credits) - 1,
                )
                for index, item in enumerate(credits)
            )
    else:
        label = "Track artist"
        if extended:
            credit = _literal(outcome.stated_track_artist_credit)
        else:
            credit = _literal(
                outcome.stated_track_artist_credit,
                quote_comma=True,
                protect_dash_delimiter=True,
                followed_by_dash_delimiter=True,
            )
    marker = _style("+", "32", color)
    if extended:
        return [
            f"{marker} {title}{count}",
            f"  {_style(label + ':', '2', color)} {credit}",
        ]
    return [f"{marker} {credit} — {title}{count}"]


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
    proposals.sort(key=_proposal_credit_key)
    unresolved.sort(key=lambda outcome: outcome.candidate.album_title.casefold())

    lines = []
    for index, outcome in enumerate(proposals):
        if extended and index:
            lines.append("")
        lines.extend(_candidate_row(outcome, extended=extended, color=color))
    if proposals and unresolved:
        lines.append("")
    if unresolved:
        lines.append("Unresolved")
        for index, outcome in enumerate(unresolved):
            if extended and index:
                lines.append("")
            lines.extend(_candidate_row(outcome, extended=extended, color=color))
    if proposals or unresolved:
        lines.append("")
    return lines


def _footer(ungrouped: int, *, color: bool) -> list[str]:
    lines = []
    if ungrouped:
        noun = "file" if ungrouped == 1 else "files"
        lines.extend([f"{ungrouped} {noun} without a clear album title.", ""])
    lines.append(
        f"{_style('+', '32', color)} Proposed, {_style('?', '33', color)} Unresolved"
    )
    lines.append(_style("Groups are suggestions and may be incomplete.", "2", color))
    return lines


def format_album_grouping_report(
    result: AlbumGroupingProposalResult, *, extended: bool = False, color: bool = False
) -> str:
    """Format album grouping results for display."""
    return "\n".join(
        [
            *_summary(result),
            *_candidate_rows(result, extended=extended, color=color),
            *_footer(len(result.unplaced), color=color),
        ]
    )
