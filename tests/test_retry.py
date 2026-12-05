from __future__ import annotations

import logging
from collections.abc import Callable

import pytest

from ogm_fetch._retry import (
    PRESETS,
    RetryError,
    RetryPolicy,
    failure_message,
    redact_urls,
    retry,
)

# No jitter, so the waits are exact.
_THREE: RetryPolicy = RetryPolicy(attempts=3, base_wait=1.0, jitter=False, transient=("503",))


class _Waits:
    """Records the waits instead of sleeping."""

    def __init__(self) -> None:
        self.seconds: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


@pytest.fixture
def waits() -> _Waits:
    return _Waits()


def _failing(*errors: Exception) -> Callable[[], str]:
    """A call that raises ``errors`` in turn and then returns "ok"."""
    queue = list(errors)
    calls: list[None] = []

    def call() -> str:
        calls.append(None)
        if queue:
            raise queue.pop(0)
        return "ok"

    call.calls = calls  # type: ignore[attr-defined]
    return call


class TestSuccess:
    def test_a_call_that_succeeds_is_made_once(self, waits: _Waits) -> None:
        call = _failing()
        assert retry(call, _THREE, sleep=waits) == "ok"
        assert len(call.calls) == 1  # type: ignore[attr-defined]
        assert waits.seconds == []

    def test_transient_errors_are_retried_until_the_call_succeeds(self, waits: _Waits) -> None:
        call = _failing(RuntimeError("503"), RuntimeError("503 again"))
        assert retry(call, _THREE, sleep=waits) == "ok"
        assert waits.seconds == [1.0, 2.0]


class TestTransient:
    def test_an_error_that_is_not_transient_propagates_at_once(self, waits: _Waits) -> None:
        error = RuntimeError("404 not found")
        with pytest.raises(RuntimeError) as raised:
            retry(_failing(error), _THREE, sleep=waits)
        assert raised.value is error
        assert waits.seconds == []

    def test_an_exception_not_given_is_not_retried(self, waits: _Waits) -> None:
        with pytest.raises(KeyError):
            retry(_failing(KeyError("503")), _THREE, exceptions=(OSError,), sleep=waits)
        assert waits.seconds == []

    @pytest.mark.parametrize(
        "message",
        [
            "503 Server Error",
            "502 Bad Gateway",
            "Read timed out",
            "Connection aborted",
            "The request exceeded the maximum allowed time, please try again.",
        ],
    )
    def test_the_stac_preset_retries_what_servers_report(self, message: str, waits: _Waits) -> None:
        assert retry(_failing(RuntimeError(message)), "stac", sleep=waits) == "ok"
        assert len(waits.seconds) == 1

    def test_messages_are_compared_without_case(self, waits: _Waits) -> None:
        assert retry(_failing(RuntimeError("TIMED OUT")), "stac", sleep=waits) == "ok"

    def test_without_transient_parts_every_given_exception_is_retried(self, waits: _Waits) -> None:
        policy = RetryPolicy(attempts=2, base_wait=1.0, jitter=False, transient=())
        call = _failing(OSError("anything at all"))
        assert retry(call, policy, exceptions=(OSError,), sleep=waits) == "ok"


class TestGivingUp:
    def test_the_call_is_made_as_often_as_the_policy_says(self, waits: _Waits) -> None:
        call = _failing(*[RuntimeError("503")] * 5)
        with pytest.raises(RetryError):
            retry(call, _THREE, sleep=waits)
        assert len(call.calls) == 3  # type: ignore[attr-defined]

    def test_waits_double_and_there_is_none_after_the_last_attempt(self, waits: _Waits) -> None:
        with pytest.raises(RetryError):
            retry(_failing(*[RuntimeError("503")] * 9), "wcs", sleep=waits)
        assert waits.seconds == [5.0, 10.0, 20.0]

    def test_the_last_error_is_the_cause(self, waits: _Waits) -> None:
        last = RuntimeError("503 last")
        call = _failing(RuntimeError("503"), RuntimeError("503"), last)
        with pytest.raises(RetryError, match="read item failed 3 times: 503 last") as raised:
            retry(call, _THREE, label="read item", sleep=waits)
        assert raised.value.__cause__ is last

    def test_jitter_shortens_each_wait_by_up_to_half(self, waits: _Waits) -> None:
        with pytest.raises(RetryError):
            retry(_failing(*[RuntimeError("503")] * 9), "stac", sleep=waits)
        assert len(waits.seconds) == 7
        for attempt, seconds in enumerate(waits.seconds):
            full = 2.0 * 2**attempt
            assert full / 2 <= seconds <= full


