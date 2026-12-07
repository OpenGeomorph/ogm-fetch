"""Data acquisition for OpenGeomorph.

ogm-fetch searches, selects and downloads satellite and elevation data and builds datacubes from
them on a grid given by the caller.
"""

from __future__ import annotations

from importlib.metadata import version

from ogm_fetch._build import Build, BuildError, build_cube
from ogm_fetch._download import AssetFailure, Download, download
from ogm_fetch._retry import RetryError
from ogm_fetch._search import Candidate, search
from ogm_fetch._select import Acquisition, select
from ogm_fetch._stac import StacError

__all__ = [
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
]

__version__ = version("ogm-fetch")
