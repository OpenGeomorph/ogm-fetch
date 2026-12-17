# ogm-fetch

ogm-fetch is the data acquisition of OpenGeomorph. It searches, selects and downloads satellite
and elevation data and builds datacubes from them on a grid given by the caller. It delivers
physical quantities, such as reflectance and elevation in metres; the datacube format itself is
defined by [ogm-cube](https://github.com/OpenGeomorph/ogm-cube).

The package is in alpha, and its API may still change. It finds what a source offers for a grid
and a period, selects among it, downloads the part over the grid and builds the datacube in one
call.

```{image} _static/pipeline.svg
:alt: build_cube runs search, select and download for a grid and a period, reading from Planetary Computer into a cache, and ogm-cube writes the cached rasters as layers of a cube; if an asset fails, the next acquisition is taken.
```

```{toctree}
:caption: Getting started
:maxdepth: 2

getting-started/installation
```

```{toctree}
:caption: User guide
:maxdepth: 2

user-guide/search
user-guide/select
user-guide/download
user-guide/build
```

```{toctree}
:caption: Development
:maxdepth: 2

development/index
```

```{toctree}
:caption: Reference
:maxdepth: 2

reference/api
reference/changelog
```
