# Building a cube

{func}`~ogm_fetch.build_cube` builds a cube on a grid in one call. For each source it searches,
selects and downloads the best acquisition and writes its assets as layers of one cube through
ogm-cube:

```python
from ogm_cube import Grid
from ogm_fetch import build_cube

grid = Grid("EPSG:32719", (10.0, 10.0), (420_000.0, 7_310_000.0, 430_000.0, 7_320_000.0))
result = build_cube(
    grid,
    "2024-06-01/2024-08-31",
    {"sentinel-2-l2a": ["B02", "B03", "B04", "B08", "SCL"], "landsat-c2-l2": ["lwir11"]},
    "area.nc",
    "cache",
    max_cloud_cover=20,
)

result.layers  # {"sentinel-2-l2a": ("s2_B02", ..., "s2_SCL"), "landsat-c2-l2": ("landsat_lwir11",)}
result.acquisitions["sentinel-2-l2a"].coverage  # the share of the grid with data
```

`max_cloud_cover` is passed to {func}`~ogm_fetch.search`, `near` and `exclude` to
{func}`~ogm_fetch.select`. The assets are named as in the [table of assets](download.md#assets).
The request is checked before anything is searched: an unknown source or asset, an unknown
resampling method or fewer than one worker is an error at once.

## Layers

Each asset becomes one layer, named by a short prefix of its source and the key of the asset:
`s2_` for Sentinel-2 and `landsat_` for Landsat, as in `s2_B04` or `landsat_red`. Several sensors
therefore fit in one cube. The layers follow the order of the sources and their assets in the
request.

Each layer is described from a fixed table in ogm-fetch, not from the catalogue at run time:

| Field | Content |
|---|---|
| `long_name` | Such as `Sentinel-2 MSI B04 surface reflectance` |
| `units` | `1` for reflectance and codes, `K` for the Landsat surface temperature `lwir11` |
| `band`, `wavelength`, `bandwidth` | Band name, central wavelength and full width at half maximum in nm, as Planetary Computer states them |
| `instrument` | `MSI`, `OLI` or `TIRS` |
| `platform` | The satellite of the acquisition, such as `Sentinel-2B` or `landsat-9` |
| `acquisition_time`, `acquisition_end` | When the first and the last item of the acquisition were recorded; the end only if they differ |

The values are physical quantities, decoded with the scale and offset that
{func}`~ogm_fetch.download` wrote into each file.

## Resampling

Measurements are resampled with `bilinear`, or with the method given as `resampling`, one of
`ogm_cube.RESAMPLING`. Codes are always resampled with `nearest`, whatever `resampling` says:

- `SCL`, the Sentinel-2 scene classification, is a layer of classes. Its classes 1 to 11 are
  stored as `flag_values` and `flag_meanings`, named as in ESA's table of scene classification
  values, such as `cast_shadows` and `not_vegetated`. Class 0 means no data and is missing in the
  cube.
- `qa_pixel`, the Landsat pixel quality, holds bit flags. ogm-cube can describe classes but not
  bit masks, so the layer has no class description; its values are the stored numbers. 1, which
  marks fill, is missing in the cube.

## Which acquisition is used

The acquisitions of a source are taken in the order of {func}`~ogm_fetch.select`. The first one
whose assets download completely, and whose rasters reach the grid, is used. If an asset of an
acquisition fails, the next one is tried, up to 3 acquisitions per source, so that a failure that
repeats on every acquisition, such as a network outage, does not cost a download of every
overpass.

If no acquisition of a source covers the grid, or none of those tried downloads completely,
{class}`~ogm_fetch.BuildError` is raised. It names the source and lists the failed assets of every
acquisition tried. No cube is written then, and an existing file at the path is left as it was.

Where the chosen acquisition does not cover the whole grid, its layers have no data there. The
layers are not marked for this; `coverage` of the acquisition in the result tells how much of the
grid it covers.

There are no mosaics over several days: each source contributes the items of one overpass.
