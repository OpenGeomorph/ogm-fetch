from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest
from ogm_cube import Grid
from pystac import Item
from shapely.geometry import box, mapping

from ogm_fetch import Acquisition, Candidate, select

# One degree square, so that areas are easy to reason about.
_GRID = Grid("EPSG:4326", (0.01, 0.01), (14.0, 44.0, 15.0, 45.0))
_WHOLE = (13.9, 43.9, 15.1, 45.1)
_WEST = (13.9, 43.9, 14.5, 45.1)
_EAST = (14.5, 43.9, 15.1, 45.1)
_DAY = "2024-06-28T10:00:00+00:00"


def _candidate(
    name: str,
    bounds: tuple[float, float, float, float] | None = _WHOLE,
    *,
    time: str = _DAY,
    source: str = "sentinel-2-l2a",
    platform: str | None = "Sentinel-2A",
    cloud: float | None = 10.0,
) -> Candidate:
    geometry: dict[str, Any] | None = mapping(box(*bounds)) if bounds else None
    acquired = datetime.fromisoformat(time)
    item = Item(
        id=name,
        geometry=geometry,
        bbox=list(bounds) if bounds else None,
        datetime=acquired,
        properties={},
    )
    return Candidate(source, name, acquired, cloud, platform, item)


def _ids(acquisitions: list[Acquisition]) -> list[list[str]]:
    return [[c.id for c in a.candidates] for a in acquisitions]


class TestOverpasses:
    def test_items_of_one_overpass_form_one_acquisition(self) -> None:
        west = _candidate("T33TVK", _WEST, time="2024-06-28T10:00:31+00:00")
        east = _candidate("T33TWK", _EAST, time="2024-06-28T10:00:30+00:00")
        [acquisition] = select([west, east], _GRID)
        assert acquisition.candidates == (east, west)
        assert acquisition.source == "sentinel-2-l2a"
        assert acquisition.platform == "Sentinel-2A"
        assert acquisition.day == date(2024, 6, 28)
        assert acquisition.start == east.time
        assert acquisition.end == west.time

    def test_other_days_platforms_and_sources_are_other_acquisitions(self) -> None:
        candidates = [
            _candidate("a"),
            _candidate("b", time="2024-06-29T10:00:00+00:00"),
            _candidate("c", platform="Sentinel-2B"),
            _candidate("d", source="landsat-c2-l2", platform="landsat-9"),
        ]
        assert sorted(_ids(select(candidates, _GRID))) == [["a"], ["b"], ["c"], ["d"]]

    def test_the_day_is_the_day_in_utc(self) -> None:
        # 01:00 at UTC+02:00 is still the day before in UTC.
        late = _candidate("late", time="2024-06-28T23:30:00+00:00")
        early = _candidate("early", time="2024-06-29T01:00:00+02:00")
        [acquisition] = select([late, early], _GRID)
        assert acquisition.day == date(2024, 6, 28)


class TestCoverage:
    def test_two_halves_cover_the_whole_grid(self) -> None:
        [acquisition] = select([_candidate("w", _WEST), _candidate("e", _EAST)], _GRID)
        assert acquisition.coverage == pytest.approx(1.0)

    def test_overlapping_items_are_not_counted_twice(self) -> None:
        [acquisition] = select([_candidate("a", _WHOLE), _candidate("b", _WEST)], _GRID)
        assert acquisition.coverage == pytest.approx(1.0)

    def test_an_item_over_part_of_the_grid_covers_that_part(self) -> None:
        [acquisition] = select([_candidate("w", (14.0, 44.0, 14.25, 45.0))], _GRID)
        assert acquisition.coverage == pytest.approx(0.25)

    def test_acquisitions_that_miss_the_grid_are_left_out(self) -> None:
        beside = _candidate("beside", (15.5, 44.0, 16.0, 45.0))
        without = _candidate("without", None, time="2024-06-29T10:00:00+00:00")
        assert select([beside, without], _GRID) == []

    def test_coverage_is_measured_on_a_projected_grid(self) -> None:
        grid = Grid("EPSG:32633", (10.0, 10.0), (500_000.0, 4_964_000.0, 536_000.0, 5_000_000.0))
        west, south, east, north = grid.bbox_wgs84
        whole = _candidate("whole", (west - 0.01, south - 0.01, east + 0.01, north + 0.01))
        half = _candidate(
            "half", (15.0, south - 0.01, east + 0.01, north + 0.01), platform="Sentinel-2B"
        )
        by_platform = {a.platform: a.coverage for a in select([whole, half], grid)}
        assert by_platform["Sentinel-2A"] == pytest.approx(1.0)
        # Longitude 15 runs through the grid at x of about 500 km to 500.2 km: almost all of it.
        assert by_platform["Sentinel-2B"] == pytest.approx(1.0, abs=0.01)

    def test_an_invalid_geometry_is_repaired(self) -> None:
        candidate = _candidate("bowtie")
        candidate.item.geometry = {
            "type": "Polygon",
            "coordinates": [[[14, 44], [15, 45], [15, 44], [14, 45], [14, 44]]],
        }
        [acquisition] = select([candidate], _GRID)
        assert acquisition.coverage == pytest.approx(0.5)


