# ogm-fetch <img src="https://github.com/OpenGeomorph/ogm-fetch/raw/main/docs/logo.svg" align="right" height="139" alt="ogm-fetch logo" />

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](https://github.com/OpenGeomorph/ogm-fetch/blob/main/LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-alpha-lightgrey)](https://github.com/OpenGeomorph/ogm-fetch#current-state)
[![CI](https://github.com/OpenGeomorph/ogm-fetch/actions/workflows/ci.yml/badge.svg)](https://github.com/OpenGeomorph/ogm-fetch/actions/workflows/ci.yml)

## About

ogm-fetch is the data acquisition of OpenGeomorph. It searches, selects and downloads satellite and elevation data
and builds datacubes from them on a grid given by the caller, with physical quantities such as reflectance and
elevation in metres.

## Current state

**Alpha.** Version 0.1.0 finds the items of Sentinel-2 L2A and Landsat 8 and 9 for a grid and a period,
ranks their overpasses by coverage and cloud cover, downloads the part over the grid with its decoding and builds
the datacube in one call. The API may still change before 1.0.

## Scope

* Search, select and download satellite and elevation data, each step usable on its own
* Build a datacube on a grid given by the caller, as one call
* Deliver physical quantities, with the provenance of every layer

Out of scope:

* The datacube format and assembling rasters onto the grid (ogm-cube)
* Model-specific encoding of the data
* Computing embeddings (ogm-embed)

## Installation

```bash
uv add "ogm-fetch @ git+https://github.com/OpenGeomorph/ogm-fetch@v0.1.0"
```

Without `@v0.1.0`, the latest state of `main` is installed.

## Usage

```python
from ogm_cube import Grid
from ogm_fetch import download, search, select

grid = Grid("EPSG:32633", (10.0, 10.0), (500_000.0, 4_964_000.0, 536_000.0, 5_000_000.0))

candidates = search(grid, "2024-06-01/2024-08-31", "sentinel-2-l2a", max_cloud_cover=20)
best = select(candidates, grid)[0]
result = download(best, grid, ["B04", "B08", "SCL"], "cache")
print(best.day, best.coverage, result.files["B04"])
```

## Part of OpenGeomorph

ogm-fetch builds the datacubes that the other OpenGeomorph libraries read; their format is defined by ogm-cube.
See [OpenGeomorph](https://github.com/OpenGeomorph) for all packages.

## Links

* [Documentation](https://opengeomorph.github.io/ogm-fetch/)
* [Changelog](https://github.com/OpenGeomorph/ogm-fetch/blob/main/CHANGELOG.md)
* [How to cite](https://github.com/OpenGeomorph/ogm-fetch/blob/main/CITATION.cff)
* [Contributing](https://github.com/OpenGeomorph/.github/blob/main/CONTRIBUTING.md)
* License: GNU General Public License v3.0 or later
  ([GPL-3.0-or-later](https://github.com/OpenGeomorph/ogm-fetch/blob/main/LICENSE))
