from __future__ import annotations

import logging
import time
from collections import defaultdict, deque

from aesa_core.config import Settings
from aesa_core.security import decode_access_token
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

logger = logging.getLogger("aesa.api.ratelimit")


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Fixed-window-ish limiter per principal (fallback: client IP).

    Kept in-process on purpose: it is a guardrail, not a billing meter. For a
    multi-process deployment the same interface can be backed by Redis.
    """

    def __init__(self, app, settings: Settings):
        super().__init__(app)
        self.settings = settings
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def _key(self, request: Request) -> str:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            try:
                principal = decode_access_token(header.split(" ", 1)[1], self.settings)
                return f"user:{principal.user_id}"
            except Exception:  # noqa: BLE001 - invalid tokens are rate limited by IP
                logger.debug("rate limit: falling back to client IP for an invalid token")
        return f"ip:{request.client.host if request.client else 'unknown'}"

    async def dispatch(self, request: Request, call_next):
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        key = self._key(request)
        now = time.time()
        window = self.settings.rate_limit_window_seconds
        bucket = self.hits[key]
        while bucket and bucket[0] < now - window:
            bucket.popleft()
        if len(bucket) >= self.settings.rate_limit_requests:
            retry_after = max(1, int(window - (now - bucket[0])))
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": "too many requests",
                        "details": {"retry_after_seconds": retry_after},
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)
        return await call_next(request)
