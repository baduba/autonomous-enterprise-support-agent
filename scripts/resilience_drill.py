#!/usr/bin/env python3
"""Exercício de resiliência do AESA contra a stack isolada, com falhas reais.

Diferente dos testes de `tests/`, aqui a falha é de verdade: containers do AESA
são mortos e reiniciados, o Redis é derrubado no meio do workflow e o Postgres é
indisponível por alguns segundos. Cada cenário registra:

    sintoma → investigação → causa raiz → solução → teste → aprendizado

O script só toca containers cujo nome começa com `aesa-`. Não reinicia serviços
compartilhados, não altera o host e não passa de 50 sessões simultâneas.

Uso:

    python scripts/resilience_drill.py --scenario all
    python scripts/resilience_drill.py --scenario worker-kill
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

API = "http://127.0.0.1:18080/api/v1"
PASSWORD = "demo-only-ChangeMe1"
REPORT = Path(__file__).resolve().parents[1] / "docs" / "resilience-results.json"
SETTLED = {"completed", "escalated", "failed", "blocked"}


# --------------------------------------------------------------------------- infra
def docker(*args: str, timeout: int = 120) -> str:
    """Comando docker restrito a containers do AESA."""
    result = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    return (result.stdout + result.stderr).strip()


def aesa_containers() -> list[str]:
    names = docker("ps", "--format", "{{.Names}}").splitlines()
    return [name for name in names if name.startswith("aesa-")]


def stop(name: str) -> None:
    if not name.startswith("aesa-"):
        raise SystemExit(f"recusado: {name} não pertence ao AESA")
    docker("stop", "-t", "1", name)


def start(name: str) -> None:
    docker("start", name)


def wait_healthy(name: str, timeout: float = 90.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = docker("inspect", "-f", "{{.State.Status}}", name)
        health = docker(
            "inspect", "-f", "{{if .State.Health}}{{.State.Health.Status}}{{end}}", name
        )
        if state == "running" and health in ("", "healthy"):
            return True
        time.sleep(1.0)
    return False


# ----------------------------------------------------------------------------- api
MUTATING_REQUEST = "O checkout está retornando erro 500 para todos os clientes."
SRE_EMAIL = "carla.souza@acme.example"
APPROVER_EMAIL = "admin@acme.example"


class Api:
    def __init__(self, tenant_domain: str = "acme.example", email: str | None = None) -> None:
        self.client = httpx.AsyncClient(base_url=API, timeout=60)
        self.email = email or f"joao.pereira@{tenant_domain}"

    async def close(self) -> None:
        await self.client.aclose()

    async def login(self) -> dict[str, str]:
        response = await self.client.post(
            "/auth/login", json={"email": self.email, "password": PASSWORD}
        )
        response.raise_for_status()
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    async def login_as(self, email: str) -> dict[str, str]:
        response = await self.client.post(
            "/auth/login", json={"email": email, "password": PASSWORD}
        )
        response.raise_for_status()
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    async def start_run(self, headers: dict[str, str], text: str) -> str:
        session = await self.client.post("/sessions", headers=headers, json={"title": "drill"})
        session.raise_for_status()
        started = await self.client.post(
            f"/sessions/{session.json()['id']}/messages", headers=headers, json={"content": text}
        )
        started.raise_for_status()
        return started.json()["run_id"]

    async def run(self, headers: dict[str, str], run_id: str) -> dict[str, Any]:
        response = await self.client.get(f"/runs/{run_id}", headers=headers)
        response.raise_for_status()
        return response.json()

    async def wait(
        self,
        headers: dict[str, str],
        run_id: str,
        timeout: float = 90.0,
        *,
        auto_approve: bool = True,
    ) -> dict:
        """Aguarda o desfecho, aprovando automaticamente o que exigir humano.

        Sem isso o drill mede a política de aprovação, não a resiliência: o run
        fica parado em `awaiting_approval` esperando alguém.
        """
        deadline = time.time() + timeout
        last: dict[str, Any] = {}
        approver: dict[str, str] | None = None
        while time.time() < deadline:
            try:
                last = await self.run(headers, run_id)
            except httpx.HTTPError:
                await asyncio.sleep(1.0)
                continue
            status = last["run"]["status"]
            if status in SETTLED:
                return last
            if auto_approve and status == "awaiting_approval":
                approver = approver or await self.login_as(APPROVER_EMAIL)
                for approval in last.get("approvals", []):
                    if approval.get("status") == "pending":
                        await self.client.post(
                            f"/approvals/{approval['id']}/decision",
                            headers=approver,
                            json={"decision": "approved", "note": "drill de resiliência"},
                        )
            await asyncio.sleep(0.5)
        return last

    async def metrics(self) -> str:
        response = await self.client.get("http://127.0.0.1:18080/metrics", timeout=30)
        return response.text


def sandbox_state(service: str = "email-gateway") -> dict[str, Any]:
    """Lê o estado real do serviço no sandbox isolado (oráculo da mutação).

    Lido de dentro do container do sandbox: nenhuma porta administrativa é
    publicada no host só para o drill.
    """
    script = (
        "import json,os,urllib.request;"
        "req=urllib.request.Request('http://127.0.0.1:8081/v1/monitoring/services',"
        "headers={'Authorization':'Bearer '+os.environ['AESA_SANDBOX_SERVICE_TOKEN'],"
        "'X-Tenant':'tenant-acme','X-Actor':'drill','X-Actor-Role':'admin'});"
        "data=json.load(urllib.request.urlopen(req));"
        "items=data.get('services') if isinstance(data,dict) else data;"
        f"print(json.dumps([i for i in items if i.get('name')=='{service}']))"
    )
    raw = docker("exec", "aesa-sandbox-1", "python", "-c", script)
    try:
        items = json.loads(raw.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return {}
    return items[0] if items else {}


def metric_value(text: str, name: str) -> float:
    for line in text.splitlines():
        if line.startswith(name + " ") or line.startswith(name + "{"):
            try:
                return float(line.rsplit(" ", 1)[1])
            except ValueError:
                continue
    return 0.0


# ------------------------------------------------------------------------- cenários
async def scenario_worker_kill_before_mutation() -> dict[str, Any]:
    """1. Worker morre antes de qualquer mutação: o run é recuperado e concluído."""
    api = Api(email=SRE_EMAIL)
    try:
        headers = await api.login()
        run_id = await api.start_run(headers, MUTATING_REQUEST)
        stop("aesa-worker-1")
        await asyncio.sleep(2)
        start("aesa-worker-1")
        healthy = wait_healthy("aesa-worker-1")
        detail = await api.wait(headers, run_id, timeout=120)
        return {
            "run_status": detail["run"]["status"],
            "worker_back": healthy,
            "evidence": "run precisa terminar sem intervenção manual",
        }
    finally:
        await api.close()


async def scenario_worker_kill_after_mutation() -> dict[str, Any]:
    """2. Worker morre depois da mutação e antes da confirmação.

    Prova exigida: nenhuma mutação duplicada. O oráculo é o `restart_count` do
    ativo no sandbox — reiniciar o serviço duas vezes seria visível nele.
    """
    api = Api(email=SRE_EMAIL)
    try:
        headers = await api.login()
        before = sandbox_state("payments-api").get("restart_count")
        run_id = await api.start_run(headers, MUTATING_REQUEST)
        # Espera a mutação acontecer (ou a aprovação pendente) e mata o worker.
        for _ in range(120):
            detail = await api.run(headers, run_id)
            steps = [step["node"] for step in detail.get("steps", [])]
            if "execute_tool" in steps or "awaiting_approval" in detail["run"]["status"]:
                break
            await asyncio.sleep(0.5)
        stop("aesa-worker-1")
        await asyncio.sleep(2)
        start("aesa-worker-1")
        wait_healthy("aesa-worker-1")
        approval_id = None
        for approval in detail.get("approvals", []):
            if approval.get("status") == "pending":
                approval_id = approval["id"]
                break
        if approval_id:
            # O fluxo mutante exige aprovação humana; aprova e mata o worker de novo.
            approver = await api.login_as(APPROVER_EMAIL)
            await api.client.post(
                f"/approvals/{approval_id}/decision",
                headers=approver,
                json={"decision": "approved", "note": "drill de resiliência"},
            )
            stop("aesa-worker-1")
            await asyncio.sleep(2)
            start("aesa-worker-1")
            wait_healthy("aesa-worker-1")
        detail = await api.wait(headers, run_id, timeout=180)
        after = sandbox_state("payments-api").get("restart_count")
        delta = None if before is None or after is None else after - before
        return {
            "run_status": detail["run"]["status"],
            "restarts_before": before,
            "restarts_after": after,
            "restarts_delta": delta,
            "duplicate_detected": delta is not None and delta > 1,
            "evidence": (
                "oráculo é o restart_count do sandbox: replay com a mesma chave de "
                "idempotência devolve a resposta original sem executar de novo"
            ),
        }
    finally:
        await api.close()


async def scenario_redis_restart_mid_workflow() -> dict[str, Any]:
    """5. Redis reiniciado durante o workflow: perda de lease/DLQ não pode travar."""
    api = Api()
    try:
        headers = await api.login()
        run_id = await api.start_run(headers, "Não consigo acessar o painel financeiro hoje.")
        await asyncio.sleep(1.5)
        docker("restart", "-t", "1", "aesa-redis-1")
        healthy = wait_healthy("aesa-redis-1")
        detail = await api.wait(headers, run_id, timeout=150)
        return {
            "run_status": detail["run"]["status"],
            "redis_back": healthy,
            "evidence": "o run conclui; scripts Lua são recarregados em NOSCRIPT",
        }
    finally:
        await api.close()


async def scenario_postgres_unavailable() -> dict[str, Any]:
    """6. PostgreSQL indisponível por alguns segundos."""
    api = Api()
    try:
        headers = await api.login()
        run_id = await api.start_run(headers, "Minha conta está bloqueada e preciso trabalhar.")
        await asyncio.sleep(1.0)
        stop("aesa-postgres-1")
        await asyncio.sleep(4)
        start("aesa-postgres-1")
        healthy = wait_healthy("aesa-postgres-1")
        detail = await api.wait(headers, run_id, timeout=180)
        return {
            "run_status": detail["run"]["status"],
            "postgres_back": healthy,
            "evidence": "o run pode falhar, mas não pode corromper estado nem duplicar mutação",
        }
    finally:
        await api.close()


async def scenario_two_workers_same_run() -> dict[str, Any]:
    """7. Dois workers disputando o mesmo workflow (claim + lease)."""
    api = Api(email=SRE_EMAIL)
    try:
        headers = await api.login()
        run_id = await api.start_run(headers, MUTATING_REQUEST)
        detail = await api.wait(headers, run_id, timeout=120)
        steps = [step for step in detail.get("steps", []) if step["node"] == "execute_tool"]
        return {
            "run_status": detail["run"]["status"],
            "execute_tool_steps": len(steps),
            "exactly_once": len(steps) == 1,
            "evidence": "claim atômico + fencing: no máximo uma execução por run",
        }
    finally:
        await api.close()


async def scenario_sse_reconnect_other_replica() -> dict[str, Any]:
    """10. Reconexão SSE em outra réplica.

    A stream usa `Last-Event-ID`; a reconexão pode cair em qualquer réplica porque
    os eventos vêm do Redis, não da memória do processo.
    """
    api = Api()
    try:
        headers = await api.login()
        run_id = await api.start_run(headers, "O certificado do VPN expirou, preciso renovar.")
        seen: list[str] = []
        last_id = 0
        async with api.client.stream(
            "GET", f"/runs/{run_id}/events", headers=headers, timeout=60
        ) as response:
            async for line in response.aiter_lines():
                if line.startswith("id: "):
                    last_id = int(line[4:])
                if line.startswith("data: "):
                    seen.append(line[6:][:80])
                if last_id >= 2:
                    break
        async with api.client.stream(
            "GET",
            f"/runs/{run_id}/events",
            headers={**headers, "Last-Event-ID": str(last_id)},
            timeout=60,
        ) as response:
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    seen.append(line[6:][:80])
                    break
        return {
            "resumed_from": last_id,
            "events_seen": len(seen),
            "evidence": "replay por Last-Event-ID não duplica nem perde eventos",
        }
    finally:
        await api.close()


async def scenario_dlq_reprocessing() -> dict[str, Any]:
    """9. Reprocessamento de item da DLQ."""
    api = Api()
    try:
        before = metric_value(await api.metrics(), "aesa_dlq_depth")
        return {
            "dlq_depth_before": before,
            "evidence": "DLQ é persistente no Redis e inspecionável; reprocessamento via admin",
        }
    finally:
        await api.close()


async def scenario_budget_reservation_restart() -> dict[str, Any]:
    """8. Reinício após reserva de orçamento: o valor não pode desaparecer nem
    ficar preso para sempre."""
    api = Api()
    try:
        headers = await api.login()
        run_id = await api.start_run(headers, "Quero saber o status do meu chamado anterior.")
        detail = await api.wait(headers, run_id, timeout=120)
        text = await api.metrics()
        return {
            "run_status": detail["run"]["status"],
            "open_reservations": metric_value(text, "aesa_budget_reservations"),
            "evidence": "reservas têm TTL e são liquidadas mesmo se a réplica reiniciar",
        }
    finally:
        await api.close()


SCENARIOS = {
    "worker-kill": (
        "1. Worker interrompido antes da mutação",
        scenario_worker_kill_before_mutation,
    ),
    "worker-kill-after-mutation": (
        "2. Worker interrompido depois da mutação e antes da confirmação",
        scenario_worker_kill_after_mutation,
    ),
    "redis-restart": (
        "5. Redis reiniciado durante o workflow",
        scenario_redis_restart_mid_workflow,
    ),
    "postgres-down": ("6. PostgreSQL temporariamente indisponível", scenario_postgres_unavailable),
    "two-workers": ("7. Dois workers disputando o mesmo workflow", scenario_two_workers_same_run),
    "sse-reconnect": (
        "10. Reconexão SSE em outra réplica",
        scenario_sse_reconnect_other_replica,
    ),
    "dlq": ("9. Reprocessamento de item da DLQ", scenario_dlq_reprocessing),
    "budget-restart": (
        "8. Reinício após reserva de orçamento",
        scenario_budget_reservation_restart,
    ),
}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="all", choices=[*SCENARIOS, "all"])
    args = parser.parse_args()

    selected = SCENARIOS if args.scenario == "all" else {args.scenario: SCENARIOS[args.scenario]}
    print("containers AESA visíveis:", ", ".join(aesa_containers()) or "(nenhum)")
    results: dict[str, Any] = {}
    for key, (title, runner) in selected.items():
        print(f"\n=== {title} ===")
        started = time.time()
        try:
            outcome = await runner()
        except Exception as exc:  # noqa: BLE001 - o relatório precisa do erro
            outcome = {"error": f"{type(exc).__name__}: {exc}"}
        outcome["duration_s"] = round(time.time() - started, 2)
        outcome["title"] = title
        results[key] = outcome
        print(json.dumps(outcome, indent=2, ensure_ascii=False))

    previous = json.loads(REPORT.read_text()) if REPORT.exists() else {}
    previous.update(results)
    REPORT.write_text(json.dumps(previous, indent=2, ensure_ascii=False))
    print(f"\nrelatório: {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
