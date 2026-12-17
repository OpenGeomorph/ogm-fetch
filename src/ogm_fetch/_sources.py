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
class Band:
    """What an asset holds, for describing it as a layer of a cube.

    Attributes:
        long_name: What the decoded values are, for people.
        units: Units of the decoded values as a UDUNITS string, ``"1"`` for reflectance.
        instrument: The sensor that recorded the asset.
        band: The name of the band in the catalogue, or ``None`` if it has none.
        wavelength: Central wavelength in nm, or ``None`` if the asset is not a band of light.
        bandwidth: Full width at half maximum in nm.
        classes: For an asset of classes, the name of each class by its value; empty otherwise.
        nearest: Whether the asset holds codes rather than measurements, such as classes or bit
            flags, and so must be resampled with ``nearest``.
    """

    long_name: str
    units: str
    instrument: str
    band: str | None = None
    wavelength: float | None = None
    bandwidth: float | None = None
    classes: Mapping[int, str] = field(default_factory=dict)
    nearest: bool = False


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
        prefix: What the names of its layers in a cube start with, such as ``"s2"`` in
            ``"s2_B04"``.
        bands: What each asset that can be downloaded holds, by the key of the asset.
        decoding: How the numbers of an asset of an item are decoded, for items that do not state
            it in ``raster:bands``.
    """

    name: str
    catalogue: str
    collection: str
    query: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    prefix: str = ""
    bands: Mapping[str, Band] = field(default_factory=dict)
    decoding: Callable[[Item, str], Decoding] = lambda item, asset: Decoding()

    @property
    def assets(self) -> frozenset[str]:
        """The keys of the assets that can be downloaded."""
        return frozenset(self.bands)


def _reflectance(
    sensor: str, instrument: str, band: str, name: str, wavelength: float, bandwidth: float
) -> Band:
    return Band(
        long_name=f"{sensor} {instrument} {name} surface reflectance",
        units="1",
        instrument=instrument,
        band=band,
        wavelength=wavelength,
        bandwidth=bandwidth,
    )


# Central wavelength and full width at half maximum in nm, as Planetary Computer states them in
# eo:bands of the collection (Sentinel-2) or of the items (Landsat 8 and 9).
_S2_WAVELENGTHS: Final = {
    "B01": (443.0, 27.0),
    "B02": (490.0, 98.0),
    "B03": (560.0, 45.0),
    "B04": (665.0, 38.0),
    "B05": (704.0, 19.0),
    "B06": (740.0, 18.0),
    "B07": (783.0, 28.0),
    "B08": (842.0, 145.0),
    "B8A": (865.0, 33.0),
    "B09": (945.0, 26.0),
    "B11": (1610.0, 143.0),
    "B12": (2190.0, 242.0),
}
_LANDSAT_WAVELENGTHS: Final = {
    "coastal": ("OLI_B1", 440.0, 20.0),
    "blue": ("OLI_B2", 480.0, 60.0),
    "green": ("OLI_B3", 560.0, 60.0),
    "red": ("OLI_B4", 650.0, 40.0),
    "nir08": ("OLI_B5", 870.0, 30.0),
    "swir16": ("OLI_B6", 1610.0, 90.0),
    "swir22": ("OLI_B7", 2200.0, 190.0),
}
# The classes of the scene classification, as in Table 3 of the Sentinel-2 processing page of
# ESA's SentiWiki. 0 is no data and decoded as missing. Class 2 was called DARK_FEATURES before
# processing baseline 05.11.
_S2_SCENE_CLASSES: Final = {
    1: "saturated_or_defective",
    2: "cast_shadows",
    3: "cloud_shadows",
    4: "vegetation",
    5: "not_vegetated",
    6: "water",
    7: "unclassified",
    8: "cloud_medium_probability",
    9: "cloud_high_probability",
    10: "thin_cirrus",
    11: "snow_or_ice",
}

_S2_BANDS: Final = {
    **{
        key: _reflectance("Sentinel-2", "MSI", key, key, wavelength, bandwidth)
        for key, (wavelength, bandwidth) in _S2_WAVELENGTHS.items()
    },
    "SCL": Band(
        long_name="Sentinel-2 scene classification",
        units="1",
        instrument="MSI",
        band="SCL",
        classes=_S2_SCENE_CLASSES,
        nearest=True,
    ),
}
_LANDSAT_BANDS: Final = {
    **{
        key: _reflectance("Landsat", "OLI", band, key, wavelength, bandwidth)
        for key, (band, wavelength, bandwidth) in _LANDSAT_WAVELENGTHS.items()
    },
    "lwir11": Band(
        long_name="Landsat TIRS band 10 surface temperature",
        units="K",
        instrument="TIRS",
        band="TIRS_B10",
        wavelength=10900.0,
        bandwidth=590.0,
    ),
    # Bit flags, which LayerInfo cannot describe: it knows classes, not bit masks.
    "qa_pixel": Band(
        long_name="Landsat pixel quality bit flags", units="1", instrument="OLI", nearest=True
    ),
}

# Sentinel-2 L2A stores reflectance as whole numbers. From processing baseline 04.00, which ESA
# introduced on 2022-01-25, 1000 is added to every number so that dark pixels are not cut at 0.
_S2_SPECTRAL: Final = frozenset(_S2_WAVELENGTHS)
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


# The scale and offset USGS gives for Collection 2 Level-2 products, which the items on Planetary
# Computer also state. In qa_pixel, bit 0 marks fill, so a pixel without data is 1, not 0.
_LANDSAT_SPECTRAL: Final = frozenset(_LANDSAT_WAVELENGTHS)


def _landsat(_item: Item, asset: str) -> Decoding:
    if asset in _LANDSAT_SPECTRAL:
        return Decoding(scale=2.75e-5, offset=-0.2, nodata=0)
    if asset == "lwir11":
        return Decoding(scale=0.00341802, offset=149.0, nodata=0)
    return Decoding(nodata=1)


SOURCES: Final[Mapping[str, Source]] = MappingProxyType(
    {
        source.name: source
        for source in (
            Source(
                "sentinel-2-l2a",
                PLANETARY_COMPUTER,
                "sentinel-2-l2a",
                prefix="s2",
                bands=MappingProxyType(_S2_BANDS),
                decoding=_sentinel_2,
            ),
            # The collection also holds Landsat 4, 5 and 7, whose assets differ.
            Source(
                "landsat-c2-l2",
                PLANETARY_COMPUTER,
                "landsat-c2-l2",
                {"platform": {"in": ["landsat-8", "landsat-9"]}},
                prefix="landsat",
                bands=MappingProxyType(_LANDSAT_BANDS),
                decoding=_landsat,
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
