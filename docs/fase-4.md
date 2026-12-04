# Fase 4 — auditoria do deploy público, arquitetura de produção e rastreabilidade

Documento de fechamento da Fase 4. Ele responde três perguntas:

1. **O que o deploy público no Cloud Run realmente faz** (medido, não suposto).
2. **Como a arquitetura local, a POC pública e a arquitetura recomendada se
   comparam.**
3. **O que foi entregue, o que foi validado e o que continua pendente.**

> A Fase 4 **não está concluída**. A seção 8 lista, item por item, o que falta e
> por quê. CI verde prova que o que existe funciona; não prova que o que falta
> existe.

---

## 1. Auditoria do deploy no Cloud Run

Ambiente: projeto `validid-vcert-all-services`, região `us-east1`, serviço
`aesa-poc` (2 GiB / 1 vCPU, `min-instances=0`, `max-instances=1`) e `aesa-web`
(512 MiB). O backend roda em **um único container** com PostgreSQL 17, Redis 7,
sandbox, worker e API.

### 1.1 Workflow continua sem polling nem SSE?

**Medido.** Um run foi criado, a conexão foi fechada e **nenhuma requisição** foi
feita por 90 s. Ao consultar no fim, o run estava `completed` com 10 nós
executados. Ou seja: o worker dentro do container consome a fila do Postgres
sem depender do cliente.

Caveat honesto: com `min-instances=0` e CPU *throttled*, o Cloud Run reduz o CPU
entre requisições. O run terminou dentro de 90 s, mas não medi o tempo exato sem
requisições — medir exigiria polling, que é justamente o que acorda a instância.
Baseline quente (com polling) é ~2–4 s.

### 1.2 Cold start

**Medido por log.** Do início do container até `Application startup complete`:
~20 s (initdb + Postgres + Redis + sandbox + seed + uvicorn). O probe de startup
do Cloud Run passou na 1ª tentativa. Impacto prático: a primeira visita depois de
15 min ocioso leva ~20–30 s.

### 1.3 Reinicialização de instância e perda de estado

**Medido.** Cada revisão nova começa com banco vazio e o app re-semeia
automaticamente (dados sintéticos, 7 artigos de KB por tenant, 4 tickets). O que
se perde: histórico de sessões, auditoria e **orçamento consumido**. Um deploy
zera o consumo de IA — é aceitável em demo, inaceitável em produção.

### 1.4 Limites de memória

2 GiB para o container inteiro. Não há métrica de RSS exposta publicamente (o
`/metrics` do processo não traz cgroup). **Não medido**; risco real: Postgres +
Redis + 5 processos Python num único limite. O sintoma seria OOM kill e restart
silencioso.

### 1.5 Redis ao atingir `maxmemory`

Configuração atual: `--maxmemory 128mb --maxmemory-policy allkeys-lru`.
**Risco identificado, não testado sob pressão:** com `allkeys-lru`, o Redis pode
expulsar as chaves de **orçamento e TPM** para liberar memória — o controle de
custo simplesmente desapareceria. Correção recomendada: `noeviction` (falha
explícita) ou `volatile-lru` com as chaves de controle sem TTL curto.

### 1.6 Durabilidade do PostgreSQL

**Não durável, por construção.** O `entrypoint` roda com `-c fsync=off -c
full_page_writes=off` e o disco é a memória do container. Um crash perde
transações confirmadas. É uma escolha explícita de POC (velocidade e baixo
custo), documentada — não um bug.

### 1.7 Encerramento gracioso

`exec uvicorn` recebe SIGTERM e faz shutdown gracioso das requisições HTTP. O
PostgreSQL e o worker **não** têm trap: são mortos junto com o container. Runs em
execução ficam `running` no banco e ninguém os retoma, porque a instância morre
com o banco efêmero.

### 1.8 Health checks individuais

| Componente | Endpoint | Estado |
|---|---|---|
| API | `/readyz` | 200 com `{"database": true}` (verificado) |
| API | `/healthz` | **404 quando passa pelo front end do Cloud Run** (caminho reservado) |
| Métricas | `/metrics` | 200, aberto (necessário para coleta) |
| Sandbox | `/healthz` interno | só loopback, não exposto |
| Postgres/Redis | `pg_isready` / `redis-cli ping` no entrypoint | não expostos |

### 1.9 Segurança dos endpoints públicos

| Caminho | Proteção | Verificado |
|---|---|---|
| Web (`/`, `/login`, `/demo`, ...) | portão `/portao` + cookie HMAC 12h | 307 sem cookie |
| `/api/portal` | credencial de convite, comparação em tempo constante | 401 errado / 200 certo |
| `/api/proxy/*` | mesma exigência do portão | 401 sem cookie |
| API `/api/v1/*` | header `X-AESA-Gate` injetado pelo BFF | 401 direto |
| API `/readyz`, `/metrics` | **abertos** | 200 |
| Cookie adulterado/expirado | assinatura HMAC + `exp` | redirect |

