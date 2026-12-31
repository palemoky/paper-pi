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

# Wake up this long after a holiday screen is due to change, like the midnight
# refresh, so a slightly early wake-up never redraws the outgoing screen
SWITCH_MARGIN = 60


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

        Holiday greetings and the December 31st year-end summary are the
        day's special screens. They only show while the current hour is within
        HOLIDAY_TIME_SLOTS (an empty setting means all day); outside those
        hours the configured display mode shows. A day with several special
        screens rotates through them every HOLIDAY_ROTATE_INTERVAL seconds.

        Args:
            now: Current time (defaults to now in configured timezone)

        Returns:
            Display mode name: "dashboard", "quote", "poetry", "wallpaper",
            "holiday" or "year_end"
        """
        if now is None:
            now = pendulum.now(self.config.hardware.timezone)

        screen = self._current_special_screen(now)
        if screen is None:
            return self.config.display.mode

        mode, holiday = screen
        if holiday:
            logger.info(f"🎉 Holiday detected ({holiday.get('name')}), using holiday mode")
        else:
            logger.info("🎊 Year-end detected, using year-end mode")
        return mode

    def get_current_holiday(self, now: pendulum.DateTime | None = None) -> dict[str, str] | None:
        """Holiday greeting to show right now.

        Args:
            now: Current time (defaults to now in configured timezone)

        Returns:
            The holiday whose turn it is in today's rotation. If the rotation
            is not on a holiday at this moment (it moved on between choosing
            the mode and fetching its data), today's first holiday; None if
            today has no holiday
        """
        if now is None:
            now = pendulum.now(self.config.hardware.timezone)

        screen = self._current_special_screen(now)
        if screen and screen[1]:
            return screen[1]
        return HolidayManager().get_holiday(now)

    def _special_screens(self, now: pendulum.DateTime) -> list[tuple[str, dict[str, str] | None]]:
        """Today's special screens in rotation order, ignoring HOLIDAY_TIME_SLOTS.

        Args:
            now: Current time

        Returns:
            (mode, holiday) pairs: one ("holiday", greeting) per holiday today,
            then ("year_end", None) on December 31st; empty on a regular day
        """
        screens: list[tuple[str, dict[str, str] | None]] = [
            ("holiday", holiday) for holiday in HolidayManager().get_holidays(now)
        ]
        if now.month == 12 and now.day == 31:
            screens.append(("year_end", None))
        return screens

    def _current_special_screen(
        self, now: pendulum.DateTime
    ) -> tuple[str, dict[str, str] | None] | None:
        """The special screen showing at this moment, if any.

        Args:
            now: Current time

        Returns:
            The (mode, holiday) pair whose turn it is, or None on a regular
            day or outside HOLIDAY_TIME_SLOTS
        """
        screens = self._special_screens(now)
        if not screens:
            return None

        slots = TimeSlots(self.config.display.holiday_time_slots)
        if slots and not slots.contains_hour(now.hour):
            logger.debug(f"Special day, but outside holiday time slots ({slots})")
            return None

        # Rotation follows the clock, so it needs no state and survives restarts
        turn = _seconds_since_midnight(now) // self.config.display.holiday_rotate_interval
        return screens[turn % len(screens)]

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

        # Wake up in time for the holiday greeting or year-end summary to
        # appear, give way, or hand over to the day's next special screen
        switch = self._seconds_until_special_switch(now)
        if switch is not None and switch < interval:
            logger.debug(f"Refresh interval for mode '{mode}': {switch}s (holiday screen switch)")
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

    def _seconds_until_special_switch(self, now: pendulum.DateTime) -> int | None:
        """Seconds until today's special screen next changes.

        The screen changes at a HOLIDAY_TIME_SLOTS boundary (a greeting or the
        year-end summary turns on or off) and, on a day with several special
        screens, when the rotation moves on.

        Args:
            now: Current time

        Returns:
            Seconds until the next change today (plus a one-minute margin,
            like the midnight refresh), or None if today is neither a holiday
            nor December 31st, or nothing changes again before midnight
        """
        screens = self._special_screens(now)
        if not screens:
            return None

        slots = TimeSlots(self.config.display.holiday_time_slots)
        waits = []

        if slots:
            change_hour = slots.next_change_hour(now.hour)
            if change_hour is not None:
                switch_at = now.set(hour=change_hour, minute=0, second=0, microsecond=0)
                waits.append(int((switch_at - now).total_seconds()))

        if len(screens) > 1 and (not slots or slots.contains_hour(now.hour)):
            interval = self.config.display.holiday_rotate_interval
            waits.append(interval - _seconds_since_midnight(now) % interval)

        return min(waits) + SWITCH_MARGIN if waits else None


def _seconds_since_midnight(now: pendulum.DateTime) -> int:
    """Whole seconds elapsed today on the wall clock."""
    return now.hour * 3600 + now.minute * 60 + now.second
