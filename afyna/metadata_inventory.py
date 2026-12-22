# SPDX-License-Identifier: MPL-2.0

"""Observe metadata for a captured file-discovery baseline without rediscovery."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .audio.file_formats.flac.metadata import observe_flac_metadata
from .audio.observation import AudioFileObservation, AudioFileObservationFailure
from .discovery import FileDiscoveryInventory


@dataclass(frozen=True)
class DiscoveryDiagnostic:
    """A discovery diagnostic with path and exception bindings."""

    path: Path
    error: OSError


@dataclass(frozen=True)
class MetadataObservationOccurrence:
    """One baseline file occurrence and its optional observation outcome.

    ``outcome`` is ``None`` when the observed pathname was not selected for
    observation.
    """

    path: Path
    outcome: AudioFileObservation | AudioFileObservationFailure | None


@dataclass(frozen=True)
class MetadataObservationInventory:
    """Historical metadata evidence for a captured discovery baseline.

    Preserves occurrence order and multiplicity. Discovery diagnostics
    are retained separately from observation failures.
    """

    occurrences: tuple[MetadataObservationOccurrence, ...]
    discovery_errors: tuple[DiscoveryDiagnostic, ...]


@dataclass(frozen=True)
class MetadataInventoryProgress:
    """Completed and total occurrence counts for the captured baseline."""

    processed_occurrences: int
    total_occurrences: int


def _has_flac_suffix(path: Path) -> bool:
    return path.suffix.lower() == ".flac"


def observe_metadata_inventory(
    discovery_inventory: FileDiscoveryInventory,
    *,
    flac_observer: Callable[
        [Path], AudioFileObservation | AudioFileObservationFailure
    ] = observe_flac_metadata,
    on_progress: Callable[[MetadataInventoryProgress], None] | None = None,
) -> MetadataObservationInventory:
    """Observe FLAC metadata over an independently captured discovery baseline.

    Select occurrences by case-insensitive pathname suffix, passing each
    original Path to flac_observer in baseline order.

    Retain returned successes and failures unchanged. Reject None observer
    results. Raised exceptions propagate.

    If supplied, on_progress runs synchronously after baseline capture with
    zero completed, then after each retained occurrence, including returned
    failures and unattempted paths. The total stays fixed. Callback returns
    are ignored; exceptions and interruptions propagate and stop processing.
    The final count precedes construction and return of the inventory.
    """

    baseline_paths = tuple(discovery_inventory.files)
    discovery_errors = tuple(
        DiscoveryDiagnostic(path=error.path, error=error.error)
        for error in discovery_inventory.errors
    )

    total_occurrences = len(baseline_paths)
    if on_progress is not None:
        on_progress(MetadataInventoryProgress(0, total_occurrences))

    occurrences = []
    for path in baseline_paths:
        outcome = None
        if _has_flac_suffix(path):
            outcome = flac_observer(path)
            if outcome is None:
                raise TypeError("flac_observer must not return None")
        occurrences.append(MetadataObservationOccurrence(path=path, outcome=outcome))
        if on_progress is not None:
            on_progress(MetadataInventoryProgress(len(occurrences), total_occurrences))

    return MetadataObservationInventory(
        occurrences=tuple(occurrences),
        discovery_errors=discovery_errors,
    )
