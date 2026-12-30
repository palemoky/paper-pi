"""Tests that one failing provider cannot abort the whole dashboard refresh.

A single expired credential used to blank the entire panel: TaskGroup is
fail-fast, so one failing child cancelled its siblings and re-raised before
_get_with_cache_fallback ever ran, and main's loop skipped the display update.
"""

import time
from unittest.mock import AsyncMock, patch

import pytest

from src.exceptions import ProviderError
from src.providers.dashboard import AI_USAGE_STALE_MAX_AGE, Dashboard


@pytest.fixture
def dashboard(tmp_path):
    """Dashboard with an isolated cache file."""
    dm = Dashboard()
    dm.cache_file = tmp_path / "dashboard_cache.json"
    return dm


def _patch_providers(**overrides):
    """Patch every provider called by fetch_dashboard_data.

    Defaults are healthy responses; pass an override to make one fail.
    """
    defaults = {
        "get_weather": {"temp": 21, "desc": "Clear"},
        "get_github_commits": {"day": 3, "week": 12, "month": 40, "year": 500},
        "get_vps_info": 17,
        "get_btc_data": {"usd": 95000, "change": 1.5},
        "get_claude_usage": {"provider_name": "Claude", "percent": 42},
        "get_chatgpt_usage": None,
        "get_kimi_usage": None,
        "get_reading_time": {"day": 600, "week": 3600, "month": 7200, "year": 36000},
    }
    defaults.update(overrides)

    patchers = []
    for name, value in defaults.items():
        mock = (
            AsyncMock(side_effect=value)
            if isinstance(value, Exception)
            else AsyncMock(return_value=value)
        )
        patchers.append(patch(f"src.providers.dashboard.{name}", mock))
    return patchers


async def _fetch(dashboard, **overrides):
    """Run fetch_dashboard_data in HackerNews mode with providers patched."""
    patchers = _patch_providers(**overrides)
    for p in patchers:
        p.start()
    try:
        # Force the HackerNews branch so the TODO/Notion path stays out of it
        with patch("src.core.TimeSlots") as MockSlots:
            MockSlots.return_value.contains_hour.return_value = False
            with patch(
                "src.providers.hackernews.get_hackernews",
                new_callable=AsyncMock,
                return_value={"page": 1, "total_pages": 10, "stories": []},
            ):
                return await dashboard.fetch_dashboard_data()
    finally:
        for p in patchers:
            p.stop()


class TestDashboardResilience:
    @pytest.mark.asyncio
    async def test_failing_github_does_not_abort_refresh(self, dashboard):
        """An expired GitHub token must not take the rest of the panel down."""
        data = await _fetch(
            dashboard,
            get_github_commits=ProviderError("github", "401 Unauthorized"),
        )

        # The refresh completed instead of raising
        assert data is not None

        # Healthy providers still delivered their data
        assert data["weather"] == {"temp": 21, "desc": "Clear"}
        assert data["vps_usage"] == 17
        assert data["btc_price"] == {"usd": 95000, "change": 1.5}
        assert data["hackernews"]["page"] == 1

        # The failing one fell back to its default
        assert data["github_commits"] == 0

    @pytest.mark.asyncio
    async def test_failing_provider_falls_back_to_cache(self, dashboard):
        """A provider that fails should reuse its last known good value."""
        # First refresh succeeds and populates the cache
        await _fetch(dashboard)
        assert dashboard.load_cache()["github_commits"]["week"] == 12

        # Second refresh: GitHub is down, cached value should survive
        data = await _fetch(
            dashboard,
            get_github_commits=ProviderError("github", "401 Unauthorized"),
        )
        assert data["github_commits"]["week"] == 12

    @pytest.mark.asyncio
    async def test_all_providers_failing_still_returns_data(self, dashboard):
        """Total API blackout should still render a (degraded) panel."""
        boom = ProviderError("any", "network down")
        data = await _fetch(
            dashboard,
            get_weather=boom,
            get_github_commits=boom,
            get_vps_info=boom,
            get_btc_data=boom,
            get_claude_usage=boom,
        )

        assert data is not None
        assert data["weather"] == {}
        assert data["github_commits"] == 0
        assert data["vps_usage"] == 0


