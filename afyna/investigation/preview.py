# SPDX-License-Identifier: MPL-2.0

"""Pure focused grouping previews for prepared investigation entries."""

from dataclasses import dataclass

from ..album_candidate_artist_evidence import (
    AlbumCandidateArtistEvidence,
    summarize_album_candidate_artist_evidence,
)
from ..album_grouping_presentation import (
    ProposalBasisKind,
    artist_evidence_lines,
    literal,
    proposal_basis_evidence_line,
    proposal_basis_kind,
    proposal_credits,
)
from ..album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    TrackArtistCreditGroupingProposal,
)
from .collection import PreparedAlbumGroupingInvestigation

_Outcome = (
    AlbumArtistCreditSetGroupingProposal
    | TrackArtistCreditGroupingProposal
    | AlbumCandidateWithoutProposal
)
_KIND_LABELS = {"proposal": "Proposed", "unresolved": "Unresolved"}
_BASIS_LABELS: dict[ProposalBasisKind, str] = {
    "album_artist_credit_set": "album-artist credit set",
    "track_artist_credit": "track-artist credit",
}


@dataclass(frozen=True)
class AlbumGroupingPreviewBasis:
    """Concrete supplied basis for one proposed grouping."""

    kind: ProposalBasisKind
    credits: tuple[str, ...]


@dataclass(frozen=True)
class PreparedAlbumGroupingPreview:
    """Focused grouping preview associated with one prepared collection entry."""

    entry: PreparedAlbumGroupingInvestigation
    title: str
    basis: AlbumGroupingPreviewBasis | None
    artist_evidence: AlbumCandidateArtistEvidence


def _style(text: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if color else text


def _basis(outcome: _Outcome) -> AlbumGroupingPreviewBasis | None:
    if isinstance(outcome, AlbumCandidateWithoutProposal):
        return None
    return AlbumGroupingPreviewBasis(
        kind=proposal_basis_kind(outcome),
        credits=proposal_credits(outcome),
    )


def prepare_album_grouping_preview(
    entry: PreparedAlbumGroupingInvestigation,
) -> PreparedAlbumGroupingPreview:
    """Prepare one focused preview from the entry's retained outcome and evidence."""
    outcome = entry.outcome
    return PreparedAlbumGroupingPreview(
        entry=entry,
        title=literal(outcome.candidate.album_title),
        basis=_basis(outcome),
        artist_evidence=summarize_album_candidate_artist_evidence(outcome.candidate),
    )


def prepare_album_grouping_previews(
    entries: tuple[PreparedAlbumGroupingInvestigation, ...],
) -> tuple[PreparedAlbumGroupingPreview, ...]:
    """Prepare one preview per supplied entry without reordering or omission."""
    return tuple(prepare_album_grouping_preview(entry) for entry in entries)


def format_album_grouping_preview(
    preview: PreparedAlbumGroupingPreview,
    *,
    color: bool = False,
) -> str:
    """Format one focused grouping preview with optional structural styling."""
    entry = preview.entry
    kind_code = "32" if entry.kind == "proposal" else "33"
    kind = _style(_KIND_LABELS[entry.kind], kind_code, color)
    count = _style(f" ({entry.occurrence_count})", "2", color)
    lines = [f"{kind}: {preview.title}{count}"]
    if preview.basis is not None:
        basis_kind = _style(_BASIS_LABELS[preview.basis.kind], "2", color)
        lines.append(f"  {_style('Basis:', '2', color)} {basis_kind}")
        lines.append(
            proposal_basis_evidence_line(
                preview.basis.kind,
                preview.basis.credits,
                color=color,
                quote_evidence_collisions=True,
            )
        )
    if preview.artist_evidence.album_artist or preview.artist_evidence.track_artist:
        lines.extend(artist_evidence_lines(preview.artist_evidence, color=color))
    return "\n".join(lines)
