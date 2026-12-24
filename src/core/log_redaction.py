"""Keep credentials out of the logs.

Some APIs only accept their key as a query parameter (OpenWeatherMap's
``appid``, 64clouds' ``api_key``). httpx logs every request URL at INFO, and
its exceptions quote the URL too, so those keys would end up in ``docker logs``.
"""

import logging
import re

REDACTED = "***"

# Query parameters whose value is a credential
_SECRET_PARAMS = (
    "appid",
    "api_key",
    "apikey",
    "key",
    "token",
    "access_token",
    "secret",
    "client_secret",
    "password",
)

# "?name=value" or "&name=value"; the value runs to the next separator
_SECRET_PARAM_RE = re.compile(
    rf"([?&](?:{'|'.join(_SECRET_PARAMS)})=)[^&\s\"'<>]+",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Mask the values of credential query parameters found in ``text``."""
    return _SECRET_PARAM_RE.sub(rf"\g<1>{REDACTED}", text)


class RedactingFormatter(logging.Formatter):
    """Formatter that masks credentials in the finished log line.

    Working on the formatted output covers the message, its arguments and any
    traceback, whichever logger the record came from.
    """

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))