def _usage(provider, hourly=10, weekly=20):
    return {
        "provider_name": provider,
        "hourly_usage": hourly,
        "weekly_usage": weekly,
        "hourly_reset": "3h",
        "weekly_reset": "2d",
    }


def _unavailable(provider):
    return _usage(provider, hourly="--", weekly="--") | {"hourly_reset": "--", "weekly_reset": "--"}


class TestAiUsageFallback:
    async def test_failed_fetch_reuses_recent_good_usage(self, dashboard):
        """A transient usage failure should keep showing the last good numbers."""
        first = await _fetch(dashboard, get_claude_usage=_usage("Claude", 32, 17))
        assert first["llm_usage"]["hourly_usage"] == 32

        second = await _fetch(dashboard, get_claude_usage=_unavailable("Claude"))

        assert second["claude_usage"] == _usage("Claude", 32, 17)
        assert second["llm_usage"] == _usage("Claude", 32, 17)

    async def test_stale_good_usage_is_not_reused(self, dashboard):
        """Numbers older than the max age are dropped in favour of "--"."""
        await _fetch(dashboard, get_claude_usage=_usage("Claude", 32, 17))

        later = time.time() + AI_USAGE_STALE_MAX_AGE + 1
        with patch("src.providers.dashboard.time.time", return_value=later):
            data = await _fetch(dashboard, get_claude_usage=_unavailable("Claude"))

        assert data["llm_usage"] == _unavailable("Claude")

    async def test_unavailable_usage_without_history_stays_unavailable(self, dashboard):
        data = await _fetch(dashboard, get_claude_usage=_unavailable("Claude"))

        assert data["llm_usage"] == _unavailable("Claude")


class TestAiUsageRotation:
    async def test_rotates_through_available_providers(self, dashboard):
        providers = {
            "get_claude_usage": _usage("Claude"),
            "get_chatgpt_usage": _usage("ChatGPT"),
            "get_kimi_usage": _usage("Kimi"),
        }

        shown = [
            (await _fetch(dashboard, **providers))["llm_usage"]["provider_name"] for _ in range(4)
        ]

        assert shown == ["Claude", "ChatGPT", "Kimi", "Claude"]

    async def test_skips_provider_without_data(self, dashboard):
        """A provider stuck on "--" must not take a turn while others have data."""
        providers = {
            "get_claude_usage": _usage("Claude"),
            "get_chatgpt_usage": _unavailable("ChatGPT"),
            "get_kimi_usage": _usage("Kimi"),
        }

        shown = [
            (await _fetch(dashboard, **providers))["llm_usage"]["provider_name"] for _ in range(4)
        ]

        assert shown == ["Claude", "Kimi", "Claude", "Kimi"]

    async def test_shows_unavailable_provider_when_nothing_else_has_data(self, dashboard):
        data = await _fetch(
            dashboard,
            get_claude_usage=_unavailable("Claude"),
            get_chatgpt_usage=_unavailable("ChatGPT"),
        )

        assert data["llm_usage"] == _unavailable("Claude")

    async def test_no_configured_provider_yields_none(self, dashboard):
        data = await _fetch(dashboard, get_claude_usage=None)

        assert data["llm_usage"] is None
        assert data["ai_usage_last_provider"] == ""


class TestCacheWrites:
    async def test_refresh_reads_and_writes_cache_file_once(self, dashboard):
        """One refresh should cost one cache read and one write (SD card wear)."""
        with (
            patch.object(dashboard, "load_cache", wraps=dashboard.load_cache) as load,
            patch.object(dashboard, "save_cache", wraps=dashboard.save_cache) as save,
        ):
            await _fetch(dashboard, get_claude_usage=_usage("Claude"))

        assert load.call_count == 1
        assert save.call_count == 1

    async def test_cache_keeps_last_good_usage_between_refreshes(self, dashboard):
        await _fetch(dashboard, get_claude_usage=_usage("Claude", 32, 17))

        cache = dashboard.load_cache()

        assert cache["ai_usage_last_good"]["Claude"]["usage"] == _usage("Claude", 32, 17)
        assert cache["ai_usage_last_provider"] == "Claude"
