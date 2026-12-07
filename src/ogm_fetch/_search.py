"""Finding what a source offers for a grid and a period."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from ogm_cube import Grid
from pystac import Item

from ogm_fetch import _stac
from ogm_fetch._sources import source as _source

_CLOUD_COVER = "eo:cloud_cover"


@dataclass(frozen=True)
class Candidate:
    """An item of a source that intersects the grid that was searched.

    Attributes:
        source: The name of the source, as given to :func:`search`.
        id: The ID of the item in its catalogue.
        time: When the item was acquired, in UTC.
        cloud_cover: The cloud cover of the whole item in percent, as the catalogue states it,
            or ``None`` if it states none. It is not the cloud cover over the grid.
        platform: The satellite, such as ``"Sentinel-2A"`` or ``"landsat-9"``, or ``None`` if the
            catalogue does not say.
        item: The STAC item, with its assets.
    """

    source: str
    id: str
    time: datetime
    cloud_cover: float | None
    platform: str | None
    item: Item


def search(
    grid: Grid, period: str, source: str, *, max_cloud_cover: float | None = None
) -> list[Candidate]:
    """The items of ``source`` that intersect ``grid`` and were acquired within ``period``.

    Args:
        grid: The grid to find data for. Its extent in WGS84 is searched, so an item can
            intersect that extent but miss the grid itself near its corners.
        period: A time or an interval in RFC 3339, such as ``"2024-06-01/2024-08-31"``; ``".."``
            leaves one end open.
        source: The name of a source, such as ``"sentinel-2-l2a"`` or ``"landsat-c2-l2"``.
        max_cloud_cover: The most cloud cover in percent an item may have, as the catalogue
            states it for the whole item; items without that statement are left out. If not
            given, items are found whatever their cloud cover.

    Returns:
        The candidates, ordered by acquisition time and then by ID, so that every run gives the
        same order.

    Raises:
        ValueError: If ``source`` is unknown or ``max_cloud_cover`` is not between 0 and 100.
        ogm_fetch.StacError: If the catalogue answers with an error.
        ogm_fetch.RetryError: If the catalogue kept failing with transient errors.
    """
    product = _source(source)
    query = dict(product.query)
    if max_cloud_cover is not None:
        if not 0 <= max_cloud_cover <= 100:
            raise ValueError(f"max_cloud_cover must be between 0 and 100, got {max_cloud_cover}")
        query[_CLOUD_COVER] = {"lte": max_cloud_cover}
    items = _stac.search(
        product.catalogue, [product.collection], grid.bbox_wgs84, period, query=query or None
    )
    found = [_candidate(source, item) for item in items]
    return sorted(found, key=lambda candidate: (candidate.time, candidate.id))


def _candidate(source: str, item: Item) -> Candidate:
    properties = item.properties
    cloud_cover = properties.get(_CLOUD_COVER)
    platform = properties.get("platform")
    return Candidate(
        source=source,
        id=item.id,
        time=_acquired(item),
        cloud_cover=_number(cloud_cover),
        platform=str(platform) if platform is not None else None,
        item=item,
    )


def _acquired(item: Item) -> datetime:
    """The acquisition time of ``item``; the start of its period if it has no single time."""
    time = item.datetime or item.common_metadata.start_datetime
    if time is None:
        raise ValueError(f"item {item.id} has neither datetime nor start_datetime")
    return time


def _number(value: object) -> float | None:
    """``value`` as a float if it is a finite number, otherwise ``None``."""
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None
