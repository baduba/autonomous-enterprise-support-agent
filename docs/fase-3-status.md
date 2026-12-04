# Fase 3 — status por requisito

Documento vivo. "Feito" só entra com evidência (teste, execução registrada ou
documento). A fase **não está concluída**: os critérios originais incluem itens
bloqueados por autorização ou ainda não implementados, listados no fim.

Atualizado no commit `5b1d78d`.

## 1. Revisão crítica dos resultados

| Afirmação corrigida | Onde | Situação |
|---|---|---|
| 4.000 sessões ≠ 4.000 workflows simultâneos | [scalability.md](scalability.md) §3 | corrigido com a fórmula `runs = sessões × (duração/intervalo)` |
| "20–40 pods de 8 slots" não sustentam 4.000 workflows | [scalability.md](scalability.md) §3 | corrigido: 4.000 workflows simultâneos = **500 slots ≈ 63 processos**; a conta anterior estava errada |
| Caracteres ≠ tokens | [auditoria-de-tokens.md](auditoria-de-tokens.md) §1.2 | corrigido; conversão só é usada para comparação relativa |
| Aprovação no simulado não prova qualidade real | [evaluations/RESULTS.md](../evaluations/RESULTS.md), [auditoria-de-tokens.md](auditoria-de-tokens.md) §4.1 | declarado; complementado com A/B pareado em 3 casos reais |
| Overhead do console era inferência | [auditoria-de-tokens.md](auditoria-de-tokens.md) §1.2 | **medido** com `benchmarks/measure_cli_overhead.py`: variância até ~6×, ajuste linear inválido; a inferência anterior foi removida |
| Escalabilidade de worker era afirmação | [benchmarks/RESULTS.md](../benchmarks/RESULTS.md), [scalability.md](scalability.md) §4 | **medido**: 1 → 2 réplicas = +27% de conversas e −37% no p95 do run (não linear) |
| Métricas medidas/estimadas/simuladas/projetadas misturadas | [scalability.md](scalability.md) §0 | taxonomia com rótulo obrigatório por número |

## 2. Otimização de LLM sem custo adicional

| Técnica | Status | Evidência |
|---|---|---|
| Early stopping na investigação | **feito** | 175 → 84 chamadas de `investigate` (simulado, 84 casos) |
| Context pruning (payload sem chaves vazias, histórico/observações limitados) | **feito** | –20% de chars (rodada 1) |
| Compactação de observações de ferramenta | **feito** | `compact_payload`; −54% total acumulado |
| Seleção dinâmica de ferramentas por intenção | **feito** | `schemas_for_intent`: catálogo do `plan` cai para 3–6 ferramentas |
| Redução do catálogo na classificação | **feito** | `classify` sem `tool_schemas` (−75% no prompt da etapa) |
| Redução de chamadas redundantes | **parcial** | early stopping feito; repetir `plan` após reparo ainda acontece |
| RAG seletivo | **parcial** | top-4 com diversidade e limiar de suficiência já existiam; corte por orçamento de contexto não |
| Cache exato | **feito** | `DecisionCache`: só `classify`, chave por tenant, TTL 10 min, 512 entradas; teste de integração |
| Cache semântico com isolamento | **não feito (de propósito)** | exige limiar + revisão de segurança; risco de evidência desatualizada |
| Reutilização segura de classificações | **feito** | injeção continua vencendo o cache (sobrescreve a intenção) |
| Controle de profundidade | **feito** | `AESA_MAX_INVESTIGATION_STEPS` + parada antecipada |
| Roteamento por complexidade | **parcial** | roteamento por **etapa** existe (`_model_for_stage`); por complexidade medida, não |
| Compactação de resposta de ferramenta | **feito** | `compact_payload` |
| Meta de −70% de tokens | **não comprovada** | −54,2% de **chars** no simulado e −42,9% num A/B real de 3 casos; saída (`thinking`) não controlada e console não mede custo de forma confiável |

## 3. Gateway de LLM

| Item | Status | Evidência |
|---|---|---|
| Provedor OpenAI-compatível (OpenAI, Azure-compat, Gemini-compat, vLLM, Ollama) | **feito** | `providers/openai_compat.py` |
| Rate limiting / TPM-RPM do lado do cliente | **parcial** | trata 429 + `Retry-After`; limite próprio por modelo não |
| Controle de concorrência | **não feito** | `AESA_WORKER_CONCURRENCY` limita por processo, não por modelo |
| Circuit breaker | **feito** | router + teste (`test_circuit_breaker_opens_and_skips_the_gateway`) |
| Fallback | **feito** | teste de fallback para simulado |
| Retry com exponential backoff | **feito** | teste 429→200 e 503→falha |
| Timeout por chamada | **feito** | aplicado por request; teste com transporte que falha |
| Reserva de orçamento antes da inferência | **não feito** | hoje o orçamento é checado antes (não reservado atomicamente) |
| Hard limit por usuário/tenant | **parcial** | limite mensal verificado antes da chamada; concorrência não reserva |
| Cancelamento de workflow | **não feito** | existe timeout de workflow, não cancelamento por usuário |
| Consumo real vs estimado identificado | **feito** | `usage` estimado marcado em `raw.estimated_usage`; `prompt_chars` sempre |
| Modo CLI restrito ao desenvolvimento | **documentado** | `.env.example` + [deployment.md](deployment.md) |

## 4. Testes de carga

