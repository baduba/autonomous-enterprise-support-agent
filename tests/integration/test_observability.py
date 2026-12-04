"""End-to-end observability: correlation ids, per-step timing and real metrics."""

from __future__ import annotations

import re

import pytest

from tests.conftest import login, start_run, wait_run

pytestmark = pytest.mark.e2e

SETTLED = {"completed", "escalated", "failed", "blocked"}


async def test_run_exposes_correlation_ids_and_step_timing(api):
    headers = await login(api, "joao.pereira@acme.example")
    run_id = await start_run(api, headers, "Não consigo conectar na VPN, certificado expirado.")
    detail = await wait_run(api, headers, run_id, states=SETTLED)

    run = detail["run"]
    assert run["trace_id"], "every run must carry a trace id"
    assert run["session_id"]
    assert len(run["trace_id"]) == 32

    steps = detail["steps"]
    assert len(steps) >= 10
    started = [step["started_at"] for step in steps]
    assert started == sorted(started), "steps must be ordered by start time"
    assert all(step["latency_ms"] >= 0 for step in steps)


async def test_metrics_expose_pipeline_instruments(api):
    headers = await login(api, "joao.pereira@acme.example")
    run_id = await start_run(api, headers, "Minha conta está bloqueada, preciso de ajuda.")
    await wait_run(api, headers, run_id, states=SETTLED)

    metrics = await api.get("/metrics")
    assert metrics.status_code == 200
    body = metrics.text
    for family in (
        "aesa_http_requests_total",
        "aesa_agent_runs_total",
        "aesa_llm_requests_total",
        "aesa_llm_tokens_total",
        "aesa_tool_calls_total",
        "aesa_policy_decisions_total",
        "aesa_time_to_first_token_seconds_count",
        "aesa_concurrent_sessions",
        "aesa_queue_depth",
        "aesa_db_pool_in_use",
    ):
        assert family in body, f"missing metric {family}"

    ttft = re.search(r"aesa_time_to_first_token_seconds_count\s+(\d+)", body)
    assert ttft and int(ttft.group(1)) >= 1, "TTFT must be observed once per run"


async def test_escalated_incident_carries_the_trace_id(api):
    sre = await login(api, "carla.souza@acme.example")
    approver = await login(api, "diego.lima@acme.example")
    run_id = await start_run(
        api, sre, "O payments-api está instável, reinicie por favor.", fault="timeout"
    )
    paused = await wait_run(api, sre, run_id, states={"awaiting_approval", "completed", "failed"})
    if paused["run"]["status"] == "awaiting_approval":
        await api.post(
            f"/api/v1/approvals/{paused['approvals'][0]['id']}/decision",
            headers=approver,
            json={"decision": "approved", "note": "ok"},
        )
        paused = await wait_run(api, sre, run_id, states=SETTLED)

    assert paused["run"]["status"] == "escalated"
    ref = paused["run"]["state"]["incident_ref"]
    incidents = await api.get("/api/v1/incidents", headers=sre)
    incident = next(item for item in incidents.json()["items"] if item["ref"] == ref)
    assert incident["trace_id"] == paused["run"]["trace_id"]


async def test_step_agent_attribution_maps_the_workflow(api):
    headers = await login(api, "bruno.costa@acme.example")
    run_id = await start_run(
        api, headers, "A conta da ana.silva@acme.example está bloqueada, pode desbloquear?"
    )
    detail = await wait_run(api, headers, run_id, states=SETTLED)
    owners = {step["node"]: step["agent"] for step in detail["steps"]}
    assert owners["classify_intent"] == "t0_knowledge"
    assert owners["investigate"] == "t1_diagnostics"
    assert owners["evaluate_policy"] == "policy_engine"
    assert owners["verify_outcome"] == "verifier"
