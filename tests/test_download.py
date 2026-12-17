from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import rasterio
from affine import Affine
from ogm_cube import Grid
from pystac import Asset, Item
from rasterio.errors import RasterioIOError

from ogm_fetch import Acquisition, AssetFailure, Candidate, Download, _download, _stac, download
from ogm_fetch._retry import RetryPolicy

# A grid of 1 km by 1 km at 10 m, inside the rasters below.
_GRID = Grid("EPSG:32633", (10.0, 10.0), (500_000.0, 4_999_000.0, 501_000.0, 5_000_000.0))
# 3 source pixels of margin on each side.
_MARGIN_M = 30.0


def _raster(
    path: Path,
    *,
    crs: str = "EPSG:32633",
    origin: tuple[float, float] = (499_000.0, 5_001_000.0),
    size: float = 10.0,
    shape: tuple[int, int] = (300, 300),
    dtype: str = "uint16",
) -> Path:
    """A raster whose pixels count up from the top left, so that every window has its own values."""
    height, width = shape
    data = np.arange(height * width, dtype="uint32").reshape(shape).astype(dtype)
    transform = Affine(size, 0, origin[0], 0, -size, origin[1])
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype=dtype,
        crs=crs,
        transform=transform,
    ) as dst:
        dst.write(data, 1)
    return path


def _candidate(
    name: str,
    hrefs: dict[str, Path],
    *,
    source: str = "landsat-c2-l2",
    properties: dict[str, Any] | None = None,
    bands: dict[str, list[dict[str, Any]]] | None = None,
    time: datetime = datetime(2024, 6, 28, 10, tzinfo=UTC),
) -> Candidate:
    item = Item(id=name, geometry=None, bbox=None, datetime=time, properties=dict(properties or {}))
    for key, href in hrefs.items():
        extra = {"raster:bands": bands[key]} if bands and key in bands else {}
        item.add_asset(key, Asset(href=str(href), extra_fields=extra))
    return Candidate(source, name, time, 1.0, None, item)


