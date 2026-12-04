# AESA — Autonomous Enterprise Support Agent

Agente de suporte corporativo autônomo (T0/T1/T2) que **investiga, age, verifica o
resultado e escala** quando a evidência ou a política exigem. Construído como
implementação de referência para portfólio — não é um chatbot com prompt bonito.

> Todos os dados são sintéticos. Nada neste repositório toca infraestrutura real.

## Demonstração publicada

| Superfície | URL |
|---|---|
| Aplicação | https://aesa-web-bawtkysf7q-ue.a.run.app |
| Portão de acesso | https://aesa-web-bawtkysf7q-ue.a.run.app/portao |

A demo fica atrás de um portão de credencial (HTTP form + cookie assinado). A
credencial é entregue junto com o convite e **não** está neste repositório. Depois
do portão, a tela de login lista as contas sintéticas de demonstração
(senha pública, dados sintéticos) para o entrevistador escolher o perfil:
employee, support_agent, sre, approver, auditor e admin, em dois tenants.

Ambiente publicado: Cloud Run `us-east1` — **PoC de demonstração**, com estado
efêmero e provider de LLM simulado. Não é arquitetura de produção
([docs/architecture-options.md](docs/architecture-options.md)).

## Arquitetura atual

```
Navegador
   │  cookie de portão (HMAC, 12h)
   ▼
Next.js (Cloud Run) ── BFF /api/proxy ──► API (Cloud Run, mesmo container)
   │  6 páginas + portão                       │  header X-AESA-Gate
   │                                           ├─ worker (fila Postgres)
   ▼                                           ├─ sandbox (APIs corporativas simuladas)
SSE (timeline, replay Last-Event-ID)            ├─ PostgreSQL 17 (efêmero)
                                                └─ Redis 7 (orçamento, TPM, leases, DLQ)
```

- **Local (compose)**: 10 containers, Redis e Postgres reais, coordenação
  distribuída de verdade entre réplicas.
- **Publicado (PoC)**: dois serviços Cloud Run; Postgres/Redis dentro do container da
  API, porque Cloud Run só roteia HTTP e não tem volume persistente.
- **Produção recomendada**: Cloud Run + Cloud SQL + Memorystore + Secret Manager
  (US$ 90–170/mês estimado) ou GKE Autopilot acima de 10 réplicas.

Detalhes: [docs/architecture.md](docs/architecture.md),
[docs/fase-4.md](docs/fase-4.md), [docs/capacity-4000.md](docs/capacity-4000.md).

## Funcionalidades

| Capacidade | Onde |
|---|---|
| Motor de política determinístico (o LLM nunca é a autoridade de segurança) | `services/agent/aesa_agent/policy` |
| Workflow com estado persistido, checkpoint e retomada | `services/agent/aesa_agent/workflow` |
| 16 ferramentas sobre APIs corporativas simuladas, com mutação real de estado | `services/agent/aesa_agent/tools`, `services/sandbox` |
| RAG híbrido com ACL por documento e checagem de suficiência | `services/agent/aesa_agent/rag` |
| Aprovação humana vinculada a ação + alvo + expiração | `services/api/aesa_api/routes/approvals.py` |
| Auditoria encadeada por hash, com verificação de integridade | `services/core/aesa_core/audit.py` |
| Isolamento multi-tenant e RBAC em cada ferramenta | `services/core/aesa_core/security.py` |
| Timeline SSE com replay, trace, latência, tokens e custo por nó | `apps/web/src/app/(app)/agent` |
| Governança de IA: orçamento dia/mês, RPM, TPM, tokens/chamadas por workflow, concorrência, bloqueio, modelo desabilitado, kill switch | `services/api/aesa_api/routes/governance.py`, `apps/web/src/app/(app)/admin` |
| Operations Center com runtime real (workers, fila, DLQ, breakers, componentes) e fonte declarada | `apps/web/src/app/(app)/ops`, `GET /ops/runtime` |
| Failure Lab isolado por tenant (timeout, rate limit, indisponível, inválido, lento, orçamento, fila) | `apps/web/src/app/(app)/failure-lab`, `aesa_core/faults.py` |
| Business Impact com premissas ajustáveis e cenários rotulados | `apps/web/src/app/(app)/impact` |
| Observabilidade: Prometheus, Grafana (3 dashboards), OTel + Tempo | `observability/` |
| Coordenação distribuída: orçamento atômico, TPM, leases com fencing, DLQ | `services/core/aesa_core/distributed.py` |
| Recuperação sem duplicar mutação (intenção persistida + idempotência) | `orchestrator.execute_tool`, `tests/recovery/` |

