"""Offline Gemini transport policy checks. All provider responses are synthetic."""

import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from scout import judge, retry


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_explicit_transient_http_status(status):
    assert retry.classify(judge.ProviderError(status)) == "transient"


@pytest.mark.parametrize("status", [200, 307, 400, 401, 403, 404, 408, 501, 505])
def test_other_statuses_do_not_schedule_a_generation(status):
    assert retry.classify(judge.ProviderError(status, retry_after=12)) == "permanent"


def quota_error(*violations, message="", reason=None, extra=None):
    details = [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": list(violations)},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "11.8s"},
    ]
    if reason:
        details.append({"reason": reason, "metadata": extra or {}})
    data = {"status": "RESOURCE_EXHAUSTED", "message": message, "details": details}
    return judge.ProviderError(429, receipt=json.dumps({"error": data}).encode())


def test_daily_quota_takes_precedence_over_other_limits_and_delay():
    minute = {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "5"}
    day = {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "100"}
    msg = "You exceeded your current quota, please check your plan and billing details."
    assert retry.classify(quota_error(minute, message=msg)) == "transient"
    assert retry.classify(quota_error(day, message=msg)) == "quota"
    assert retry.classify(quota_error(minute, day, message=msg)) == "quota"
    assert retry.classify(quota_error(dict(minute, quotaValue="0"))) == "quota"
    assert retry.classify(quota_error(dict(minute, quotaValue=0))) == "quota"


@pytest.mark.parametrize(
    "message",
    [
        "Daily quota exhausted",
        "You have exhausted your monthly quota",
        "Quota exceeded for metric: generate_content_free_tier_requests, limit: 0, model: test",
        "Insufficient credits",
        "insufficient_quota",
        "Billing account disabled",
        "Quota exhausted",
    ],
)
def test_exhausted_quota_even_when_retry_delay_present(message):
    assert retry.classify(quota_error(message=message)) == "quota"


def test_error_info_quota_metadata():
    def error(**metadata):
        return quota_error(reason="RATE_LIMIT_EXCEEDED", extra=metadata)

    assert retry.classify(error(quota_limit="RequestsPerDay")) == "quota"
    assert retry.classify(error(quota_unit="1/d/{project}")) == "quota"
    assert retry.classify(error(quota_limit="RequestsPerMinute")) == "transient"
    assert retry.classify(error(quota_limit_value="0")) == "quota"
    assert retry.classify(quota_error(reason="BILLING_DISABLED")) == "quota"
    assert retry.classify(quota_error(reason="QUOTA_EXCEEDED")) == "quota"


@pytest.mark.parametrize("body", [None, b"bad-json", b"\xff", b"[]", b'{"error":{"details":2}}'])
def test_malformed_error_retains_status_policy(body):
    assert retry.classify(judge.ProviderError(429, receipt=body)) == "transient"


@pytest.mark.parametrize(
    "header,body_delay,expected",
    [("120", "4s", 120), ("2", "95.1s", 96), ("invalid", "17s", 17), ("99", "-3s", 99)],
)
def test_one_post_respects_later_http_or_provider_delay(header, body_delay, expected):
    calls = []

    def send(request):
        calls.append(request.method)
        detail = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": body_delay}
        return httpx.Response(
            status_code=503,
            headers={"Retry-After": header},
            json={"error": {"message": "private-marker", "details": [detail]}},
        )

    with pytest.raises(judge.ProviderError) as err:
        judge.generate({}, [], lambda: None, httpx.MockTransport(send))
    assert calls == ["POST"]
    assert err.value.retry_after == expected
    assert retry.classify(err.value) == "transient"
    assert "private-marker" not in str(err.value)
    assert b"private-marker" in err.value.receipt


def test_http_date_and_jitter_never_discard_later_hint():
    future = format_datetime(datetime.now(UTC) + timedelta(minutes=20), usegmt=True)
    seconds = judge.retry_hint(future)
    assert 1198 <= seconds <= 1200
    assert retry.delay_seconds(2, seconds) == seconds
    assert retry.delay_seconds(1, 10_000) == 10_000


