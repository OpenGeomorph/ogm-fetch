"""The sources ogm-fetch knows: where each product is catalogued and how to find it there."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from ogm_fetch._stac import PLANETARY_COMPUTER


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
    """

    name: str
    catalogue: str
    collection: str
    query: Mapping[str, Mapping[str, object]] = field(default_factory=dict)


SOURCES: Final[Mapping[str, Source]] = MappingProxyType(
    {
        source.name: source
        for source in (
            Source("sentinel-2-l2a", PLANETARY_COMPUTER, "sentinel-2-l2a"),
            # The collection also holds Landsat 4, 5 and 7, whose assets differ.
            Source(
                "landsat-c2-l2",
                PLANETARY_COMPUTER,
                "landsat-c2-l2",
                {"platform": {"in": ["landsat-8", "landsat-9"]}},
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
