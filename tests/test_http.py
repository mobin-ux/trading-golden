import httpx

from goldarb.parsers.xau import parse_metalsdev
from goldarb.providers.http import retryable
from goldarb.providers.hub import _soft_failure


def test_permanent_client_errors_are_not_retried():
    request = httpx.Request("GET", "https://example.test/quote")
    blocked = httpx.HTTPStatusError("blocked", request=request, response=httpx.Response(451, request=request))
    missing = httpx.HTTPStatusError("missing", request=request, response=httpx.Response(404, request=request))
    busy = httpx.HTTPStatusError("busy", request=request, response=httpx.Response(503, request=request))
    assert retryable(blocked) is False
    assert retryable(missing) is False
    assert retryable(busy) is True
    assert retryable(httpx.ConnectError("down")) is True


def test_a_legal_block_or_a_timeout_is_not_a_bad_price():
    request = httpx.Request("GET", "https://example.test/quote")
    blocked = httpx.HTTPStatusError("blocked", request=request, response=httpx.Response(451, request=request))
    assert _soft_failure(blocked) == "not offered in this region"
    assert _soft_failure(httpx.ConnectTimeout("timed out")) == "unreachable"
    assert _soft_failure(RuntimeError("parse")) == ""


def test_metalsdev_keeps_the_price_when_the_timestamp_is_not_a_date():
    quote = parse_metalsdev({"status": "success", "metals": {"gold": 3800}, "timestamp": "not-a-date"})
    assert quote is not None
    assert quote.last == 3800
    assert quote.source == "metalsdev"
