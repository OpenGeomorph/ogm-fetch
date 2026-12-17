# Downloading

{func}`~ogm_fetch.download` reads the part of an acquisition that lies over the grid into a cache
of local files:

```python
from ogm_fetch import download, search, select

acquisition = select(search(grid, "2024-06-01/2024-08-31", "sentinel-2-l2a"), grid)[0]
result = download(acquisition, grid, ["B04", "B08", "SCL"], "cache")

result.files["B04"]  # the files of band 4, one per item that reaches the grid
result.complete  # False if an asset of an item could not be downloaded
```

The files can be given to `CubeWriter.add_layer_from_rasters` of ogm-cube, which brings them onto
the grid. {func}`~ogm_fetch.build_cube` does that for you, see [Building a cube](build.md).

## Assets

Assets are named by their keys in the STAC catalogue. ogm-fetch downloads no fixed set; each
source offers these:

| Source | Assets |
|---|---|
| `sentinel-2-l2a` | `B01` to `B12`, `B8A`, and `SCL`, the scene classification |
| `landsat-c2-l2` | `coastal`, `blue`, `green`, `red`, `nir08`, `swir16`, `swir22`, `lwir11`, and `qa_pixel` |

A key the source does not offer is an error before anything is read.

## What is written

For each item and asset, only the window over the grid is read, with a margin of 3 pixels of the
source on each side, so that resampling finds its neighbours at the edge of the grid. The window
is written unchanged: in the CRS and resolution of the asset, with the numbers as they are stored.
An item whose raster does not reach the grid gets no file, also when it reaches only the margin.

Each file records how its numbers become physical values, as scale, offset and nodata of its band,
which ogm-cube applies to each raster on its own:

- Where the item states them in `raster:bands`, as Landsat does, those values are used.
- Where it does not, ogm-fetch uses the values USGS gives for Landsat Collection 2 Level-2:
  surface reflectance with scale 0.0000275 and offset −0.2, `lwir11` with scale 0.00341802 and
  offset 149, both with nodata 0. `qa_pixel` holds bit flags and is not scaled; its nodata is 1,
  because bit 0 marks fill.
- Sentinel-2 states none. Its spectral bands are decoded with scale 0.0001, and from processing
  baseline 04.00, which ESA introduced on 2022-01-25, with offset −0.1, because from then on 1000
  is added to every stored number. Without a readable baseline, the date of the item decides.
  `SCL` holds classes and is not scaled.

Because each file carries its own decoding, a mosaic of items before and after baseline 04.00 is
decoded correctly.

## The cache

The cache is a folder the caller names; ogm-fetch has no default. Its files lie under
`<cache>/<source>/<item>/<asset>-<key>.tif`, where the key stands for the grid. A file is written
under another name first and renamed when it is complete, so a file in the cache is never half
written. A file that is already there is used again without network access; a second download of
the same acquisition for the same grid reads nothing.

A file for another grid is downloaded again, even where the windows overlap.

## Failures

Reading over the network is retried after transient errors, and hrefs of Planetary Computer are
signed just before they are opened, since their token lasts about an hour. An asset that still
cannot be downloaded does not raise an error. It is listed in `result.failures`, with the item,
the asset and the reason, so that the caller can take the next acquisition of
{func}`~ogm_fetch.select` or download again with the item excluded.

`workers` sets how many files are downloaded at the same time, 4 by default.
