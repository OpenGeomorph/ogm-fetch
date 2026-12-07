from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from ogm_cube import Grid
from pystac import Item

import ogm_fetch
from ogm_fetch import Candidate, search
from ogm_fetch import _search as search_module
from ogm_fetch._sources import SOURCES, source
from ogm_fetch._stac import PLANETARY_COMPUTER

# 36 km by 36 km in UTM zone 33N, in Lika, Croatia.
_GRID = Grid("EPSG:32633", (10.0, 10.0), (500_000.0, 4_964_000.0, 536_000.0, 5_000_000.0))


def _item(name: str, time: str | None, **properties: Any) -> Item:
    return Item(
        id=name,
        geometry=None,
        bbox=None,
        datetime=datetime.fromisoformat(time) if time else None,
        properties=dict(properties),
    )


@dataclass
class _Catalogue:
    """Stands in for _stac.search and records what it was asked."""

    items: list[Item] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __call__(
        self,
        url: str,
        collections: Sequence[str],
        bbox: tuple[float, float, float, float],
        period: str,
        *,
        query: Mapping[str, Mapping[str, object]] | None = None,
    ) -> list[Item]:
        self.calls.append(
            {
                "url": url,
                "collections": list(collections),
                "bbox": bbox,
                "period": period,
                "query": query,
            }
        )
        return list(self.items)


@pytest.fixture
def catalogue(monkeypatch: pytest.MonkeyPatch) -> _Catalogue:
    fake = _Catalogue()
    monkeypatch.setattr(search_module._stac, "search", fake)
    return fake


class TestQuery:
    def test_sentinel_2_is_searched_on_planetary_computer(self, catalogue: _Catalogue) -> None:
        search(_GRID, "2024-06-01/2024-08-31", "sentinel-2-l2a")
        [call] = catalogue.calls
        assert call == {
            "url": PLANETARY_COMPUTER,
            "collections": ["sentinel-2-l2a"],
            "bbox": _GRID.bbox_wgs84,
            "period": "2024-06-01/2024-08-31",
            "query": None,
        }

    def test_landsat_is_limited_to_landsat_8_and_9_by_the_catalogue(
        self, catalogue: _Catalogue
    ) -> None:
        search(_GRID, "2024", "landsat-c2-l2")
        [call] = catalogue.calls
        assert call["collections"] == ["landsat-c2-l2"]
        assert call["query"] == {"platform": {"in": ["landsat-8", "landsat-9"]}}

    def test_the_cloud_cover_is_passed_to_the_catalogue(self, catalogue: _Catalogue) -> None:
        search(_GRID, "2024", "landsat-c2-l2", max_cloud_cover=20)
        [call] = catalogue.calls
        assert call["query"] == {
            "platform": {"in": ["landsat-8", "landsat-9"]},
            "eo:cloud_cover": {"lte": 20},
        }

    def test_the_source_query_is_not_changed_by_a_search(self, catalogue: _Catalogue) -> None:
        search(_GRID, "2024", "landsat-c2-l2", max_cloud_cover=20)
        assert dict(source("landsat-c2-l2").query) == {
            "platform": {"in": ["landsat-8", "landsat-9"]}
        }

    @pytest.mark.parametrize("cover", [-1.0, 100.5, float("nan")])
    def test_a_cloud_cover_outside_0_to_100_is_rejected(
        self, catalogue: _Catalogue, cover: float
    ) -> None:
        with pytest.raises(ValueError, match="max_cloud_cover must be between 0 and 100"):
            search(_GRID, "2024", "sentinel-2-l2a", max_cloud_cover=cover)
        assert catalogue.calls == []

    def test_an_unknown_source_names_the_known_ones(self, catalogue: _Catalogue) -> None:
        with pytest.raises(
            ValueError,
            match="unknown source 'sentinel-3'; ogm-fetch knows landsat-c2-l2, sentinel-2-l2a",
        ):
            search(_GRID, "2024", "sentinel-3")
        assert catalogue.calls == []


