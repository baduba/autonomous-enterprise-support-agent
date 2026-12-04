from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from aesa_core.config import Settings, reset_settings_cache
from httpx import ASGITransport, AsyncClient

TEST_PASSWORD = "demo-only-ChangeMe1"


def _settings(tmp_path, **overrides) -> Settings:
    base = {
        "env": "test",
        "demo_mode": True,
        "demo_password": TEST_PASSWORD,
        "database_url": f"sqlite+aiosqlite:///{tmp_path}/api.db",
        "sandbox_database_url": f"sqlite+aiosqlite:///{tmp_path}/sandbox.db",
        "sandbox_base_url": "http://sandbox",
        "sandbox_service_token": "test-service-token",
        "jwt_secret": "test-secret-0123456789abcdefghijklmnopqrstuvwxyz",
        "search_backend": "memory",
        "llm_mode": "simulated",
        "rate_limit_requests": 10000,
        "otel_enabled": False,
        "run_dispatch": "inline",
    }
    base.update(overrides)
    return Settings(**base)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("AESA_"):
            monkeypatch.delenv(key, raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest_asyncio.fixture
async def sandbox_app(tmp_path) -> AsyncIterator:
    from aesa_sandbox.main import create_app

    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture
async def sandbox_transport(sandbox_app) -> ASGITransport:
    return ASGITransport(app=sandbox_app)


@pytest_asyncio.fixture
async def api_app(tmp_path, sandbox_transport, monkeypatch) -> AsyncIterator:
    import aesa_agent.tools.client as client_module
    from aesa_api.main import create_app

    monkeypatch.setattr(
        client_module,
        "CLIENT_FACTORY",
        lambda **kwargs: httpx.AsyncClient(transport=sandbox_transport, **kwargs),
    )
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):
        yield app


@pytest_asyncio.fixture
async def app_factory(tmp_path, sandbox_transport, monkeypatch) -> AsyncIterator:
    """Cria apps com overrides de settings (ex.: Failure Lab ligado).

    Cada app recebe um banco SQLite próprio para que dois cenários no mesmo teste
    não compartilhem estado.
    """
    import contextlib

    import aesa_agent.tools.client as client_module
    from aesa_api.main import create_app

    monkeypatch.setattr(
        client_module,
        "CLIENT_FACTORY",
        lambda **kwargs: httpx.AsyncClient(transport=sandbox_transport, **kwargs),
    )
    stack = contextlib.AsyncExitStack()
    counter = {"n": 0}

    async def make(**overrides) -> AsyncClient:
        counter["n"] += 1
        directory = tmp_path / f"app{counter['n']}"
        directory.mkdir()
        app = create_app(_settings(directory, **overrides))
        await stack.enter_async_context(app.router.lifespan_context(app))
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://api", timeout=30)
        client.app = app  # type: ignore[attr-defined]
        await stack.enter_async_context(client)
        return client

    try:
        yield make
    finally:
        await stack.aclose()


@pytest_asyncio.fixture
async def api(api_app) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app=api_app), base_url="http://api", timeout=30
    ) as client:
        client.app = api_app  # type: ignore[attr-defined] - test convenience handle
        yield client


async def login(api: AsyncClient, email: str) -> dict[str, str]:
    response = await api.post(
        "/api/v1/auth/login", json={"email": email, "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def start_run(
    api: AsyncClient,
    headers: dict[str, str],
    text: str,
    *,
    fault: str | None = None,
    scenario: str | None = None,
) -> str:
    session = await api.post("/api/v1/sessions", headers=headers, json={"title": "pytest"})
    assert session.status_code == 201, session.text
    payload: dict = {"content": text}
    if fault:
        payload["fault"] = fault
    if scenario:
        payload["scenario"] = scenario
    started = await api.post(
        f"/api/v1/sessions/{session.json()['id']}/messages", headers=headers, json=payload
    )
    assert started.status_code == 202, started.text
    return started.json()["run_id"]


async def wait_run(
    api: AsyncClient,
    headers: dict[str, str],
    run_id: str,
    states: set[str] | None = None,
    max_wait_seconds: float = 25.0,
) -> dict:
    states = states or {"completed", "escalated", "failed", "blocked", "awaiting_approval"}
    deadline = asyncio.get_event_loop().time() + max_wait_seconds
    last: dict = {}
    while asyncio.get_event_loop().time() < deadline:
        response = await api.get(f"/api/v1/runs/{run_id}", headers=headers)
        assert response.status_code == 200, response.text
        last = response.json()
        if last["run"]["status"] in states:
            return last
        await asyncio.sleep(0.1)
    raise AssertionError(
        f"run {run_id} did not reach {states}; last={last.get('run', {}).get('status')}"
    )


def unique_email(prefix: str = "probe") -> str:
    return f"{prefix}.{uuid.uuid4().hex[:8]}@acme.example"
