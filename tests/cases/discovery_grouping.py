# SPDX-License-Identifier: MPL-2.0

"""Integration from real discovery through metadata observation to grouping."""

import errno
import shutil
from pathlib import Path

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AudioFileObservation,
    discover_files,
    observe_metadata_inventory,
)
from afyna.inventory_grouping import (
    propose_album_groupings_from_vorbis_comment_inventory,
)

FIXTURE_AUDIO = Path(__file__).resolve().parents[1] / "fixtures" / "audio"


def test_real_discovery_grouping_retains_inventory_and_diagnostic(tmp_path):
    # tests/fixtures/SOURCES.md documents these distinct files sharing Fixture
    # Album One and Fixture Artist One, so different directories should group

    # tmp_path
    # - album-a
    # - - blackbird.flac
    # - album-b
    # - - flamenco-road.flac
    # - broken.flac
    # - missing.flac -> broken.flac

    first_directory = tmp_path / "album-a"
    second_directory = tmp_path / "album-b"
    first_directory.mkdir()
    second_directory.mkdir()
    blackbird_path = first_directory / "blackbird.flac"
    flamenco_path = second_directory / "flamenco-road.flac"
    shutil.copyfile(FIXTURE_AUDIO / "blackbird.flac", blackbird_path)
    shutil.copyfile(FIXTURE_AUDIO / "flamenco-road.flac", flamenco_path)
    broken_link = tmp_path / "broken.flac"
    broken_link.symlink_to(tmp_path / "missing.flac")

    discovery_inventory = discover_files(tmp_path)
    inventory = observe_metadata_inventory(discovery_inventory)
    result = propose_album_groupings_from_vorbis_comment_inventory(inventory)

    assert result.inventory is inventory
    assert [occurrence.path for occurrence in inventory.occurrences] == [
        blackbird_path,
        flamenco_path,
    ]
    blackbird_observation = inventory.occurrences[0].outcome
    flamenco_observation = inventory.occurrences[1].outcome
    assert isinstance(blackbird_observation, AudioFileObservation)
    assert isinstance(flamenco_observation, AudioFileObservation)

    (outcome,) = result.grouping_result.candidate_outcomes
    assert isinstance(outcome, AlbumArtistCreditSetGroupingProposal)
    assert outcome.stated_album_artist_credits == frozenset({"Fixture Artist One"})

    outcome_candidate = outcome.candidate
    assert outcome_candidate.album_title == "Fixture Album One"
    first_characterization, second_characterization = (
        outcome_candidate.characterizations
    )
    assert first_characterization.observation.path == blackbird_path
    assert second_characterization.observation.path == flamenco_path
    assert first_characterization.observation is blackbird_observation
    assert second_characterization.observation is flamenco_observation

    assert result.grouping_result.unplaced == ()
    (diagnostic,) = result.inventory.discovery_errors
    assert diagnostic.path == broken_link
    assert diagnostic.error.errno == errno.ENOENT
