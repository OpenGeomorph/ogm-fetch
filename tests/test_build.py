from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import rasterio
from affine import Affine
from ogm_cube import Grid, Window, open_cube
from pystac import Asset, Item
from shapely.geometry import box, mapping

from ogm_fetch import Build, BuildError, Candidate, _build, _download, _stac, build_cube
from ogm_fetch._retry import RetryPolicy

# A grid of 1 km by 1 km at 10 m in UTM zone 33N, near 15° E, 45.1° N.
_GRID = Grid("EPSG:32633", (10.0, 10.0), (500_000.0, 4_999_000.0, 501_000.0, 5_000_000.0))
# The footprint of every item, in WGS84, around the whole grid.
_FOOTPRINT = mapping(box(14.9, 45.0, 15.1, 45.3))
_TIME = datetime(2024, 6, 28, 10, tzinfo=UTC)
_LANDSAT_BANDS = [{"scale": 2.75e-05, "offset": -0.2, "nodata": 0}]


def _raster(path: Path, value: int = 10_000, *, dtype: str = "uint16") -> Path:
    """A raster of 10 m pixels over the grid and around it, every pixel ``value``."""
    data = np.full((160, 160), value, dtype=dtype)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=160,
        width=160,
        count=1,
        dtype=dtype,
        crs="EPSG:32633",
        # 300 m beyond the grid on every side.
        transform=Affine(10.0, 0, 499_700.0, 0, -10.0, 5_000_300.0),
    ) as dst:
        dst.write(data, 1)
    return path


def _candidate(
    name: str,
    hrefs: dict[str, Path],
    *,
    source: str = "landsat-c2-l2",
    platform: str | None = "landsat-9",
    cloud: float = 10.0,
    time: datetime = _TIME,
) -> Candidate:
    item = Item(id=name, geometry=_FOOTPRINT, bbox=None, datetime=time, properties={})
    for key, href in hrefs.items():
        bands = _LANDSAT_BANDS if source == "landsat-c2-l2" and key != "qa_pixel" else []
        extra = {"raster:bands": bands} if bands else {}
        item.add_asset(key, Asset(href=str(href), extra_fields=extra))
    return Candidate(source, name, time, cloud, platform, item)


class _Catalogue:
    """Stands in for :func:`search`: the candidates of each source, and the calls made."""

    def __init__(self) -> None:
        self.candidates: dict[str, list[Candidate]] = {}
        self.calls: list[str] = []

    def search(self, grid: Grid, period: str, source: str, **_: Any) -> list[Candidate]:
        self.calls.append(source)
        return list(self.candidates.get(source, []))


@pytest.fixture
def catalogue(monkeypatch: pytest.MonkeyPatch) -> _Catalogue:
    found = _Catalogue()
    monkeypatch.setattr(_build, "search", found.search)
    return found


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_stac.planetary_computer, "sign_url", lambda href: href)
    fast = RetryPolicy(attempts=1, base_wait=0.0, jitter=False, transient=())
    monkeypatch.setattr(_download, "_READ_POLICY", fast)


