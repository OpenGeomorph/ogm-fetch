"""Reading the part of an acquisition that lies over a grid into a cache of local files."""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import rasterio
from ogm_cube import Grid
from rasterio.errors import RasterioIOError
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds

from ogm_fetch import _stac
from ogm_fetch._parallel import Done, run_each
from ogm_fetch._retry import RetryPolicy, failure_message, retry
from ogm_fetch._search import Candidate
from ogm_fetch._select import Acquisition
from ogm_fetch._sources import Decoding, Source, decoding
from ogm_fetch._sources import source as _source

# Pixels of the source added around the grid, so that a resampling kernel of ogm-cube finds its
# neighbours at the edge of the grid.
_MARGIN: Final = 3
# Points per edge when the grid extent is transformed into the CRS of an asset.
_DENSIFY: Final = 21
# Changing how files are cut or written changes this, so that old cache entries are not reused.
_LAYOUT: Final = 2
_READ_POLICY: RetryPolicy | str = "rasterio_io"
_GDAL_OPTIONS: Final = {
    # Opening a remote file would otherwise list its whole directory first.
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    # No .aux.xml beside a cache file: it would outlive a replaced file and describe the old one.
    "GDAL_PAM_ENABLED": "NO",
}


@dataclass(frozen=True)
class AssetFailure:
    """An asset of an item that could not be downloaded.

    Attributes:
        item: The ID of the item.
        asset: The key of the asset.
        message: What went wrong, with the errors that caused it.
    """

    item: str
    asset: str
    message: str


@dataclass(frozen=True)
class Download:
    """The files of an acquisition in the cache.

    Attributes:
        acquisition: The acquisition that was downloaded.
        files: For each asset, the files of its items in the order of the items. An item whose
            raster does not reach the grid has no file.
        failures: The assets of items that could not be downloaded.
    """

    acquisition: Acquisition
    files: Mapping[str, tuple[Path, ...]]
    failures: tuple[AssetFailure, ...]

    @property
    def complete(self) -> bool:
        """Whether every asset of every item was downloaded."""
        return not self.failures


@dataclass(frozen=True)
class _Job:
    candidate: Candidate
    asset: str


def download(
    acquisition: Acquisition,
    grid: Grid,
    assets: Sequence[str],
    cache_dir: str | os.PathLike[str],
    *,
    workers: int = 4,
) -> Download:
    """Download the part of ``acquisition`` that lies over ``grid`` into ``cache_dir``.

    For each item and asset, only the window over the grid is read, with a margin of a few pixels
    for resampling. It is written unchanged, in the CRS and resolution of the asset, as a GeoTIFF
    that records how its numbers are decoded: scale and offset from the item where it states
    them, otherwise from the rules of the source, such as the offset of Sentinel-2 from
    processing baseline 04.00. A file that is already in the cache is used again without network
    access.

    Args:
        acquisition: An acquisition from :func:`select`.
        grid: The grid the acquisition was selected for.
        assets: The keys of the assets to download, such as ``["B04", "B08", "SCL"]``.
        cache_dir: The folder of the cache. It is created if it does not exist.
        workers: How many files are downloaded at the same time.

    Returns:
        The files per asset and the assets that failed. A failure does not raise, so that the
        caller can take the next acquisition or exclude the item.

    Raises:
        ValueError: If ``assets`` is empty, names an asset twice or names one the source does not
            offer, or if ``workers`` is less than 1.
    """
    product = _source(acquisition.source)
    _check_assets(assets, product)
    folder = Path(cache_dir) / product.name
    key = _grid_key(grid)
    jobs = [_Job(c, asset) for c in acquisition.candidates for asset in assets]

    def fetch(job: _Job) -> Path | None:
        return _fetch(job, product, grid, folder, key)

    outcomes = run_each(
        jobs, fetch, workers=workers, label=f"download {product.name} {acquisition.day}"
    )
    files: dict[str, list[Path]] = {asset: [] for asset in assets}
    failures: list[AssetFailure] = []
    for outcome in outcomes:
        job = outcome.item
        if isinstance(outcome, Done):
            if outcome.value is not None:
                files[job.asset].append(outcome.value)
        else:
            failures.append(
                AssetFailure(job.candidate.id, job.asset, failure_message(outcome.error))
            )
    return Download(
        acquisition=acquisition,
        files={asset: tuple(paths) for asset, paths in files.items()},
        failures=tuple(failures),
    )


