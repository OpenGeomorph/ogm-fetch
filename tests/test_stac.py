from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest

from ogm_fetch import _stac
from ogm_fetch._retry import RetryError, RetryPolicy
from ogm_fetch._stac import PLANETARY_COMPUTER, StacError, catalogue, search, signed

# Retries without waiting.
_FAST = RetryPolicy(attempts=3, base_wait=0.0, jitter=False, transient=("503",))
_BBOX = (14.0, 44.0, 15.0, 45.0)
_CONFORMS = [
    "https://api.stacspec.org/v1.0.0/core",
    "https://api.stacspec.org/v1.0.0/item-search",
    "https://api.stacspec.org/v1.0.0/item-search#query",
]


def _item(name: str) -> dict[str, Any]:
    return {
        "type": "Feature",
        "stac_version": "1.0.0",
        "id": name,
        "geometry": {
            "type": "Polygon",
            "coordinates": [[[14, 44], [15, 44], [15, 45], [14, 45], [14, 44]]],
        },
        "bbox": [14, 44, 15, 45],
        "properties": {"datetime": "2024-06-01T10:00:00Z"},
        "links": [],
        "assets": {},
        "collection": "sentinel-2-l2a",
    }


@dataclass
class _Api:
    """What the local STAC API answers, and what it was asked."""

    url: str
    pages: list[list[str]] = field(default_factory=lambda: [["a", "b"]])
    # Errors to answer with, in turn, for requests whose path starts with the key.
    failures: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    requests: list[tuple[str, str, dict[str, Any] | None]] = field(default_factory=list)

    def landing_page(self) -> dict[str, Any]:
        return {
            "type": "Catalog",
            "stac_version": "1.0.0",
            "id": "test",
            "description": "A local STAC API for tests",
            "conformsTo": _CONFORMS,
            "links": [
                {"rel": "self", "href": f"{self.url}/", "type": "application/json"},
                {"rel": "root", "href": f"{self.url}/", "type": "application/json"},
                {
                    "rel": "search",
                    "href": f"{self.url}/search",
                    "type": "application/geo+json",
                    "method": "POST",
                },
            ],
        }

    def page(self, number: int) -> dict[str, Any]:
        links = []
        if number + 1 < len(self.pages):
            links.append(
                {
                    "rel": "next",
                    "href": f"{self.url}/search?page={number + 1}",
                    "type": "application/geo+json",
                    "method": "GET",
                }
            )
        return {
            "type": "FeatureCollection",
            "features": [_item(name) for name in self.pages[number]],
            "links": links,
        }


