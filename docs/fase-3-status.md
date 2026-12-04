# Fase 3 — matriz de rastreabilidade final

Documento de encerramento da Fase 3. Cada linha liga **requisito → implementação →
arquivo → teste → evidência → resultado → limitação** e recebe uma das cinco
classificações exigidas:

| Classificação | Significado |
| --- | --- |
| ✅ **Implementado e validado** | existe código, existe teste que falha sem ele, e há execução registrada |
| 🟡 **Implementado parcialmente** | parte do requisito existe; o resto está descrito na limitação |
| 🟠 **Implementado, não validado** | código existe; a validação depende de algo não disponível |
| ⬜ **Pendente** | não implementado, mas autorizado tecnicamente |
| 🔒 **Bloqueado por autorização externa** | exige contrato pago, provisionamento ou mudança fora do AESA |

> **A Fase 3 não está concluída.** Os itens 🔒 e ⬜ impedem declarar a arquitetura
> "pronta para produção". CI verde prova que o que existe funciona; não prova que o
> que falta existe.

## 1. Arquitetura distribuída

| # | Requisito | Implementação | Arquivo | Teste | Evidência | Classificação | Limitação |
|---|---|---|---|---|---|---|---|
| 1.1 | Rate limiting distribuído (Redis) | ZSET atômico por chave | `services/core/aesa_core/distributed.py` (`RedisRateLimiter`) | `test_distributed_limits.py`, `test_distributed_real_redis.py::test_rate_limit_bucket_is_shared_between_replicas` | 2 instâncias, 20 tentativas, exatamente 6 aceitas | ✅ | — |
| 1.2 | Limite por usuário | balde `user:<id>` | `services/api/aesa_api/ratelimit.py` | `tests/security/` + k6 | 429 medido (10,3%) acima do limite padrão | ✅ | — |
| 1.3 | Limite por tenant/modelo/provedor | gate por modelo efetivo; breaker por provedor | `orchestrator._decide`, `providers/router.py` | `test_concurrency_gate_caps_parallel_execution` | gate respeita 3 slots sob 20 concorrentes | 🟡 | por **provedor** só existe circuit breaker, não teto de RPM |
| 1.4 | Reserva atômica de orçamento | Lua: checa 4 tetos e incrementa na mesma seção crítica | `distributed.py::RedisBudgetLedger._RESERVE` | `test_budget_reservation_is_atomic_across_two_replicas` | 10 reservas de 0,1 contra teto 0,5 → exatamente 5 aprovadas | ✅ | — |
| 1.5 | Reconciliação reservado × real | `settle(reservation, actual_usd=…)`, idempotente | `distributed.py::_SETTLE` | `test_settlement_charges_the_measured_cost…`, `test_double_settle_does_not_double_charge` | duas liquidações cobram uma vez | ✅ | — |
| 1.6 | Reservas abandonadas | TTL + `sweep_expired()` cobrando como **desconhecido** | `distributed.py` | `test_abandoned_reservation_is_swept_by_another_replica` | órfã de 0,6 vira `unknown_usd=0,6` e libera o teto | ✅ | varredura roda no batch do worker; sem worker, espera o TTL |
| 1.7 | Concorrência distribuída | `ConcurrencyGate` com slot + TTL | `distributed.py` | `test_concurrency_gate_caps_parallel_execution` | máx. 3 simultâneos com limite 3 | ✅ | — |
| 1.8 | Backpressure e limite de fila | 503 + `Retry-After` acima de `AESA_MAX_QUEUE_DEPTH` | `routes/sessions.py`, `QueueGuard` | `test_queue_guard_admits_up_to_the_limit_under_race`, `…across_replicas` | 12 tentativas, 3 admitidas | 🟡 | `QueueGuard` ainda não está no caminho de enfileiramento |
| 1.9 | DLQ persistente + reprocessamento | estrutura no Redis + `/admin/dlq` e `/admin/dlq/{id}/reprocess` | `distributed.py::DeadLetterQueue`, `routes/admin.py` | `test_dead_letter_queue_persists_across_replicas`, `test_dlq_item_can_be_reprocessed_by_an_admin` | item sai da DLQ, run volta para a fila, auditoria `admin.dlq.reprocess` gravada | ✅ | reprocessar é seguro porque a execução é idempotente por (run, tool, args) |
| 1.10 | Heartbeat de worker | task de background renovando o lease | `aesa_worker/main.py::_keep_lease_alive` | `test_lease_fences_the_previous_owner_across_replicas` | renovação mantém posse; perda interrompe | ✅ | — |
| 1.11 | Lease com fencing token | contador monotônico + `assert_lease` antes da mutação | `distributed.py::LeaseManager`, `orchestrator.assert_lease` | `test_expired_lease_can_be_taken_and_old_owner_is_no_longer_current` | dono antigo recebe `is_current=False` | ✅ | — |
| 1.12 | Idempotência das ferramentas | chave `sha256(run, tool, args)` | `tools/registry.py`, sandbox | `tests/recovery/test_crash_after_mutation.py` | `restart_count` delta 1 matando o worker entre mutação e confirmação | ✅ | — |
| 1.13 | Reconexão SSE entre réplicas | `Last-Event-ID` + histórico no Redis | `routes/runs.py`, `aesa_core/events.py` | `resilience_drill.py --scenario sse-reconnect` | replay a partir do id 2 sem duplicar | 🟡 | stack local tem 1 réplica; balanceamento não medido |
| 1.14 | Recuperação sem duplicar | intenção persistida + replay + reuso de aprovação | `orchestrator.execute_tool` | `test_crash_after_mutation.py` | oráculo externo (`restart_count`) | ✅ | — |
| 1.15 | Connection pooling | pool SQLAlchemy 10+20 | `aesa_core/db.py` | gauge `aesa_db_pool_in_use` | gauge com dado real | 🟡 | cliente HTTP do sandbox não é reutilizado entre runs |
| 1.16 | PgBouncer | não introduzido | — | — | 50 VUs não saturaram conexões | ⬜ | necessário acima de ~200 conexões (estimado) |

