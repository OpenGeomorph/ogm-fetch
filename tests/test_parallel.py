from __future__ import annotations

import logging
import threading

import pytest

from ogm_fetch._parallel import Done, Failed, reason, run_each, summarise_failures
from ogm_fetch._retry import RetryError

_LOGGER = "ogm_fetch._parallel"


def _square(number: int) -> int:
    return number * number


def _odd_fails(number: int) -> int:
    if number % 2:
        raise ValueError(f"{number} is odd")
    return number


def _no_coverage(number: int) -> int:
    # Each message names its own path and numbers, as real failures do.
    raise RuntimeError(
        f"DEM coverage for scene /data/scene_{number:03d}.tif is only 0.{number}% valid"
    )


class TestOutcomes:
    def test_every_item_gets_its_value_in_the_order_given(self) -> None:
        outcomes = run_each(range(20), _square, workers=4, label="square")
        assert outcomes == [Done(n, n * n) for n in range(20)]

    def test_a_failure_stops_only_its_own_item(self) -> None:
        outcomes = run_each(range(6), _odd_fails, workers=3, label="odd")
        assert [type(o) for o in outcomes] == [Done, Failed] * 3
        failed = outcomes[1]
        assert isinstance(failed, Failed)
        assert failed.item == 1
        assert str(failed.error) == "1 is odd"

    def test_a_value_of_none_is_a_result_not_a_failure(self) -> None:
        assert run_each([1], lambda _: None, workers=1, label="none") == [Done(1, None)]

    def test_no_items_give_no_outcomes(self) -> None:
        assert run_each([], _square, workers=2, label="empty") == []

    def test_items_are_worked_on_at_the_same_time(self) -> None:
        # Each call waits for the other; with one thread at a time this would time out.
        barrier = threading.Barrier(2, timeout=5)

        def meet(number: int) -> int:
            barrier.wait()
            return number

        outcomes = run_each([1, 2], meet, workers=2, label="both")
        assert outcomes == [Done(1, 1), Done(2, 2)]

    def test_items_can_be_any_iterable(self) -> None:
        outcomes = run_each((n for n in range(3)), _square, workers=2, label="generator")
        assert [o.item for o in outcomes] == [0, 1, 2]

    @pytest.mark.parametrize("workers", [0, -1])
    def test_fewer_than_one_worker_is_rejected(self, workers: int) -> None:
        with pytest.raises(ValueError, match=f"workers must be at least 1, got {workers}"):
            run_each([1], _square, workers=workers, label="none")

    def test_an_interrupt_is_not_caught(self) -> None:
        def interrupt(_: int) -> int:
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run_each([1], interrupt, workers=1, label="interrupt")


