from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

# Test seam: allows the agent to talk to an ASGI app in-process. Production code
# leaves this as None and uses a real HTTP client.
CLIENT_FACTORY: Callable[..., httpx.AsyncClient] | None = None


class SandboxError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str, details: Any = None):
        super().__init__(f"{code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {
            "status_code": self.status_code,
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


class SandboxClient:
    """HTTP client that always forwards the acting identity to the sandbox.

    The sandbox re-checks authorization independently, so a prompt-injected agent
    cannot escalate privileges by simply calling a tool.
    """

    def __init__(
        self,
        base_url: str,
        service_token: str,
        *,
        tenant_id: str,
        actor: str,
        role: str,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ):
        self._headers = {
            "Authorization": f"Bearer {service_token}",
            "X-Tenant": tenant_id,
            "X-Actor": actor,
            "X-Actor-Role": role,
        }
        self._owns_client = client is None
        headers = {**self._headers, "User-Agent": "aesa-agent/0.1"}
        if client is not None:
            self._client = client
        elif CLIENT_FACTORY is not None:
            self._client = CLIENT_FACTORY(base_url=base_url, timeout=timeout, headers=headers)
        else:
            self._client = httpx.AsyncClient(
                base_url=base_url, timeout=timeout, transport=transport, headers=headers
            )

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        kwargs.setdefault("headers", {})
        kwargs["headers"] = {**self._headers, **kwargs["headers"]}
        response = await self._client.request(method, path, **kwargs)
        if response.status_code >= 400:
            payload: dict[str, Any] = {}
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            error = payload.get("detail", {}).get("error", {}) if isinstance(payload, dict) else {}
            raise SandboxError(
                response.status_code,
                error.get("code", "sandbox_error"),
                error.get("message", response.text[:300]),
                error.get("details"),
            )
        if response.status_code == 204:
            return {}
        return response.json()

    async def get(self, path: str, **params: Any) -> Any:
        return await self._request(
            "GET", path, params={k: v for k, v in params.items() if v is not None}
        )

    async def post(
        self, path: str, json: dict[str, Any] | None = None, idempotency_key: str | None = None
    ) -> Any:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        return await self._request("POST", path, json=json or {}, headers=headers)

    async def patch(self, path: str, json: dict[str, Any] | None = None) -> Any:
        return await self._request("PATCH", path, json=json or {})

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
