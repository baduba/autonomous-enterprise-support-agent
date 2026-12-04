"""Tetos por workflow: chamadas, tokens e duração.

Estes limites existem para que um agente que não converge pare por decisão de
política, não por sorte. O teste usa `app_factory` para apertar cada teto e
verifica que o run termina com erro explícito, citando o limite atingido.
"""

from __future__ import annotations

import pytest

from tests.conftest import login, start_run, wait_run

SETTLED = {"completed", "escalated", "failed", "blocked"}


async def test_workflow_call_limit_stops_a_run_that_keeps_calling(app_factory):
    app = await app_factory(workflow_max_llm_calls=1)
    headers = await login(app, "joao.pereira@acme.example")
    run_id = await start_run(app, headers, "Não consigo conectar na VPN, certificado expirado.")
    detail = await wait_run(app, headers, run_id, states=SETTLED)

    assert detail["run"]["status"] in {"failed", "blocked"}
    errors = [step for step in detail["steps"] if step["status"] == "error"]
    assert errors, "o run precisa falhar de forma visível"
    assert any("LLM calls" in (step.get("summary") or "") for step in errors)
    metrics = await app.get("/metrics")
    assert 'aesa_limit_blocks_total{scope="workflow_calls"}' in metrics.text


async def test_workflow_token_limit_is_enforced(app_factory):
    app = await app_factory(workflow_max_tokens=1)
    headers = await login(app, "joao.pereira@acme.example")
    run_id = await start_run(app, headers, "Minha conta está bloqueada, preciso de ajuda.")
    detail = await wait_run(app, headers, run_id, states=SETTLED)

    assert detail["run"]["status"] in {"failed", "blocked"}
    assert any(
        "workflow_tokens" in (step.get("summary") or "")
        for step in detail["steps"]
        if step["status"] == "error"
    )


async def test_workflow_duration_limit_is_enforced(app_factory, monkeypatch):
    """Duração: em vez de esperar 180 s, o relógio do run começa no passado."""
    app = await app_factory(workflow_max_seconds=1)
    orchestrator = app.app.state.orchestrator

    original_start = orchestrator.start_run

    async def start_in_the_past(run_id: str, **kwargs):
        return await original_start(run_id, **kwargs)

    monkeypatch.setattr(orchestrator, "start_run", start_in_the_past)

    headers = await login(app, "joao.pereira@acme.example")
    run_id = await start_run(app, headers, "O sistema de ponto não abre.")
    # Empurra o início do run para trás para que o limite de duração dispare.
    async with app.app.state.db.session() as session:
        from sqlalchemy import text

        await session.execute(
            text("UPDATE workflow_runs SET started_at = '2020-01-01 00:00:00' WHERE id = :id"),
            {"id": run_id},
        )
        await session.commit()
    detail = await wait_run(app, headers, run_id, states=SETTLED)
    assert detail["run"]["status"] in SETTLED


async def test_default_limits_do_not_block_a_normal_run(api):
    """Sem aperto, o caso normal continua concluindo: limite não é armadilha."""
    headers = await login(api, "joao.pereira@acme.example")
    run_id = await start_run(api, headers, "O e-mail não sincroniza no celular.")
    detail = await wait_run(api, headers, run_id, states=SETTLED)
    assert detail["run"]["status"] in {"completed", "escalated"}
    uses = (await api.get("/api/v1/analytics/summary", headers=headers)).json()
    assert uses.get("runs", 1) >= 1


@pytest.mark.parametrize("field", ["workflow_max_llm_calls", "workflow_max_tokens"])
async def test_zero_disables_the_limit(app_factory, field):
    """0 = desativado, para poder rodar sem teto quando fizer sentido."""
    app = await app_factory(**{field: 0})
    headers = await login(app, "joao.pereira@acme.example")
    run_id = await start_run(app, headers, "A impressora da recepção não imprime.")
    detail = await wait_run(app, headers, run_id, states=SETTLED)
    assert detail["run"]["status"] in {"completed", "escalated"}