class TestLogging:
    def test_each_failure_is_one_line_naming_the_item(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            run_each(range(4), _odd_fails, workers=2, label="read tiles")
        lines = [r for r in caplog.records if " failed: " in r.getMessage()]
        assert sorted(r.getMessage() for r in lines) == [
            "read tiles: 1 failed: ValueError: 1 is odd",
            "read tiles: 3 failed: ValueError: 3 is odd",
        ]
        assert all(r.exc_info is None for r in lines)

    def test_the_traceback_is_logged_at_debug_level(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            run_each([1], _odd_fails, workers=1, label="odd")
        debug = [r for r in caplog.records if r.levelno == logging.DEBUG]
        assert len(debug) == 1
        assert debug[0].exc_info is not None

    def test_the_failures_of_a_batch_are_summarised_by_cause(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            run_each(range(12), _no_coverage, workers=4, label="dem")
        summaries = [r.getMessage() for r in caplog.records if "by cause" in r.getMessage()]
        assert len(summaries) == 1
        assert summaries[0] == (
            "dem: 12 of 12 items failed, by cause:\n"
            "     12 x RuntimeError: DEM coverage for scene <path> is only <n>% valid"
        )

    def test_a_batch_without_failures_logs_nothing(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            run_each(range(3), _square, workers=2, label="square")
        assert caplog.text == ""

    def test_the_given_logger_is_used(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="fetch-test"):
            run_each(
                [1], _odd_fails, workers=1, label="odd", logger=logging.getLogger("fetch-test")
            )
        assert {r.name for r in caplog.records} == {"fetch-test"}

    def test_tokens_do_not_reach_the_log(self, caplog: pytest.LogCaptureFixture) -> None:
        url = "https://data.example.org/B04.tif?sig=SECRET"

        def unavailable(href: str) -> int:
            raise OSError(f"503 for {href}")

        with caplog.at_level(logging.DEBUG, logger=_LOGGER):
            run_each([url], unavailable, workers=1, label="read")
        messages = " ".join(r.getMessage() for r in caplog.records)
        assert "data.example.org/B04.tif" in messages
        assert "SECRET" not in messages


class TestSummary:
    def test_distinct_causes_stay_distinct(self, caplog: pytest.LogCaptureFixture) -> None:
        def mixed(number: int) -> int:
            if number % 2:
                raise RuntimeError(f"DEM coverage for /data/s_{number}.tif is only 0.0% valid")
            raise ValueError(f"no source covers /data/s_{number}.tif")

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            run_each(range(8), mixed, workers=4, label="dem")
        summary = next(r.getMessage() for r in caplog.records if "by cause" in r.getMessage())
        assert "4 x RuntimeError" in summary
        assert "4 x ValueError" in summary

    def test_only_the_most_frequent_causes_are_listed(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        failures = [Failed(i, KeyError(f"code {chr(97 + i)}")) for i in range(12)]
        logger = logging.getLogger("summary-test")
        with caplog.at_level(logging.WARNING, logger="summary-test"):
            summarise_failures(failures, 20, "codes", logger)
        message = caplog.records[0].getMessage()
        assert message.startswith("codes: 12 of 20 items failed, by cause:")
        assert message.count(" x KeyError") == 10
        assert message.endswith("and 2 further causes")


class TestReason:
    def test_one_cause_is_one_reason_whatever_its_coordinates(self) -> None:
        reasons = {
            reason(RuntimeError(message))
            for message in (
                "No Sentinel-1 items for scene /mnt/c/scene_S2B_T02KPD.tif "
                "(WGS84 bbox=(-170.04997107670587, -19.189244513091786, -169.6796543252, -18.98)).",
                "No Sentinel-1 items for scene /mnt/c/scene_LC09_128068.tif "
                "(WGS84 bbox=(96.73431350716771, -12.333070177475518, 97.10414694312338, -11.97)).",
            )
        }
        assert reasons == {
            "RuntimeError: No Sentinel-1 items for scene <path> (WGS84 bbox=<bbox>)."
        }

    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("No dual-pol (vv/vh) items", "ValueError: No dual-pol (vv/vh) items"),
            ("tile C:\\data\\a.tif is empty", "ValueError: tile <path> is empty"),
            ("open https://x.org/a.tif?sig=1 failed", "ValueError: open <url> failed"),
            ("bounds [1.5, 2, 3e5, -4] are empty", "ValueError: bounds <bbox> are empty"),
            ("value -3.5 and 1e-3 out of range", "ValueError: value <n> and <n> out of range"),
            ("EPSG:32633 and WGS84 differ", "ValueError: EPSG:<n> and WGS84 differ"),
            ("Sentinel-1 at -3 dB", "ValueError: Sentinel-1 at <n> dB"),
        ],
    )
    def test_what_differs_per_item_is_replaced(self, message: str, expected: str) -> None:
        assert reason(ValueError(message)) == expected

    def test_the_cause_of_a_retry_is_part_of_the_reason(self) -> None:
        error = RetryError("read failed 3 times: 503")
        error.__cause__ = OSError("503 Service Unavailable")
        assert reason(error) == (
            "RetryError: read failed <n> times: <n> <- OSError: <n> Service Unavailable"
        )

    def test_a_long_reason_is_shortened_after_it_is_made_alike(self) -> None:
        text = reason(ValueError("x" * 300))
        assert len(text) == 200
