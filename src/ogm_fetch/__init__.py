"""Data acquisition for OpenGeomorph.

ogm-fetch searches, selects and downloads satellite and elevation data and builds datacubes from
them on a grid given by the caller.
"""

from __future__ import annotations

from importlib.metadata import version

__version__ = version("ogm-fetch")
