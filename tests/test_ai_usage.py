"""Tests for AI usage token file loading and invalid-token short-circuit."""

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.config import Config
from src.providers import ai_usage


@pytest.mark.asyncio
async def test_claude_usage_uses_token_file(monkeypatch, tmp_path: Path):
    """Provider should read OAuth token from mounted secret file."""
    token_file = tmp_path / "claude_oauth_token"
    token_file.write_text("file-token\n", encoding="utf-8")

    monkeypatch.setattr(Config.api, "claude_oauth_token_file", str(token_file))
    monkeypatch.setattr(Config.api, "claude_oauth_token", "env-token")

    ai_usage._INVALID_TOKEN_BY_PROVIDER.clear()
    await ai_usage.get_claude_usage.cache.clear()

    payload = {
        "five_hour": {"utilization": 10, "remaining_seconds": 1800},
        "seven_day": {"utilization": 20, "remaining_seconds": 3600},
    }
    request = httpx.Request("GET", "https://api.anthropic.com/api/oauth/usage")
    client = MagicMock()
    client.get = AsyncMock(return_value=httpx.Response(200, request=request, json=payload))

    result = await ai_usage.get_claude_usage(client)

    assert result is not None
    assert result["provider_name"] == "Claude"
    assert result["hourly_usage"] == 10
    assert result["weekly_usage"] == 20
    client.get.assert_awaited_once()
    assert client.get.await_args.kwargs["headers"]["Authorization"] == "Bearer file-token"


@pytest.mark.asyncio
async def test_claude_usage_shows_scoped_limit_without_five_hour_window(
    monkeypatch, tmp_path: Path
):
    """Plans with no 5h window should surface the model-scoped weekly limit."""
    token_file = tmp_path / "claude_oauth_token"
    token_file.write_text("file-token\n", encoding="utf-8")

    monkeypatch.setattr(Config.api, "claude_oauth_token_file", str(token_file))
    monkeypatch.setattr(Config.api, "claude_oauth_token", "")

    ai_usage._INVALID_TOKEN_BY_PROVIDER.clear()
    await ai_usage.get_claude_usage.cache.clear()

    payload = {
        "five_hour": None,
        "seven_day": {"utilization": 17.0, "remaining_seconds": 2 * 24 * 3600},
        "limits": [
            {"kind": "weekly_all", "percent": 17, "remaining_seconds": 2 * 24 * 3600},
            {
                "kind": "weekly_scoped",
                "percent": 32,
                "remaining_seconds": 2 * 24 * 3600,
                "scope": {"model": {"id": None, "display_name": "Fable"}, "surface": None},
                "is_active": True,
                "scope_key": "fable",
            },
        ],
    }
    request = httpx.Request("GET", "https://api.anthropic.com/api/oauth/usage")
    client = MagicMock()
    client.get = AsyncMock(return_value=httpx.Response(200, request=request, json=payload))

    result = await ai_usage.get_claude_usage(client)

    assert result == {
        "provider_name": "Claude",
        "hourly_usage": 32,
        "weekly_usage": 17,
        "hourly_reset": "2d",
        "weekly_reset": "2d",
        "hourly_caption": "Fable",
    }


@pytest.mark.asyncio
async def test_claude_usage_short_circuits_after_non_200(monkeypatch, tmp_path: Path):
    """After non-200, same token should be skipped until token rotates."""
    token_file = tmp_path / "claude_oauth_token"
    token_file.write_text("stale-token\n", encoding="utf-8")

    monkeypatch.setattr(Config.api, "claude_oauth_token_file", str(token_file))
    monkeypatch.setattr(Config.api, "claude_oauth_token", "")

    ai_usage._INVALID_TOKEN_BY_PROVIDER.clear()
    await ai_usage.get_claude_usage.cache.clear()

    request = httpx.Request("GET", "https://api.anthropic.com/api/oauth/usage")
    response = httpx.Response(401, request=request)
    status_error = httpx.HTTPStatusError("Unauthorized", request=request, response=response)

    client = MagicMock()
    client.get = AsyncMock(side_effect=status_error)

    first = await ai_usage.get_claude_usage(client)
    assert first == {
        "provider_name": "Claude",
        "hourly_usage": "--",
        "weekly_usage": "--",
        "hourly_reset": "--",
        "weekly_reset": "--",
    }
    client.get.assert_awaited_once()

    await ai_usage.get_claude_usage.cache.clear()
    client.get.reset_mock()

    second = await ai_usage.get_claude_usage(client)
    assert second == first
    client.get.assert_not_awaited()

    token_file.write_text("fresh-token\n", encoding="utf-8")
    await ai_usage.get_claude_usage.cache.clear()

    success_payload = {
        "five_hour": {"utilization": 33, "remaining_seconds": 1200},
        "seven_day": {"utilization": 44, "remaining_seconds": 7200},
    }
    client.get = AsyncMock(return_value=httpx.Response(200, request=request, json=success_payload))

    third = await ai_usage.get_claude_usage(client)
    assert third is not None
    assert third["hourly_usage"] == 33
    assert third["weekly_usage"] == 44
    client.get.assert_awaited_once()