## Resultados efetivamente medidos

| Medida | Valor | Tipo |
|---|---|---|
| Casos de avaliação preservados | **84/84** | medido |
| Redução de caracteres de prompt | **−54,2%** | medido |
| Redução de chamadas ao LLM | **−26,5%** | medido |
| Vazão com 2 workers vs 1 | **+27%** (run p95 −37%) | medido |
| Carga suportada em teste | **50 VUs**, 0% erro, p95 46 ms | medido |
| Reserva de orçamento entre réplicas | 10 tentativas de 0,1 contra teto 0,5 → **5 aprovadas** | medido |
| Mutação duplicada com worker morto entre mutação e confirmação | **0** (`restart_count` delta 1) | medido |
| Cold start no Cloud Run | ~20 s | medido |
| Economia em dólares | **não declarada** | requer provider pago |

**Não há suporte comprovado a 4.000 sessões.** O que existe é estudo de capacidade
com cada extrapolação rotulada em [docs/capacity-4000.md](docs/capacity-4000.md).

## Testes

- **188 testes** automatizados passando, **10 ignorados** (integração com Redis e
  PostgreSQL reais roda só com `AESA_TEST_REDIS_URL` / `AESA_TEST_POSTGRES_URL`).
- Inclui: 10 testes de integração contra Redis/Postgres reais, suíte de recuperação
  (incluindo falha entre mutação e confirmação) e suíte de segurança adversarial.
- Harness de avaliação: 84 casos, simulado e real separados.

```bash
make test           # suíte completa
ruff check services tests && npx tsc --noEmit   # lint e tipos
```

## Como rodar local

```bash
cp .env.example .env    # defina AESA_JWT_SECRET e AESA_SANDBOX_SERVICE_TOKEN
make install            # uv venv + deps python + npm ci
make up                 # postgres, redis, sandbox, api, worker, web
open http://localhost:3000
```

Observabilidade: `make up-observability` (Grafana em :3001).

## Limitações conhecidas

1. **Provider simulado** na demo pública: qualidade medida em LLM real cobre 24 casos
   via console, não 84.
2. **Estado efêmero** no Cloud Run: cada deploy zera histórico, auditoria e orçamento.
3. **Coordenação distribuída nominal** na PoC (um processo de cada); a coordenação
   real é validada nos testes de integração e no ambiente local.
4. **TPM** implementado por modelo/provedor com reserva e teto global; sem validação
   contra o TPM real de um provedor pago.
5. **Redis com `allkeys-lru`** na PoC pode expulsar chaves de controle sob pressão de
   memória (risco documentado; recomendação: `noeviction`).
6. `/metrics` e `/readyz` da API são públicos.
7. Benchmarks acima de 50 VUs e 4.000 SSE não executados (exigem autorização).

## Documentação

| Documento | O que responde |
|---|---|
| [docs/README.md](docs/README.md) | índice completo |
| [docs/fase-5.md](docs/fase-5.md) | matriz final de requisitos, evidências e riscos |
| [docs/bugs.md](docs/bugs.md) | catálogo de bugs: sintoma → causa → correção → teste |
| [docs/capacity-4000.md](docs/capacity-4000.md) | estudo de capacidade com rótulos de evidência |
| [docs/architecture-options.md](docs/architecture-options.md) | arquitetura recomendada e comparação A/B/C/D |
| [docs/interview/perguntas-tecnicas-50.md](docs/interview/perguntas-tecnicas-50.md) | 50+ perguntas de entrevista ancoradas no código |
| [docs/interview/demos.md](docs/interview/demos.md) | roteiros de demonstração de 5, 15 e 30 minutos |
| [docs/observabilidade.md](docs/observabilidade.md) | dashboards e diagnóstico de gargalo |
| [docs/resilience-drill.md](docs/resilience-drill.md) | 8 cenários de falha executados com containers reais |

## Estrutura

```
services/api       FastAPI: sessões, runs (SSE), aprovações, governança, analytics
services/agent     orquestrador LangGraph, política, RAG, providers, ferramentas
services/worker    consumidor da fila com heartbeat, lease e recuperação
services/sandbox   APIs corporativas simuladas (identidade, infra, service desk)
services/core      modelos, auditoria, segurança, telemetria, coordenação distribuída
packages/contracts OpenAPI e tipos compartilhados
apps/web           Next.js: portão, login, demo, agent, ops, governança, impact, failure lab
evaluations        harness e relatórios (simulado vs real)
benchmarks         k6, resultados medidos e capacidade
observability      Prometheus, Grafana, OTel Collector, Tempo
```
