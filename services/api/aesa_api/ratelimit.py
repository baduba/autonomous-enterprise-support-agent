from __future__ import annotations

import logging

from aesa_core.config import Settings
from aesa_core.distributed import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from aesa_core.security import decode_access_token
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

logger = logging.getLogger("aesa.api.ratelimit")

# Endpoints que disparam inferência custam dinheiro; compartilham um balde menor.
INFERENCE_PATHS = ("/sessions/", "/messages")


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Limite por principal, com contador compartilhado entre réplicas.

    Em processo o limite vira N × limite quando há N réplicas de API, então o
    contador vive no Redis quando ele existe (janela deslizante atômica) e cai para
    memória apenas no modo demo/teste — com aviso explícito no log.
    """

    def __init__(self, app, settings: Settings, limiter: RateLimiter | None = None):
        super().__init__(app)
        self.settings = settings
        if limiter is not None:
            self.limiter = limiter
        elif settings.redis_url:
            try:
                import redis.asyncio as aioredis

                self.limiter = RedisRateLimiter(aioredis.from_url(settings.redis_url))
            except Exception as exc:  # noqa: BLE001 - sem Redis, cai para memória
                logger.warning("redis rate limiter unavailable (%s); using in-process", exc)
                self.limiter = MemoryRateLimiter()
        else:
            self.limiter = MemoryRateLimiter()

    def _key(self, request: Request) -> str:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            try:
                principal = decode_access_token(header.split(" ", 1)[1], self.settings)
                return f"user:{principal.user_id}"
            except Exception:  # noqa: BLE001 - invalid tokens are rate limited by IP
                logger.debug("rate limit: falling back to client IP for an invalid token")
        return f"ip:{request.client.host if request.client else 'unknown'}"

    def _bucket(self, path: str) -> tuple[str, int]:
        if any(marker in path for marker in INFERENCE_PATHS):
            return "llm", self.settings.rate_limit_llm_requests
        return "http", self.settings.rate_limit_requests

    async def dispatch(self, request: Request, call_next):
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        scope, limit = self._bucket(request.url.path)
        key = f"{scope}:{self._key(request)}"
        allowed, retry_after = await self.limiter.allow(
            key, limit=limit, window_seconds=self.settings.rate_limit_window_seconds
        )
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": "too many requests",
                        "details": {"retry_after_seconds": retry_after, "scope": scope},
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)