def _status_error(status: int, url: str = "https://example.com/usage") -> httpx.HTTPStatusError:
    request = httpx.Request("GET", url)
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


def _json_client(payload, url: str = "https://example.com/usage") -> MagicMock:
    request = httpx.Request("GET", url)
    client = MagicMock()
    client.get = AsyncMock(return_value=httpx.Response(200, request=request, json=payload))
    return client


@pytest.fixture
def claude_token(monkeypatch, tmp_path: Path) -> Path:
    token_file = tmp_path / "claude_oauth_token"
    token_file.write_text("file-token\n", encoding="utf-8")
    monkeypatch.setattr(Config.api, "claude_oauth_token_file", str(token_file))
    monkeypatch.setattr(Config.api, "claude_oauth_token", "")
    ai_usage._INVALID_TOKEN_BY_PROVIDER.clear()
    return token_file


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_claude_usage_retries_after_transient_status(claude_token, status):
    """Rate limits and server errors must not block requests until the token rotates."""
    await ai_usage.get_claude_usage.cache.clear()
    client = MagicMock()
    client.get = AsyncMock(side_effect=_status_error(status))

    first = await ai_usage.get_claude_usage(client)
    assert first == ai_usage._fallback_usage("Claude")
    assert "Claude" not in ai_usage._INVALID_TOKEN_BY_PROVIDER

    await ai_usage.get_claude_usage.cache.clear()
    second = await ai_usage.get_claude_usage(client)
    assert second == first
    assert client.get.await_count == 2


@pytest.mark.parametrize("status", [401, 403])
async def test_claude_usage_marks_token_invalid_on_auth_failure(claude_token, status):
    await ai_usage.get_claude_usage.cache.clear()
    client = MagicMock()
    client.get = AsyncMock(side_effect=_status_error(status))

    await ai_usage.get_claude_usage(client)

    assert ai_usage._INVALID_TOKEN_BY_PROVIDER["Claude"] == "file-token"


async def test_claude_usage_returns_none_when_not_configured(monkeypatch):
    monkeypatch.setattr(Config.api, "claude_oauth_token_file", "")
    monkeypatch.setattr(Config.api, "claude_oauth_token", "")
    await ai_usage.get_claude_usage.cache.clear()
    client = MagicMock()
    client.get = AsyncMock()

    assert await ai_usage.get_claude_usage(client) is None
    client.get.assert_not_awaited()


async def test_claude_usage_falls_back_on_network_error(claude_token):
    await ai_usage.get_claude_usage.cache.clear()
    client = MagicMock()
    client.get = AsyncMock(side_effect=httpx.ConnectError("down"))

    assert await ai_usage.get_claude_usage(client) == ai_usage._fallback_usage("Claude")
    assert "Claude" not in ai_usage._INVALID_TOKEN_BY_PROVIDER


def test_is_usage_available():
    assert ai_usage.is_usage_available({"hourly_usage": 1, "weekly_usage": 2})
    assert ai_usage.is_usage_available({"hourly_usage": "--", "weekly_usage": 2})
    assert not ai_usage.is_usage_available(ai_usage._fallback_usage("Claude"))
    assert not ai_usage.is_usage_available(None)


@pytest.fixture
def chatgpt_token(monkeypatch):
    monkeypatch.setattr(Config.api, "chatgpt_oauth_token_file", "")
    monkeypatch.setattr(Config.api, "chatgpt_oauth_token", "gpt-token")
    monkeypatch.setattr(Config.api, "chatgpt_base_url", "https://chatgpt.com")
    monkeypatch.setattr(Config.api, "chatgpt_account_id", "acct-1")
    ai_usage._INVALID_TOKEN_BY_PROVIDER.clear()


