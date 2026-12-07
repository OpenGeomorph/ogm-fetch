# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Project scaffold: package layout, pre-commit checks, CI, dependency audit and documentation build (#1)
- Runtime dependencies pystac-client, for searching STAC catalogues, and planetary-computer, for
  signing the assets of Planetary Computer (#8)
- `search`: find the items of a source for an `ogm_cube.Grid` and a period, as `Candidate` objects
  in a fixed order, optionally up to a cloud cover. Sources are `sentinel-2-l2a` and
  `landsat-c2-l2` (Landsat 8 and 9) on Planetary Computer (#10)
- Runtime dependency ogm-cube 0.3.0, for the grid (#10)
- `select`: group candidates into `Acquisition` objects, one per overpass, measure how much of the
  grid they cover and rank them by preferred source, coverage, cloud cover and closeness to a
  date, from metadata alone (#12)
- Runtime dependency shapely, for the footprints of items on the grid (#12)
- `download`: read the window of an acquisition over a grid into a cache the caller names, one
  GeoTIFF per item and asset in its own CRS and resolution, with scale, offset and nodata in the
  file, including the Sentinel-2 offset from processing baseline 04.00. Failures are returned as
  `AssetFailure`, not raised (#14)
- Runtime dependency rasterio, for reading and writing rasters (#14)
- `build_cube`: build a cube on a grid in one call. For each source it searches, selects and
  downloads the best acquisition, taking the next one if an asset fails, up to 3, and writes each
  asset as a layer named by source and asset, such as `s2_B04`, described from a fixed table:
  long name, units, band, wavelength, instrument, platform and time. `SCL` carries its classes;
  classes and bit flags are resampled with `nearest`. `BuildError` when no acquisition can be
  used (#16)
