"""Tests for the main loop and its helpers in src.main."""

import asyncio
import signal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _import_main():
    """Import src.main without leaving its signal handlers installed.

    The module registers SIGTERM/SIGINT handlers at import time; restore the
    previous ones so Ctrl-C keeps working for the test run.
    """
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        import src.main as main_module
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)
    return main_module


main_module = _import_main()


class StopLoop(Exception):
    """Raised by a patched wait_for_refresh to leave the endless main loop."""


@pytest.fixture
def epd():
    driver = MagicMock()
    driver.width = 800
    driver.height = 480
    return driver


class TestUpdateDisplay:
    async def test_draws_image_then_sleeps(self, epd):
        image = object()

        await main_module.update_display(epd, image, asyncio.Event())

        epd.init.assert_called_once()
        epd.display.assert_called_once_with(image)
        epd.sleep.assert_called_once()

    async def test_skips_update_when_config_changed(self, epd):
        config_changed = asyncio.Event()
        config_changed.set()

        await main_module.update_display(epd, object(), config_changed)

        epd.init.assert_not_called()
        epd.display.assert_not_called()
        assert not config_changed.is_set()

    async def test_propagates_driver_errors(self, epd):
        epd.display.side_effect = RuntimeError("SPI failure")

        with pytest.raises(RuntimeError, match="SPI failure"):
            await main_module.update_display(epd, object(), asyncio.Event())


class TestHandleQuietHours:
    async def test_returns_false_outside_quiet_hours(self):
        quiet = MagicMock()
        quiet.check.return_value = (False, 0)

        assert await main_module.handle_quiet_hours(quiet, asyncio.Event()) is False

    async def test_sleeps_until_quiet_hours_end(self):
        quiet = MagicMock()
        quiet.check.return_value = (True, 0.01)

        assert await main_module.handle_quiet_hours(quiet, asyncio.Event()) is True

    async def test_config_change_ends_quiet_sleep_early(self):
        quiet = MagicMock()
        quiet.check.return_value = (True, 60)
        config_changed = asyncio.Event()
        config_changed.set()

        assert await main_module.handle_quiet_hours(quiet, config_changed) is True
        assert not config_changed.is_set()


class TestWaitForRefresh:
    async def test_returns_false_on_timeout(self):
        assert await main_module.wait_for_refresh(0.01, asyncio.Event()) is False

    async def test_returns_true_and_clears_event_on_config_change(self):
        config_changed = asyncio.Event()
        config_changed.set()

        assert await main_module.wait_for_refresh(60, config_changed) is True
        assert not config_changed.is_set()


class TestSignalHandler:
    def test_sleeps_display_and_exits(self, epd, monkeypatch):
        monkeypatch.setattr(main_module, "_driver", epd)

        with pytest.raises(SystemExit) as exc_info:
            main_module.signal_handler(signal.SIGTERM, None)

        assert exc_info.value.code == 0
        epd.sleep.assert_called_once()

    def test_exits_even_when_display_sleep_fails(self, epd, monkeypatch):
        epd.sleep.side_effect = RuntimeError("busy")
        monkeypatch.setattr(main_module, "_driver", epd)

        with pytest.raises(SystemExit):
            main_module.signal_handler(signal.SIGINT, None)


def test_ensure_fonts_swallows_download_errors():
    with patch("src.utils.fonts.FontManager.get_font_path", side_effect=OSError("offline")):
        main_module.ensure_fonts()


class TestMainLoop:
    @pytest.fixture
    def loop_env(self, epd, monkeypatch):
        """Patch main()'s collaborators; the loop ends when wait_for_refresh raises."""
        fetcher = MagicMock()
        fetcher.fetch = AsyncMock(return_value={"quote": "hi"})
        builder = MagicMock()
        builder.build.return_value = "image"
        controller = MagicMock()
        controller.get_current_mode.return_value = "quote"  # keeps the HackerNews task out
        controller.get_refresh_interval.return_value = 300
        quiet = MagicMock()
        quiet.check.return_value = (False, 0)
        sleep = AsyncMock()
        wait = AsyncMock(side_effect=StopLoop)

        monkeypatch.setattr(main_module, "_driver", None)
        monkeypatch.setattr(type(main_module.Config), "validate_required", MagicMock())
        monkeypatch.setattr(main_module, "ensure_fonts", MagicMock())
        monkeypatch.setattr(main_module, "get_driver", MagicMock(return_value=epd))
        monkeypatch.setattr(main_module, "DashboardLayout", MagicMock())
        monkeypatch.setattr(main_module, "DisplayController", MagicMock(return_value=controller))
        monkeypatch.setattr(main_module, "QuietHours", MagicMock(return_value=quiet))
        monkeypatch.setattr(main_module, "DataFetcher", MagicMock(return_value=fetcher))
        monkeypatch.setattr(main_module, "ImageBuilder", MagicMock(return_value=builder))
        monkeypatch.setattr(main_module, "wait_for_refresh", wait)
        monkeypatch.setattr(main_module.asyncio, "sleep", sleep)

        return MagicMock(epd=epd, fetcher=fetcher, builder=builder, sleep=sleep, wait=wait)

    async def test_refresh_fetches_builds_and_displays(self, loop_env):
        with pytest.raises(StopLoop):
            await main_module.main()

        loop_env.fetcher.fetch.assert_awaited_once_with("quote")
        loop_env.epd.display.assert_called_once_with("image")
        assert loop_env.wait.await_args.args[0] == 300
        loop_env.sleep.assert_not_awaited()

    async def test_display_sleeps_on_shutdown(self, loop_env):
        with pytest.raises(StopLoop):
            await main_module.main()

        # Once after the update, once more from main()'s finally block
        assert loop_env.epd.sleep.call_count == 2

    async def test_fetch_failures_back_off_then_recover(self, loop_env):
        loop_env.fetcher.fetch.side_effect = [
            RuntimeError("network down"),
            RuntimeError("network down"),
            {"quote": "hi"},
        ]

        with pytest.raises(StopLoop):
            await main_module.main()

        assert [call.args[0] for call in loop_env.sleep.await_args_list] == [30, 60]
        loop_env.epd.display.assert_called_once_with("image")

    async def test_build_failure_backs_off_without_touching_display(self, loop_env):
        loop_env.builder.build.side_effect = [ValueError("bad data"), "image"]

        with pytest.raises(StopLoop):
            await main_module.main()

        assert [call.args[0] for call in loop_env.sleep.await_args_list] == [30]
        loop_env.epd.display.assert_called_once_with("image")

    async def test_backoff_is_capped(self, loop_env):
        loop_env.fetcher.fetch.side_effect = [RuntimeError("down")] * 12 + [{"quote": "hi"}]

        with pytest.raises(StopLoop):
            await main_module.main()

        delays = [call.args[0] for call in loop_env.sleep.await_args_list]
        assert max(delays) == 300
        assert delays[-1] == 300