@pytest.fixture
def downloads(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The first item of each acquisition that is downloaded."""
    started: list[str] = []
    original = _build.download

    def counting(acquisition: Any, *args: Any, **kwargs: Any) -> Any:
        started.append(acquisition.candidates[0].id)
        return original(acquisition, *args, **kwargs)

    monkeypatch.setattr(_build, "download", counting)
    yield started


def _build_landsat(tmp_path: Path, assets: list[str], **kwargs: Any) -> Build:
    return build_cube(
        _GRID,
        "2024-06",
        {"landsat-c2-l2": assets},
        tmp_path / "cube.nc",
        tmp_path / "cache",
        **kwargs,
    )


def _values(path: Path, name: str) -> np.ndarray[Any, np.dtype[np.float32]]:
    with open_cube(path) as cube:
        return cube.read([name], Window(0, 0, _GRID.height, _GRID.width))[0]


class TestLayers:
    def test_each_asset_becomes_a_decoded_layer_named_by_prefix_and_key(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("a", {"red": _raster(tmp_path / "red.tif")})
        ]
        result = _build_landsat(tmp_path, ["red"])
        assert result.path == tmp_path / "cube.nc"
        assert result.layers == {"landsat-c2-l2": ("landsat_red",)}
        # 10000 * 2.75e-05 - 0.2
        assert np.allclose(_values(result.path, "landsat_red"), 0.075)

    def test_a_layer_is_described_from_the_table_and_the_acquisition(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("a", {"red": _raster(tmp_path / "red.tif")})
        ]
        result = _build_landsat(tmp_path, ["red"])
        with open_cube(result.path) as cube:
            info = cube.layers["landsat_red"]
        assert info.long_name == "Landsat OLI red surface reflectance"
        assert info.units == "1"
        assert info.source == "landsat-c2-l2"
        assert info.resampling == "bilinear"
        assert info.band == "OLI_B4"
        assert info.wavelength == 650.0
        assert info.bandwidth == 40.0
        assert info.instrument == "OLI"
        assert info.platform == "landsat-9"
        assert info.acquisition_time is not None
        assert datetime.fromisoformat(info.acquisition_time) == _TIME
        assert info.acquisition_end is None

    def test_an_acquisition_without_a_platform_records_none(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("a", {"red": _raster(tmp_path / "red.tif")}, platform=None)
        ]
        result = _build_landsat(tmp_path, ["red"])
        with open_cube(result.path) as cube:
            assert cube.layers["landsat_red"].platform is None

    def test_surface_temperature_is_in_kelvin(self, tmp_path: Path, catalogue: _Catalogue) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("a", {"lwir11": _raster(tmp_path / "lwir11.tif")})
        ]
        result = _build_landsat(tmp_path, ["lwir11"])
        with open_cube(result.path) as cube:
            assert cube.layers["landsat_lwir11"].units == "K"

    def test_the_resampling_of_measurements_can_be_chosen(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate(
                "a",
                {"red": _raster(tmp_path / "red.tif"), "qa_pixel": _raster(tmp_path / "qa.tif")},
            )
        ]
        result = _build_landsat(tmp_path, ["red", "qa_pixel"], resampling="cubic")
        with open_cube(result.path) as cube:
            assert cube.layers["landsat_red"].resampling == "cubic"
            assert cube.layers["landsat_qa_pixel"].resampling == "nearest"

    def test_bit_flags_are_written_without_classes(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("a", {"qa_pixel": _raster(tmp_path / "qa.tif", 21824)})
        ]
        result = _build_landsat(tmp_path, ["qa_pixel"])
        with open_cube(result.path) as cube:
            info = cube.layers["landsat_qa_pixel"]
        assert info.flag_values == ()
        assert info.wavelength is None
        assert np.all(_values(result.path, "landsat_qa_pixel") == 21824)

    def test_the_scene_classification_is_a_layer_of_classes(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["sentinel-2-l2a"] = [
            _candidate(
                "s",
                {"SCL": _raster(tmp_path / "scl.tif", 5, dtype="uint8")},
                source="sentinel-2-l2a",
                platform="Sentinel-2B",
            )
        ]
        result = build_cube(
            _GRID, "2024-06", {"sentinel-2-l2a": ["SCL"]}, tmp_path / "c.nc", tmp_path / "cache"
        )
        with open_cube(result.path) as cube:
            info = cube.layers["s2_SCL"]
        assert info.resampling == "nearest"
        assert info.flag_values == tuple(float(v) for v in range(1, 12))
        assert info.flag_meanings[1] == "cast_shadows"
        assert info.flag_meanings[4] == "not_vegetated"
        assert np.all(_values(result.path, "s2_SCL") == 5)

    def test_several_sources_go_into_one_cube_in_the_order_given(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["sentinel-2-l2a"] = [
            _candidate(
                "s",
                {"B04": _raster(tmp_path / "b04.tif"), "B08": _raster(tmp_path / "b08.tif")},
                source="sentinel-2-l2a",
                platform="Sentinel-2B",
            )
        ]
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("l", {"red": _raster(tmp_path / "red.tif")})
        ]
        result = build_cube(
            _GRID,
            "2024-06",
            {"sentinel-2-l2a": ["B08", "B04"], "landsat-c2-l2": ["red"]},
            tmp_path / "c.nc",
            tmp_path / "cache",
        )
        with open_cube(result.path) as cube:
            assert list(cube.layers) == ["s2_B08", "s2_B04", "landsat_red"]
            assert cube.layers["s2_B04"].long_name == "Sentinel-2 MSI B04 surface reflectance"
        assert {name: a.candidates[0].id for name, a in result.acquisitions.items()} == {
            "sentinel-2-l2a": "s",
            "landsat-c2-l2": "l",
        }

    def test_an_overpass_of_several_items_records_its_end(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        later = datetime(2024, 6, 28, 10, 0, 30, tzinfo=UTC)
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("a", {"red": _raster(tmp_path / "a.tif")}),
            _candidate("b", {"red": _raster(tmp_path / "b.tif")}, time=later),
        ]
        result = _build_landsat(tmp_path, ["red"])
        with open_cube(result.path) as cube:
            end = cube.layers["landsat_red"].acquisition_end
        assert end is not None
        assert datetime.fromisoformat(end) == later


class TestFallback:
    def test_the_best_acquisition_is_used(
        self, tmp_path: Path, catalogue: _Catalogue, downloads: list[str]
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("cloudy", {"red": _raster(tmp_path / "c.tif")}, cloud=80.0, time=_late(1)),
            _candidate("clear", {"red": _raster(tmp_path / "k.tif")}, cloud=5.0),
        ]
        result = _build_landsat(tmp_path, ["red"])
        assert result.acquisitions["landsat-c2-l2"].candidates[0].id == "clear"
        assert downloads == ["clear"]

    def test_the_next_acquisition_is_taken_when_an_asset_fails(
        self, tmp_path: Path, catalogue: _Catalogue, downloads: list[str]
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("broken", {"red": tmp_path / "missing.tif"}, cloud=5.0),
            _candidate("good", {"red": _raster(tmp_path / "g.tif")}, cloud=50.0, time=_late(1)),
        ]
        result = _build_landsat(tmp_path, ["red"])
        assert result.acquisitions["landsat-c2-l2"].candidates[0].id == "good"
        assert downloads == ["broken", "good"]

    def test_an_acquisition_whose_rasters_miss_the_grid_is_skipped(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        far = tmp_path / "far.tif"
        with rasterio.open(
            far,
            "w",
            driver="GTiff",
            height=10,
            width=10,
            count=1,
            dtype="uint16",
            crs="EPSG:32633",
            transform=Affine(10.0, 0, 600_000.0, 0, -10.0, 5_000_000.0),
        ) as dst:
            dst.write(np.ones((1, 10, 10), dtype="uint16"))
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("far", {"red": far}, cloud=5.0),
            _candidate("near", {"red": _raster(tmp_path / "n.tif")}, cloud=50.0, time=_late(1)),
        ]
        result = _build_landsat(tmp_path, ["red"])
        assert result.acquisitions["landsat-c2-l2"].candidates[0].id == "near"

    def test_an_acquisition_that_only_reaches_the_margin_is_skipped(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        # It ends 20 m west of the grid, inside the margin download reads around the grid.
        edge = tmp_path / "edge.tif"
        with rasterio.open(
            edge,
            "w",
            driver="GTiff",
            height=10,
            width=10,
            count=1,
            dtype="uint16",
            crs="EPSG:32633",
            transform=Affine(10.0, 0, 499_880.0, 0, -10.0, 5_000_000.0),
        ) as dst:
            dst.write(np.ones((1, 10, 10), dtype="uint16"))
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate("edge", {"red": edge}, cloud=5.0),
            _candidate("near", {"red": _raster(tmp_path / "n.tif")}, cloud=50.0, time=_late(1)),
        ]
        result = _build_landsat(tmp_path, ["red"])
        assert result.acquisitions["landsat-c2-l2"].candidates[0].id == "near"

    def test_at_most_three_acquisitions_are_tried(
        self, tmp_path: Path, catalogue: _Catalogue, downloads: list[str]
    ) -> None:
        catalogue.candidates["landsat-c2-l2"] = [
            _candidate(f"bad{day}", {"red": tmp_path / "missing.tif"}, time=_late(day))
            for day in range(4)
        ]
        with pytest.raises(BuildError, match="none of the 3 best acquisitions") as raised:
            _build_landsat(tmp_path, ["red"])
        assert len(downloads) == 3
        assert raised.value.source == "landsat-c2-l2"
        assert [f.item for f in raised.value.failures] == downloads
        assert not (tmp_path / "cube.nc").exists()

    def test_no_acquisition_over_the_grid_is_an_error(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        with pytest.raises(BuildError, match="no acquisition of landsat-c2-l2 covers the grid"):
            _build_landsat(tmp_path, ["red"])
        assert not (tmp_path / "cube.nc").exists()

    def test_a_failing_second_source_leaves_no_cube(
        self, tmp_path: Path, catalogue: _Catalogue
    ) -> None:
        catalogue.candidates["sentinel-2-l2a"] = [
            _candidate(
                "s", {"B04": _raster(tmp_path / "b04.tif")}, source="sentinel-2-l2a", platform=None
            )
        ]
        with pytest.raises(BuildError):
            build_cube(
                _GRID,
                "2024-06",
                {"sentinel-2-l2a": ["B04"], "landsat-c2-l2": ["red"]},
                tmp_path / "c.nc",
                tmp_path / "cache",
            )
        assert not (tmp_path / "c.nc").exists()


class TestRequest:
    @pytest.mark.parametrize(
        ("assets", "kwargs", "message"),
        [
            ({}, {}, "at least one source"),
            ({"modis": ["red"]}, {}, "unknown source 'modis'"),
            ({"landsat-c2-l2": ["B04"]}, {}, "offers no asset B04"),
            ({"landsat-c2-l2": []}, {}, "at least one asset"),
            ({"landsat-c2-l2": ["red"]}, {"resampling": "smooth"}, "unknown resampling"),
            ({"landsat-c2-l2": ["red"]}, {"workers": 0}, "workers must be at least 1"),
            (
                {"landsat-c2-l2": ["red"]},
                {"near": datetime(2024, 6, 15)},
                "near must have a time zone",
            ),
        ],
    )
    def test_the_request_is_checked_before_anything_is_searched(
        self,
        tmp_path: Path,
        catalogue: _Catalogue,
        assets: dict[str, list[str]],
        kwargs: dict[str, Any],
        message: str,
    ) -> None:
        with pytest.raises(ValueError, match=message):
            build_cube(_GRID, "2024-06", assets, tmp_path / "c.nc", tmp_path / "cache", **kwargs)
        assert catalogue.calls == []


class TestSources:
    @pytest.mark.parametrize("name", ["sentinel-2-l2a", "landsat-c2-l2"])
    def test_every_layer_name_of_a_source_is_valid_and_unique(self, name: str) -> None:
        from ogm_fetch._sources import source

        product = source(name)
        names = {f"{product.prefix}_{key}" for key in product.assets}
        assert len(names) == len(product.assets)
        assert all(n.replace("_", "").isalnum() and n[0].isalpha() for n in names)


def _late(days: int) -> datetime:
    """A time ``days`` days after the default, so that items form separate acquisitions."""
    return _TIME.replace(day=_TIME.day - days)
