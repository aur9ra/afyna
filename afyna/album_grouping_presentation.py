# SPDX-License-Identifier: MPL-2.0

"""Proposal presentation shared by inspection, preparation, and reporting."""

import re
import unicodedata
from typing import Literal

from .album_candidate_artist_evidence import (
    AlbumCandidateArtistEvidence,
    ArtistCreditEvidenceCount,
)
from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    TrackArtistCreditGroupingProposal,
)

ProposalBasisKind = Literal["album_artist_credit_set", "track_artist_credit"]
_EVIDENCE_STRUCTURAL_LITERALS = frozenset({"absent", "blank", "blank only"})
_EVIDENCE_COUNT = re.compile(r"\(\d+\)")


def has_comma_list_collision(value: str) -> bool:
    return ", " in value or value.endswith(",")


def _contains_dash_delimiter(value: str) -> bool:
    return " — " in value


def literal(value: str, *, quote: bool = False) -> str:
    """Quote and escape metadata when unsafe or required by display context."""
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
    needs_quotes = (
        quote
        or not value
        or value != value.strip()
        or any(character in value for character in ("\\", '"'))
        or not all(natural_characters)
    )
    if not needs_quotes:
        return value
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


def compact_proposal_title(value: str) -> str:
    quote = _contains_dash_delimiter(value) or value.startswith("— ")
    return literal(value, quote=quote)


def _compact_credit(value: str, *, last: bool) -> str:
    quote = (
        has_comma_list_collision(value)
        or _contains_dash_delimiter(value)
        or (last and value.endswith(" —"))
    )
    return literal(value, quote=quote)


def proposal_credits(
    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
) -> tuple[str, ...]:
    """Return the supporting credit literals in deterministic order."""
    if isinstance(proposal, AlbumArtistCreditSetGroupingProposal):
        return tuple(sorted(proposal.stated_album_artist_credits))
    return (proposal.stated_track_artist_credit,)


def compact_credit_list(
    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
) -> str:
    credits = proposal_credits(proposal)
    return ", ".join(
        _compact_credit(value, last=index == len(credits) - 1)
        for index, value in enumerate(credits)
    )


def compact_proposal_description(
    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
) -> str:
    """Render unstyled supporting credits and album title on one line."""
    return (
        f"{compact_credit_list(proposal)} — "
        f"{compact_proposal_title(proposal.candidate.album_title)}"
    )


def proposal_order_key(
    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
) -> tuple[tuple[str, ...], str]:
    """Order by casefolded original credit literals, then casefolded title."""
    if isinstance(proposal, AlbumArtistCreditSetGroupingProposal):
        credits = tuple(
            sorted(credit.casefold() for credit in proposal.stated_album_artist_credits)
        )
    else:
        credits = (proposal.stated_track_artist_credit.casefold(),)
    return credits, proposal.candidate.album_title.casefold()


def _style(text: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if color else text


def _has_evidence_collision(value: str) -> bool:
    return (
        value in _EVIDENCE_STRUCTURAL_LITERALS
        or has_comma_list_collision(value)
        or any(character in value for character in "[];")
        or _EVIDENCE_COUNT.search(value) is not None
    )


def _evidence_credit(value: str) -> str:
    return literal(value, quote=_has_evidence_collision(value))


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


def artist_evidence_lines(
    evidence: AlbumCandidateArtistEvidence, *, color: bool
) -> list[str]:
    """Render both independent artist-credit distributions."""
    fields = (
        ("Album artist:", evidence.album_artist),
        ("Track artist:", evidence.track_artist),
    )
    return [
        f"  {_style(label, '2', color)} {_evidence_patterns(patterns, color=color)}"
        for label, patterns in fields
    ]


def proposal_basis_kind(
    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
) -> ProposalBasisKind:
    if isinstance(proposal, AlbumArtistCreditSetGroupingProposal):
        return "album_artist_credit_set"
    return "track_artist_credit"


def proposal_basis_evidence_line(
    kind: ProposalBasisKind,
    credits: tuple[str, ...],
    *,
    color: bool,
    quote_evidence_collisions: bool = False,
) -> str:
    if kind == "album_artist_credit_set":
        label = "Album artist" if len(credits) == 1 else "Album artist credits"
    else:
        label = "Track artist"
    if quote_evidence_collisions:
        credit = ", ".join(_evidence_credit(value) for value in credits)
    else:
        protect_comma = len(credits) > 1
        credit = ", ".join(
            literal(
                value,
                quote=protect_comma and has_comma_list_collision(value),
            )
            for value in credits
        )
    return f"  {_style(label + ':', '2', color)} {credit}"


def proposal_rows(
    proposal: AlbumArtistCreditSetGroupingProposal | TrackArtistCreditGroupingProposal,
    *,
    extended: bool,
    color: bool,
) -> list[str]:
    """Render one proposal in compact or extended presentation."""
    count = _style(f" ({len(proposal.candidate.characterizations)})", "2", color)
    marker = _style("+", "32", color)
    if extended:
        title = literal(proposal.candidate.album_title)
        return [
            f"{marker} {title}{count}",
            proposal_basis_evidence_line(
                proposal_basis_kind(proposal),
                proposal_credits(proposal),
                color=color,
            ),
        ]
    return [f"{marker} {compact_proposal_description(proposal)}{count}"]
