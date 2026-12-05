# ogm-fetch

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](https://github.com/OpenGeomorph/ogm-fetch/blob/main/LICENSE)
[![Status: design](https://img.shields.io/badge/status-design-lightgrey)](https://github.com/OpenGeomorph/ogm-fetch#current-state)
[![CI](https://github.com/OpenGeomorph/ogm-fetch/actions/workflows/ci.yml/badge.svg)](https://github.com/OpenGeomorph/ogm-fetch/actions/workflows/ci.yml)

## About

ogm-fetch is the data acquisition of OpenGeomorph. It searches, selects and downloads satellite and elevation data
and builds datacubes from them on a grid given by the caller, with physical quantities such as reflectance and
elevation in metres.

## Current state

**Design.** The package setup is in place; searching, selecting and downloading are being designed.

## Scope

* Search, select and download satellite and elevation data, each step usable on its own
* Build a datacube on a grid given by the caller, as one call
* Deliver physical quantities, with the provenance of every layer

Out of scope:

* The datacube format and assembling rasters onto the grid (ogm-cube)
* Model-specific encoding of the data
* Computing embeddings (ogm-embed)

## Part of OpenGeomorph

ogm-fetch builds the datacubes that the other OpenGeomorph libraries read; their format is defined by ogm-cube.
See [OpenGeomorph](https://github.com/OpenGeomorph) for all packages.

## Links

* [Changelog](https://github.com/OpenGeomorph/ogm-fetch/blob/main/CHANGELOG.md)
* [Contributing](https://github.com/OpenGeomorph/.github/blob/main/CONTRIBUTING.md)
* License: GNU General Public License v3.0 or later
  ([GPL-3.0-or-later](https://github.com/OpenGeomorph/ogm-fetch/blob/main/LICENSE))
