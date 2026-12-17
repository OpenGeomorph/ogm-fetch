"""Building a cube for a grid in one call: search, select, download and write."""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from ogm_cube import RESAMPLING, CubeWriter, Grid, OptionalLayerFields

from ogm_fetch._download import AssetFailure, Download, _check_assets, download
from ogm_fetch._search import search
from ogm_fetch._select import Acquisition, select
from ogm_fetch._sources import Band
from ogm_fetch._sources import source as _source

# How many acquisitions of a source are downloaded before giving up. Failures that repeat on
# every acquisition, such as a network outage, should not cost a download of every overpass.
_TRIES: Final = 3


@dataclass(frozen=True)
class Build:
    """A cube written by :func:`build_cube`.

    Attributes:
        path: Where the cube was written.
        acquisitions: For each source, the acquisition its layers come from. Its ``coverage``
            tells how much of the grid has data.
        layers: For each source, the names of its layers in the cube, in the order of its assets.
    """

    path: Path
    acquisitions: Mapping[str, Acquisition]
    layers: Mapping[str, tuple[str, ...]]


class BuildError(Exception):
    """No acquisition of a source could be used for the cube.

    Attributes:
        source: The name of the source.
        failures: The assets that could not be downloaded, of every acquisition that was tried.
    """

    def __init__(self, source: str, message: str, failures: Sequence[AssetFailure] = ()) -> None:
        super().__init__(message)
        self.source = source
        self.failures = tuple(failures)


def build_cube(
    grid: Grid,
    period: str,
    assets: Mapping[str, Sequence[str]],
    out: str | os.PathLike[str],
    cache_dir: str | os.PathLike[str],
    *,
    max_cloud_cover: float | None = None,
    near: datetime | None = None,
    exclude: Collection[str] = (),
    resampling: str = "bilinear",
    workers: int = 4,
) -> Build:
    """Build a cube on ``grid`` from the best acquisition of each source in ``period``.

    For each source, its candidates are searched and ranked with :func:`select`, and acquisitions
    are downloaded in that order until one has every asset complete, at most 3 of them. Each
    asset becomes a layer named by the prefix of the source and the key of the asset, such as
    ``s2_B04`` or ``landsat_red``, described from a fixed table of the source: long name, units,
    band, wavelength, instrument, and the platform and time of the acquisition. Classes and bit
    flags, such as ``SCL`` and ``qa_pixel``, are always resampled with ``nearest``.

    Where the chosen acquisition does not cover the grid, the layers have no data; ``coverage``
    of the acquisition tells how much of the grid they cover.

    Args:
        grid: The grid of the cube.
        period: A time or an interval in RFC 3339, as for :func:`search`.
        assets: For each source, the keys of the assets to put in the cube, such as
            ``{"sentinel-2-l2a": ["B04", "B08", "SCL"]}``. Layers follow this order.
        out: The path of the cube. An existing file there is replaced once the cube is complete.
        cache_dir: The folder of the download cache, as for :func:`download`.
        max_cloud_cover: The most cloud cover in percent an item may have, as for :func:`search`.
        near: A time to stay close to, as for :func:`select`.
        exclude: IDs of items to leave out, as for :func:`select`.
        resampling: How measurements are brought onto the grid, one of ``ogm_cube.RESAMPLING``.
        workers: How many files are downloaded at the same time.

    Returns:
        The path of the cube, and per source the acquisition and the names of its layers.

    Raises:
        ValueError: If ``assets`` is empty, names an unknown source or an asset a source does not
            offer, if ``near`` has no time zone, or if ``resampling`` or ``workers`` is invalid.
            This is checked before anything is searched.
        BuildError: If no acquisition of a source covers the grid, or none of those tried could
            be downloaded completely. No cube is written then.
    """
    _check_request(assets, near, resampling, workers)
    chosen = {
        name: _acquire(
            grid,
            period,
            name,
            keys,
            cache_dir,
            max_cloud_cover=max_cloud_cover,
            near=near,
            exclude=exclude,
            workers=workers,
        )
        for name, keys in assets.items()
    }
    with CubeWriter(out, grid) as cube:
        layers = {name: _write(cube, result, resampling) for name, result in chosen.items()}
    return Build(
        path=Path(out),
        acquisitions={name: result.acquisition for name, result in chosen.items()},
        layers=layers,
    )


def _check_request(
    assets: Mapping[str, Sequence[str]], near: datetime | None, resampling: str, workers: int
) -> None:
    if not assets:
        raise ValueError("assets must name at least one source")
    for name, keys in assets.items():
        _check_assets(keys, _source(name))
    # select checks this too, but only after the first source has been searched.
    if near is not None and near.utcoffset() is None:
        raise ValueError(f"near must have a time zone, got {near.isoformat()}")
    if resampling not in RESAMPLING:
        known = ", ".join(sorted(RESAMPLING))
        raise ValueError(f"unknown resampling {resampling!r}; ogm-cube knows {known}")
    if workers < 1:
        raise ValueError(f"workers must be at least 1, got {workers}")


def _acquire(
    grid: Grid,
    period: str,
    name: str,
    keys: Sequence[str],
    cache_dir: str | os.PathLike[str],
    *,
    max_cloud_cover: float | None,
    near: datetime | None,
    exclude: Collection[str],
    workers: int,
) -> Download:
    """The download of the first acquisition of ``name`` that has every asset complete."""
    candidates = search(grid, period, name, max_cloud_cover=max_cloud_cover)
    acquisitions = select(candidates, grid, near=near, exclude=exclude)
    if not acquisitions:
        raise BuildError(name, f"no acquisition of {name} covers the grid in {period}")
    failures: list[AssetFailure] = []
    tried = acquisitions[:_TRIES]
    for acquisition in tried:
        result = download(acquisition, grid, keys, cache_dir, workers=workers)
        # An asset without files has no raster that reaches the grid, although the footprints
        # of the items do.
        if result.complete and all(result.files[key] for key in keys):
            return result
        failures.extend(result.failures)
    raise BuildError(
        name,
        f"none of the {len(tried)} best acquisitions of {name} could be downloaded completely",
        failures,
    )


def _write(cube: CubeWriter, result: Download, resampling: str) -> tuple[str, ...]:
    """Write every asset of ``result`` as a layer of ``cube``; the names of the layers."""
    acquisition = result.acquisition
    product = _source(acquisition.source)
    names = []
    for key, paths in result.files.items():
        band = product.bands[key]
        name = f"{product.prefix}_{key}"
        cube.add_layer_from_rasters(
            name,
            paths,
            long_name=band.long_name,
            units=band.units,
            source=product.name,
            resampling="nearest" if band.nearest else resampling,
            **_optional(band, acquisition),
        )
        names.append(name)
    return tuple(names)


def _optional(band: Band, acquisition: Acquisition) -> OptionalLayerFields:
    """The optional fields of the layer of ``band`` from ``acquisition``."""
    fields: OptionalLayerFields = {
        "instrument": band.instrument,
        "acquisition_time": acquisition.start.isoformat(),
    }
    if acquisition.end != acquisition.start:
        fields["acquisition_end"] = acquisition.end.isoformat()
    if acquisition.platform is not None:
        fields["platform"] = acquisition.platform
    if band.band is not None:
        fields["band"] = band.band
    if band.wavelength is not None:
        fields["wavelength"] = band.wavelength
    if band.bandwidth is not None:
        fields["bandwidth"] = band.bandwidth
    if band.classes:
        fields["flag_values"] = tuple(float(value) for value in band.classes)
        fields["flag_meanings"] = tuple(band.classes.values())
    return fields