def _check_assets(assets: Sequence[str], product: Source) -> None:
    if isinstance(assets, str):
        raise ValueError(f"assets must be a list of asset keys, got the string {assets!r}")
    if not assets:
        raise ValueError("assets must name at least one asset")
    if len(set(assets)) != len(assets):
        raise ValueError(f"assets names an asset more than once: {list(assets)}")
    unknown = [asset for asset in assets if asset not in product.assets]
    if unknown:
        offered = ", ".join(sorted(product.assets))
        raise ValueError(
            f"{product.name} offers no asset {', '.join(unknown)}; it offers {offered}"
        )


def _grid_key(grid: Grid) -> str:
    """A short hash that names the cut of a file for ``grid``."""
    described = json.dumps(
        [_LAYOUT, _MARGIN, grid.crs.to_wkt(), list(grid.resolution), list(grid.bounds)]
    )
    return hashlib.sha256(described.encode()).hexdigest()[:16]


def _fetch(job: _Job, product: Source, grid: Grid, folder: Path, key: str) -> Path | None:
    """The cache file of one asset of one item, read from its href if it is not cached yet.

    ``None`` if the raster does not reach the grid. A marker file remembers that, so that the
    raster is not opened again.
    """
    item = job.candidate.item
    target = folder / _safe(item.id) / f"{_safe(job.asset)}-{key}.tif"
    empty = target.with_suffix(".empty")
    if target.exists():
        return target
    if empty.exists():
        return None
    if job.asset not in item.assets:
        raise KeyError(f"item {item.id} has no asset {job.asset}")
    href = item.assets[job.asset].href
    codes = decoding(item, job.asset, product)
    target.parent.mkdir(parents=True, exist_ok=True)

    def read() -> bool:
        with rasterio.Env(**_GDAL_OPTIONS):
            return _cut(_stac.signed(href, product.catalogue), grid, target, codes)

    written = retry(read, _READ_POLICY, exceptions=(RasterioIOError, OSError), label=f"read {href}")
    if written:
        return target
    empty.touch()
    return None


def _cut(href: str, grid: Grid, target: Path, codes: Decoding) -> bool:
    """Write the window of ``href`` over ``grid`` to ``target``; ``False`` if there is none."""
    with rasterio.open(href) as src:
        window = _window(src, grid)
        if window is None:
            return False
        data = src.read(window=window)
        profile = {
            "driver": "GTiff",
            "dtype": data.dtype,
            "count": src.count,
            "height": data.shape[1],
            "width": data.shape[2],
            "crs": src.crs,
            "transform": src.window_transform(window),
            "nodata": codes.nodata if codes.nodata is not None else src.nodata,
            "compress": "deflate",
            "tiled": True,
        }
    partial = target.with_suffix(".tif.partial")
    try:
        with rasterio.open(partial, "w", **profile) as dst:
            dst.write(data)
            dst.scales = (codes.scale,) * profile["count"]
            dst.offsets = (codes.offset,) * profile["count"]
        # The file appears under its name only when it is complete.
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return True


def _window(src: rasterio.io.DatasetReader, grid: Grid) -> Window | None:
    """The window of ``src`` over ``grid`` with a margin, or ``None`` if ``src`` misses the grid.

    A raster that only reaches the margin misses the grid: it would have nothing on the grid
    itself, and ogm-cube rejects such rasters. The test is the one ogm-cube applies, on the grid's
    bounds in the raster's CRS.
    """
    west, south, east, north = transform_bounds(
        grid.crs, src.crs, *grid.bounds, densify_pts=_DENSIFY
    )
    left, bottom, right, top = src.bounds
    if max(west, left) >= min(east, right) or max(south, bottom) >= min(north, top):
        return None
    window = from_bounds(west, south, east, north, transform=src.transform)
    col = max(math.floor(window.col_off) - _MARGIN, 0)
    row = max(math.floor(window.row_off) - _MARGIN, 0)
    col_end = min(math.ceil(window.col_off + window.width) + _MARGIN, src.width)
    row_end = min(math.ceil(window.row_off + window.height) + _MARGIN, src.height)
    return Window(col, row, col_end - col, row_end - row)


def _safe(name: str) -> str:
    """``name`` as a file name: characters other than letters, digits and ``-_.`` become ``_``."""
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
