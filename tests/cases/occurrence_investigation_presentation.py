# SPDX-License-Identifier: MPL-2.0

"""Contribution occurrence investigation presentation over retained evidence."""

from pathlib import Path

import pytest

from afyna import AudioFileMetadataEntry, AudioFileObservation
from afyna.audio.characterization import (
    AudioFileMetadataCharacterization,
    MetadataFieldCharacterization,
)
from afyna.audio.metadata_formats.vorbis_comment.characterization import (
    characterize_vorbis_comment,
)
from afyna.occurrence_investigation_presentation import (
    format_occurrence_investigation_details,
    prepare_occurrence_investigation_presentation,
)

_SOURCE = Path("/incoming")


def _characterization(
    path: str | Path,
    *,
    title: str | None = "Album",
    album_artists: tuple[tuple[str, str], ...] = (),
    track_artists: tuple[tuple[str, str], ...] = (),
) -> AudioFileMetadataCharacterization:
    entries = []
    if title is not None:
        entries.append(AudioFileMetadataEntry("ALBUM", title))
    entries.extend(AudioFileMetadataEntry(name, value) for name, value in album_artists)
    entries.extend(AudioFileMetadataEntry(name, value) for name, value in track_artists)
    return characterize_vorbis_comment(AudioFileObservation(Path(path), tuple(entries)))


def test_mixed_spellings_differing_and_repeated_entries_are_retained_in_order():
    characterization = _characterization(
        "/incoming/Shared/01.flac",
        title="Lanterns",
        album_artists=(
            ("Album Artist", "Blue Harbour"),
            ("ALBUMARTIST", "Blue Harbour"),
            ("ALBUM_ARTIST", "Harbour Collective"),
        ),
        track_artists=(
            ("ARTIST", "Mira Lane"),
            ("artist", "Mira Lane"),
            ("ARTIST", "Guest"),
        ),
    )

    presentation = prepare_occurrence_investigation_presentation(
        characterization, source_directory=_SOURCE
    )

    assert presentation.pathname == "Shared/01.flac"
    assert presentation.album_title.label == "Album"
    assert presentation.album_artist.label == "Album artist"
    assert presentation.track_artist.label == "Track artist"
    assert [
        (entry.field_name, entry.value, entry.is_blank)
        for entry in presentation.album_title.entries
    ] == [("ALBUM", '"Lanterns"', False)]
    assert [
        (entry.field_name, entry.value, entry.is_blank)
        for entry in presentation.album_artist.entries
    ] == [
        ("Album Artist", '"Blue Harbour"', False),
        ("ALBUMARTIST", '"Blue Harbour"', False),
        ("ALBUM_ARTIST", '"Harbour Collective"', False),
    ]
    assert [
        (entry.field_name, entry.value, entry.is_blank)
        for entry in presentation.track_artist.entries
    ] == [
        ("ARTIST", '"Mira Lane"', False),
        ("artist", '"Mira Lane"', False),
        ("ARTIST", '"Guest"', False),
    ]
    assert presentation.searchable_artist_evidence == (
        '"Blue Harbour" "Blue Harbour" "Harbour Collective" '
        '"Mira Lane" "Mira Lane" "Guest"'
    )
    assert format_occurrence_investigation_details(presentation) == (
        'Album\n  ALBUM = "Lanterns"\n\n'
        "Album artist\n"
        '  Album Artist = "Blue Harbour"\n'
        '  ALBUMARTIST = "Blue Harbour"\n'
        '  ALBUM_ARTIST = "Harbour Collective"\n\n'
        "Track artist\n"
        '  ARTIST = "Mira Lane"\n'
        '  artist = "Mira Lane"\n'
        '  ARTIST = "Guest"'
    )


def test_absent_empty_and_whitespace_entries_stay_structurally_distinct():
    characterization = _characterization(
        "/incoming/Blank/01.flac",
        title=None,
        album_artists=(("ALBUMARTIST", ""), ("Album Artist", "   ")),
    )

    presentation = prepare_occurrence_investigation_presentation(
        characterization, source_directory=_SOURCE
    )

    assert presentation.album_title.is_absent is True
    assert presentation.album_title.entries == ()
    assert presentation.album_artist.is_absent is False
    assert [
        (entry.value, entry.is_blank) for entry in presentation.album_artist.entries
    ] == [('""', True), ('"   "', True)]
    assert presentation.track_artist.is_absent is True
    assert presentation.track_artist.entries == ()
    assert presentation.searchable_artist_evidence == '"" blank "   " blank absent'
    assert format_occurrence_investigation_details(presentation) == (
        "Album\n  absent\n\n"
        "Album artist\n"
        '  ALBUMARTIST = "" (blank)\n'
        '  Album Artist = "   " (blank)\n\n'
        "Track artist\n  absent"
    )


@pytest.mark.parametrize(
    ("source", "observed", "expected"),
    [
        ("/incoming", "/incoming/Album/Disc 2/01.flac", "Album/Disc 2/01.flac"),
        ("/incoming", "/incoming/alias/01.flac", "alias/01.flac"),
        ("/incoming", "/incoming/../elsewhere/01.flac", "../elsewhere/01.flac"),
        (
            "/incoming/../collection",
            "/incoming/../collection/A/01.flac",
            "A/01.flac",
        ),
    ],
)
def test_pathname_is_lexical_source_relative_without_filesystem_state(
    source, observed, expected
):
    characterization = _characterization(observed)

    presentation = prepare_occurrence_investigation_presentation(
        characterization, source_directory=Path(source)
    )

    assert presentation.pathname == expected


