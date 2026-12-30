"""Tests for dashboard layout and image generation."""

from PIL import Image

from src.config import Config
from src.layouts import DashboardLayout


def test_layout_creation(monkeypatch):
    """Test basic layout creation with TODO lists."""
    # Mock Config to ensure consistent data - patch the grouped config
    monkeypatch.setattr(Config.api, "city_name", "TestCity")
    # Disable grayscale for consistent test results
    monkeypatch.setattr(Config.hardware, "use_grayscale", False)

    layout = DashboardLayout()

    # Mock data with all required fields
    data = {
        "weather": {"temp": "20.0", "desc": "Sunny", "icon": "Clear"},
        "github_commits": {"day": 5, "week": 23, "month": 90, "year": 860},
        "vps_usage": 50,
        "btc_price": {"usd": 50000, "usd_24h_change": 5.0},
        "week_progress": 75,
        "show_hackernews": False,  # Show TODO lists
        "todo_goals": ["Goal 1", "Goal 2"],
        "todo_must": ["Must 1", "Must 2"],
        "todo_optional": ["Optional 1"],
        "hackernews": {"stories": [], "page": 1, "total_pages": 1},
    }

    # Generate image
    img = layout.create_image(800, 480, data)

    assert isinstance(img, Image.Image)
    assert img.size == (800, 480)
    assert img.mode == "1"  # Black/white mode when grayscale is disabled


def test_layout_creation_grayscale(monkeypatch):
    """Test layout creation with grayscale mode enabled."""
    # Mock Config to ensure consistent data
    monkeypatch.setattr(Config.api, "city_name", "TestCity")
    # Enable grayscale mode
    monkeypatch.setattr(Config.hardware, "use_grayscale", True)

    layout = DashboardLayout()

    # Mock data
    data = {
        "weather": {"temp": "20.0", "desc": "Sunny", "icon": "Clear"},
        "github_commits": {"day": 5, "week": 23, "month": 90, "year": 860},
        "vps_usage": 50,
        "btc_price": {"usd": 50000, "usd_24h_change": 5.0},
        "week_progress": 75,
        "show_hackernews": False,
        "todo_goals": ["Goal 1"],
        "todo_must": ["Must 1"],
        "todo_optional": ["Optional 1"],
        "hackernews": {"stories": [], "page": 1, "total_pages": 1},
    }

    # Generate image
    img = layout.create_image(800, 480, data)

    assert isinstance(img, Image.Image)
    assert img.size == (800, 480)
    assert img.mode == "L"  # Grayscale mode when enabled


def test_layout_hackernews_mode(monkeypatch):
    """Test layout with HackerNews display mode."""
    monkeypatch.setattr(Config.api, "city_name", "TestCity")
    monkeypatch.setattr(Config.hardware, "use_grayscale", False)

    layout = DashboardLayout()

    # Mock data with HackerNews
    data = {
        "weather": {"temp": "20.0", "desc": "Sunny", "icon": "Clear"},
        "github_commits": {"day": 5, "week": 23, "month": 90, "year": 860},
        "vps_usage": 50,
        "btc_price": {"usd": 50000, "usd_24h_change": 5.0},
        "week_progress": 75,
        "show_hackernews": True,  # Show HackerNews
        "hackernews": {
            "stories": [
                {"title": "Test Story 1", "score": 100},
                {"title": "Test Story 2", "score": 200},
            ],
            "page": 1,
            "total_pages": 10,
            "start_idx": 1,
            "end_idx": 5,
        },
    }

    # Generate image
    img = layout.create_image(800, 480, data)

    assert isinstance(img, Image.Image)
    assert img.size == (800, 480)
    assert img.mode == "1"


def test_layout_with_llm_usage_cross_item(monkeypatch):
    """Test layout renders with LLM usage cross footer item."""
    monkeypatch.setattr(Config.api, "city_name", "TestCity")
    monkeypatch.setattr(Config.hardware, "use_grayscale", False)

    layout = DashboardLayout()

    data = {
        "weather": {"temp": "20.0", "desc": "Sunny", "icon": "Clear"},
        "github_commits": {"day": 5, "week": 23, "month": 90, "year": 860},
        "vps_usage": 50,
        "btc_price": {"usd": 50000, "usd_24h_change": 5.0},
        "week_progress": 75,
        "llm_usage": {
            "provider_name": "ChatGPT",
            "hourly_usage": 42,
            "weekly_usage": 66,
            "hourly_reset": "1h",
            "weekly_reset": "2d",
        },
        "show_hackernews": False,
        "todo_goals": ["Goal 1"],
        "todo_must": ["Must 1"],
        "todo_optional": ["Optional 1"],
        "hackernews": {"stories": [], "page": 1, "total_pages": 1},
    }

    img = layout.create_image(800, 480, data)

    assert isinstance(img, Image.Image)
    assert img.size == (800, 480)
    assert img.mode == "1"


def test_layout_with_llm_usage_unavailable_values(monkeypatch):
    """Test layout renders when LLM usage falls back to '--' values."""
    monkeypatch.setattr(Config.api, "city_name", "TestCity")
    monkeypatch.setattr(Config.hardware, "use_grayscale", False)

    layout = DashboardLayout()

    data = {
        "weather": {"temp": "20.0", "desc": "Sunny", "icon": "Clear"},
        "github_commits": {"day": 5, "week": 23, "month": 90, "year": 860},
        "vps_usage": 50,
        "btc_price": {"usd": 50000, "usd_24h_change": 5.0},
        "week_progress": 75,
        "llm_usage": {
            "provider_name": "ChatGPT",
            "hourly_usage": "--",
            "weekly_usage": "--",
            "hourly_reset": "--",
            "weekly_reset": "--",
        },
        "show_hackernews": False,
        "todo_goals": ["Goal 1"],
        "todo_must": ["Must 1"],
        "todo_optional": ["Optional 1"],
        "hackernews": {"stories": [], "page": 1, "total_pages": 1},
    }

    img = layout.create_image(800, 480, data)

    assert isinstance(img, Image.Image)
    assert img.size == (800, 480)
    assert img.mode == "1"