def _acquisition(*candidates: Candidate) -> Acquisition:
    first = candidates[0]
    return Acquisition(first.source, None, date(2024, 6, 28), tuple(candidates), 1.0, 1.0)


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    # No token is fetched, and reads are retried without waiting.
    monkeypatch.setattr(_stac.planetary_computer, "sign_url", lambda href: href)
    fast = RetryPolicy(attempts=3, base_wait=0.0, jitter=False, transient=("503",))
    monkeypatch.setattr(_download, "_READ_POLICY", fast)


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The hrefs the download opens for reading."""
    hrefs: list[str] = []
    original = rasterio.open

    def counting(path: Any, mode: str = "r", **kwargs: Any) -> Any:
        if mode == "r":
            hrefs.append(str(path))
        return original(path, mode, **kwargs)

    monkeypatch.setattr(_download.rasterio, "open", counting)
    yield hrefs


class TestWindow:
    def test_the_window_over_the_grid_is_written_with_a_margin(self, tmp_path: Path) -> None:
        source = _raster(tmp_path / "red.tif")
        result = download(
            _acquisition(_candidate("a", {"red": source})), _GRID, ["red"], tmp_path / "cache"
        )
        [path] = result.files["red"]
        with rasterio.open(path) as written, rasterio.open(source) as original:
            assert written.crs == original.crs
            assert written.res == original.res
            assert tuple(written.bounds) == pytest.approx(
                (
                    500_000 - _MARGIN_M,
                    4_999_000 - _MARGIN_M,
                    501_000 + _MARGIN_M,
                    5_000_000 + _MARGIN_M,
                )
            )
            window = original.window(*written.bounds)
            assert np.array_equal(written.read(1), original.read(1, window=window))

    def test_a_raster_in_another_crs_is_cut_in_its_own_crs(self, tmp_path: Path) -> None:
        source = _raster(
            tmp_path / "red.tif", crs="EPSG:4326", origin=(14.9, 45.2), size=0.001, shape=(400, 400)
        )
        result = download(
            _acquisition(_candidate("a", {"red": source})), _GRID, ["red"], tmp_path / "cache"
        )
        [path] = result.files["red"]
        west, south, east, north = _GRID.bbox_wgs84
        with rasterio.open(path) as written:
            assert written.crs.to_epsg() == 4326
            assert written.bounds.left < west and written.bounds.right > east
            assert written.bounds.bottom < south and written.bounds.top > north

    def test_the_window_stops_at_the_edge_of_the_raster(self, tmp_path: Path) -> None:
        # The raster ends 10 m east of the grid's west edge.
        source = _raster(tmp_path / "red.tif", origin=(499_000.0, 5_001_000.0), shape=(300, 101))
        result = download(
            _acquisition(_candidate("a", {"red": source})), _GRID, ["red"], tmp_path / "cache"
        )
        [path] = result.files["red"]
        with rasterio.open(path) as written:
            assert written.bounds.right == pytest.approx(500_010.0)
            assert written.bounds.left == pytest.approx(500_000 - _MARGIN_M)

    def test_a_raster_that_misses_the_grid_gives_no_file(
        self, tmp_path: Path, opened: list[str]
    ) -> None:
        beside = _raster(tmp_path / "red.tif", origin=(600_000.0, 5_001_000.0))
        acquisition = _acquisition(_candidate("a", {"red": beside}))
        result = download(acquisition, _GRID, ["red"], tmp_path / "cache")
        assert result.files == {"red": ()}
        assert result.complete
        # It is remembered, so the raster is not opened again.
        download(acquisition, _GRID, ["red"], tmp_path / "cache")
        assert [Path(href) for href in opened] == [beside]

    @pytest.mark.parametrize("width", [98, 100], ids=["inside the margin", "touching the grid"])
    def test_a_raster_that_only_reaches_the_margin_gives_no_file(
        self, tmp_path: Path, width: int
    ) -> None:
        # The raster ends 20 m or 0 m west of the grid: ogm-cube would find nothing on the grid.
        source = _raster(tmp_path / "red.tif", origin=(499_000.0, 5_001_000.0), shape=(300, width))
        result = download(
            _acquisition(_candidate("a", {"red": source})), _GRID, ["red"], tmp_path / "cache"
        )
        assert result.files == {"red": ()}
        assert result.complete


class TestCache:
    def test_a_cached_file_is_used_without_opening_the_raster(
        self, tmp_path: Path, opened: list[str]
    ) -> None:
        acquisition = _acquisition(_candidate("a", {"red": _raster(tmp_path / "red.tif")}))
        first = download(acquisition, _GRID, ["red"], tmp_path / "cache")
        second = download(acquisition, _GRID, ["red"], tmp_path / "cache")
        assert first == second
        assert len(opened) == 1

    def test_the_file_is_named_by_source_item_asset_and_grid(self, tmp_path: Path) -> None:
        acquisition = _acquisition(_candidate("LC09:a/b", {"red": _raster(tmp_path / "red.tif")}))
        [path] = download(acquisition, _GRID, ["red"], tmp_path / "cache").files["red"]
        assert path.parent == tmp_path / "cache" / "landsat-c2-l2" / "LC09_a_b"
        assert path.name.startswith("red-") and path.suffix == ".tif"

    def test_another_grid_gets_its_own_file(self, tmp_path: Path) -> None:
        acquisition = _acquisition(_candidate("a", {"red": _raster(tmp_path / "red.tif")}))
        other = Grid("EPSG:32633", (20.0, 20.0), (500_000.0, 4_999_000.0, 501_000.0, 5_000_000.0))
        [one] = download(acquisition, _GRID, ["red"], tmp_path / "cache").files["red"]
        [two] = download(acquisition, other, ["red"], tmp_path / "cache").files["red"]
        assert one != two

    def test_only_tif_files_are_left_in_the_cache(self, tmp_path: Path) -> None:
        acquisition = _acquisition(_candidate("a", {"red": _raster(tmp_path / "red.tif")}))
        download(acquisition, _GRID, ["red"], tmp_path / "cache")
        assert {p.suffix for p in (tmp_path / "cache").rglob("*") if p.is_file()} == {".tif"}

    def test_a_file_that_failed_to_be_written_leaves_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(source: Any, target: Any) -> None:
            raise PermissionError("the file is open in another program")

        monkeypatch.setattr(_download.os, "replace", refuse)
        acquisition = _acquisition(_candidate("a", {"red": _raster(tmp_path / "red.tif")}))
        result = download(acquisition, _GRID, ["red"], tmp_path / "cache")
        assert not result.complete
        assert [p for p in (tmp_path / "cache").rglob("*") if p.is_file()] == []


class TestDecoding:
    @staticmethod
    def _written(path: Path) -> tuple[float, float, float | None]:
        with rasterio.open(path) as written:
            return written.scales[0], written.offsets[0], written.nodata

    def _download(self, tmp_path: Path, candidate: Candidate, asset: str) -> Path:
        [path] = download(_acquisition(candidate), _GRID, [asset], tmp_path / "cache").files[asset]
        return path

    def test_raster_bands_of_the_item_are_written(self, tmp_path: Path) -> None:
        bands = {"red": [{"scale": 2.75e-05, "offset": -0.2, "nodata": 0}]}
        candidate = _candidate("a", {"red": _raster(tmp_path / "red.tif")}, bands=bands)
        assert self._written(self._download(tmp_path, candidate, "red")) == pytest.approx(
            (2.75e-05, -0.2, 0.0)
        )

    @pytest.mark.parametrize(
        ("asset", "decoding"),
        [
            ("red", (2.75e-05, -0.2, 0.0)),
            ("lwir11", (0.00341802, 149.0, 0.0)),
            # Bit 0 of qa_pixel marks fill.
            ("qa_pixel", (1.0, 0.0, 1.0)),
        ],
    )
    def test_landsat_without_raster_bands_is_decoded_as_usgs_documents(
        self, tmp_path: Path, asset: str, decoding: tuple[float, float, float]
    ) -> None:
        candidate = _candidate("a", {asset: _raster(tmp_path / f"{asset}.tif")})
        assert self._written(self._download(tmp_path, candidate, asset)) == pytest.approx(decoding)

    def test_what_raster_bands_leave_out_comes_from_the_source(self, tmp_path: Path) -> None:
        bands = {"B04": [{"nodata": 65535}]}
        candidate = _candidate(
            "a",
            {"B04": _raster(tmp_path / "b04.tif")},
            source="sentinel-2-l2a",
            properties={"s2:processing_baseline": "05.11"},
            bands=bands,
        )
        assert self._written(self._download(tmp_path, candidate, "B04")) == pytest.approx(
            (1e-4, -0.1, 65535.0)
        )

    @pytest.mark.parametrize(
        ("properties", "time", "offset"),
        [
            ({"s2:processing_baseline": "05.11"}, datetime(2024, 6, 1, tzinfo=UTC), -0.1),
            ({"s2:processing_baseline": "04.00"}, datetime(2022, 2, 1, tzinfo=UTC), -0.1),
            ({"s2:processing_baseline": "03.01"}, datetime(2021, 6, 1, tzinfo=UTC), 0.0),
            # A baseline that cannot be read leaves the date to decide.
            ({"s2:processing_baseline": "N/A"}, datetime(2023, 6, 1, tzinfo=UTC), -0.1),
            ({}, datetime(2022, 1, 25, tzinfo=UTC), -0.1),
            ({}, datetime(2022, 1, 24, tzinfo=UTC), 0.0),
        ],
    )
    def test_sentinel_2_has_an_offset_from_baseline_04_00(
        self, tmp_path: Path, properties: dict[str, Any], time: datetime, offset: float
    ) -> None:
        candidate = _candidate(
            "a",
            {"B04": _raster(tmp_path / "b04.tif")},
            source="sentinel-2-l2a",
            properties=properties,
            time=time,
        )
        assert self._written(self._download(tmp_path, candidate, "B04")) == pytest.approx(
            (1e-4, offset, 0.0)
        )

    def test_the_sentinel_2_scene_classification_is_not_scaled(self, tmp_path: Path) -> None:
        candidate = _candidate(
            "a",
            {"SCL": _raster(tmp_path / "scl.tif", dtype="uint8")},
            source="sentinel-2-l2a",
            properties={"s2:processing_baseline": "05.11"},
        )
        assert self._written(self._download(tmp_path, candidate, "SCL")) == (1.0, 0.0, 0.0)


class TestFailures:
    def test_a_raster_that_cannot_be_read_is_a_failure_not_an_error(self, tmp_path: Path) -> None:
        good = _candidate("good", {"red": _raster(tmp_path / "red.tif")})
        bad = _candidate("bad", {"red": tmp_path / "missing.tif"})
        result = download(_acquisition(good, bad), _GRID, ["red"], tmp_path / "cache")
        assert len(result.files["red"]) == 1
        [failure] = result.failures
        assert isinstance(failure, AssetFailure)
        assert (failure.item, failure.asset) == ("bad", "red")
        assert "missing.tif" in failure.message
        assert not result.complete

    def test_an_item_without_the_asset_is_a_failure(self, tmp_path: Path) -> None:
        candidate = _candidate("a", {"red": _raster(tmp_path / "red.tif")})
        result = download(_acquisition(candidate), _GRID, ["red", "nir08"], tmp_path / "cache")
        assert [(f.item, f.asset) for f in result.failures] == [("a", "nir08")]
        assert "item a has no asset nir08" in result.failures[0].message

    def test_a_transient_read_error_is_retried(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = rasterio.open
        calls: list[str] = []

        def flaky(path: Any, mode: str = "r", **kwargs: Any) -> Any:
            if mode == "r" and not calls:
                calls.append(str(path))
                raise RasterioIOError("HTTP response code: 503")
            return original(path, mode, **kwargs)

        monkeypatch.setattr(_download.rasterio, "open", flaky)
        acquisition = _acquisition(_candidate("a", {"red": _raster(tmp_path / "red.tif")}))
        result = download(acquisition, _GRID, ["red"], tmp_path / "cache")
        assert result.complete
        assert calls

    def test_hrefs_are_signed_before_they_are_opened(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        signed: list[str] = []

        def sign(href: str) -> str:
            signed.append(href)
            return href

        monkeypatch.setattr(_stac.planetary_computer, "sign_url", sign)
        source = _raster(tmp_path / "red.tif")
        download(_acquisition(_candidate("a", {"red": source})), _GRID, ["red"], tmp_path / "cache")
        assert [Path(href) for href in signed] == [source]


class TestRequest:
    def test_files_follow_the_order_of_the_items_for_each_asset(self, tmp_path: Path) -> None:
        first = _candidate(
            "first", {"red": _raster(tmp_path / "1.tif"), "nir08": _raster(tmp_path / "2.tif")}
        )
        second = _candidate(
            "second", {"red": _raster(tmp_path / "3.tif"), "nir08": _raster(tmp_path / "4.tif")}
        )
        result = download(
            _acquisition(first, second), _GRID, ["nir08", "red"], tmp_path / "cache", workers=2
        )
        assert list(result.files) == ["nir08", "red"]
        assert [p.parent.name for p in result.files["red"]] == ["first", "second"]
        assert isinstance(result, Download)

    @pytest.mark.parametrize(
        ("assets", "message"),
        [
            ([], "assets must name at least one asset"),
            ("red", "assets must be a list of asset keys"),
            (["red", "red"], "assets names an asset more than once"),
            (["B04"], "landsat-c2-l2 offers no asset B04; it offers blue, coastal"),
        ],
    )
    def test_assets_are_checked_before_anything_is_read(
        self, tmp_path: Path, opened: list[str], assets: Any, message: str
    ) -> None:
        acquisition = _acquisition(_candidate("a", {"red": _raster(tmp_path / "red.tif")}))
        with pytest.raises(ValueError, match=message):
            download(acquisition, _GRID, assets, tmp_path / "cache")
        assert opened == []