def test_equal_filenames_in_different_directories_remain_distinct():
    first = prepare_occurrence_investigation_presentation(
        _characterization("/incoming/Album/01.flac"), source_directory=_SOURCE
    )
    second = prepare_occurrence_investigation_presentation(
        _characterization("/incoming/Other/01.flac"), source_directory=_SOURCE
    )

    assert (first.pathname, second.pathname) == ("Album/01.flac", "Other/01.flac")


def test_presentation_ignores_later_file_content_changes_and_removal(tmp_path):
    source = tmp_path / "incoming"
    observed = source / "Album" / "01.flac"
    observed.parent.mkdir(parents=True)
    observed.write_bytes(b"original")
    characterization = _characterization(
        observed,
        track_artists=(("ARTIST", "Mira Lane"),),
    )

    before = prepare_occurrence_investigation_presentation(
        characterization, source_directory=source
    )
    observed.write_bytes(b"changed")
    after_change = prepare_occurrence_investigation_presentation(
        characterization, source_directory=source
    )
    observed.unlink()
    after_removal = prepare_occurrence_investigation_presentation(
        characterization, source_directory=source
    )

    assert before == after_change == after_removal
    assert before.pathname == "Album/01.flac"


def test_unsafe_metadata_and_pathnames_cannot_introduce_controls_or_ambiguity():
    hostile = 'Fake"\x1b[31m\n? Forged\r\x00\u202e\u2028\\'
    observed = f"/incoming/Unsafe/{hostile}.flac"
    entries = (
        AudioFileMetadataEntry("ALBUM", "absent"),
        AudioFileMetadataEntry("ALBUMARTIST", "blank"),
        AudioFileMetadataEntry("ALBUMARTIST", " "),
        AudioFileMetadataEntry("ALBUMARTIST", "blank only"),
        AudioFileMetadataEntry("ALBUM_ARTIST", hostile),
        AudioFileMetadataEntry("ARTIST", "absent"),
        AudioFileMetadataEntry("ARTIST", hostile),
    )
    characterization = characterize_vorbis_comment(
        AudioFileObservation(Path(observed), entries)
    )

    presentation = prepare_occurrence_investigation_presentation(
        characterization, source_directory=_SOURCE
    )
    details = format_occurrence_investigation_details(presentation)
    searchable = presentation.searchable_artist_evidence

    for text in (presentation.pathname, details, searchable):
        assert "\x1b" not in text
        assert "\r" not in text
        assert "\x00" not in text
        assert all(character == "\n" or character.isprintable() for character in text)

    escaped_hostile = r'"Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\"'
    assert presentation.pathname == (
        r'"Unsafe/Fake\"\x1b[31m\n? Forged\r\x00\u202e\u2028\\.flac"'
    )
    assert presentation.album_title.is_absent is False
    assert presentation.album_title.entries[0].value == '"absent"'
    assert [
        (entry.value, entry.is_blank) for entry in presentation.album_artist.entries
    ] == [
        ('"blank"', False),
        ('" "', True),
        ('"blank only"', False),
        (escaped_hostile, False),
    ]
    assert details.splitlines() == [
        "Album",
        '  ALBUM = "absent"',
        "",
        "Album artist",
        '  ALBUMARTIST = "blank"',
        '  ALBUMARTIST = " " (blank)',
        '  ALBUMARTIST = "blank only"',
        f"  ALBUM_ARTIST = {escaped_hostile}",
        "",
        "Track artist",
        '  ARTIST = "absent"',
        f"  ARTIST = {escaped_hostile}",
    ]
    assert searchable.count(escaped_hostile) == 2
    assert '" " blank ' in searchable
    assert '"absent"' in searchable


def test_structural_like_and_unsafe_field_names_are_quoted_and_escaped():
    characterization = AudioFileMetadataCharacterization(
        observation=AudioFileObservation(Path("/incoming/Unsafe/01.flac"), ()),
        album_title=MetadataFieldCharacterization(
            (AudioFileMetadataEntry("absent", "value"),)
        ),
        album_artist_credit=MetadataFieldCharacterization(
            (AudioFileMetadataEntry('ALBUM\n? Forged\x1b[31m"\\', "x"),)
        ),
        track_artist_credit=MetadataFieldCharacterization(()),
    )

    presentation = prepare_occurrence_investigation_presentation(
        characterization, source_directory=_SOURCE
    )
    details = format_occurrence_investigation_details(presentation)

    assert '  "absent" = "value"\n' in details
    assert '  "ALBUM\\n? Forged\\x1b[31m\\"\\\\" = "x"\n' in details
    assert all(character == "\n" or character.isprintable() for character in details)


@pytest.mark.parametrize(
    ("source", "observed"),
    [
        ("relative/source", "/incoming/Album/01.flac"),
        ("relative/source", "relative/source/Album/01.flac"),
        ("/incoming", "/incoming-other/01.flac"),
        ("/incoming", "/incoming"),
        ("/incoming", "incoming/Album/01.flac"),
    ],
)
def test_incompatible_pathname_context_is_rejected_without_fallback(source, observed):
    characterization = _characterization(observed)

    with pytest.raises(ValueError):
        prepare_occurrence_investigation_presentation(
            characterization, source_directory=Path(source)
        )
