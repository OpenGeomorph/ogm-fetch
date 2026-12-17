"""Sphinx configuration for the ogm-fetch documentation.

Pages are written in Markdown (MyST); the API reference is generated from the docstrings.
"""

from __future__ import annotations

from importlib.metadata import version as _version

# -- Project information -----------------------------------------------------

project = "ogm-fetch"
author = "OpenGeomorph contributors"
copyright = "2026, OpenGeomorph contributors"
release = _version("ogm-fetch")
version = release

# -- General configuration ---------------------------------------------------

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinx.ext.intersphinx",
    "sphinx_rtd_theme",
]

source_suffix = {".md": "markdown"}
root_doc = "index"
exclude_patterns = ["_build", "build"]

myst_enable_extensions = ["colon_fence", "deflist"]
myst_heading_anchors = 3

autodoc_member_order = "bysource"
autodoc_typehints = "description"

napoleon_google_docstring = True
napoleon_numpy_docstring = False
# Fields listed under "Attributes:" become :ivar: entries, so they do not collide with the
# attributes autodoc documents itself.
napoleon_use_ivar = True

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "ogm_cube": ("https://opengeomorph.github.io/ogm-cube/", None),
    "pystac": ("https://pystac.readthedocs.io/en/stable/", None),
}

# Every cross-reference must resolve, so a renamed class or method breaks the build.
nitpicky = True

# -- HTML output -------------------------------------------------------------

html_theme = "sphinx_rtd_theme"
html_title = f"ogm-fetch {release}"
html_logo = "../logo.svg"
html_theme_options = {"navigation_depth": 3, "logo_only": False}
html_context = {
    "display_github": True,
    "github_user": "OpenGeomorph",
    "github_repo": "ogm-fetch",
    "github_version": "main",
    "conf_py_path": "/docs/source/",
}
