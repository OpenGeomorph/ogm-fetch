"""The sources ogm-fetch knows: where each product is catalogued and how to read its assets."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final

from pystac import Item

from ogm_fetch._stac import PLANETARY_COMPUTER


@dataclass(frozen=True)
class Decoding:
    """How the stored numbers of an asset become physical values: ``stored * scale + offset``.

    Attributes:
        scale: The factor, 1 if the numbers need none.
        offset: The value added after scaling.
        nodata: The stored number that marks a missing value, or ``None`` if there is none.
    """

    scale: float = 1.0
    offset: float = 0.0
    nodata: float | None = None


@dataclass(frozen=True)
class Source:
    """A product in a STAC catalogue.

    Attributes:
        name: The name callers use, the same that goes into ``LayerInfo.source``.
        catalogue: The landing page of the STAC API that holds the product.
        collection: The collection of the product in that catalogue.
        query: Conditions every item must meet, in the STAC query extension. They are applied by
            the catalogue, so items that do not belong to the product never count towards a
            limit.
        assets: The keys of the assets that can be downloaded.
        decoding: How the numbers of an asset of an item are decoded, for items that do not state
            it in ``raster:bands``.
    """

    name: str
    catalogue: str
    collection: str
    query: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    assets: frozenset[str] = frozenset()
    decoding: Callable[[Item, str], Decoding] = lambda item, asset: Decoding()


# Sentinel-2 L2A stores reflectance as whole numbers. From processing baseline 04.00, which ESA
# introduced on 2022-01-25, 1000 is added to every number so that dark pixels are not cut at 0.
_S2_SPECTRAL: Final = frozenset(
    {"B01", "B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B09", "B11", "B12"}
)
_S2_OFFSET_BASELINE: Final = (4, 0)
_S2_OFFSET_SINCE: Final = datetime(2022, 1, 25, tzinfo=UTC)


def _sentinel_2(item: Item, asset: str) -> Decoding:
    if asset not in _S2_SPECTRAL:
        return Decoding(nodata=0)
    offset = -0.1 if _s2_has_offset(item) else 0.0
    return Decoding(scale=1e-4, offset=offset, nodata=0)


def _s2_has_offset(item: Item) -> bool:
    """Whether the numbers of ``item`` carry the offset of processing baseline 04.00."""
    baseline = item.properties.get("s2:processing_baseline")
    if isinstance(baseline, str):
        major, _, minor = baseline.partition(".")
        if major.isdigit() and minor.isdigit():
            return (int(major), int(minor)) >= _S2_OFFSET_BASELINE
    # Without a readable baseline, the date decides.
    time = item.datetime or item.common_metadata.start_datetime
    return time is not None and time >= _S2_OFFSET_SINCE


SOURCES: Final[Mapping[str, Source]] = MappingProxyType(
    {
        source.name: source
        for source in (
            Source(
                "sentinel-2-l2a",
                PLANETARY_COMPUTER,
                "sentinel-2-l2a",
                assets=_S2_SPECTRAL | {"SCL"},
                decoding=_sentinel_2,
            ),
            # The collection also holds Landsat 4, 5 and 7, whose assets differ. Its items state
            # scale, offset and nodata in raster:bands.
            Source(
                "landsat-c2-l2",
                PLANETARY_COMPUTER,
                "landsat-c2-l2",
                {"platform": {"in": ["landsat-8", "landsat-9"]}},
                assets=frozenset(
                    {"coastal", "blue", "green", "red", "nir08", "swir16", "swir22", "lwir11"}
                    | {"qa_pixel"}
                ),
            ),
        )
    }
)


def source(name: str) -> Source:
    """The source called ``name``.

    Raises:
        ValueError: If ogm-fetch knows no source of that name.
    """
    try:
        return SOURCES[name]
    except KeyError:
        known = ", ".join(sorted(SOURCES))
        raise ValueError(f"unknown source {name!r}; ogm-fetch knows {known}") from None


def decoding(item: Item, asset: str, product: Source) -> Decoding:
    """How the numbers of ``asset`` of ``item`` are decoded.

    What the item states in ``raster:bands`` comes first; the rule of the source fills in what it
    leaves out.
    """
    rule = product.decoding(item, asset)
    bands = item.assets[asset].extra_fields.get("raster:bands")
    stated = bands[0] if isinstance(bands, list) and bands and isinstance(bands[0], dict) else {}
    return Decoding(
        scale=_number(stated.get("scale"), rule.scale),
        offset=_number(stated.get("offset"), rule.offset),
        nodata=_number(stated.get("nodata"), rule.nodata),
    )


def _number[T: float | None](value: object, default: T) -> float | T:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return default
