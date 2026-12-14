"""Per-monitor check cadence.

n8n still ticks every 10 seconds. The backend tells it which monitors are
due, so a page you control can be checked every 10 seconds while a public
site is read far less often. That keeps load on third-party sites polite
and keeps model calls within the provider's quota.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from urllib.parse import urlparse

LOCAL_CHECK_INTERVAL_SECONDS = 10
PUBLIC_CHECK_INTERVAL_SECONDS = 90
SCHEDULER_TICK_SECONDS = 10


def _is_local_host(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".test"):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def default_check_interval(url: str) -> int:
    """10 seconds for local or private hosts, 90 seconds for public sites."""
    if _is_local_host(url):
        return LOCAL_CHECK_INTERVAL_SECONDS
    return PUBLIC_CHECK_INTERVAL_SECONDS


def effective_check_interval(stored: int | None, url: str) -> int:
    if stored is not None and stored > 0:
        return int(stored)
    return default_check_interval(url)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def next_check_at(last_checked_at: datetime | None, interval_seconds: int) -> datetime | None:
    if last_checked_at is None:
        return None
    return _aware(last_checked_at) + timedelta(seconds=interval_seconds)


def is_due(
    last_checked_at: datetime | None,
    interval_seconds: int,
    now: datetime | None = None,
) -> bool:
    """Due when never checked, or when the interval has elapsed.

    Half a scheduler tick of slack keeps a 10-second monitor from slipping
    to every 20 seconds because a check finished a moment after the tick.
    """
    if last_checked_at is None:
        return True
    current = now or datetime.now(timezone.utc)
    slack = timedelta(seconds=SCHEDULER_TICK_SECONDS / 2)
    return _aware(current) + slack >= _aware(last_checked_at) + timedelta(seconds=interval_seconds)
