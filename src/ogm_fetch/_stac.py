"""Searching STAC catalogues and signing the hrefs of their assets.

A catalogue is opened on first use and then shared between threads. Searches are retried after
transient errors. Assets on Planetary Computer are signed only just before they are opened,
since their access token lasts about an hour.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Final

import planetary_computer
from pystac import Item, STACError
from pystac_client import Client
from pystac_client.exceptions import APIError

from ogm_fetch._retry import RetryPolicy, retry

PLANETARY_COMPUTER: Final = "https://planetarycomputer.microsoft.com/api/stac/v1"

_catalogues: dict[str, Client] = {}
_catalogues_lock: Final = threading.Lock()


class StacError(RuntimeError):
    """A STAC API answered with an error; the message starts with the HTTP status if known."""


def catalogue(url: str, *, policy: RetryPolicy | str = "stac") -> Client:
    """The catalogue at ``url``, opened on first use and shared afterwards.

    Args:
        url: The landing page of a STAC API.
        policy: How opening is retried after transient errors.

    Raises:
        StacError: If the catalogue cannot be opened.
        RetryError: If opening failed with a transient error on every attempt.
    """
    # One lock for all catalogues: opening is rare, and each URL is opened only once.
    with _catalogues_lock:
        if url not in _catalogues:
            _catalogues[url] = retry(
                lambda: _answered(lambda: Client.open(url)), policy, label=f"open {url}"
            )
        return _catalogues[url]


def search(
    url: str,
    collections: Sequence[str],
    bbox: tuple[float, float, float, float],
    period: str,
    *,
    query: Mapping[str, Mapping[str, object]] | None = None,
    limit: int | None = None,
    policy: RetryPolicy | str = "stac",
) -> list[Item]:
    """The items of ``collections`` that intersect ``bbox`` within ``period``.

    Args:
        url: The landing page of a STAC API.
        collections: The IDs of the collections to search.
        bbox: The extent as ``(west, south, east, north)`` in degrees of WGS84. West may be
            greater than east for an extent across the antimeridian.
        period: A single time or an interval in RFC 3339, such as ``"2024-06-01/2024-08-31"``.
        query: Conditions on item properties in the STAC query extension, such as
            ``{"eo:cloud_cover": {"lt": 20}}``.
        limit: The most items to return; all if not given.
        policy: How the search is retried after transient errors.

    Returns:
        The items in the order the catalogue returns them.

    Raises:
        ValueError: If ``bbox`` is not an extent in degrees, for example one in metres.
        StacError: If the catalogue answers with an error.
        RetryError: If the search failed with a transient error on every attempt.
    """
    _check_bbox(bbox)
    client = catalogue(url, policy=policy)

    def run() -> list[Item]:
        found = client.search(
            collections=list(collections),
            bbox=list(bbox),
            datetime=period,
            query=dict(query) if query is not None else None,
            max_items=limit,
        )
        return list(found.items())

    label = f"search {', '.join(collections)} in {url}"
    return retry(lambda: _answered(run), policy, label=label)


def signed(href: str, url: str, *, policy: RetryPolicy | str = "stac") -> str:
    """``href`` ready to open: signed if it comes from Planetary Computer, otherwise as given.

    Sign a href just before it is opened, not when it is found: the token lasts about an hour.

    Args:
        href: The href of an asset.
        url: The landing page of the catalogue the asset was found in.
        policy: How getting a token is retried after transient errors.
    """
    if url != PLANETARY_COMPUTER:
        return href
    return retry(lambda: str(planetary_computer.sign_url(href)), policy, label=f"sign {href}")


def _answered[R](call: Callable[[], R]) -> R:
    """The result of ``call``, with an error of the API turned into a :class:`StacError`.

    pystac-client puts only the body of an error response in its message, and pystac wraps it
    when it reads the catalogue again. The status is put in front of the body, so that a 503 is
    recognised as transient whatever the server writes.
    """
    try:
        return call()
    except (APIError, STACError) as error:
        cause = _api_error(error)
        if cause is None:
            raise
        status = getattr(cause, "status_code", None)
        prefix = f"HTTP {status}: " if status is not None else ""
        raise StacError(f"{prefix}{cause}") from error


def _api_error(error: BaseException | None) -> APIError | None:
    """The first :class:`APIError` in the chain of ``error``, if there is one."""
    while error is not None and not isinstance(error, APIError):
        error = error.__cause__ or error.__context__
    return error


def _check_bbox(bbox: tuple[float, float, float, float]) -> None:
    west, south, east, north = bbox
    if not all(-180 <= x <= 180 for x in (west, east)) or not -90 <= south <= north <= 90:
        raise ValueError(
            "bbox must be (west, south, east, north) in degrees of WGS84 with south <= north, "
            f"got {bbox}"
        )
