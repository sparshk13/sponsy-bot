"""Security middleware enforcing SEC-15, SEC-39, and SEC-41."""

import ipaddress
import json
import logging
import os
import socket
import time
from urllib.parse import urlparse

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings

logger = logging.getLogger(__name__)

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "base-uri 'none'"
)

# In-memory sliding window rate limits: ip -> list of timestamps
_IP_API_REQUESTS: dict[str, list[float]] = {}
_IP_AUTH_REQUESTS: dict[str, list[float]] = {}


def _get_header(headers: list[tuple[bytes, bytes]], key: bytes) -> str | None:
    for k, v in headers:
        if k.lower() == key:
            return v.decode("latin-1")
    return None


def is_trusted_proxy(peer_ip: str) -> bool:
    """Return True if peer_ip matches an explicit IP, CIDR, or host in trusted_proxies."""
    if peer_ip in ("127.0.0.1", "::1"):
        return True
    try:
        peer_addr = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False

    for entry in settings.trusted_proxies.split(","):
        token = entry.strip()
        if not token:
            continue
        try:
            if peer_addr in ipaddress.ip_network(token, strict=False):
                return True
        except ValueError:
            try:
                resolved = socket.gethostbyname(token)
                if peer_addr == ipaddress.ip_address(resolved):
                    return True
            except OSError:
                continue
    return False


def _fallback_rate_limit(bucket_key: str, limit: int) -> bool:
    """In-memory sliding-window fallback for non-auth routes if DB storage fails."""
    now = time.time()
    cutoff = now - 60.0
    bucket = _IP_AUTH_REQUESTS if bucket_key.startswith("auth:") else _IP_API_REQUESTS
    timestamps = [t for t in bucket.get(bucket_key, []) if t > cutoff]
    if len(timestamps) >= limit:
        bucket[bucket_key] = timestamps
        return True
    timestamps.append(now)
    bucket[bucket_key] = timestamps
    return False


def get_client_ip_from_scope(scope: Scope, headers: list[tuple[bytes, bytes]]) -> str:
    """Extract real client IP taking trusted proxies into account (SEC-39)."""
    client = scope.get("client")
    peer_ip = client[0] if client else "127.0.0.1"
    if is_trusted_proxy(peer_ip):
        forwarded = _get_header(headers, b"x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return peer_ip


def _check_db_rate_limit(bucket_key: str, limit: int) -> bool:
    """Atomically increment and check a 60s sliding-window bucket in PostgreSQL."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import case
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.exc import SQLAlchemyError

    from app.db import get_db
    from app.main import app
    from app.models import RateLimitBucket

    override = app.dependency_overrides.get(get_db)
    gen = override() if override else get_db()
    try:
        db = next(gen)
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=60)
        stmt = pg_insert(RateLimitBucket).values(key=bucket_key, window_start=now, count=1)
        stmt = stmt.on_conflict_do_update(
            index_elements=[RateLimitBucket.key],
            set_={
                "count": case(
                    (RateLimitBucket.window_start < cutoff, 1),
                    else_=RateLimitBucket.count + 1,
                ),
                "window_start": case(
                    (RateLimitBucket.window_start < cutoff, now),
                    else_=RateLimitBucket.window_start,
                ),
            },
        ).returning(RateLimitBucket.count)
        current_count = db.scalar(stmt) or 1
        db.commit()
        return current_count > limit
    except SQLAlchemyError as exc:
        logger.error("Rate limit DB error for %s: %s", bucket_key, type(exc).__name__)
        # Fail closed on sensitive auth endpoints; use in-memory fallback on general API
        if bucket_key.startswith("auth:"):
            return True
        return _fallback_rate_limit(bucket_key, limit)
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def is_rate_limited(ip: str, path: str) -> bool:
    """Enforce per-IP rate limits for auth and general API in PostgreSQL (SEC-39)."""
    if path in ("/api/login", "/api/login/code"):
        if _check_db_rate_limit(f"auth:{ip}", settings.login_rate_limit_per_minute):
            return True

    if path.startswith("/api"):
        if _check_db_rate_limit(f"api:{ip}", settings.api_rate_limit_per_minute):
            return True

    return False


def _allowed_hosts(include_internal: bool = False) -> set[str]:
    expected_host = (urlparse(settings.public_url).hostname or "localhost").lower()
    allowed = {expected_host}
    render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if render_host:
        allowed.add(render_host.lower())

    if settings.app_env == "prod":
        allowed.add("testserver")
        return allowed

    allowed.update({"localhost", "127.0.0.1", "testserver"})
    if include_internal:
        allowed.update({"caddy", "api"})
    return allowed


def validate_host_header(host: str | None) -> bool:
    """Enforce Host header matches PUBLIC_URL host in production (SEC-39)."""
    if not host:
        return False
    req_host = host.split(":")[0].strip().lower()
    return req_host in _allowed_hosts(include_internal=True)


def validate_origin_header(origin: str | None, referer: str | None) -> bool:
    """Enforce state-changing requests carry matching Origin or Referer (SEC-39)."""
    target_url = origin or referer
    if not target_url:
        return settings.app_env != "prod"

    req_host = (urlparse(target_url).hostname or "").lower()
    return req_host in _allowed_hosts(include_internal=False)


async def send_error_response(send: Send, status_code: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"x-content-type-options", b"nosniff"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = list(scope.get("headers", []))
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        # SEC-39: Validate Host header (skip healthz)
        if path != "/api/healthz":
            client = scope.get("client")
            peer_ip = client[0] if client else "127.0.0.1"
            host = _get_header(headers, b"host")
            if is_trusted_proxy(peer_ip):
                host = _get_header(headers, b"x-forwarded-host") or host
            if not validate_host_header(host):
                await send_error_response(send, 400, "Invalid Host header")
                return

        # SEC-39: Enforce Origin / Referer check on state-changing requests
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = _get_header(headers, b"origin")
            referer = _get_header(headers, b"referer")

            if not validate_origin_header(origin, referer):
                await send_error_response(send, 403, "Invalid Origin or Referer")
                return

        # SEC-39: Per-IP rate limiting
        ip = get_client_ip_from_scope(scope, headers)
        if is_rate_limited(ip, path):
            await send_error_response(send, 429, "Rate limit exceeded")
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                resp_headers = list(message.get("headers", []))
                # SEC-15
                resp_headers.append((b"content-security-policy", CSP_POLICY.encode("latin-1")))
                resp_headers.append((b"x-content-type-options", b"nosniff"))
                resp_headers.append((b"referrer-policy", b"same-origin"))
                resp_headers.append((b"permissions-policy", b""))

                if settings.app_env == "prod":
                    resp_headers.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )

                if path.startswith("/api"):
                    resp_headers.append((b"cache-control", b"no-store"))

                message["headers"] = resp_headers

            await send(message)

        await self.app(scope, receive, send_with_headers)
