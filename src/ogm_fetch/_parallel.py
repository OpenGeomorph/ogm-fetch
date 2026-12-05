"""Running a call for many items at once, such as reading many tiles.

One failed item does not stop the others. Each failure is logged in one line, and the batch ends
with a summary of the failures grouped by cause: a batch that loses many items to one cause says
so in one line instead of repeating the cause for every item.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Final

from ogm_fetch._retry import failure_message, redact_urls

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Done[T, R]:
    """An item whose call returned ``value``."""

    item: T
    value: R


@dataclass(frozen=True)
class Failed[T]:
    """An item whose call raised ``error``."""

    item: T
    error: Exception


type Outcome[T, R] = Done[T, R] | Failed[T]


def run_each[T, R](
    items: Iterable[T],
    call: Callable[[T], R],
    *,
    workers: int,
    label: str,
    logger: logging.Logger | None = None,
) -> list[Outcome[T, R]]:
    """The outcome of ``call`` for each item, computed in a pool of threads.

    Args:
        items: The items to call ``call`` with.
        call: The call for one item. An :class:`Exception` it raises becomes a :class:`Failed`
            outcome; it does not stop the other items.
        workers: How many items are worked on at the same time, at least 1.
        label: What the batch does, for log messages.
        logger: Where failures are logged; this module's logger if not given.

    Returns:
        One :class:`Done` or :class:`Failed` per item, in the order of ``items``.

    Raises:
        ValueError: If ``workers`` is less than 1.
    """
    if workers < 1:
        raise ValueError(f"workers must be at least 1, got {workers}")
    log = logger or _logger
    todo = list(items)
    outcomes: list[Outcome[T, R] | None] = [None] * len(todo)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures: dict[Future[R], int] = {pool.submit(call, item): i for i, item in enumerate(todo)}
        for future in as_completed(futures):
            index = futures[future]
            outcomes[index] = _outcome(todo[index], future, label, log)
    done = [outcome for outcome in outcomes if outcome is not None]
    summarise_failures([o for o in done if isinstance(o, Failed)], len(done), label, log)
    return done


def _outcome[T, R](item: T, future: Future[R], label: str, log: logging.Logger) -> Outcome[T, R]:
    try:
        return Done(item, future.result())
    except Exception as error:
        # The item, so that the reader knows what to fetch again; the traceback only on demand.
        log.warning("%s: %s failed: %s", label, redact_urls(repr(item)), failure_message(error))
        log.debug("%s: traceback for %s", label, redact_urls(repr(item)), exc_info=error)
        return Failed(item, error)


# A number standing on its own, with its sign. Digits that belong to a word stay, as in WGS84 and
# Sentinel-1.
_NUMBER: Final = r"(?:(?<![\w.])-|(?<![\w.-]))\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
# Four numbers in brackets, as a bounding box is printed: (-5.84, -16.1, -5.46, -15.78).
_BBOX: Final = re.compile(r"[(\[]\s*" + _NUMBER + r"(?:\s*,\s*" + _NUMBER + r"){3}\s*[)\]]")
_URL: Final = re.compile(r"[a-z][a-z0-9+.-]*://[^\s'\"<>]+", re.IGNORECASE)
# An absolute path, from a drive letter or a slash, but not a pair of words such as (vv/vh).
_PATH: Final = re.compile(r"(?<![\w(])(?:[A-Za-z]:[\\/]|/)[^\s,;)'\"]+")
_NUMBERS: Final = re.compile(_NUMBER)
# Long enough to tell causes apart, short enough for one line of the summary.
_REASON_LENGTH: Final = 200
_SUMMARY_ROWS: Final = 10


def reason(error: BaseException) -> str:
    """The cause of ``error``, without what differs from item to item.

    URLs, paths, bounding boxes and numbers are replaced by placeholders, so that the same cause
    for different items gives the same text. The whole message is made alike before it is
    shortened; shortening first would cut each message at a different place.
    """
    text = " ".join(failure_message(error).split())
    text = _BBOX.sub("<bbox>", text)
    text = _URL.sub("<url>", text)
    text = _PATH.sub("<path>", text)
    text = _NUMBERS.sub("<n>", text)
    return text[:_REASON_LENGTH]


def summarise_failures(
    failures: Sequence[Failed[object]], total: int, label: str, logger: logging.Logger
) -> None:
    """Log the failures of a batch grouped by cause, most frequent first; nothing if none failed.

    Args:
        failures: The failed items of the batch.
        total: How many items the batch had.
        label: What the batch does.
        logger: Where the summary is logged, as one warning.
    """
    if not failures:
        return
    counts = Counter(reason(failure.error) for failure in failures)
    rows = "".join(
        f"\n  {count:>5} x {cause}" for cause, count in counts.most_common(_SUMMARY_ROWS)
    )
    more = len(counts) - _SUMMARY_ROWS
    rest = f"\n  and {more} further causes" if more > 0 else ""
    logger.warning(
        "%s: %d of %d items failed, by cause:%s%s", label, len(failures), total, rows, rest
    )
