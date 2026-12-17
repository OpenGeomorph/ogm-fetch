# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-17

### Added

- `search`: find the items of a source for an `ogm_cube.Grid` and a period, as `Candidate` objects
  in a fixed order, optionally up to a cloud cover. Sources are `sentinel-2-l2a` and
  `landsat-c2-l2` (Landsat 8 and 9) on Planetary Computer (#10)
- `select`: group candidates into `Acquisition` objects, one per overpass, measure how much of the
  grid they cover and rank them by preferred source, coverage, cloud cover and closeness to a
  date, from metadata alone (#12)
- `download`: read the window of an acquisition over a grid into a cache the caller names, one
  GeoTIFF per item and asset in its own CRS and resolution, with scale, offset and nodata in the
  file. They come from `raster:bands` of the item, or else from a fixed rule per source, including
  the Sentinel-2 offset from processing baseline 04.00. An item whose raster does not reach the
  grid gets no file. Failures are returned as `AssetFailure`, not raised (#14, #18, #19)
- `build_cube`: build a cube on a grid in one call. For each source it searches, selects and
  downloads the best acquisition, taking the next one if an asset fails, up to 3, and writes each
  asset as a layer named by source and asset, such as `s2_B04`, described from a fixed table:
  long name, units, band, wavelength, instrument, platform and time. `SCL` carries its classes;
  classes and bit flags are resampled with `nearest`. `BuildError` when no acquisition can be
  used (#16, #18)
- Runtime dependencies ogm-cube 0.3.0, pystac-client, planetary-computer, rasterio and shapely
  (#8, #10, #12, #14)

[Unreleased]: https://github.com/OpenGeomorph/ogm-fetch/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/OpenGeomorph/ogm-fetch/releases/tag/v0.1.0