Bypasses testados e bloqueados: `/login` direto, `x-middleware-subrequest`
(CVE-2025-29927), requisição RSC, cookie forjado, `next=//evil.com` e chamada
direta na API.

### 1.10 Credenciais de demonstração

Ficam no repositório público (`demo-only-ChangeMe1`) e na tela de login, por
decisão de produto: o entrevistador escolhe o perfil. A credencial do **portão**
(`aesa` / `demo-aesa-2026`) e os segredos (`PORTAL_SECRET`, `AESA_API_GATE_SECRET`,
`AESA_JWT_SECRET`, token do sandbox) **não** estão no git.

### 1.11 Abuso e geração de custo

- `max-instances=1` limita o dano a uma instância.
- Rate limit por principal (429 medido) e orçamento por usuário/tenant.
- LLM simulado ⇒ custo de token é **zero**; o custo real de abuso é tempo de CPU
  e memória no Cloud Run, limitado pelo timeout de 300–600 s por requisição.
- Sem `min-instances=1`, o custo em repouso é ~US$ 0.

### 1.12 Não escalar o backend com Postgres/Redis embutidos

Confirmado como restrição de projeto: um segundo container de API não
compartilharia o banco nem o Redis (cada container tem os seus em loopback). A
coerência distribuída da POC é **por processo**. Escalar horizontalmente exige o
caminho da seção 3.

---

## 2. Diferenças entre as três arquiteturas

| Aspecto | Local (compose) | POC pública (Cloud Run) | Produção recomendada |
|---|---|---|---|
| Serviços | 10 containers, rede própria | 2 serviços, backend monolítico em 1 container | API, worker, sandbox, web separados + serviços gerenciados |
| Banco | PostgreSQL 16 + volume | PostgreSQL 17 efêmero, `fsync=off` | Cloud SQL / Aurora com backup e PITR |
| Cache/coordenação | Redis 7 + volume | Redis 7 efêmero, 128 MB, allkeys-lru | Memorystore com `noeviction` |
| Réplicas | 1 (2 ao rodar o teste de escala) | 1 (fixo) | 3+ com autoscaling |
| Coordenação distribuída | **real** (testada entre réplicas) | **nominal** (um processo de cada) | real, com fencing e leases |
| Observabilidade | Prometheus + Grafana + Tempo | `/metrics` aberto, sem coleta | Prometheus gerenciado + OTel + alertas |
| Persistência | sim | **não** | sim |
| Custo/mês | ~US$ 0 (máquina própria) | ~US$ 0–15 | US$ 150–600 (estimado) |
| Uso pretendido | desenvolvimento e provas | demo de entrevista | operação real |

---

## 3. Arquiteturas comparadas (`docs/architecture-options.md`)

A comparação detalhada A/B/C/D (PoC atual, Cloud Run com serviços externos, K8s
gerenciado, Sliplane com serviços privados) está em
[architecture-options.md](architecture-options.md), com custo, complexidade,
disponibilidade, persistência, escalabilidade, segurança, DR, manutenção e
limitações operacionais.

Resumo de qual componente escala primeiro para 4.000 sessões:

1. **Conexões SSE** — não é CPU, é file descriptor e memória por conexão.
2. **Concorrência de execução (slots de worker)** — 200 workflows simultâneos no
   cenário de 100% ativo com LLM real.
3. **Conexões de banco** — exige PgBouncer acima de ~200.
4. **TPM do provedor** — teto prático antes de qualquer limite de máquina.

Ver [capacity-4000.md](capacity-4000.md) para as contas com rótulo de evidência.

---

## 4. Centro de operações (`/ops`)

Já existia e foi revisado. Fonte de cada indicador exibido:

| Indicador | Endpoint | Campo |
|---|---|---|
| Chamados recebidos | `GET /metrics/summary` | `runs_total` |
| Resolvidos / escalonados | idem | `runs_completed`, `runs_escalated` |
| Taxa de resolução | idem | `autonomous_resolution_rate` |
| Latência P50/P95/P99 | idem | `p50_latency_ms`, `p95_latency_ms`, `p99_latency_ms` |
| Sessões ativas | idem | `sessions_active` |
| Aprovações pendentes | idem | `approvals_pending` |
| Incidentes abertos | idem | `incidents_open` |
| Tokens e custo | idem / `finops/summary` | `tokens_total`, `total_cost_usd` |
| Cache hit rate | `GET /finops/summary` | `cache_hit_rate` |
| Série temporal | `GET /metrics/summary` | `timeseries` |

