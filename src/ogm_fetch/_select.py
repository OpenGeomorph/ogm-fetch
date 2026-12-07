"""Choosing among the candidates of a search, from their metadata alone."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import shapely
from ogm_cube import Grid
from pyproj import Transformer
from shapely.geometry import box, shape
from shapely.geometry.base import BaseGeometry

from ogm_fetch._search import Candidate
from ogm_fetch._sources import source as _source

# Item geometries are in WGS84 degrees. Their edges are cut into pieces of at most this many
# degrees, about a kilometre, before they are transformed, so that a straight edge in degrees
# becomes the curve it is on the grid.
_SEGMENT_DEGREES = 0.01


@dataclass(frozen=True)
class Acquisition:
    """Candidates of one source taken on one overpass, together with how well they fit a grid.

    Attributes:
        source: The name of the source.
        platform: The satellite, or ``None`` if the catalogue does not say.
        day: The day of the overpass, in UTC.
        candidates: The items of the overpass, ordered by time and then by ID.
        coverage: The share of the grid that the items cover together, from 0 to 1.
        cloud_cover: The cloud cover of the items in percent as the catalogue states it, averaged
            with the part of the grid each item covers as weight; ``None`` if an item states
            none. It is not the cloud cover over the grid.
    """

    source: str
    platform: str | None
    day: date
    candidates: tuple[Candidate, ...]
    coverage: float
    cloud_cover: float | None

    @property
    def start(self) -> datetime:
        """When the first item was acquired."""
        return self.candidates[0].time

    @property
    def end(self) -> datetime:
        """When the last item was acquired."""
        return self.candidates[-1].time


def select(
    candidates: Iterable[Candidate],
    grid: Grid,
    *,
    prefer: Sequence[str] | None = None,
    near: datetime | None = None,
    exclude: Collection[str] = (),
) -> list[Acquisition]:
    """The acquisitions among ``candidates`` that cover part of ``grid``, best first.

    Candidates of the same source and platform taken on the same day in UTC form one
    acquisition, such as the tiles of one Sentinel-2 overpass. Acquisitions are ranked by:

    1. the order of their source in ``prefer``,
    2. the share of the grid they cover, in whole percent,
    3. their cloud cover as the catalogue states it, those without one last,
    4. how far they lie from ``near``,
    5. the ID of their first item.

    The first acquisition is the choice; the others are fallbacks, in case it cannot be read or
    turns out to be unusable.

    Args:
        candidates: The candidates of one or more searches.
        grid: The grid the candidates were searched for.
        prefer: The sources to choose from, most preferred first. Candidates of other sources
            are left out. If not given, every source is equal.
        near: A time to stay close to. Acquisitions are compared by when they began.
        exclude: IDs of items to leave out, for example items that could not be read.

    Returns:
        The acquisitions that cover at least part of the grid, best first.

    Raises:
        ValueError: If ``prefer`` names a source that ogm-fetch does not know or names one twice,
            or if ``near`` has no time zone.
    """
    rank = _source_ranks(prefer)
    if near is not None and near.utcoffset() is None:
        raise ValueError(f"near must have a time zone, got {near.isoformat()}")
    kept = [
        candidate
        for candidate in candidates
        if candidate.id not in exclude and (rank is None or candidate.source in rank)
    ]
    footprint = _Footprint(grid)
    found = [footprint.acquisition(group) for group in _overpasses(kept)]
    covering = [acquisition for acquisition in found if acquisition.coverage > 0]

    def key(acquisition: Acquisition) -> tuple[int, int, bool, float, timedelta, str]:
        cloud = acquisition.cloud_cover
        return (
            rank[acquisition.source] if rank is not None else 0,
            -round(acquisition.coverage * 100),
            cloud is None,
            cloud if cloud is not None else 0.0,
            abs(acquisition.start - near) if near is not None else timedelta(0),
            acquisition.candidates[0].id,
        )

    return sorted(covering, key=key)


def _source_ranks(prefer: Sequence[str] | None) -> dict[str, int] | None:
    """The position of each preferred source, after checking that every name is known."""
    if prefer is None:
        return None
    for name in prefer:
        _source(name)
    if len(set(prefer)) != len(prefer):
        raise ValueError(f"prefer names a source more than once: {list(prefer)}")
    return {name: position for position, name in enumerate(prefer)}


def _overpasses(candidates: Iterable[Candidate]) -> list[list[Candidate]]:
    """The candidates grouped by source, platform and day in UTC, each group by time and ID."""
    groups: defaultdict[tuple[str, str | None, date], list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        day = candidate.time.astimezone(UTC).date()
        groups[(candidate.source, candidate.platform, day)].append(candidate)
    return [sorted(group, key=lambda c: (c.time, c.id)) for group in groups.values()]


class _Footprint:
    """The area of a grid, for measuring how much of it item geometries cover."""

    def __init__(self, grid: Grid) -> None:
        self._area = box(*grid.bounds)
        transformer = Transformer.from_crs("EPSG:4326", grid.crs, always_xy=True)
        self._to_grid = transformer.transform

    def acquisition(self, group: list[Candidate]) -> Acquisition:
        parts = [self._part(candidate) for candidate in group]
        weights = [part.area for part in parts]
        first = group[0]
        return Acquisition(
            source=first.source,
            platform=first.platform,
            day=first.time.astimezone(UTC).date(),
            candidates=tuple(group),
            coverage=shapely.union_all(parts).area / self._area.area,
            cloud_cover=_weighted([c.cloud_cover for c in group], weights),
        )

    def _part(self, candidate: Candidate) -> BaseGeometry:
        """The part of the grid that ``candidate`` covers, in the CRS of the grid."""
        geometry = candidate.item.geometry
        if not geometry:
            return shapely.Polygon()
        degrees = shapely.segmentize(shapely.make_valid(shape(geometry)), _SEGMENT_DEGREES)
        # The stubs of types-shapely do not know the signature that interleaved=False expects.
        on_grid = shapely.transform(degrees, self._to_grid, interleaved=False)  # type: ignore[arg-type]
        return shapely.make_valid(on_grid).intersection(self._area)


def _weighted(values: Sequence[float | None], weights: Sequence[float]) -> float | None:
    """The mean of ``values`` with ``weights``; ``None`` if a value is missing or all weigh 0."""
    total = sum(weights)
    if total == 0 or any(value is None for value in values):
        return None
    return sum(v * w for v, w in zip(values, weights, strict=True) if v is not None) / total
