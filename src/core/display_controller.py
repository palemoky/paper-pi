"""Display controller for managing display modes and refresh intervals.

This module handles display mode selection based on time and configuration,
as well as refresh interval calculation for different modes.
"""

import logging

import pendulum

from src.config import Config, _seconds_until_midnight
from src.core.time_slots import TimeSlots
from src.layouts.holiday import HolidayManager

logger = logging.getLogger(__name__)

# How often a random wallpaper rotates when REFRESH_INTERVAL_WALLPAPER is 0
RANDOM_WALLPAPER_INTERVAL = 3600


class DisplayController:
    """Controls display mode selection and refresh intervals.

    Responsibilities:
    - Determine current display mode based on time and configuration
    - Calculate refresh intervals for different modes
    - Handle special modes (holiday, year-end)

    Example:
        >>> controller = DisplayController()
        >>> mode = controller.get_current_mode()
        >>> interval = controller.get_refresh_interval(mode)
    """

    def __init__(self, config=None):
        """Initialize display controller.

        Args:
            config: Configuration object (defaults to global Config)
        """
        self.config = config or Config

    def get_current_mode(self, now: pendulum.DateTime | None = None) -> str:
        """Determine current display mode based on time and configuration.

        Priority order:
        1. Holiday mode (if today is a configured holiday and the current hour
           is within HOLIDAY_TIME_SLOTS; an empty setting means all day)
        2. Year-end mode (if December 31st)
        3. Configured display mode

        Args:
            now: Current time (defaults to now in configured timezone)

        Returns:
            Display mode name: "dashboard", "quote", "poetry", "wallpaper", "holiday"
        """
        if now is None:
            now = pendulum.now(self.config.hardware.timezone)

        # Check for holiday
        holiday_manager = HolidayManager()
        if holiday_manager.get_holiday(now):
            slots = TimeSlots(self.config.display.holiday_time_slots)
            if not slots or slots.contains_hour(now.hour):
                logger.info("🎉 Holiday detected, using holiday mode")
                return "holiday"
            logger.debug(f"Holiday detected, but outside holiday time slots ({slots})")

        # Check for year-end (December 31st)
        if now.month == 12 and now.day == 31:
            logger.info("🎊 Year-end detected, using year-end mode")
            return "year_end"

        # Use configured mode
        return self.config.display.mode

    def get_refresh_interval(self, mode: str, now: pendulum.DateTime | None = None) -> int:
        """Get refresh interval for a display mode.

        Args:
            mode: Display mode name
            now: Current time (defaults to now in configured timezone)

        Returns:
            Refresh interval in seconds
        """
        if now is None:
            now = pendulum.now(self.config.hardware.timezone)

        # For holiday and year_end modes, dynamically calculate seconds until midnight
        if mode in ("holiday", "year_end"):
            interval = _seconds_until_midnight(self.config.hardware.timezone)
        elif mode == "wallpaper":
            interval = self._wallpaper_interval()
        else:
            interval_map = {
                "dashboard": self.config.display.refresh_interval_dashboard,
                "quote": self.config.display.refresh_interval_quote,
                "poetry": self.config.display.refresh_interval_poetry,
            }
            interval = interval_map.get(mode, self.config.hardware.refresh_interval)

        # Wake up in time for the holiday greeting to appear or give way
        switch = self._seconds_until_holiday_switch(now)
        if switch is not None and switch < interval:
            logger.debug(f"Refresh interval for mode '{mode}': {switch}s (holiday time slot)")
            return switch

        logger.debug(f"Refresh interval for mode '{mode}': {interval}s")
        return interval

    def _wallpaper_interval(self) -> int:
        """Refresh interval for wallpaper mode.

        A configured interval of 0 means "no periodic refresh". The main loop
        cannot wait for zero seconds (it would redraw the panel non-stop), so:
        - a named wallpaper is static: wait until midnight, when the mode is
          re-evaluated for holidays and the year-end summary
        - a random wallpaper rotates hourly
        """
        interval = self.config.display.refresh_interval_wallpaper
        if interval > 0:
            return interval
        if self.config.display.wallpaper_name:
            return _seconds_until_midnight(self.config.hardware.timezone)
        return RANDOM_WALLPAPER_INTERVAL

    def _seconds_until_holiday_switch(self, now: pendulum.DateTime) -> int | None:
        """Seconds until today's holiday greeting next turns on or off.

        Args:
            now: Current time

        Returns:
            Seconds until the next HOLIDAY_TIME_SLOTS boundary today (plus a
            one-minute margin, like the midnight refresh), or None if today is
            not a holiday or the greeting does not change again before midnight
        """
        slots = TimeSlots(self.config.display.holiday_time_slots)
        if not slots or not HolidayManager().get_holiday(now):
            return None

        change_hour = slots.next_change_hour(now.hour)
        if change_hour is None:
            return None

        switch_at = now.set(hour=change_hour, minute=0, second=0, microsecond=0)
        return int((switch_at - now).total_seconds()) + 60