@pytest.mark.parametrize("attempt,low,high", [(1, 15, 30), (2, 30, 60)])
def test_exponential_backoff_with_bounded_jitter(monkeypatch, attempt, low, high):
    monkeypatch.setattr(retry, "randint", lambda start, end: start)
    assert retry.delay_seconds(attempt, None) == low
    monkeypatch.setattr(retry, "randint", lambda start, end: end)
    assert retry.delay_seconds(attempt, 1) == high


def _envelope(candidate):
    return {"candidates": [candidate], "responseId": "fixture-id"}


def _generation(payload):
    events = []

    def send(request):
        assert request.method == "POST"
        events.append("post")
        return httpx.Response(200, json=payload)

    result = judge.generate(
        {},
        [],
        lambda: events.append("dispatch"),
        httpx.MockTransport(send),
        on_receipt=lambda status, body: events.append("receipt"),
        on_generated=lambda: events.append("generated"),
    )
    return events, result


@pytest.mark.parametrize("finish", [{"finishReason": "STOP"}, {}])
def test_completed_generation_is_counted_before_validation(finish):
    parts = [{"thought": True, "text": "omit"}, {"text": "bad "}, {"text": "decision"}]
    payload = _envelope({**finish, "content": {"parts": parts}})
    events, (raw, rid) = _generation(payload)
    assert events == ["dispatch", "post", "receipt", "generated"]
    assert rid == "fixture-id"
    assert raw == "bad decision"
    with pytest.raises(judge.InvalidOutput):
        judge.parse(raw, [])


_CONTENT = {"parts": [{"text": "candidate"}]}


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"candidates": []},
        {"candidates": [{"content": _CONTENT}, {"content": _CONTENT}]},
        {"promptFeedback": {"blockReason": "SAFETY"}, **_envelope({"content": _CONTENT})},
        _envelope({"finishReason": "MAX_TOKENS", "content": _CONTENT}),
        _envelope({"finishReason": "SAFETY", "content": _CONTENT}),
        _envelope({"safetyRatings": [{"blocked": True}], "content": _CONTENT}),
        _envelope({"content": {"parts": [{"text": "reasoning", "thought": True}]}}),
        _envelope({"content": {"parts": [{"text": "  "}]}}),
        _envelope({"content": {"parts": [{"text": None}]}}),
        _envelope({"content": {"parts": []}}),
        _envelope(None),
    ],
)
def test_receipt_alone_does_not_count_generation(payload):
    events, _ = _generation(payload)
    assert events == ["dispatch", "post", "receipt"]


@pytest.mark.parametrize(
    "receipt,kind",
    [
        (b"Daily quota exceeded", "quota"),
        (b"Temporary per-minute quota exceeded", "transient"),
        (b"Billing has been disabled", "quota"),
        (b'{"error":{"message":"You exceeded your current quota"}}', "quota"),
        (b'{"error":{"message":"Quota exceeded. Limit: 0."}}', "quota"),
        (
            b'{"error":{"message":"You exceeded your current quota. Please retry in 12s"}}',
            "transient",
        ),
    ],
)
def test_quota_messages_without_structured_details(receipt, kind):
    assert retry.classify(judge.ProviderError(429, receipt=receipt)) == kind


@pytest.mark.parametrize(
    "header,body_delay",
    [("2147483648", "1s"), ("Fri, 31 Dec 2112 23:59:59 GMT", "0s"), ("", "2147483647.1s")],
)
def test_unrepresentable_provider_wait_stops_automatic_recovery(header, body_delay):
    response = httpx.Response(
        503,
        headers={"Retry-After": header},
        json={"error": {"details": [{"retryDelay": body_delay}]}},
    )
    with pytest.raises(judge.ProviderError) as err:
        judge.generate({}, [], lambda: None, httpx.MockTransport(lambda _: response))
    assert retry.classify(err.value) == "permanent"
    assert err.value.retry_after is None