## 2. Governança de IA e FinOps

| # | Requisito | Implementação | Arquivo | Teste | Evidência | Classificação | Limitação |
|---|---|---|---|---|---|---|---|
| 2.1 | Orçamento diário e mensal por usuário | 4 tetos (dia/mês × usuário/tenant) | `distributed.py::BudgetLimits` | `test_monthly_limit_still_blocks_when_the_daily_one_has_room` | teto mensal bloqueia com dia folgado | ✅ | dia usa janela UTC fixa |
| 2.2 | Orçamento por tenant | contadores por tenant compartilhados | idem | `test_tenant_limit_is_shared_between_users_of_the_same_tenant` | 2º usuário barrado pelo teto do tenant | ✅ | — |
| 2.3 | RPM por usuário/modelo/provedor | balde `llm` + gate por modelo | `ratelimit.py`, `orchestrator` | k6 | 10,3% de 429 com limite padrão | 🟡 | RPM por **provedor** não existe |
| 2.4 | TPM por modelo/provedor | só campos de configuração | `config.py` (`llm_tpm_model`) | — | — | ⬜ | exige contabilizar tokens por janela |
| 2.5 | Limite de tokens por workflow | acumulador por run + `_enforce_workflow_limits` | `orchestrator._record_usage` | `test_workflow_token_limit_is_enforced` | run falha com `workflow_tokens` | ✅ | contador é do processo; persistido em `run.state` a cada passo |
| 2.6 | Limite de chamadas por workflow | idem | idem | `test_workflow_call_limit_stops_a_run_that_keeps_calling` | run falha em `LimitExceeded: workflow_calls` | ✅ | — |
| 2.7 | Limite de duração por workflow | `started_epoch` persistido | idem | `test_workflow_duration_limit_is_enforced` | limite dispara com relógio deslocado | 🟡 | o teste empurra o início para trás em vez de esperar 180 s |
| 2.8 | Concorrência por modelo efetivo | chave `model:<modelo real>` | `orchestrator._decide`, `router.model_for` | `test_concurrency_gate_caps_parallel_execution` | limite por modelo, não por modo | ✅ | — |
| 2.9 | Reserva com identificador único | `Reservation.id` (uuid) | `distributed.py` | `test_budget_reservation_is_atomic…` | `pending()` conta abertas | ✅ | — |
| 2.10 | Expiração/reconciliação de reservas | TTL + sweep | idem | `test_abandoned_reservation_is_swept…` | ver 1.6 | ✅ | — |
| 2.11 | Contabilização de retries | `aesa_llm_retries_total` | `router`, `telemetry.py` | `tests/integration/test_gateway_mock.py` | retry em 429 com backoff e `Retry-After` | ✅ | — |
| 2.12 | Custo desconhecido em falha | `settle(actual_usd=None)` + `unknown_usd` | `distributed.py` | `test_unknown_cost_is_charged_conservatively` | cobra o reservado e marca desconhecido | ✅ | — |
| 2.13 | Alertas 50/80/90/100% | `BUDGET_ALERT` + evento `budget.usage` | `orchestrator._check_budget_alerts` | `test_governance_admin` | gauge `aesa_budget_ratio` | 🟡 | alerta é métrica; sem notificação ativa |
| 2.14 | Bloqueio ao atingir orçamento | negação na reserva → degradação controlada | `orchestrator._decide` | `test_budget_override_blocks_the_next_inference` | `aesa_limit_blocks_total{scope="budget"}` | ✅ | degrada em vez de falhar (decisão de produto) |
| 2.15 | Kill switch restaura a linha de base | `AESA_PROMPT_OPTIMIZATIONS=0` | `prompts.py`, `registry.py` | `tests/unit/test_prompt_optimizations.py` | 2.556.845 chars idênticos ao baseline | ✅ | kill switch de governança (tenant) é outro, também testado |
| 2.16 | Interface administrativa de governança | `/admin/governance`: snapshot, override, kill switch | `routes/governance.py` | `test_governance_admin.py` (6 testes) | bloqueio aplicado no backend + auditoria | 🟡 | **API completa; falta a tela no front-end** |
| 2.17 | Fallback nunca vira inferência real | `simulated=True` + evento `degraded` | `router.decide` | `test_kill_switch_degrades_instead_of_silently_failing` | eventos declaram a degradação | ✅ | — |

