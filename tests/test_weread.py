"""Tests for the WeRead reading time provider."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pendulum
import pytest

from src.config import Config
from src.exceptions import ProviderError
from src.providers import weread

# Wednesday 2026-12-30 10:00 in Beijing
NOW = pendulum.datetime(2026, 12, 30, 10, tz=weread.WEREAD_TIMEZONE)


def _ts(year: int, month: int, day: int) -> str:
    """Bucket key for the Beijing day that starts on the given date."""
    return str(pendulum.datetime(year, month, day, tz=weread.WEREAD_TIMEZONE).int_timestamp)


WEEKLY = {
    "baseTime": int(_ts(2026, 12, 28)),
    "totalReadTime": 6334,
    "readTimes": {_ts(2026, 12, 28): 0, _ts(2026, 12, 29): 5801, _ts(2026, 12, 30): 533},
}
ANNUALLY = {
    "baseTime": int(_ts(2026, 1, 1)),
    "totalReadTime": 14523,
    "readTimes": {_ts(2026, 11, 1): 1191, _ts(2026, 12, 1): 13280},
}


def _client(responses: dict[str, httpx.Response]) -> MagicMock:
    """Client whose post() answers by the request's ``mode``."""
    client = MagicMock()
    client.post = AsyncMock(side_effect=lambda url, **kwargs: responses[kwargs["json"]["mode"]])
    return client


def _response(status: int, payload: dict) -> httpx.Response:
    request = httpx.Request("POST", weread.WEREAD_GATEWAY_URL)
    return httpx.Response(status, request=request, json=payload)


@pytest.fixture(autouse=True)
async def _fresh_provider(monkeypatch):
    monkeypatch.setattr(Config.api, "weread_api_key", "wrk-test")
    monkeypatch.setattr(pendulum, "now", lambda tz=None: NOW.in_timezone(tz) if tz else NOW)
    await weread.get_reading_time.cache.clear()


@pytest.mark.asyncio
async def test_reading_time_combines_weekly_and_annual_reports():
    client = _client({"weekly": _response(200, WEEKLY), "annually": _response(200, ANNUALLY)})

    result = await weread.get_reading_time(client)

    assert result == {"day": 533, "week": 6334, "month": 13280, "year": 14523}
    assert client.post.await_count == 2
    for call in client.post.await_args_list:
        assert call.args[0] == weread.WEREAD_GATEWAY_URL
        assert call.kwargs["headers"]["Authorization"] == "Bearer wrk-test"
        body = call.kwargs["json"]
        assert body["api_name"] == "/readdata/detail"
        assert body["skill_version"] == weread.WEREAD_SKILL_VERSION


@pytest.mark.asyncio
async def test_reading_time_is_zero_for_a_day_without_a_bucket():
    """The weekly report has no entry for today until something is read."""
    weekly = {"totalReadTime": 5801, "readTimes": {_ts(2026, 12, 29): 5801}}
    client = _client({"weekly": _response(200, weekly), "annually": _response(200, ANNUALLY)})

    result = await weread.get_reading_time(client)

    assert result is not None
    assert result["day"] == 0
    assert result["week"] == 5801


@pytest.mark.asyncio
async def test_reading_time_is_none_without_api_key(monkeypatch):
    monkeypatch.setattr(Config.api, "weread_api_key", "")
    client = _client({})

    assert await weread.get_reading_time(client) is None
    client.post.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejected_key_raises_provider_error():
    rejected = _response(401, {"errcode": -2013, "errmsg": "鉴权失败"})
    client = _client({"weekly": rejected, "annually": rejected})

    with pytest.raises(ProviderError, match="-2013"):
        await weread.get_reading_time(client)


@pytest.mark.asyncio
async def test_network_failure_raises_provider_error():
    client = MagicMock()
    client.post = AsyncMock(side_effect=httpx.ConnectError("boom"))

    with pytest.raises(ProviderError):
        await weread.get_reading_time(client)