@pytest.mark.parametrize(
    "payload",
    [
        {
            "usage": {
                "primary": {"used_percent": 12, "remaining_seconds": 7200},
                "secondary": {"used_percent": 34, "remaining_seconds": 3 * 86400},
            }
        },
        {
            "rate_limit": {
                "primary_window": {"used_percent": 12, "remaining_seconds": 7200},
                "secondary_window": {"usage_percent": 34, "remaining_seconds": 3 * 86400},
            }
        },
        {
            "rate_limits": [
                {"used_percent": 12, "remaining_seconds": 7200},
                {"used_percent": 34, "remaining_seconds": 3 * 86400},
            ]
        },
    ],
    ids=["usage", "rate_limit", "rate_limits"],
)
async def test_chatgpt_usage_parses_payload_variants(chatgpt_token, payload):
    await ai_usage.get_chatgpt_usage.cache.clear()
    client = _json_client(payload)

    result = await ai_usage.get_chatgpt_usage(client)

    assert result is not None
    assert result["provider_name"] == "ChatGPT"
    assert result["hourly_usage"] == 12
    assert result["weekly_usage"] == 34
    assert client.get.await_args.args[0] == "https://chatgpt.com/backend-api/wham/usage"
    headers = client.get.await_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer gpt-token"
    assert headers["ChatGPT-Account-Id"] == "acct-1"


async def test_chatgpt_usage_formats_reset_from_timestamp(chatgpt_token):
    await ai_usage.get_chatgpt_usage.cache.clear()
    in_two_days = int(time.time()) + 2 * 86400 + 600
    client = _json_client({"usage": {"primary": {"used_percent": 5, "reset_at": in_two_days}}})

    result = await ai_usage.get_chatgpt_usage(client)

    assert result is not None
    assert result["hourly_reset"] == "2d"
    assert result["weekly_usage"] == 0
    assert result["weekly_reset"] == "--"


async def test_chatgpt_usage_retries_after_rate_limit(chatgpt_token):
    await ai_usage.get_chatgpt_usage.cache.clear()
    client = MagicMock()
    client.get = AsyncMock(side_effect=_status_error(429))

    assert await ai_usage.get_chatgpt_usage(client) == ai_usage._fallback_usage("ChatGPT")
    assert "ChatGPT" not in ai_usage._INVALID_TOKEN_BY_PROVIDER


@pytest.fixture
def kimi_token(monkeypatch):
    monkeypatch.setattr(Config.api, "kimi_api_key_file", "")
    monkeypatch.setattr(Config.api, "kimi_api_key", "kimi-key")
    monkeypatch.setattr(Config.api, "kimi_base_url", "https://api.kimi.com/coding/v1/")
    ai_usage._INVALID_TOKEN_BY_PROVIDER.clear()


async def test_kimi_usage_parses_summary_and_limits(kimi_token):
    await ai_usage.get_kimi_usage.cache.clear()
    client = _json_client(
        {
            "usage": {"limit": 200, "used": 50, "reset_at": int(time.time()) + 5 * 3600 + 600},
            "limits": [
                {"name": "Weekly", "detail": {"limit": 1000, "remaining": 900}},
                "ignored",
            ],
        }
    )

    result = await ai_usage.get_kimi_usage(client)

    assert result == {
        "provider_name": "Kimi",
        "hourly_usage": 25,
        "weekly_usage": 10,
        "hourly_reset": "5h",
        "weekly_reset": "--",
    }
    assert client.get.await_args.args[0] == "https://api.kimi.com/coding/v1/usages"


async def test_kimi_usage_falls_back_on_unexpected_payload(kimi_token):
    await ai_usage.get_kimi_usage.cache.clear()
    client = _json_client(["not", "a", "dict"])

    assert await ai_usage.get_kimi_usage(client) == ai_usage._fallback_usage("Kimi")


async def test_kimi_usage_marks_token_invalid_on_auth_failure(kimi_token):
    await ai_usage.get_kimi_usage.cache.clear()
    client = MagicMock()
    client.get = AsyncMock(side_effect=_status_error(401))

    assert await ai_usage.get_kimi_usage(client) == ai_usage._fallback_usage("Kimi")
    assert ai_usage._INVALID_TOKEN_BY_PROVIDER["Kimi"] == "kimi-key"


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (None, "--"),
        (0, "0m"),
        (59, "0m"),
        (25 * 60, "25m"),
        (3 * 3600 + 5, "3h"),
        (86400 * 2, "2d"),
    ],
)
def test_format_window_reset_left(seconds, expected):
    window = {} if seconds is None else {"remaining_seconds": seconds}
    assert ai_usage._format_window_reset_left(window) == expected