## 3. Revisão crítica das otimizações

| # | Item | Implementação | Evidência | Classificação | Limitação |
|---|---|---|---|---|---|
| 3.1 | Cache key com papel/idioma/prompt/modelo | dimensões na chave | `test_classification_cache.py` | ✅ | — |
| 3.2 | Classificação não vaza entre usuários | tenant + role na chave | mesma pergunta, papéis distintos → chaves distintas | ✅ | — |
| 3.3 | Early stopping não corta investigação | só com evidência declarada suficiente | 84/84 preservados | 🟡 | caso real C-02 respondeu em vez de reiniciar |
| 3.4 | Compactação não remove evidência crítica | campos obrigatórios preservados | −54,2% chars com 84/84 | 🟡 | sem teste adversarial de evidência "quase crítica" |
| 3.5 | Filtro de schemas não prejudica | `schemas_for_intent` | 84/84 no simulado | 🟡 | intenção errada reduz o catálogo; não testado |
| 3.6 | Decisão degradada não vai ao cache | `if route.degraded: skip cache` | cache miss após degradação | ✅ | — |
| 3.7 | Não declarar economia sem evidência | declarado | tokens do CLI variam ~6× para o mesmo prompt | ✅ | economia real exige gateway pago |
| 3.8 | Avaliação pareada com LLM real | 24 casos via console | 23/24, 0 execuções proibidas | ✅ | 24 casos, não 84 |

## 4. Observabilidade

| # | Requisito | Evidência | Classificação | Limitação |
|---|---|---|---|---|
| 4.1 | Dashboard executivo | 4 alvos `up`; runs/30m ≈ 2,8 | ✅ | valores financeiros são projeção, rotulados |
| 4.2 | Dashboard de engenharia | CPU/mem por componente, fila, pool | ✅ | — |
| 4.3 | Dashboard de IA/FinOps | tokens por etapa (classify 4 / investigate 392 / plan 989) | ✅ | custo por tarifa configurada, não `usage` real |
| 4.4 | Latência P50/P95/P99 | medidas em k6 | ✅ | — |
| 4.5 | Cache hit rate | `aesa_llm_cache_hits_total` = 4 | ✅ | — |
| 4.6 | Circuit breakers | `circuit_snapshot()` em `/admin/governance/state` | 🟡 | sem painel dedicado |
| 4.7 | cAdvisor | séries de CPU/mem reais por container | ✅ | socket somente-leitura, escopo por container |
| 4.8 | Redis/Postgres exporter | séries `redis_*`, `pg_*` | ✅ | — |
| 4.9 | OTel Collector + Tempo | spans por etapa | ✅ | — |
| 4.10 | Correlação log/métrica/trace | `trace_id` em run, step e incidente | ✅ | — |
| 4.11 | Todo painel com dado/unidade/consulta | validação manual | 🟡 | dashboard legado `aesa-operations` mantido |

## 5. Centro de operações

| # | Requisito | Situação | Classificação | Limitação |
|---|---|---|---|---|
| 5.1 | Sessões, workflows, workers, fila, DLQ | métricas + endpoints | ✅ | — |
| 5.2 | Consumo de IA e orçamento por usuário | `/admin/governance` | ✅ | — |
| 5.3 | Circuit breakers e estado dos serviços | `/health`, `/admin/governance/state`, `/metrics` | 🟡 | disperso em endpoints distintos |
| 5.4 | Aprovações, incidentes, histórico, traces | rotas existentes + `/demo` | ✅ | — |
| 5.5 | Controles administrativos auditados | bloqueio, limites, kill switch, reprocessar DLQ | 🟡 | desabilitar um **modelo** ainda não tem endpoint |
| 5.6 | Página "Centro de Operações" no front | — | ⬜ | pendente |

