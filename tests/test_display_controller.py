"""Tests for display controller."""

import pendulum

from src.core.display_controller import DisplayController


class TestDisplayController:
    """Tests for DisplayController class."""

    def test_get_current_mode_default(self, mocker):
        """Test default mode when no special conditions."""
        # Mock HolidayManager to not return any holiday
        mocker.patch("src.core.display_controller.HolidayManager.get_holiday", return_value=None)
        controller = DisplayController()

        # Regular day
        now = pendulum.parse("2024-06-15 12:00:00")
        mode = controller.get_current_mode(now)
        assert mode == "dashboard"

    def test_get_current_mode_year_end(self, mocker):
        """Test year-end mode on December 31st."""
        # Mock HolidayManager to not return any holiday
        mocker.patch("src.core.display_controller.HolidayManager.get_holiday", return_value=None)
        controller = DisplayController()

        # December 31st
        now = pendulum.parse("2024-12-31 12:00:00")
        mode = controller.get_current_mode(now)
        assert mode == "year_end"

    def test_get_refresh_interval_dashboard(self):
        """Test refresh interval for dashboard mode."""
        controller = DisplayController()

        interval = controller.get_refresh_interval("dashboard")
        assert interval > 0
        assert isinstance(interval, int)

    def test_get_refresh_interval_quote(self):
        """Test refresh interval for quote mode."""
        controller = DisplayController()

        interval = controller.get_refresh_interval("quote")
        assert interval > 0
        assert isinstance(interval, int)

    def test_get_refresh_interval_unknown(self):
        """Test refresh interval for unknown mode defaults to dashboard."""
        controller = DisplayController()

        interval = controller.get_refresh_interval("unknown_mode")
        # Should return fallback interval
        assert interval > 0
        assert isinstance(interval, int)

    def test_get_current_mode_uses_config(self):
        """Test that get_current_mode uses configured mode."""
        controller = DisplayController()

        # Regular day should use configured mode
        now = pendulum.parse("2024-06-15 12:00:00")
        mode = controller.get_current_mode(now)
        # Mode should be one of the valid modes
        assert mode in ["dashboard", "quote", "poetry", "wallpaper", "holiday"]


class TestHolidayTimeSlots:
    """Tests for limiting the holiday greeting to HOLIDAY_TIME_SLOTS."""

    HOLIDAY = {"name": "Christmas", "title": "Merry Christmas!", "message": "", "icon": "tree"}

    def _controller(self, mocker, monkeypatch, slots, holiday=HOLIDAY):
        mocker.patch("src.core.display_controller.HolidayManager.get_holiday", return_value=holiday)
        controller = DisplayController()
        monkeypatch.setattr(controller.config.display, "holiday_time_slots", slots)
        monkeypatch.setattr(controller.config.display, "mode", "dashboard")
        monkeypatch.setattr(controller.config.display, "refresh_interval_dashboard", 600)
        return controller

    def test_holiday_all_day_by_default(self, mocker, monkeypatch):
        """An empty setting keeps the greeting up all day."""
        controller = self._controller(mocker, monkeypatch, "")

        for hour in (0, 9, 15, 23):
            now = pendulum.datetime(2025, 12, 25, hour, tz="Asia/Shanghai")
            assert controller.get_current_mode(now) == "holiday"

    def test_holiday_only_within_slots(self, mocker, monkeypatch):
        """Outside the slots the configured mode shows, even on a holiday."""
        controller = self._controller(mocker, monkeypatch, "0-12,18-24")

        def mode_at(hour):
            return controller.get_current_mode(
                pendulum.datetime(2025, 12, 25, hour, tz="Asia/Shanghai")
            )

        assert mode_at(9) == "holiday"
        assert mode_at(11) == "holiday"
        assert mode_at(12) == "dashboard"
        assert mode_at(17) == "dashboard"
        assert mode_at(18) == "holiday"
        assert mode_at(23) == "holiday"

    def test_year_end_shows_outside_holiday_slots(self, mocker, monkeypatch):
        """A holiday on December 31st gives way to the year-end summary."""
        controller = self._controller(mocker, monkeypatch, "18-24")

        now = pendulum.datetime(2025, 12, 31, 10, tz="Asia/Shanghai")
        assert controller.get_current_mode(now) == "year_end"

    def test_holiday_interval_ends_with_slot(self, mocker, monkeypatch):
        """Holiday mode wakes up when its slot ends, not at midnight."""
        controller = self._controller(mocker, monkeypatch, "0-12,18-24")

        now = pendulum.datetime(2025, 12, 25, 9, 30, tz="Asia/Shanghai")
        # 2.5 hours to 12:00, plus the one-minute margin
        assert controller.get_refresh_interval("holiday", now) == 2.5 * 3600 + 60

    def test_dashboard_interval_capped_before_slot(self, mocker, monkeypatch):
        """The regular mode wakes up when the next holiday slot starts."""
        controller = self._controller(mocker, monkeypatch, "0-12,18-24")

        now = pendulum.datetime(2025, 12, 25, 17, 58, tz="Asia/Shanghai")
        assert controller.get_refresh_interval("dashboard", now) == 2 * 60 + 60

        # Far from the boundary the normal interval applies
        now = pendulum.datetime(2025, 12, 25, 13, 0, tz="Asia/Shanghai")
        assert controller.get_refresh_interval("dashboard", now) == 600

    def test_interval_unchanged_after_last_slot_boundary(self, mocker, monkeypatch):
        """With no boundary left today, holiday mode still waits for midnight."""
        controller = self._controller(mocker, monkeypatch, "0-12,18-24")
        mocker.patch("src.core.display_controller._seconds_until_midnight", return_value=4321)

        now = pendulum.datetime(2025, 12, 25, 20, 0, tz="Asia/Shanghai")
        assert controller.get_refresh_interval("holiday", now) == 4321

    def test_interval_unchanged_on_regular_day(self, mocker, monkeypatch):
        """Holiday slots have no effect when today is not a holiday."""
        controller = self._controller(mocker, monkeypatch, "0-12,18-24", holiday=None)

        now = pendulum.datetime(2025, 6, 1, 11, 58, tz="Asia/Shanghai")
        assert controller.get_refresh_interval("dashboard", now) == 600


class TestWallpaperInterval:
    """Tests for wallpaper mode's refresh interval, where 0 means no periodic refresh."""

    def _controller(self, mocker, monkeypatch, interval, name):
        mocker.patch("src.core.display_controller.HolidayManager.get_holiday", return_value=None)
        mocker.patch("src.core.display_controller._seconds_until_midnight", return_value=4321)
        controller = DisplayController()
        monkeypatch.setattr(controller.config.display, "refresh_interval_wallpaper", interval)
        monkeypatch.setattr(controller.config.display, "wallpaper_name", name)
        return controller

    def test_configured_interval_is_used(self, mocker, monkeypatch):
        controller = self._controller(mocker, monkeypatch, 1800, "cat")
        assert controller.get_refresh_interval("wallpaper") == 1800

        controller = self._controller(mocker, monkeypatch, 1800, "")
        assert controller.get_refresh_interval("wallpaper") == 1800

    def test_static_wallpaper_waits_until_midnight(self, mocker, monkeypatch):
        """0 must never reach the main loop: a zero wait redraws the panel non-stop."""
        controller = self._controller(mocker, monkeypatch, 0, "cat")
        assert controller.get_refresh_interval("wallpaper") == 4321

    def test_random_wallpaper_rotates_hourly(self, mocker, monkeypatch):
        controller = self._controller(mocker, monkeypatch, 0, "")
        assert controller.get_refresh_interval("wallpaper") == 3600