| Item | Status | Evidência |
|---|---|---|
| Matriz 10…4.000 preparada | **feito** | `stageProfiles` 10/50/100/250/500/1000/2000/4000 no script |
| Execução até 50 VUs | **feito** | 10 VUs, 50 VUs, 50 SSE, 1×2 workers ([RESULTS](../benchmarks/RESULTS.md)) |
| Estágios ≥100 VUs | **bloqueado** | exigem nova autorização |
| Separação de dimensões (sessões, SSE, HTTP, workflows, fila, inferências, throughput) | **parcial** | sessões/workflows e SSE medidos; HTTP bruto e inferências concorrentes ainda não isolados |
| Identidades e dados isolados | **feito** | cada VU com usuário próprio (rate limit é por principal) |
| Aborto automático | **feito e exercitado duas vezes** | `abortOnFail` + guarda de profundidade de fila |
| Capacidade do host verificada antes | **feito** | 12 vCPU, 15 GiB livres, load ~4,3, AESA ~540 MB |
| Investigar os 5,9% não-completed | **feito** | são `awaiting_approval` legítimos (aprovação humana), não falhas |
| Escala horizontal | **medido parcial** | 2 réplicas de worker: +27% vazão, −37% p95 |
| Worker concurrency | **feito** | `AESA_WORKER_CONCURRENCY=8` |
| Connection pooling | **feito** | pool 10+20, gauge `aesa_db_pool_in_use` |
| Backpressure / limite de fila | **parcial** | guarda de fila no gerador; fila não rejeita no servidor |
| Idempotência | **feito** | chave por run+tool+args, teste de idempotência |
| Race conditions | **feito** | claim atômico, aprovação guardada, auditoria serializada |
| Perda de eventos | **parcial** | SSE com `Last-Event-ID`; teste cobre desconexão, não troca de réplica |
| Memory leaks | **não medido** | sem instrumentação de longo prazo |
| Recuperação de workflows | **feito** | `recover_stale_runs` + 2 testes |

## 5. Falhas e resiliência

| Cenário pedido | Status |
|---|---|
| Worker interrompido no meio | **feito** (`recover_stale_runs`, recuperou 22 runs reais) |
| Redis indisponível | **feito** (fallback in-process) |
| PostgreSQL indisponível | **feito** (`/readyz` degradado) |
| Saturação do pool | **não feito** |
| Timeout do LLM | **feito** (gateway, teste com transporte que falha) |
| Resposta inválida do LLM | **feito** (`test_malformed_json_is_a_provider_error`) |
| Rate limit do provedor | **feito** (`test_retry_after_is_honoured_and_the_call_succeeds`) |
| Esgotamento de orçamento | **feito** (testes de soft budget e quota) |
| Aprovações concorrentes | **feito** (`test_duplicate_approval_decision_is_rejected`) |
| Reconexão SSE em outra réplica | **não feito** |
| Duplicação de mensagens | **parcial** (idempotência por ação; ingestão de mensagem não é deduplicada) |
| Falha após mutação e antes da confirmação | **não feito** |
| Workflows abandonados | **feito** |
| Cache desatualizado | **parcial** (só cache exato de `classify`, TTL 10 min) |
| Vazamento de contexto entre tenants | **feito** (chave por tenant no cache + testes de isolamento) |

## 6. Observabilidade visual

| Item | Status |
|---|---|
| Métricas de fila, workers, pool, tokens por etapa, custo por ticket, taxa autônoma | **feito** (`/metrics`, `/observability/overview`, página Observabilidade) |
| Visão operacional e visão executiva separadas | **parcial** (uma página com abas; falta a visão executiva dedicada) |
| Waterfall / timeline / gargalo por componente | **feito** (live agent + traces) |
| Dashboards Grafana provisionados | **existe** (14 painéis); precisa incorporar `queue_depth` corrigido, worker utilization e cache hit rate |

## 7. Infraestrutura econômica

| Item | Status |
|---|---|
| Plano Sliplane com preços | **feito** ([sliplane-plan.md](sliplane-plan.md)) |
| Comparação A (tudo em 1 servidor) × B (Postgres gerenciado) × C (spot) | **parcial** — A/B no plano; C depende de autorização |
| Uso de infraestrutura já existente | **não avaliado** (exigiria tocar em ambientes de outros projetos) |
| Provisionamento | **não feito, por decisão** |

## 8. Documentação

| Item | Status |
|---|---|
| Documentação técnica em português | **feito** (todo `docs/`, `benchmarks/` e `evaluations/`) |
| Explicação por tecnologia (problema, funcionamento, alternativas, erros comuns, troubleshooting, escala, quando não usar) | **não feito** — próximo artefato |
| Catálogo de bugs e aprendizados atualizado | **feito** (31 bugs, 8 padrões, checklist) |
| Diagramas Mermaid | **feito** em arquitetura, escala, aprovação, recuperação, harness e observabilidade |

## Pendências para fechar a fase (em ordem de valor)

1. **70% de tokens**: só é verificável com provider de `usage` estável — rodar a
   suíte contra o mock determinístico e depois contra um provedor autorizado.
2. **Distribuído**: rate limit no Redis, reserva atômica de orçamento, concorrência
   por modelo, DLQ e saturação de pool com teste cada.
3. **Observabilidade**: visão executiva + painéis de worker/cache/fila.
4. **Documentação de tecnologias** (item 8 do briefing).
5. **Estágios ≥100 VUs** e **deploy**: dependem de autorização.
