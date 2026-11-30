# SPDX-License-Identifier: MPL-2.0

"""Tests for field-level evidence independent of a metadata format."""

from afyna.audio.characterization import MetadataFieldCharacterization
from afyna.audio.observation import AudioFileMetadataEntry


def test_no_entries_have_no_nonblank_value():
    field = MetadataFieldCharacterization(())

    assert not field.has_nonblank_value


def test_blank_only_entries_have_no_nonblank_value():
    field = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", ""),
            AudioFileMetadataEntry("FIELD", "\t\u2003"),
        )
    )

    assert not field.has_nonblank_value


def test_nonblank_value_after_blank_entry_is_detected():
    field = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", ""),
            AudioFileMetadataEntry("FIELD", " Value "),
        )
    )

    assert field.has_nonblank_value
