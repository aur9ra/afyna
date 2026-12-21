# SPDX-License-Identifier: MPL-2.0

"""Vorbis-comment inventory grouping composition tests."""

from pathlib import Path

from afyna import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AudioFileMetadataEntry,
    AudioFileObservation,
    AudioFileObservationFailure,
    DiscoveryDiagnostic,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
)
from afyna.inventory_grouping import (
    propose_album_groupings_from_vorbis_comment_inventory,
)


def test_mixed_inventory_composes_grouping_and_retains_evidence():
    failure_error = OSError("injected observation failure")
    failure_path = Path("failed.flac")
    unattempted_path = Path("notes.txt")
    red_path = Path("recording.ogg")
    untitled_path = Path("no-comment-block")
    unresolved_path = Path("solo.audio")
    diagnostic_path = Path("blocked")
    diagnostic_error = PermissionError("injected discovery failure")

    red_observation = AudioFileObservation(
        red_path,
        (
            AudioFileMetadataEntry("ALBUM", "Red"),
            AudioFileMetadataEntry("ALBUMARTIST", "King Crimson"),
        ),
    )
    untitled_observation = AudioFileObservation(untitled_path, None)
    unresolved_observation = AudioFileObservation(
        unresolved_path, (AudioFileMetadataEntry("ALBUM", "Unresolved"),)
    )
    failure_outcome = AudioFileObservationFailure(failure_path, failure_error)
    diagnostic = DiscoveryDiagnostic(diagnostic_path, diagnostic_error)
    inventory = MetadataObservationInventory(
        occurrences=(
            MetadataObservationOccurrence(failure_path, failure_outcome),
            MetadataObservationOccurrence(red_path, red_observation),
            MetadataObservationOccurrence(unattempted_path, None),
            MetadataObservationOccurrence(untitled_path, untitled_observation),
            MetadataObservationOccurrence(unresolved_path, unresolved_observation),
        ),
        discovery_errors=(diagnostic,),
    )

    result = propose_album_groupings_from_vorbis_comment_inventory(inventory)

    assert result.inventory is inventory
    (diagnostic_retained,) = result.inventory.discovery_errors
    assert diagnostic_retained is diagnostic

    grouping = result.grouping_result
    red_outcome, unresolved_outcome = grouping.candidate_outcomes
    assert isinstance(red_outcome, AlbumArtistCreditSetGroupingProposal)
    assert red_outcome.candidate.album_title == "Red"
    assert red_outcome.stated_album_artist_credits == frozenset({"King Crimson"})
    (red_characterization,) = red_outcome.candidate.characterizations
    assert red_characterization.observation is red_observation

    assert isinstance(unresolved_outcome, AlbumCandidateWithoutProposal)
    assert unresolved_outcome.candidate.album_title == "Unresolved"
    (unresolved_characterization,) = unresolved_outcome.candidate.characterizations
    assert unresolved_characterization.observation is unresolved_observation

    (unplaced,) = grouping.unplaced
    assert unplaced.observation is untitled_observation
    assert unplaced.album_title.matching_entries == ()


def test_candidate_and_member_order_follow_first_contribution():
    red_king_crimson = AudioFileObservation(
        Path("red-king-crimson.ogg"),
        (
            AudioFileMetadataEntry("ALBUM", "Red"),
            AudioFileMetadataEntry("ARTIST", "King Crimson"),
        ),
    )
    blue_joni_mitchell = AudioFileObservation(
        Path("blue-joni-mitchell.ogg"),
        (
            AudioFileMetadataEntry("ALBUM", "Blue"),
            AudioFileMetadataEntry("ARTIST", "Joni Mitchell"),
        ),
    )
    red_queen_crimson = AudioFileObservation(
        Path("red-queen-crimson.ogg"),
        (
            AudioFileMetadataEntry("ALBUM", "Red"),
            AudioFileMetadataEntry("ARTIST", "Queen Crimson"),  # lol
        ),
    )
    # stream starts and ends with Red, so reversing it preserves candidate
    # order while reversing Red's members and failing the member-order assertion
    inventory = MetadataObservationInventory(
        occurrences=(
            MetadataObservationOccurrence(red_king_crimson.path, red_king_crimson),
            MetadataObservationOccurrence(blue_joni_mitchell.path, blue_joni_mitchell),
            MetadataObservationOccurrence(red_queen_crimson.path, red_queen_crimson),
        ),
        discovery_errors=(),
    )

    result = propose_album_groupings_from_vorbis_comment_inventory(inventory)

    outcomes = result.grouping_result.candidate_outcomes
    red_outcome, blue_outcome = outcomes
    # Red is contributed first but sorts after Blue, failing the candidate-order
    # assertion if titles are sorted before formation
    assert [outcome.candidate.album_title for outcome in outcomes] == [
        "Red",
        "Blue",
    ]
    first_member, second_member = red_outcome.candidate.characterizations
    assert first_member.observation is red_king_crimson
    assert second_member.observation is red_queen_crimson
    (blue_member,) = blue_outcome.candidate.characterizations
    assert blue_member.observation is blue_joni_mitchell


def test_multiple_positions_and_value_equal_observations_keep_identity():
    reused_observation = AudioFileObservation(
        Path("repeated.ogg"),
        (
            AudioFileMetadataEntry("ALBUM", "Red"),
            AudioFileMetadataEntry("ALBUMARTIST", "King Crimson"),
        ),
    )
    equal_observation = AudioFileObservation(
        Path("repeated.ogg"),
        (
            AudioFileMetadataEntry("ALBUM", "Red"),
            AudioFileMetadataEntry("ALBUMARTIST", "King Crimson"),
        ),
    )
    # equality alone cannot distinguish these separately constructed observations
    assert reused_observation == equal_observation
    assert reused_observation is not equal_observation

    # repeating one reference exposes deduplication or characterization reuse
    inventory = MetadataObservationInventory(
        occurrences=(
            MetadataObservationOccurrence(reused_observation.path, reused_observation),
            MetadataObservationOccurrence(reused_observation.path, reused_observation),
            MetadataObservationOccurrence(equal_observation.path, equal_observation),
        ),
        discovery_errors=(),
    )

    result = propose_album_groupings_from_vorbis_comment_inventory(inventory)

    (outcome,) = result.grouping_result.candidate_outcomes
    assert outcome.candidate.album_title == "Red"
    first_member, second_member, third_member = outcome.candidate.characterizations
    assert first_member.observation is reused_observation
    assert second_member.observation is reused_observation
    assert third_member.observation is equal_observation
    assert first_member is not second_member


def test_empty_inventory_returns_identity_with_no_grouping_evidence():
    inventory = MetadataObservationInventory(occurrences=(), discovery_errors=())

    result = propose_album_groupings_from_vorbis_comment_inventory(inventory)

    assert result.inventory is inventory
    assert result.grouping_result.candidate_outcomes == ()
    assert result.grouping_result.unplaced == ()
