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


def test_no_entries_have_no_single_stated_value():
    field = MetadataFieldCharacterization(())

    assert field.single_stated_value is None


def test_single_and_repeated_nonblank_values_are_returned_literally():
    single = MetadataFieldCharacterization(
        (AudioFileMetadataEntry("FIELD", "\t Value \u2003"),)
    )
    repeated = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", "\t Value \u2003"),
            AudioFileMetadataEntry("FIELD", "\t Value \u2003"),
        )
    )

    assert single.single_stated_value == "\t Value \u2003"
    assert repeated.single_stated_value == "\t Value \u2003"


def test_empty_and_unicode_whitespace_values_have_no_single_stated_value():
    empty = MetadataFieldCharacterization((AudioFileMetadataEntry("FIELD", ""),))
    unicode_whitespace = MetadataFieldCharacterization(
        (AudioFileMetadataEntry("FIELD", "\u00a0\u2003"),)
    )

    assert empty.single_stated_value is None
    assert unicode_whitespace.single_stated_value is None


def test_repeated_identical_blank_values_have_no_single_stated_value():
    repeated_empty = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", ""),
            AudioFileMetadataEntry("FIELD", ""),
        )
    )
    repeated_unicode_whitespace = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", "\u00a0\u2003"),
            AudioFileMetadataEntry("FIELD", "\u00a0\u2003"),
        )
    )

    assert repeated_empty.single_stated_value is None
    assert repeated_unicode_whitespace.single_stated_value is None


def test_case_and_padding_conflicts_have_no_single_stated_value():
    case_conflict = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", "Value"),
            AudioFileMetadataEntry("FIELD", "value"),
        )
    )
    padding_conflict = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", "Value"),
            AudioFileMetadataEntry("FIELD", " Value "),
        )
    )

    assert case_conflict.single_stated_value is None
    assert padding_conflict.single_stated_value is None


def test_mixed_blank_and_nonblank_values_have_no_single_stated_value():
    blank_first = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", ""),
            AudioFileMetadataEntry("FIELD", "Value"),
        )
    )
    nonblank_first = MetadataFieldCharacterization(
        (
            AudioFileMetadataEntry("FIELD", "Value"),
            AudioFileMetadataEntry("FIELD", "\u2003"),
        )
    )

    assert blank_first.single_stated_value is None
    assert nonblank_first.single_stated_value is None
