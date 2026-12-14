"""Basic protections for the Sentinel API.

Sentinel runs on your own computer, but a Cloudflare tunnel can put the API
on the internet, so these defaults matter:

- Security headers on every response.
- A size limit on request bodies.
- A per-client rate limit on requests that change data.
- Monitored URLs may not point at link-local or cloud-metadata addresses,
  and, when BLOCK_PRIVATE_NETWORK_URLS is on, at private or loopback hosts.
- Warnings at start-up when built-in default secrets are still in use.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import socket
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import get_settings

logger = logging.getLogger("sentinel.security")

MAX_BODY_BYTES = 2 * 1024 * 1024
WRITE_LIMIT_PER_MINUTE = 60
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# n8n and Google call these with their own tokens; they are not rate limited.
_UNLIMITED_PREFIXES = ("/api/internal/", "/api/webhooks/")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
JSON_CSP = "default-src 'none'; frame-ancestors 'none'"


class RateLimiter:
    """Sliding one-minute window per client."""

    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


def client_key(request: Request) -> str:
    # Behind the Cloudflare tunnel every request arrives from 127.0.0.1;
    # Cloudflare names the real client in this header.
    forwarded = request.headers.get("cf-connecting-ip", "").strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


def _from_scheduler(request: Request) -> bool:
    """n8n's scheduled checks carry the scheduler token and are not limited."""
    expected = get_settings().scheduler_token.strip()
    provided = request.headers.get("x-sentinel-scheduler", "").strip()
    return bool(expected and provided) and hmac.compare_digest(expected, provided)


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": {"error": code, "message": message}})


def install(app: FastAPI, limiter: RateLimiter | None = None) -> None:
    """Add the security middleware. Call it before CORS is added, so CORS
    stays outermost and refusals still reach the browser readably."""
    writes = limiter or RateLimiter(WRITE_LIMIT_PER_MINUTE)

    @app.middleware("http")
    async def security_layer(request: Request, call_next):
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            return _error(413, "payload_too_large", "The request is too large.")
        path = request.url.path
        if (
            request.method in _WRITE_METHODS
            and path.startswith("/api/")
            and not path.startswith(_UNLIMITED_PREFIXES)
            and not _from_scheduler(request)
            and not writes.allow(client_key(request))
        ):
            response = _error(429, "rate_limited", "Too many changes in a short time. Wait a minute and try again.")
            response.headers["Retry-After"] = "60"
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if response.headers.get("content-type", "").startswith("application/json"):
            response.headers.setdefault("Content-Security-Policy", JSON_CSP)
        return response


# ---- Monitored URLs -----------------------------------------------------------


class UnsafeUrl(ValueError):
    pass


def _addresses(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return [ipaddress.ip_address(host.strip("[]"))]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return []  # Unresolvable hosts fail later with a clear fetch error.
    found = []
    for info in infos:
        try:
            found.append(ipaddress.ip_address(info[4][0].split("%")[0]))
        except ValueError:
            continue
    return found


def check_target_url(url: str, *, block_private: bool | None = None) -> None:
    """Refuse URLs that would make Sentinel read internal infrastructure."""
    if block_private is None:
        block_private = get_settings().block_private_network_urls
    host = urlparse(url).hostname or ""
    for address in _addresses(host):
        if address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved:
            raise UnsafeUrl("This address is not allowed: it points at internal network infrastructure.")
        if block_private and (address.is_private or address.is_loopback):
            raise UnsafeUrl("Private and local network addresses are turned off on this Sentinel.")


# ---- Start-up checks -------------------------------------------------------------


def warn_about_defaults() -> list[str]:
    settings = get_settings()
    problems = []
    if settings.scheduler_token.strip() in {"", "sentinel-local-scheduler"}:
        problems.append("SCHEDULER_TOKEN is the built-in default; set your own in backend/.env and n8n.")
    if settings.google_token_encryption_key.strip() in {"", "sentinel-local-dev-key"}:
        problems.append("GOOGLE_TOKEN_ENCRYPTION_KEY is the built-in default; stored sign-ins are weakly protected.")
    if not settings.session_secret.strip():
        problems.append("SESSION_SECRET is empty; browser identity cookies use a fallback key.")
    for problem in problems:
        logger.warning("[Security] %s", problem)
    return problems
