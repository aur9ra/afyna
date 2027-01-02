# SPDX-License-Identifier: MPL-2.0

"""Lexical source-relative pathnames for presentation."""

from pathlib import Path


def source_relative_pathname(path: Path, source_directory: Path) -> str:
    """Return path's lexical components beneath an absolute source directory."""
    if not source_directory.is_absolute():
        raise ValueError("source_directory must be an absolute path")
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
