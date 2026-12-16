# SPDX-License-Identifier: MPL-2.0

"""Handoff from real file discovery to metadata observation."""

import shutil
from pathlib import Path

from afyna import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    AudioFileObservationFailure,
    discover_files,
    observe_metadata_inventory,
)

FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def test_real_discovery_handoff_retains_outcomes_and_link_diagnostic(tmp_path):
    """Observe a disposable tree with the real discovery and observation."""

    # 01-bad.flac       invalid FLAC data
    # 02-notes.txt      regular non-FLAC file
    # 03-song.flac      copy of the committed blackbird.flac fixture
    # broken.flac  ->   missing.flac
    invalid_path = tmp_path / "01-bad.flac"
    invalid_path.write_bytes(b"not a FLAC file")
    notes_path = tmp_path / "02-notes.txt"
    notes_path.write_text("notes")
    song_path = tmp_path / "03-song.flac"
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", song_path)
    broken_link = tmp_path / "broken.flac"
    broken_link.symlink_to(tmp_path / "missing.flac")

    discovery_inventory = discover_files(tmp_path)
    inventory = observe_metadata_inventory(discovery_inventory)

    assert [occurrence.path for occurrence in inventory.occurrences] == [
        invalid_path,
        notes_path,
        song_path,
    ]
    invalid_outcome = inventory.occurrences[0].outcome
    assert isinstance(invalid_outcome, AudioFileObservationFailure)
    assert inventory.occurrences[1].outcome is None
    song_outcome = inventory.occurrences[2].outcome
    assert isinstance(song_outcome, AudioFileObservation)
    assert song_outcome.metadata_entries is not None
    assert AudioFileMetadataEntry("TITLE", "Blackbird") in song_outcome.metadata_entries

    assert len(discovery_inventory.errors) == 1
    assert len(inventory.discovery_errors) == 1
    discovered_diagnostic = discovery_inventory.errors[0]
    retained_diagnostic = inventory.discovery_errors[0]
    assert discovered_diagnostic.path == broken_link
    assert retained_diagnostic.path == broken_link
    assert retained_diagnostic.error is discovered_diagnostic.error
