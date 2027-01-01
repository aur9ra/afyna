# SPDX-License-Identifier: MPL-2.0

"""Selected album grouping reports relative to the original discovery source."""

from pathlib import Path

from .album_grouping_presentation import literal, proposal_rows
from .album_grouping_selection import AlbumGroupingChoice

_FOOTER_LINES = (
    "These groupings are suggestions and may not represent complete albums.",
    "No filesystem changes have been made.",
)


def _style(text: str, code: str, color: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if color else text


def _summary(choices: tuple[AlbumGroupingChoice, ...]) -> str:
    groupings = len(choices)
    # Count contributing occurrence positions, including repeated references.
    files = sum(len(choice.proposal.candidate.characterizations) for choice in choices)
    grouping_noun = "grouping" if groupings == 1 else "groupings"
    file_noun = "file occurrence" if files == 1 else "file occurrences"
    return f"Selected: {groupings} {grouping_noun}, {files} {file_noun}"


def _relative_pathname(path: Path, source_directory: Path) -> str:
    source_parts = source_directory.parts
    path_parts = path.parts
    if (
        len(path_parts) <= len(source_parts)
        or path_parts[: len(source_parts)] != source_parts
    ):
        raise ValueError(
            f"occurrence path {str(path)!r} is not beneath source directory "
            f"{str(source_directory)!r}"
        )
    return "/".join(path_parts[len(source_parts) :])


def _occurrence_lines(choice: AlbumGroupingChoice, source_directory: Path) -> list[str]:
    return [
        "    "
        + literal(
            _relative_pathname(characterization.observation.path, source_directory)
        )
        for characterization in choice.proposal.candidate.characterizations
    ]


def format_selected_album_grouping_report(
    choices: tuple[AlbumGroupingChoice, ...],
    *,
    source_directory: Path,
    extended: bool = False,
    color: bool = False,
) -> str:
    """Format selected prepared choices with source-relative occurrence paths."""
    if not choices:
        return ""
    if not source_directory.is_absolute():
        raise ValueError("source_directory must be an absolute path")

    lines = [_summary(choices)]
    if extended:
        for choice in choices:
            lines.append("")
            lines.extend(proposal_rows(choice.proposal, extended=True, color=color))
            lines.extend(_occurrence_lines(choice, source_directory))
    else:
        lines.append("")
        for choice in choices:
            lines.extend(proposal_rows(choice.proposal, extended=False, color=color))
    lines.append("")
    lines.extend(_style(line, "2", color) for line in _FOOTER_LINES)
    return "\n".join(lines)
