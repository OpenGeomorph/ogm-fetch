# Searching

{func}`~ogm_fetch.search` finds what a source offers for a grid and a period. The grid is an
{class}`ogm_cube.Grid`, the same grid the datacube is later built on; ogm-fetch never chooses a
grid itself.

```python
from ogm_cube import Grid
from ogm_fetch import search

grid = Grid("EPSG:32633", (10.0, 10.0), (500_000.0, 4_964_000.0, 536_000.0, 5_000_000.0))

candidates = search(grid, "2024-06-01/2024-08-31", "sentinel-2-l2a", max_cloud_cover=20)
for candidate in candidates:
    print(candidate.time, candidate.id, candidate.cloud_cover)
```

The period is a time or an interval in RFC 3339, as in STAC: `"2024-06-01/2024-08-31"`, a single
day such as `"2024-06-01"`, or an interval with an open end such as `"2024-06-01/.."`.

## Sources

A source is a product, named as it is later recorded in the provenance of a layer
(`LayerInfo.source` in ogm-cube). ogm-fetch knows where each source is catalogued:

| Source | Product | Catalogue |
|---|---|---|
| `sentinel-2-l2a` | Sentinel-2 Level-2A surface reflectance | Planetary Computer |
| `landsat-c2-l2` | Landsat 8 and 9 Collection 2 Level-2 | Planetary Computer |

The collection `landsat-c2-l2` on Planetary Computer also holds Landsat 4, 5 and 7, whose bands
differ; `search` finds only Landsat 8 and 9.

## Candidates

Each {class}`~ogm_fetch.Candidate` names its source, the ID of the item, when it was acquired,
the platform and the cloud cover the catalogue states. `candidate.item` is the STAC item itself,
with all its properties and assets. Candidates are ordered by acquisition time and then by ID, so
every search for the same grid and period gives the same order.

`search` looks within the extent of the grid in WGS84. An item can intersect that extent but miss
the grid near its corners, and many items cover only part of the grid. Choosing among the
candidates is the next step and not part of `search`.

## Cloud cover

`max_cloud_cover` leaves out items whose cloud cover, in percent, is higher, and items whose
catalogue states none. It is the cloud cover of the whole item, which for Sentinel-2 is a tile of
about 100 by 100 km: an item with little cloud can still be cloudy over a small grid, and the other
way round.

## Errors

A search that the catalogue rejects raises {class}`~ogm_fetch.StacError`, whose message starts
with the HTTP status. Transient errors, such as a busy server, are retried; if they persist, the
search raises {class}`~ogm_fetch.RetryError`. URLs in log and error messages are shown without
credentials and access tokens.
