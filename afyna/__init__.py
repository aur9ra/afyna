# SPDX-License-Identifier: MPL-2.0

"""Read-only file discovery and metadata observation for afyna."""

from .album_candidates import (
    ExactTitleAlbumCandidate,
    ExactTitleAlbumCandidateFormationResult,
    form_exact_title_album_candidates,
)
from .album_grouping_proposals import (
    AlbumArtistCreditSetGroupingProposal,
    AlbumCandidateWithoutProposal,
    AlbumGroupingProposalResult,
    TrackArtistCreditGroupingProposal,
    propose_album_groupings,
    propose_grouping_from_uniform_album_artist_credit_set,
    propose_grouping_from_uniform_track_artist_credit,
)
from .audio.file_formats.flac.metadata import observe_flac_metadata
from .audio.observation import (
    AudioFileMetadataEntry,
    AudioFileObservation,
    AudioFileObservationFailure,
)
from .discovery import (
    DiscoveryError,
    FileDiscoveryInventory,
    FileDiscoveryProgress,
    discover_files,
)
from .metadata_inventory import (
    DiscoveryDiagnostic,
    MetadataInventoryProgress,
    MetadataObservationInventory,
    MetadataObservationOccurrence,
    observe_metadata_inventory,
)

__all__ = [
    "AlbumArtistCreditSetGroupingProposal",
    "AlbumCandidateWithoutProposal",
    "AlbumGroupingProposalResult",
    "AudioFileMetadataEntry",
    "AudioFileObservation",
    "AudioFileObservationFailure",
    "DiscoveryDiagnostic",
    "DiscoveryError",
    "ExactTitleAlbumCandidate",
    "ExactTitleAlbumCandidateFormationResult",
    "FileDiscoveryInventory",
    "FileDiscoveryProgress",
    "MetadataInventoryProgress",
    "MetadataObservationInventory",
    "MetadataObservationOccurrence",
    "TrackArtistCreditGroupingProposal",
    "discover_files",
    "form_exact_title_album_candidates",
    "observe_flac_metadata",
    "observe_metadata_inventory",
    "propose_album_groupings",
    "propose_grouping_from_uniform_album_artist_credit_set",
    "propose_grouping_from_uniform_track_artist_credit",
]