def test_layout_with_btc_placeholder(monkeypatch):
    """Test layout renders when BTC provider returns placeholder (API failure)."""
    monkeypatch.setattr(Config.api, "city_name", "TestCity")
    monkeypatch.setattr(Config.hardware, "use_grayscale", False)

    layout = DashboardLayout()

    data = {
        "weather": {"temp": "20.0", "desc": "Sunny", "icon": "Clear"},
        "github_commits": {"day": 5, "week": 23, "month": 90, "year": 860},
        "vps_usage": 50,
        "btc_price": {"usd": "---", "usd_24h_change": 0},
        "week_progress": 75,
        "show_hackernews": False,
        "todo_goals": ["Goal 1"],
        "todo_must": ["Must 1"],
        "todo_optional": ["Optional 1"],
        "hackernews": {"stories": [], "page": 1, "total_pages": 1},
    }

    img = layout.create_image(800, 480, data)

    assert isinstance(img, Image.Image)
    assert img.size == (800, 480)


def test_footer_shows_caption_instead_of_duplicate_reset():
    """A captioned usage column replaces its reset time and keeps the plain label."""
    from unittest.mock import MagicMock

    from PIL import ImageDraw

    from src.layouts.components.footer import FooterComponent
    from src.renderer.dashboard import DashboardRenderer

    renderer = DashboardRenderer()
    footer = FooterComponent(renderer)
    drawn: list[str] = []
    renderer.draw_centered_text = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda draw, x, y, text, **kwargs: drawn.append(text)
    )
    draw = ImageDraw.Draw(Image.new("1", (800, 480), 255))

    footer.draw(
        draw,
        800,
        week_prog=50,
        commits={"day": 1, "week": 2, "month": 3, "year": 4},
        btc_data={"usd": 1, "usd_24h_change": 0.0},
        vps_data=10,
        llm_usage={
            "provider_name": "Claude",
            "hourly_usage": 32,
            "weekly_usage": 17,
            "hourly_reset": "2d",
            "weekly_reset": "2d",
            "hourly_caption": "Fable",
        },
    )

    assert {"Claude", "32%", "17%", "Fable", "2d"} <= set(drawn)
    assert not any("|" in text for text in drawn)
    assert drawn.count("2d") == 1


def test_cross_font_shrinks_to_fit_quadrant():
    """Text wider than a cross quadrant is drawn with a smaller font."""
    from PIL import ImageDraw

    from src.layouts.components.footer import FooterComponent
    from src.renderer.dashboard import DashboardRenderer

    renderer = DashboardRenderer()
    footer = FooterComponent(renderer)
    draw = ImageDraw.Draw(Image.new("1", (800, 480), 255))
    if not hasattr(renderer.font_cross, "font_variant"):
        return  # bitmap fallback font cannot be resized

    assert footer._fit_cross_font(draw, "2d", 30) is renderer.font_cross
    assert footer._fit_cross_font(draw, "100%", 30) is renderer.font_cross
    fitted = footer._fit_cross_font(draw, "Fable", 30)
    assert fitted.size < renderer.font_cross.size
    assert draw.textlength("Fable", font=fitted) <= 44
    assert footer._fit_cross_font(draw, "Preview", 30).size >= footer._CROSS_MIN_FONT_SIZE


def test_footer_adds_reading_column_only_when_configured():
    """WeRead reading time gets its own cross column; without it the footer keeps four."""
    from unittest.mock import MagicMock

    from PIL import ImageDraw

    from src.layouts.components.footer import FooterComponent
    from src.renderer.dashboard import DashboardRenderer

    renderer = DashboardRenderer()
    footer = FooterComponent(renderer)
    drawn: list[str] = []
    renderer.draw_centered_text = MagicMock(  # type: ignore[method-assign]
        side_effect=lambda draw, x, y, text, **kwargs: drawn.append(text)
    )
    draw = ImageDraw.Draw(Image.new("1", (800, 480), 255))
    common = {
        "week_prog": 50,
        "commits": {"day": 1, "week": 2, "month": 3, "year": 4},
        "btc_data": {"usd": 1, "usd_24h_change": 0.0},
        "vps_data": 10,
    }

    footer.draw(draw, 800, **common)
    assert "Reading" not in drawn

    drawn.clear()
    footer.draw(
        draw,
        800,
        **common,
        reading_time={"day": 533, "week": 6334, "month": 47280, "year": 562000},
    )
    assert {"Reading", "8m", "1.7h", "13h", "156h"} <= set(drawn)


def test_footer_duration_format_truncates():
    """Durations never round up into the next unit."""
    from src.layouts.components.footer import FooterComponent

    fmt = FooterComponent._format_duration
    assert fmt(0) == "0m"
    assert fmt(3599) == "59m"
    assert fmt(3600) == "1.0h"
    assert fmt(35999) == "9.9h"
    assert fmt(36000) == "10h"
    assert fmt(None) == "--"
