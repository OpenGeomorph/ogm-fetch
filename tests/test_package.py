from __future__ import annotations

from importlib.metadata import version

import ogm_fetch


def test_version_matches_installed_metadata() -> None:
    assert ogm_fetch.__version__ == version("ogm-fetch")
