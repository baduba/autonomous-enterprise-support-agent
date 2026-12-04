"""Mutação executada + confirmação perdida: a recuperação NÃO pode repetir a ação.

Cenário exigido pelo briefing: o worker chama o sandbox, a mutação acontece e o
processo morre antes de gravar a confirmação no banco. O run fica `running`, é
recuperado e o grafo executa de novo.

Sem proteção, o modelo decide outra vez — e um `reason` ou alvo diferente muda a
chave de idempotência, fazendo a mutação rodar duas vezes. A proteção é dupla:

1. a intenção (`tool` + `args`) é **commitada antes** de chamar o sandbox;
2. na recuperação o `select_action` **reproduz** a intenção persistida em vez de
   perguntar ao modelo novamente.

O oráculo é o próprio sandbox: `restart_count` só incrementa quando a mutação roda
de fato (resposta cacheada por idempotência não incrementa).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import aesa_agent.tools.registry as registry
from aesa_core.models import WorkflowRun
from aesa_worker.main import recover_stale_runs
from conftest import login, start_run, wait_run
from httpx import ASGITransport, AsyncClient

SCENARIO_C = "O checkout está retornando erro 500 para todos os clientes."

SANDBOX_HEADERS = {
    "Authorization": "Bearer test-service-token",
    "X-Tenant": "tenant-acme",
    "X-Actor": "carla.souza",
    "X-Actor-Role": "sre",
}


async def _restart_count(sandbox_app) -> int:
    async with AsyncClient(
        transport=ASGITransport(app=sandbox_app), base_url="http://sb"
    ) as client:
        response = await client.get("/v1/monitoring/services/payments-api", headers=SANDBOX_HEADERS)
        assert response.status_code == 200, response.text
        return int(response.json()["restart_count"])


async def test_crash_between_mutation_and_confirmation_does_not_repeat_it(
    api, sandbox_app, monkeypatch
):
    sre = await login(api, "carla.souza@acme.example")
    approver = await login(api, "diego.lima@acme.example")

    original_execute = registry.ToolExecutor.execute
    crashed = {"done": False}

    async def crash_after_mutation(self, ctx, tool_name, args, **kwargs):  # noqa: ANN001
        result = await original_execute(self, ctx, tool_name, args, **kwargs)
        if tool_name == "restart_sandbox_service" and not crashed["done"]:
            crashed["done"] = True
            # A mutação já aconteceu no sandbox; agora o processo "morre" antes de
            # gravar a confirmação no banco.
            raise RuntimeError("simulated crash after mutation, before confirmation")
        return result

    monkeypatch.setattr(registry.ToolExecutor, "execute", crash_after_mutation)

    run_id = await start_run(api, sre, SCENARIO_C)
    paused = await wait_run(api, sre, run_id, states={"awaiting_approval"})
    approval = paused["approvals"][0]
    await api.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        headers=approver,
        json={"decision": "approved", "note": "teste de recuperação"},
    )
    crashed_run = await wait_run(api, sre, run_id, states={"failed", "completed", "escalated"})
    assert crashed["done"], "a mutação precisa ter rodado antes do crash simulado"
    assert crashed_run["run"]["status"] != "completed"

    after_crash = await _restart_count(sandbox_app)
    assert after_crash >= 1, "o sandbox deve registrar a mutação que aconteceu"

    monkeypatch.setattr(registry.ToolExecutor, "execute", original_execute)

    # Recuperação: marca o run como abandonado e deixa o sweeper reenfileirar.
    async with api.app.state.db.session() as session:
        row = await session.get(WorkflowRun, run_id)
        assert row is not None
        row.status = "running"
        row.started_at = datetime.now(UTC) - timedelta(hours=2)
        await session.commit()

    assert await recover_stale_runs(api.app.state.settings, api.app.state.db) >= 1
    await api.app.state.orchestrator.start_run(run_id)
    replay = await wait_run(
        api,
        sre,
        run_id,
        states={"completed", "failed", "escalated", "blocked"},
        max_wait_seconds=45,
    )

    # A prova: nenhuma mutação nova, apesar da segunda execução do nó.
    after_recovery = await _restart_count(sandbox_app)
    assert after_recovery == after_crash, (
        f"a recuperação repetiu a mutação: {after_crash} -> {after_recovery}"
    )

    steps = replay["steps"]
    replays = [
        step
        for step in steps
        if step["node"] == "select_action" and step["detail"].get("replayed") is True
    ]
    assert replays, "select_action deve reutilizar a intenção persistida na recuperação"
    assert replay["run"]["state"]["execution_intent"]["tool"] == "restart_sandbox_service"
    assert replay["run"]["status"] in {"completed", "escalated"}
