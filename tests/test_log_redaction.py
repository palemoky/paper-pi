"""Tests for keeping credentials out of the logs."""

import logging

import httpx
import pytest

from src.core.log_redaction import RedactingFormatter, redact_secrets


class TestRedactSecrets:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (
                "GET http://api.example.com/weather?q=Beijing&appid=abc123&units=metric",
                "GET http://api.example.com/weather?q=Beijing&appid=***&units=metric",
            ),
            (
                "GET https://api.example.com/v1/info?veid=42&api_key=private_XyZ",
                "GET https://api.example.com/v1/info?veid=42&api_key=***",
            ),
            (
                'HTTP Request: GET https://example.com/?token=s3cret "HTTP/1.1 200 OK"',
                'HTTP Request: GET https://example.com/?token=*** "HTTP/1.1 200 OK"',
            ),
            (
                "https://example.com/?API_KEY=abc&Key=def",
                "https://example.com/?API_KEY=***&Key=***",
            ),
        ],
    )
    def test_masks_credential_parameters(self, text, expected):
        assert redact_secrets(text) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "Fetched 50 HN stories",
            "GET https://hacker-news.firebaseio.com/v0/item/51019176.json",
            "GET https://example.com/search?q=monkey&page=2",
            "VPS API missing required fields. data_counter=None, plan_monthly_data=None",
        ],
    )
    def test_leaves_other_text_alone(self, text):
        assert redact_secrets(text) == text


class TestRedactingFormatter:
    def _format(self, **kwargs):
        record = logging.LogRecord("httpx", logging.INFO, __file__, 1, **kwargs)
        return RedactingFormatter("%(name)s - %(message)s").format(record)

    def test_masks_key_passed_as_argument(self):
        """httpx logs the URL as a %s argument, not in the message template."""
        url = httpx.URL("http://api.example.com/weather", params={"appid": "abc123"})

        line = self._format(msg="HTTP Request: %s %s", args=("GET", url), exc_info=None)

        assert line == "httpx - HTTP Request: GET http://api.example.com/weather?appid=***"

    def test_masks_key_in_traceback(self):
        """httpx exceptions quote the request URL, which lands in the traceback."""
        try:
            raise RuntimeError("401 for url 'https://example.com/?api_key=private_XyZ'")
        except RuntimeError:
            import sys

            line = self._format(msg="Fatal error", args=(), exc_info=sys.exc_info())

        assert "private_XyZ" not in line
        assert "api_key=***" in line