class TestPolicy:
    def test_a_policy_without_an_attempt_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="attempts must be at least 1, got 0"):
            RetryPolicy(attempts=0, base_wait=1.0, jitter=False, transient=())

    @pytest.mark.parametrize("wait", [-1.0, float("nan")])
    def test_a_negative_or_missing_wait_is_rejected(self, wait: float) -> None:
        with pytest.raises(ValueError, match="base_wait must be 0 or more seconds"):
            RetryPolicy(attempts=1, base_wait=wait, jitter=False, transient=())

    def test_an_unknown_preset_is_a_key_error(self) -> None:
        with pytest.raises(KeyError):
            retry(lambda: 1, "ftp")

    def test_presets_cannot_be_changed(self) -> None:
        with pytest.raises(TypeError):
            PRESETS["stac"] = _THREE  # type: ignore[index]


class TestLogging:
    def test_each_retry_is_logged_with_label_and_attempt(
        self, waits: _Waits, caplog: pytest.LogCaptureFixture
    ) -> None:
        logger = logging.getLogger("test-retry")
        with caplog.at_level(logging.WARNING, logger="test-retry"):
            retry(_failing(RuntimeError("503")), _THREE, label="search", logger=logger, sleep=waits)
        assert "search failed (attempt 1/3), retrying in 1.0 s: 503" in caplog.text

    def test_a_call_that_succeeds_logs_nothing(
        self, waits: _Waits, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            retry(_failing(), _THREE, sleep=waits)
        assert caplog.text == ""

    def test_tokens_do_not_reach_the_log_or_the_error(
        self, waits: _Waits, caplog: pytest.LogCaptureFixture
    ) -> None:
        url = "https://data.example.org/B04.tif?sig=SECRET"
        call = _failing(*[RuntimeError(f"503 for {url}")] * 3)
        with caplog.at_level(logging.WARNING), pytest.raises(RetryError) as raised:
            retry(call, _THREE, label=f"read {url}", sleep=waits)
        assert "SECRET" not in caplog.text
        assert "SECRET" not in str(raised.value)


class TestRedactUrls:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "https://data.example.org/a.tif?se=2026&sig=abc",
                "https://data.example.org/a.tif",
            ),
            ("https://user:pass@data.example.org/a.tif", "https://data.example.org/a.tif"),
            ("s3://bucket/a.tif?X-Amz-Signature=abc", "s3://bucket/a.tif"),
            ("HTTPS://data.example.org/a.tif#access_token=abc", "https://data.example.org/a.tif"),
            (
                "/vsicurl/https://data.example.org/a.tif?sig=abc",
                "/vsicurl/https://data.example.org/a.tif",
            ),
            ("/vsicurl?url=https%3A%2F%2Fx.org%2Fa.tif&sig=abc", "/vsicurl"),
            (
                "failed to open 'https://x.org/a.tif?sig=abc': 503",
                "failed to open 'https://x.org/a.tif': 503",
            ),
            (
                "https://x.org/a.tif?sig=1 and https://y.org/b.tif?sig=2",
                "https://x.org/a.tif and https://y.org/b.tif",
            ),
        ],
    )
    def test_credentials_and_queries_are_removed(self, text: str, expected: str) -> None:
        assert redact_urls(text) == expected

    @pytest.mark.parametrize(
        "text", ["C:/data/a.tif", "/home/user/a.tif?", "item S2A_T33TUL 404", ""]
    )
    def test_other_text_stays(self, text: str) -> None:
        assert redact_urls(text) == text


class TestFailureMessage:
    def test_the_causes_are_named_in_one_line(self) -> None:
        try:
            try:
                raise OSError("503 for https://x.org/a.tif?sig=abc")
            except OSError as error:
                raise RetryError("read failed 3 times") from error
        except RetryError as error:
            message = failure_message(error)
        assert message == (
            "RetryError: read failed 3 times <- OSError: 503 for https://x.org/a.tif"
        )

    def test_an_error_raised_while_handling_another_names_both(self) -> None:
        try:
            try:
                raise OSError("first")
            except OSError:
                raise ValueError("second")  # noqa: B904
        except ValueError as error:
            assert failure_message(error) == "ValueError: second <- OSError: first"

    def test_a_suppressed_context_is_left_out(self) -> None:
        try:
            try:
                raise OSError("first")
            except OSError:
                raise ValueError("second") from None
        except ValueError as error:
            assert failure_message(error) == "ValueError: second"

    def test_a_long_chain_stops_after_four_errors(self) -> None:
        error: BaseException = OSError("0")
        for number in range(1, 6):
            newer = OSError(str(number))
            newer.__cause__ = error
            error = newer
        assert failure_message(error).count("<-") == 3