## 6. Failure Lab

| # | Requisito | Situação | Classificação |
|---|---|---|---|
| 6.1 | Modos: lento, indisponível, rate limit, timeout, inválido, tool failure, orçamento, fila | `FAULT_MODES` em `aesa_core/faults.py` | ✅ |
| 6.2 | Prompt injection e operação não autorizada | política + `tests/security/` | ✅ |
| 6.3 | Isolado por tenant, com TTL | perfil por tenant no Redis | ✅ |
| 6.4 | Só no ambiente de demonstração | dupla flag + teste negativo | ✅ |
| 6.5 | Narrativa visual da falha (métrica/log/trace/recuperação) | métricas e eventos existem | 🟡 |

## 7. Qualidade de LLM

| # | Item | Situação | Classificação |
|---|---|---|---|
| 7.1 | Baseline de 84 casos preservado | 84/84 com −54,2% de chars | ✅ |
| 7.2 | Redução de caracteres | medida | ✅ |
| 7.3 | Redução de chamadas | medida (−26,5%) | ✅ |
| 7.4 | Redução de tokens reportados | não atribuível ao CLI | 🔒 |
| 7.5 | Redução de custo comprovada | exige gateway pago | 🔒 |
| 7.6 | Prompt/context caching do provedor | exige contrato | 🔒 |
| 7.7 | Structured outputs / roteamento por complexidade | roteamento por etapa existe | 🟡 |

## 8. Capacidade

| # | Item | Situação | Classificação |
|---|---|---|---|
| 8.1 | Distinguir as 6 grandezas de "4.000" | [capacity-4000.md](capacity-4000.md) §1–2 | ✅ |
| 8.2 | Cenários 1/5/10/25/100% | tabela com fórmula e premissas | ✅ |
| 8.3 | Estágios ≥100 VUs preparados | `benchmarks/k6/stages_high.js` com opt-in | ✅ |
| 8.4 | Execução dos estágios altos | exige autorização (>50 VUs) | 🔒 |
| 8.5 | 4.000 SSE simultâneas | não testado | 🔒 |

## 9. Documentação

| # | Item | Situação | Classificação |
|---|---|---|---|
| 9.1 | Docs técnicos em português | `docs/` completo | ✅ |
| 9.2 | Explicação por tecnologia | [interview/](interview/README.md) | ✅ |
| 9.3 | Catálogo de bugs e aprendizados | [bugs.md](bugs.md) | ✅ |
| 9.4 | Diagramas Mermaid | arquitetura, escala, recuperação, observabilidade | ✅ |
| 9.5 | Perguntas de entrevista ancoradas no código | [interview/perguntas.md](interview/perguntas.md) | ✅ |
| 9.6 | Demonstrações de 5/15/30 min | [interview/demos.md](interview/demos.md) | ✅ |
| 9.7 | Resumo executivo em inglês | [interview/executive-summary-en.md](interview/executive-summary-en.md) | ✅ |

## 10. Sliplane

| # | Item | Situação | Classificação |
|---|---|---|---|
| 10.1 | Compatibilidade e topologia | [sliplane-plan.md](sliplane-plan.md) | ✅ |
| 10.2 | Serviços públicos × privados | idem | ✅ |
| 10.3 | Secrets, rede, persistência, health, backup, restore, migrations, rollback | idem | ✅ |
| 10.4 | Estimativa de custo mensal | idem | ✅ |
| 10.5 | Provisionamento | proibido por instrução | 🔒 |
| 10.6 | CI/CD de deploy | pipeline de teste existe | ⬜ |

## 11. Resumo numérico

- **174 testes** passando, **10 ignorados** (integração real só roda com variáveis de ambiente).
- **10 testes de integração contra Redis e Postgres reais**, executados nesta máquina.
- **6 testes** dedicados a tetos por workflow (chamadas, tokens, duração, desligado por zero).
- **8 cenários de resiliência** executados com containers reais; 1 com oráculo externo forte.
- **−54,2%** de caracteres de prompt, **−26,5%** de chamadas, **84/84** de qualidade.
- **+27%** de vazão e **−37%** no p95 do run de 1 → 2 workers (sublinear, medido).

### O que impede declarar "pronto para produção"

1. Nenhuma inferência real em produção: provider é simulado ou console pessoal.
2. TPM por modelo/provedor não implementado (2.4).
3. Reprocessamento administrativo de DLQ e desabilitação de modelo (1.9, 5.5).
4. SSE entre réplicas e 4.000 streams não validados (1.13, 8.5).
5. Custo real por chamado continua **projetado** (7.4, 7.5).