class _Handler(BaseHTTPRequestHandler):
    api: ClassVar[_Api]

    def do_GET(self) -> None:
        self._answer(None)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        self._answer(json.loads(self.rfile.read(length) or b"{}"))

    def _answer(self, body: dict[str, Any] | None) -> None:
        api = self.api
        api.requests.append((self.command, self.path, body))
        failures = next(
            (queue for prefix, queue in api.failures.items() if self.path.startswith(prefix)), []
        )
        if failures:
            status, text = failures.pop(0)
            self._send(status, text.encode())
        elif self.path == "/":
            self._send(200, json.dumps(api.landing_page()).encode())
        elif self.path.startswith("/search"):
            number = int(self.path.partition("page=")[2] or 0)
            self._send(200, json.dumps(api.page(number)).encode())
        else:
            self._send(404, b"not found")

    def _send(self, status: int, payload: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def api() -> Iterator[_Api]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    state = _Api(url=f"http://127.0.0.1:{server.server_port}")
    _Handler.api = state
    # A short poll interval, so that shutting the server down does not take half a second.
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def _fresh_catalogues() -> Iterator[None]:
    _stac._catalogues.clear()
    yield
    _stac._catalogues.clear()


def _searches(api: _Api) -> list[dict[str, Any] | None]:
    return [body for method, path, body in api.requests if path.startswith("/search")]


class TestCatalogue:
    def test_a_catalogue_is_opened_once_and_shared(self, api: _Api) -> None:
        assert catalogue(api.url) is catalogue(api.url)
        assert [path for _, path, _ in api.requests] == ["/"]

    def test_threads_opening_one_catalogue_share_it(self, api: _Api) -> None:
        opened: list[object] = []
        threads = [
            threading.Thread(target=lambda: opened.append(catalogue(api.url))) for _ in range(8)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len({id(client) for client in opened}) == 1
        assert [path for _, path, _ in api.requests] == ["/"]

    def test_opening_is_retried_after_a_transient_error(self, api: _Api) -> None:
        api.failures = {"/": [(503, "upstream unavailable")]}
        catalogue(api.url, policy=_FAST)
        assert [path for _, path, _ in api.requests] == ["/", "/"]


class TestSearch:
    def test_items_are_found(self, api: _Api) -> None:
        items = search(api.url, ["sentinel-2-l2a"], _BBOX, "2024-06-01/2024-08-31")
        assert [item.id for item in items] == ["a", "b"]

    def test_the_search_asks_for_what_was_given(self, api: _Api) -> None:
        search(
            api.url,
            ["sentinel-2-l2a"],
            _BBOX,
            "2024-06-01/2024-08-31",
            query={"eo:cloud_cover": {"lt": 20}},
        )
        [body] = _searches(api)
        assert body is not None
        assert body["collections"] == ["sentinel-2-l2a"]
        assert body["bbox"] == list(_BBOX)
        assert body["datetime"] == "2024-06-01T00:00:00Z/2024-08-31T23:59:59Z"
        assert body["query"] == {"eo:cloud_cover": {"lt": 20}}

    def test_all_pages_are_read(self, api: _Api) -> None:
        api.pages = [["a", "b"], ["c"]]
        items = search(api.url, ["sentinel-2-l2a"], _BBOX, "2024")
        assert [item.id for item in items] == ["a", "b", "c"]

    def test_limit_stops_after_that_many_items(self, api: _Api) -> None:
        api.pages = [["a", "b"], ["c"]]
        items = search(api.url, ["sentinel-2-l2a"], _BBOX, "2024", limit=2)
        assert [item.id for item in items] == ["a", "b"]

    def test_a_transient_error_is_retried_by_its_status(self, api: _Api) -> None:
        catalogue(api.url)
        api.failures = {"/search": [(503, "upstream unavailable")]}
        items = search(api.url, ["sentinel-2-l2a"], _BBOX, "2024", policy=_FAST)
        assert [item.id for item in items] == ["a", "b"]
        assert len(_searches(api)) == 2

    def test_a_transient_error_while_the_catalogue_is_read_again_is_retried(
        self, api: _Api
    ) -> None:
        # pystac reads the landing page again before a search and wraps its errors.
        catalogue(api.url)
        api.failures = {"/": [(503, "upstream unavailable")]}
        items = search(api.url, ["sentinel-2-l2a"], _BBOX, "2024", policy=_FAST)
        assert [item.id for item in items] == ["a", "b"]

    def test_an_error_that_is_not_transient_is_not_retried(self, api: _Api) -> None:
        catalogue(api.url)
        api.failures = {"/search": [(400, "unknown collection")]}
        with pytest.raises(StacError, match="HTTP 400: unknown collection"):
            search(api.url, ["nothing"], _BBOX, "2024", policy=_FAST)
        assert len(_searches(api)) == 1

    def test_a_server_that_keeps_failing_ends_the_search(self, api: _Api) -> None:
        catalogue(api.url)
        api.failures = {"/search": [(503, "busy")] * 3}
        with pytest.raises(RetryError, match="HTTP 503: busy"):
            search(api.url, ["sentinel-2-l2a"], _BBOX, "2024", policy=_FAST)

    @pytest.mark.parametrize(
        "bbox",
        [
            (500_000.0, 4_964_000.0, 536_000.0, 5_000_000.0),
            (14.0, 45.0, 15.0, 44.0),
            (14.0, -91.0, 15.0, 44.0),
            (-181.0, 44.0, 15.0, 45.0),
        ],
    )
    def test_a_bbox_that_is_not_in_degrees_is_rejected(
        self, api: _Api, bbox: tuple[float, float, float, float]
    ) -> None:
        with pytest.raises(ValueError, match="degrees of WGS84"):
            search(api.url, ["sentinel-2-l2a"], bbox, "2024")
        assert api.requests == []

    def test_a_bbox_across_the_antimeridian_is_accepted(self, api: _Api) -> None:
        search(api.url, ["sentinel-2-l2a"], (179.0, -17.0, -179.0, -16.0), "2024")
        [body] = _searches(api)
        assert body is not None
        assert body["bbox"] == [179.0, -17.0, -179.0, -16.0]


class TestErrors:
    def test_a_stac_error_without_an_api_error_propagates(self) -> None:
        error = _stac.STACError("not a STAC object")

        def broken() -> None:
            raise error

        with pytest.raises(_stac.STACError) as raised:
            _stac._answered(broken)
        assert raised.value is error


class TestSigned:
    _HREF = "https://example.blob.core.windows.net/container/B04.tif"

    def test_a_href_from_planetary_computer_is_signed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_stac.planetary_computer, "sign_url", lambda href: f"{href}?sig=x")
        assert signed(self._HREF, PLANETARY_COMPUTER) == f"{self._HREF}?sig=x"

    def test_a_href_from_another_catalogue_stays(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail(href: str) -> str:
            raise AssertionError("must not be signed")

        monkeypatch.setattr(_stac.planetary_computer, "sign_url", fail)
        assert signed(self._HREF, "https://earth-search.aws.element84.com/v1") == self._HREF

    def test_getting_a_token_is_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        answers: list[str | Exception] = [OSError("503 Server Error"), "signed"]

        def sign(href: str) -> str:
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(_stac.planetary_computer, "sign_url", sign)
        assert signed(self._HREF, PLANETARY_COMPUTER, policy=_FAST) == "signed"
