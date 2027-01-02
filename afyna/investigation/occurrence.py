# SPDX-License-Identifier: MPL-2.0

"""Pure literal presentation evidence for one contributing occurrence."""

from dataclasses import dataclass
from pathlib import Path

from ..album_grouping_presentation import literal
from ..audio.characterization import (
    AudioFileMetadataCharacterization,
    MetadataFieldCharacterization,
)
from ..audio.observation import AudioFileMetadataEntry
from ..source_relative_pathname import source_relative_pathname

_ABSENT_INDICATOR = "absent"
_BLANK_INDICATOR = "blank"
_STRUCTURAL_LABELS = frozenset({"absent", "blank", "blank only"})


@dataclass(frozen=True)
class LiteralFieldEntryPresentation:
    """One retained matching entry with display-safe name and literal value."""

    field_name: str
    value: str
    is_blank: bool


@dataclass(frozen=True)
class LiteralFieldPresentation:
    """Display-safe retained entries for one metadata concept."""

    label: str
    entries: tuple[LiteralFieldEntryPresentation, ...]

    @property
    def is_absent(self) -> bool:
        return not self.entries


@dataclass(frozen=True)
class OccurrenceInvestigationPresentation:
    """Prepared pathname, detailed field, and searchable artist evidence."""

    pathname: str
    album_title: LiteralFieldPresentation
    album_artist: LiteralFieldPresentation
    track_artist: LiteralFieldPresentation
    searchable_artist_evidence: str


def _present_field_name(name: str) -> str:
    collision = name in _STRUCTURAL_LABELS or "=" in name
    return literal(name, quote=collision)


def _present_entry(entry: AudioFileMetadataEntry) -> LiteralFieldEntryPresentation:
    return LiteralFieldEntryPresentation(
        field_name=_present_field_name(entry.name),
        value=literal(entry.value, quote=True),
        is_blank=not entry.value or entry.value.isspace(),
    )


def _present_field(
    label: str, field: MetadataFieldCharacterization
) -> LiteralFieldPresentation:
    return LiteralFieldPresentation(
        label=label,
        entries=tuple(_present_entry(entry) for entry in field.matching_entries),
    )


def _searchable_field_tokens(field: LiteralFieldPresentation) -> list[str]:
    if field.is_absent:
        return [_ABSENT_INDICATOR]
    tokens = []
    for entry in field.entries:
        tokens.append(entry.value)
        if entry.is_blank:
            tokens.append(_BLANK_INDICATOR)
    return tokens


def prepare_occurrence_investigation_presentation(
    characterization: AudioFileMetadataCharacterization,
    *,
    source_directory: Path,
) -> OccurrenceInvestigationPresentation:
    """Prepare pathname and literal metadata evidence from retained results."""
    relative_pathname = source_relative_pathname(
        characterization.observation.path, source_directory
    )
    album_artist = _present_field("Album artist", characterization.album_artist_credit)
    track_artist = _present_field("Track artist", characterization.track_artist_credit)
    searchable = (
        *_searchable_field_tokens(album_artist),
        *_searchable_field_tokens(track_artist),
    )
    return OccurrenceInvestigationPresentation(
        pathname=literal(relative_pathname),
        album_title=_present_field("Album", characterization.album_title),
        album_artist=album_artist,
        track_artist=track_artist,
        searchable_artist_evidence=" ".join(searchable),
    )


def format_occurrence_investigation_details(
    presentation: OccurrenceInvestigationPresentation,
) -> str:
    """Format detailed literal field evidence as unstyled text blocks."""
    blocks = []
    for field in (
        presentation.album_title,
        presentation.album_artist,
        presentation.track_artist,
    ):
        lines = [field.label]
        if field.is_absent:
            lines.append(f"  {_ABSENT_INDICATOR}")
        else:
            for entry in field.entries:
                line = f"  {entry.field_name} = {entry.value}"
                if entry.is_blank:
                    line += f" ({_BLANK_INDICATOR})"
                lines.append(line)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)