class TestCandidates:
    def test_an_item_becomes_a_candidate(self, catalogue: _Catalogue) -> None:
        item = _item(
            "S2B_T33TVK", "2024-06-28T09:55:49Z", platform="Sentinel-2B", **{"eo:cloud_cover": 3.5}
        )
        catalogue.items = [item]
        assert search(_GRID, "2024", "sentinel-2-l2a") == [
            Candidate(
                source="sentinel-2-l2a",
                id="S2B_T33TVK",
                time=datetime(2024, 6, 28, 9, 55, 49, tzinfo=UTC),
                cloud_cover=3.5,
                platform="Sentinel-2B",
                item=item,
            )
        ]

    def test_candidates_are_ordered_by_time_and_then_by_id(self, catalogue: _Catalogue) -> None:
        # Two tiles of one overpass share their time.
        catalogue.items = [
            _item("S2B_T33TVK", "2024-06-28T09:55:49Z"),
            _item("S2A_T33TVK", "2024-06-23T10:00:31Z"),
            _item("S2B_T33TVJ", "2024-06-28T09:55:49Z"),
        ]
        found = search(_GRID, "2024", "sentinel-2-l2a")
        assert [c.id for c in found] == ["S2A_T33TVK", "S2B_T33TVJ", "S2B_T33TVK"]

    @pytest.mark.parametrize("cover", [None, "3.5", True, float("nan")])
    def test_a_cloud_cover_that_is_not_a_number_is_none(
        self, catalogue: _Catalogue, cover: object
    ) -> None:
        properties = {} if cover is None else {"eo:cloud_cover": cover}
        catalogue.items = [_item("a", "2024-06-01T10:00:00Z", **properties)]
        [candidate] = search(_GRID, "2024", "sentinel-2-l2a")
        assert candidate.cloud_cover is None

    def test_an_integer_cloud_cover_is_a_float(self, catalogue: _Catalogue) -> None:
        catalogue.items = [_item("a", "2024-06-01T10:00:00Z", **{"eo:cloud_cover": 7})]
        [candidate] = search(_GRID, "2024", "sentinel-2-l2a")
        assert candidate.cloud_cover == 7.0
        assert isinstance(candidate.cloud_cover, float)

    def test_a_missing_platform_is_none(self, catalogue: _Catalogue) -> None:
        catalogue.items = [_item("a", "2024-06-01T10:00:00Z")]
        [candidate] = search(_GRID, "2024", "sentinel-2-l2a")
        assert candidate.platform is None

    def test_an_item_with_a_period_is_placed_at_its_start(self, catalogue: _Catalogue) -> None:
        catalogue.items = [
            _item(
                "a",
                None,
                start_datetime="2024-06-01T00:00:00Z",
                end_datetime="2024-06-30T00:00:00Z",
            )
        ]
        [candidate] = search(_GRID, "2024", "sentinel-2-l2a")
        assert candidate.time == datetime(2024, 6, 1, tzinfo=UTC)

    def test_an_item_without_a_time_is_rejected(self, catalogue: _Catalogue) -> None:
        item = _item("a", "2024-06-01T10:00:00Z")
        item.datetime = None
        catalogue.items = [item]
        with pytest.raises(ValueError, match="item a has neither datetime nor start_datetime"):
            search(_GRID, "2024", "sentinel-2-l2a")

    def test_no_items_give_no_candidates(self, catalogue: _Catalogue) -> None:
        assert search(_GRID, "2024", "sentinel-2-l2a") == []


class TestSources:
    def test_every_source_is_found_by_its_name(self) -> None:
        for name, product in SOURCES.items():
            assert source(name) is product
            assert product.name == name

    def test_the_sources_cannot_be_changed(self) -> None:
        with pytest.raises(TypeError):
            SOURCES["x"] = SOURCES["sentinel-2-l2a"]  # type: ignore[index]


def test_the_public_api_is_exported() -> None:
    assert ogm_fetch.search is search
    assert set(ogm_fetch.__all__) == {
        "Acquisition",
        "AssetFailure",
        "Build",
        "BuildError",
        "Candidate",
        "Download",
        "RetryError",
        "StacError",
        "__version__",
        "build_cube",
        "download",
        "search",
        "select",
    }