class TestCloudCover:
    def test_the_cloud_cover_is_weighted_by_the_part_of_the_grid(self) -> None:
        quarter = _candidate("q", (14.0, 44.0, 14.25, 45.0), cloud=40.0)
        rest = _candidate("r", (14.25, 44.0, 15.0, 45.0), cloud=0.0)
        [acquisition] = select([quarter, rest], _GRID)
        assert acquisition.cloud_cover == pytest.approx(10.0)

    def test_one_item_without_cloud_cover_leaves_the_acquisition_without(self) -> None:
        [acquisition] = select([_candidate("a", _WEST), _candidate("b", _EAST, cloud=None)], _GRID)
        assert acquisition.cloud_cover is None


class TestRanking:
    def test_more_coverage_comes_before_less_cloud(self) -> None:
        clear_half = _candidate("half", _WEST, cloud=0.0)
        cloudy_whole = _candidate("whole", cloud=50.0, time="2024-06-29T10:00:00+00:00")
        assert _ids(select([clear_half, cloudy_whole], _GRID)) == [["whole"], ["half"]]

    def test_coverage_counts_in_whole_percent(self) -> None:
        # 99.8 % rounds to 100 %, so the cloud cover decides.
        nearly = _candidate("nearly", (14.002, 43.9, 15.1, 45.1), cloud=1.0)
        whole = _candidate("whole", cloud=5.0, time="2024-06-29T10:00:00+00:00")
        assert _ids(select([whole, nearly], _GRID)) == [["nearly"], ["whole"]]

    def test_less_cloud_comes_first_and_unknown_cloud_last(self) -> None:
        candidates = [
            _candidate("unknown", cloud=None),
            _candidate("cloudy", cloud=30.0, time="2024-06-29T10:00:00+00:00"),
            _candidate("clear", cloud=2.0, time="2024-06-30T10:00:00+00:00"),
        ]
        assert _ids(select(candidates, _GRID)) == [["clear"], ["cloudy"], ["unknown"]]

    def test_near_prefers_the_closer_acquisition(self) -> None:
        june = _candidate("june", time="2024-06-01T10:00:00+00:00")
        august = _candidate("august", time="2024-08-01T10:00:00+00:00")
        near = datetime(2024, 7, 25, tzinfo=UTC)
        assert _ids(select([june, august], _GRID, near=near)) == [["august"], ["june"]]

    def test_near_can_be_in_any_time_zone(self) -> None:
        early = _candidate("early", time="2024-06-01T10:00:00+00:00")
        later = _candidate("later", time="2024-06-01T14:00:00+00:00", platform="Sentinel-2B")
        near = datetime(2024, 6, 1, 15, tzinfo=timezone(timedelta(hours=2)))
        assert _ids(select([later, early], _GRID, near=near)) == [["later"], ["early"]]

    def test_the_id_decides_last(self) -> None:
        b = _candidate("b", platform="Sentinel-2B")
        a = _candidate("a", platform="Sentinel-2A")
        assert _ids(select([b, a], _GRID)) == [["a"], ["b"]]


class TestPreferAndExclude:
    def test_prefer_orders_sources_before_anything_else(self) -> None:
        landsat = _candidate("landsat", source="landsat-c2-l2", platform="landsat-9", cloud=40.0)
        sentinel = _candidate("sentinel", cloud=0.0)
        found = select([sentinel, landsat], _GRID, prefer=["landsat-c2-l2", "sentinel-2-l2a"])
        assert _ids(found) == [["landsat"], ["sentinel"]]

    def test_sources_not_preferred_are_left_out(self) -> None:
        landsat = _candidate("landsat", source="landsat-c2-l2", platform="landsat-9")
        sentinel = _candidate("sentinel")
        assert _ids(select([sentinel, landsat], _GRID, prefer=["landsat-c2-l2"])) == [["landsat"]]

    def test_an_unknown_preferred_source_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown source 'sentinel2'"):
            select([_candidate("a")], _GRID, prefer=["sentinel2"])

    def test_a_source_preferred_twice_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="prefer names a source more than once"):
            select([_candidate("a")], _GRID, prefer=["sentinel-2-l2a", "sentinel-2-l2a"])

    def test_excluded_items_are_left_out(self) -> None:
        west, east = _candidate("w", _WEST), _candidate("e", _EAST)
        [acquisition] = select([west, east], _GRID, exclude={"e"})
        assert acquisition.candidates == (west,)
        assert acquisition.coverage == pytest.approx(0.5)

    def test_near_without_a_time_zone_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="near must have a time zone"):
            select([_candidate("a")], _GRID, near=datetime(2024, 6, 1))

    def test_no_candidates_give_no_acquisitions(self) -> None:
        assert select([], _GRID) == []
