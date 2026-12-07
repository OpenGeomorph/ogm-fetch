"""Retrying calls that fail for a moment, such as a request to a busy server.

Catalogues and data servers fail now and then with a 503 or a timeout. Only such transient errors
are retried: a 404 does not go away by waiting, and retrying it would spend the whole backoff on
an item that never appears.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final
from urllib.parse import urlsplit, urlunsplit

_logger = logging.getLogger(__name__)

# Lowercase parts of error messages that mark a failure worth waiting for.
_TRANSIENT_HTTP: Final = (
    "502",
    "503",
    "504",
    "bad gateway",
    "timed out",
    "timeout",
    "connection",
)


@dataclass(frozen=True)
class RetryPolicy:
    """How often a call is tried, how long to wait in between, and which errors are transient.

    Attributes:
        attempts: How often the call is tried in all, at least 1.
        base_wait: Seconds to wait after the first failure; the wait doubles after each further
            one.
        jitter: Whether each wait is shortened by a random amount of up to half, so that many
            clients that failed together do not retry together.
        transient: Lowercase parts of an error message that mark the error as transient. If
            empty, every error is transient; the exceptions given to :func:`retry` then decide
            alone.
    """

    attempts: int
    base_wait: float
    jitter: bool
    transient: tuple[str, ...]

    def __post_init__(self) -> None:
        # With no attempt the call would never run, yet the caller would get a failure.
        if self.attempts < 1:
            raise ValueError(f"attempts must be at least 1, got {self.attempts}")
        if not self.base_wait >= 0:
            raise ValueError(f"base_wait must be 0 or more seconds, got {self.base_wait}")


PRESETS: Final[Mapping[str, RetryPolicy]] = MappingProxyType(
    {
        # STAC APIs. Planetary Computer reports a query that took too long as "The request
        # exceeded the maximum allowed time, please try again.", without the word timeout.
        "stac": RetryPolicy(
            attempts=8,
            base_wait=2.0,
            jitter=True,
            transient=(*_TRANSIENT_HTTP, "read failed", "maximum allowed time"),
        ),
        # Reading rasters over HTTP with GDAL. Blob storage fails now and then while a tile is
        # read, which GDAL reports as a failed block read rather than as an HTTP status.
        "rasterio_io": RetryPolicy(
            attempts=5,
            base_wait=2.0,
            jitter=True,
            transient=(
                *_TRANSIENT_HTTP,
                "curl error",
                "read failed",
                "ireadblock failed",
                "tiffreadencodedtile",
            ),
        ),
        # OGC Web Coverage Services, which answer slowly and are retried less often.
        "wcs": RetryPolicy(attempts=4, base_wait=5.0, jitter=False, transient=_TRANSIENT_HTTP),
    }
)


class RetryError(RuntimeError):
    """A call failed with a transient error on every attempt; the last error is its cause."""


def retry[R](
    call: Callable[[], R],
    policy: RetryPolicy | str,
    *,
    exceptions: tuple[type[Exception], ...] = (Exception,),
    label: str = "operation",
    logger: logging.Logger | None = None,
    sleep: Callable[[float], object] = time.sleep,
) -> R:
    """The result of ``call``, tried again after transient errors.

    Args:
        call: The call to make, without arguments.
        policy: A :class:`RetryPolicy`, or the name of one in :data:`PRESETS`.
        exceptions: The exceptions that may be retried; any other propagates at once.
        label: What the call does, for log and error messages.
        logger: Where each retry is logged as a warning; this module's logger if not given.
        sleep: The function that waits a number of seconds.

    Returns:
        What ``call`` returned.

    Raises:
        RetryError: If every attempt failed with a transient error.
        Exception: The error of ``call`` itself if it is not transient; it is not retried.
    """
    rules = PRESETS[policy] if isinstance(policy, str) else policy
    log = logger or _logger
    for attempt in range(1, rules.attempts + 1):
        try:
            return call()
        except exceptions as error:
            if not _is_transient(error, rules):
                raise
            if attempt == rules.attempts:
                raise RetryError(
                    f"{redact_urls(label)} failed {rules.attempts} times: {redact_urls(str(error))}"
                ) from error
            wait = _wait(rules, attempt)
            log.warning(
                "%s failed (attempt %d/%d), retrying in %.1f s: %s",
                redact_urls(label),
                attempt,
                rules.attempts,
                wait,
                redact_urls(str(error)),
            )
            sleep(wait)
    raise AssertionError("unreachable: the last attempt returns or raises")  # pragma: no cover


def _is_transient(error: Exception, rules: RetryPolicy) -> bool:
    message = str(error).lower()
    return not rules.transient or any(part in message for part in rules.transient)


def _wait(rules: RetryPolicy, attempt: int) -> float:
    """Seconds to wait after the failed attempt ``attempt``, counted from 1."""
    wait = rules.base_wait * 2.0 ** (attempt - 1)
    # Not for security: the jitter only spreads out clients that failed together.
    return wait * random.uniform(0.5, 1.0) if rules.jitter else wait  # nosec B311


# A URL of any scheme, up to white space or a quote around it.
_URL: Final = re.compile(r"[a-z][a-z0-9+.-]*://[^\s'\"<>]+", re.IGNORECASE)
# GDAL options after a virtual file system, such as /vsicurl?url=...&header=..., can hold tokens.
_GDAL_OPTIONS: Final = re.compile(r"(/vsi[a-z0-9_]+)\?[^\s'\"<>]*", re.IGNORECASE)


def redact_urls(text: str) -> str:
    """``text`` with credentials, query strings and fragments removed from every URL in it.

    Signed URLs carry access tokens in their query and URLs can hold a user name and password;
    neither belongs in a log or an error message. A URL inside a GDAL path such as
    ``/vsicurl/https://...`` is cleaned as well, and so are GDAL options after ``/vsi...?``.
    Other text is left as it is.
    """
    return _URL.sub(_redacted_url, _GDAL_OPTIONS.sub(r"\1", text))


def _redacted_url(match: re.Match[str]) -> str:
    parts = urlsplit(match.group())
    host = parts.netloc.rpartition("@")[2]
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


# Enough to reach the error that started a chain, short enough for one line.
_MAX_CAUSES: Final = 4


def failure_message(error: BaseException) -> str:
    """``error`` and what caused it as one line, with URLs redacted.

    A :class:`RetryError` says that a call gave up; its causes say why.
    """
    parts: list[str] = []
    current: BaseException | None = error
    while current is not None and len(parts) < _MAX_CAUSES:
        parts.append(f"{type(current).__name__}: {current}")
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return redact_urls(" <- ".join(parts))
