"""WeRead (微信读书) reading time provider.

Uses the official Agent API Gateway: https://github.com/Tencent/WeChatReading
The API key (``wrk-...``) comes from https://weread.qq.com/r/weread-skills and
does not expire.
"""

import asyncio
import logging
from typing import Any

import httpx
import pendulum

from ..config import Config
from ..core.cache import cached
from ..exceptions import ProviderError

logger = logging.getLogger(__name__)

WEREAD_GATEWAY_URL = "https://i.weread.qq.com/api/agent/gateway"
# Required on every request. An outdated value only adds a non-blocking
# ``upgrade_info`` hint to the response; the data is still returned.
WEREAD_SKILL_VERSION = "1.0.7"
# The gateway buckets reading time by Beijing days, whatever the display timezone
WEREAD_TIMEZONE = "Asia/Shanghai"


async def _read_detail(client: httpx.AsyncClient, api_key: str, mode: str) -> dict[str, Any]:
    """Call ``/readdata/detail`` for one period (weekly, monthly, annually, overall)."""
    try:
        res = await client.post(
            WEREAD_GATEWAY_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            # Parameters sit beside api_name; the gateway ignores nested ones
            json={
                "api_name": "/readdata/detail",
                "mode": mode,
                "skill_version": WEREAD_SKILL_VERSION,
            },
            timeout=15.0,
        )
    except httpx.HTTPError as e:
        raise ProviderError("weread", f"Failed to fetch {mode} reading time", e) from e

    try:
        payload = res.json()
    except ValueError as e:
        raise ProviderError("weread", f"Invalid {mode} response (HTTP {res.status_code})", e) from e

    # Errors come with an HTTP error status and an errcode (-2013 = bad key);
    # successful responses carry no errcode at all.
    errcode = payload.get("errcode", 0) if isinstance(payload, dict) else -1
    if res.status_code != 200 or errcode != 0:
        errmsg = payload.get("errmsg", "") if isinstance(payload, dict) else ""
        raise ProviderError(
            "weread", f"{mode} request failed: HTTP {res.status_code}, errcode {errcode} {errmsg}"
        )
    return payload


def _seconds(value: Any) -> int:
    """Coerce a duration field to whole seconds, treating junk as zero."""
    try:
        return max(0, int(value))
    except TypeError, ValueError:
        return 0


def _bucket(detail: dict[str, Any], start: pendulum.DateTime) -> int:
    """Seconds read in the ``readTimes`` bucket that starts at ``start``."""
    read_times = detail.get("readTimes")
    if not isinstance(read_times, dict):
        return 0
    return _seconds(read_times.get(str(start.int_timestamp)))


@cached(ttl=900)  # Reading time moves slowly; two requests per fetch
async def get_reading_time(client: httpx.AsyncClient) -> dict[str, int] | None:
    """Fetch WeRead reading time for today, this week, this month and this year.

    The weekly report is bucketed by day and the annual one by month, so the
    two cover all four numbers. (The annual report may also carry per-day
    values, but a week can straddle New Year.)

    Returns:
        {"day": int, "week": int, "month": int, "year": int} in seconds,
        or None when no API key is configured.

    Raises:
        ProviderError: If the gateway cannot be reached or rejects the request
    """
    api_key = Config.api.weread_api_key.strip()
    if not api_key:
        return None

    weekly, annually = await asyncio.gather(
        _read_detail(client, api_key, "weekly"),
        _read_detail(client, api_key, "annually"),
    )

    now = pendulum.now(WEREAD_TIMEZONE)
    return {
        "day": _bucket(weekly, now.start_of("day")),
        "week": _seconds(weekly.get("totalReadTime")),
        "month": _bucket(annually, now.start_of("month")),
        "year": _seconds(annually.get("totalReadTime")),
    }
