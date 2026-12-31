# SPDX-License-Identifier: MPL-2.0

"""Compact presentation shared by grouping inspection and choice preparation."""

import unicodedata

from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    TrackArtistCreditGroupingProposal,
)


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
