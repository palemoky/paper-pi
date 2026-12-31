"""Tests for holiday detection and greeting generation."""

import pendulum

from src.config import Config
from src.layouts.holiday import HolidayManager


def test_holiday_birthday(monkeypatch):
    # Mock Config - patch the grouped config
    monkeypatch.setattr(Config.personal, "birthday", "11-22")
    monkeypatch.setattr(Config.personal, "user_name", "TestUser")

    # Mock time to birthday
    now = pendulum.datetime(2025, 11, 22, tz="Asia/Shanghai")
    monkeypatch.setattr(pendulum, "now", lambda tz=None: now)

    hm = HolidayManager()
    holiday = hm.get_holiday()

    assert holiday is not None
    assert holiday["name"] == "Birthday"
    assert holiday["message"] == "To TestUser"


def test_holiday_lunar_new_year(monkeypatch):
    # 2025年1月29日是春节 (农历正月初一)
    now = pendulum.datetime(2025, 1, 29, tz="Asia/Shanghai")
    monkeypatch.setattr(pendulum, "now", lambda tz=None: now)

    hm = HolidayManager()
    holiday = hm.get_holiday()

    assert holiday is not None
    assert holiday["name"] == "Spring Festival"


def test_no_holiday(monkeypatch):
    # 普通的一天
    now = pendulum.datetime(2025, 6, 1, tz="Asia/Shanghai")
    monkeypatch.setattr(pendulum, "now", lambda tz=None: now)

    hm = HolidayManager()
    holiday = hm.get_holiday()

    assert holiday is None


def test_holiday_uses_given_time(monkeypatch):
    # 传入的时间优先于当前时间
    monkeypatch.setattr(pendulum, "now", lambda tz=None: pendulum.datetime(2025, 6, 1, tz=tz))

    holiday = HolidayManager().get_holiday(pendulum.datetime(2025, 10, 31, tz="Asia/Shanghai"))

    assert holiday is not None
    assert holiday["name"] == "Halloween"


def test_holiday_programmers_day():
    holiday = HolidayManager().get_holiday(pendulum.datetime(2025, 10, 24, tz="Asia/Shanghai"))

    assert holiday is not None
    assert holiday["name"] == "Programmer's Day"


def test_holiday_lunar_festivals():
    # 2025 年的农历节日对应的公历日期
    expected = {
        (2025, 2, 12): "Lantern Festival",  # 正月十五
        (2025, 5, 31): "Dragon Boat Festival",  # 五月初五
        (2025, 8, 29): "Qixi",  # 七月初七
        (2025, 10, 6): "Mid-Autumn",  # 八月十五
        (2025, 10, 29): "Double Ninth",  # 九月初九
    }

    for (year, month, day), name in expected.items():
        holiday = HolidayManager().get_holiday(
            pendulum.datetime(year, month, day, tz="Asia/Shanghai")
        )
        assert holiday is not None, name
        assert holiday["name"] == name


def test_holiday_skips_leap_month():
    # 2028 年闰五月：五月初五是端午，闰五月初五不是
    tz = "Asia/Shanghai"
    assert HolidayManager().get_holiday(pendulum.datetime(2028, 5, 28, tz=tz)) is not None
    assert HolidayManager().get_holiday(pendulum.datetime(2028, 6, 27, tz=tz)) is None


def test_multiple_holidays_on_one_day(monkeypatch):
    # 2025-10-06 是中秋节，生日和纪念日也设在这一天
    monkeypatch.setattr(Config.personal, "birthday", "10-06")
    monkeypatch.setattr(Config.personal, "anniversary", "10-06")
    monkeypatch.setattr(Config.personal, "user_name", "TestUser")
    now = pendulum.datetime(2025, 10, 6, tz="Asia/Shanghai")

    holidays = HolidayManager().get_holidays(now)

    assert [h["name"] for h in holidays] == ["Birthday", "Anniversary", "Mid-Autumn"]
    # get_holiday 仍然返回第一个
    assert HolidayManager().get_holiday(now)["name"] == "Birthday"


def test_get_holidays_empty_on_regular_day():
    assert HolidayManager().get_holidays(pendulum.datetime(2025, 6, 1, tz="Asia/Shanghai")) == []


def test_holiday_icons_have_image_files():
    # 每个 PNG 图标都必须存在，否则会静默退化成星形
    from src.config import BASE_DIR
    from src.renderer.icons.holiday import IMAGE_ICONS

    for icon in IMAGE_ICONS:
        assert (BASE_DIR / "resources/icons/holidays" / f"{icon}.png").exists(), icon