**Não disponíveis na UI hoje** (e portanto não inventados): workers ativos, fila,
DLQ, circuit breakers, erros por tipo. Esses dados existem nas métricas
Prometheus (`aesa_worker_active`, `aesa_queue_depth`, `aesa_dlq_depth`) e nos
endpoints `/admin/dlq` e `/admin/governance/state` — aparecem em `/admin` (DLQ e
breakers) mas não em `/ops`. Pendência registrada na seção 8.

---

## 5. Governança de usuários e modelos (`/admin`)

Implementado e verificado no Cloud Run:

- seleção de usuário, orçamento diário/mensal, modelos e provedores permitidos,
  RPM, TPM, tokens por workflow, chamadas por workflow, concorrência,
  bloqueio/desbloqueio, motivo auditado;
- habilitar/desabilitar **modelo específico** (o orquestrador consulta antes de
  cada chamada; `aesa_limit_blocks_total{scope="model_disabled"}`);
- kill switch de inferência do tenant;
- circuit breakers por provedor;
- auditoria com ator, recurso e payload.

Evidência: `PUT /admin/governance/models` → `{"ok":true,"disabled_models":
["anthropic/claude-3-5-haiku-latest"]}` e entrada `admin.governance.model` na
cadeia de auditoria.

### TPM distribuído com reserva e reconciliação

`TokenWindow` (memória e Redis/Lua) reserva o custo estimado **antes** da chamada
e acerta a diferença com o consumo real depois. Sem reserva, N chamadas
concorrentes passam pelo mesmo "usado < limite" e estouram o TPM do provedor.
Chave: `aesa:tpm:{tenant}:{provider}:{model}:{minuto}`.

Testes: 5 unitários (corrida de reservas, reconciliação, piso em zero, limite 0
desativa, isolamento por tenant/modelo) + integração de bloqueio por modelo.

---

## 6. Business Impact (`/impact`)

Indicadores medidos (runs, resolução autônoma, escalonamento, P95, tokens, custo)
vêm de `/metrics/summary` e `/finops/summary`. Premissas ajustáveis na tela
(chamados/mês, custo/hora, minutos humanos, automação, preço de token, infra) e
três cenários (conservador, intermediário, otimista).

Decisão importante: com provider simulado o custo medido é **zero**. Em vez de
exibir ROI infinito, o custo por chamado passa a ser **estimado** por tokens
medidos × preço assumido, com rótulo explícito, e a página declara que o ROI
cobre apenas IA + infraestrutura (sem supervisão nem engenharia).

---

## 7. Rastreabilidade da Fase 4

| # | Requisito | Situação | Classificação |
|---|---|---|---|
| 2 | Auditoria do deploy (workflow sem polling, cold start, restart, memória, Redis, Postgres, shutdown, health, segurança, credenciais, abuso) | seção 1 com 9 itens medidos e 2 não medidos | 🟡 parcial |
| 3 | Centro de operações completo | `/ops` cobre 11 de 19 indicadores; DLQ/breakers em `/admin` | 🟡 parcial |
| 4 | Governança de usuários e modelos + TPM distribuído + desabilitar modelo | `/admin` + `TokenWindow` + 6 testes | ✅ |
| 5 | Visualização do workflow nó a nó | `/agent` tem waterfall e timeline; falta detalhe por nó (tokens/custo/política no mesmo painel) | ⬜ |
| 6 | Failure Lab visual | API `/admin/failures` pronta e testada; falta página dedicada | 🟡 parcial |
| 7 | Business Impact com premissas e cenários | `/impact` | ✅ |
| 8 | Validação com 2 réplicas locais | ainda não executada nesta fase; testes de integração já provam coordenação entre réplicas | ⬜ |
| 9 | Arquitetura de produção A/B/C/D | [architecture-options.md](architecture-options.md) | ✅ |
| 10 | Página inicial profissional PT/EN + demo guiada | `/demo` e `/portao` existem; landing dedicada não | 🟡 parcial |
| 11 | Validação final + matriz + custos + demos | seções 1–9 + [interview/demos.md](interview/demos.md) | 🟡 parcial |

Classificações: ✅ implementado e validado · 🟡 parcial · ⬜ pendente ·
🔒 bloqueado por autorização externa.

---

## 8. Pendências objetivas

1. **`/ops` sem fila, workers, DLQ e breakers** — dados existem, faltam painéis.
2. **Detalhe por nó no `/agent`** — o `run_steps.detail` já guarda modelo, tokens,
   custo e política; falta a interface.
3. **Página dedicada de Failure Lab** — a API está pronta; falta a narrativa
   antes/durante/depois.
4. **Duas réplicas locais** — script e execução para validar SSE entre réplicas.
5. **Redis com `allkeys-lru`** — trocar por `noeviction` (risco de perder
   orçamento por evicção).
6. **Benchmarks > 50 VUs** — bloqueado por autorização.
