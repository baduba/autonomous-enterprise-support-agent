# Tecnologias do AESA, uma por uma

Para cada tecnologia: o problema que resolve, como funciona internamente, por que
foi escolhida, quais alternativas existem, quais erros são comuns, como monitorar,
como diagnosticar, como escalar, quando **não** usar e **quais arquivos do projeto
a demonstram**.

---

## 1. FastAPI + Uvicorn (API)

**Problema.** Expor sessões, workflows, aprovações e streaming de eventos com
contrato tipado e autorização por rota.

**Como funciona internamente.** ASGI: cada requisição é uma corrotina; o
`APIRouter` resolve dependências (`Depends`) antes de chamar o handler; Pydantic
valida entrada e saída na borda. O event loop é único por processo — nada de
trabalho bloqueante no caminho da requisição.

**Por que foi escolhida.** Os tipos viram contrato e documentação ao mesmo tempo;
`Depends` permite injetar banco, principal e permissões sem repetir código.

**Alternativas.** Flask (síncrono por padrão, sem validação nativa), Django REST
(mais estrutura, mais peso), Go/Chi (mais rápido, menos ergonomia para Pydantic).

**Erros comuns.** Chamar SDK síncrono dentro de `async def` (trava o loop);
recriar cliente HTTP por requisição; usar `BackgroundTasks` para trabalho que
precisa sobreviver a um restart.

**Monitoração.** `aesa_http_requests_total{method,route,status}`,
`aesa_db_pool_in_use`, histograma de latência por rota.

**Troubleshooting.** p95 subindo com CPU baixa → pool do banco ou lock; p95 alto
com CPU alta → serialização/JSON grande; 429 concentrado → rate limit por
principal, não por IP.

**Escala.** Stateless: escala horizontal atrás de load balancer, desde que Redis e
Postgres sejam compartilhados (é o caso).

**Quando não usar.** Trabalho longo e pesado dentro da requisição — no AESA, todo
run vai para a fila (`AESA_RUN_DISPATCH=queue`) e é executado pelo worker.

**Arquivos.** `services/api/aesa_api/main.py`, `routes/*.py`, `deps.py`.

---

## 2. LangGraph / máquina de estados do workflow

**Problema.** Um agente que investiga precisa de passos ordenados, com estado
persistido e capacidade de retomar exatamente de onde parou.

**Como funciona internamente.** O orquestrador executa nós (`authenticate`,
`classify_intent`, `retrieve_knowledge`, `investigate`, `select_action`,
`evaluate_policy`, `request_approval`, `execute_tool`, ...). Cada nó recebe o
estado, devolve um delta, e o delta é **commitado no Postgres** antes do próximo
nó.

**Por que foi escolhida.** Estado explícito e serializável é o que permite
recuperação após crash — e recuperação é o requisito mais difícil do projeto.

**Alternativas.** CrewAI/AutoGen (mais autônomos, menos auditáveis), cadeia
linear própria, Temporal (excelente, mas é um componente a mais).

**Erros comuns.** Guardar estado só em memória e "recuperar" reprocessando do
zero; commitar depois do efeito colateral em vez de antes.

**Monitoração.** `aesa_agent_runs_total`, duração por nó (`run_steps.latency_ms`),
`aesa_runs_recovered_total`.

**Troubleshooting.** Run preso em `running` → worker morreu, o sweeper recupera após
`AESA_STALE_RUN_SECONDS`. Run repetindo nó → intenção persistida não foi reprojetada
(`detail.replayed`).

**Escala.** Aumentar `AESA_WORKER_CONCURRENCY` primeiro (I/O bound); mais processos
depois. Ganho é sublinear (medido: +27% com 2× workers).

**Quando não usar.** Fluxo realmente linear e idempotente de uma chamada só — o
custo de orquestrar não se paga.

**Arquivos.** `services/agent/aesa_agent/orchestrator.py`, `state.py`.

---

## 3. PostgreSQL + SQLAlchemy async

**Problema.** Estado transacional do workflow, auditoria encadeada, orçamento
consultável e fila confiável.

**Como funciona internamente.** `asyncpg` sobre SQLAlchemy 2.0 com `AsyncSession`;
pool por processo (`pool_size=10`, `max_overflow=20`). O claim de runs usa
`UPDATE ... WHERE status='queued' RETURNING id`, que é atômico no MVCC do Postgres.

**Por que foi escolhida.** Precisão transacional e `RETURNING` resolvem corrida de
claim sem lock distribuído.

**Alternativas.** MySQL (sem `RETURNING` em versões antigas), SQLite (usado nos
testes, não suporta concorrência real), DynamoDB (sem transação multi-linha
confortável).

**Erros comuns.** `MissingGreenlet` ao tocar atributo lazy fora da sessão; esquecer
`commit` e "perder" escrita; `SELECT ... FOR UPDATE` em linha errada.

**Monitoração.** `pg_stat_activity`, `aesa_db_pool_in_use`, exporter `pg_*`.

**Troubleshooting.** Latência alta + pool esgotado → query sem índice ou transação
longa. `IntegrityError` em cadeia de auditoria → duas transações disputando o
`pg_advisory_xact_lock`.

**Escala.** Réplica de leitura para relatórios; PgBouncer acima de ~200 conexões.

**Quando não usar.** Fila de altíssima vazão com milhões de mensagens — aí é Kafka
ou SQS, não uma tabela.

**Arquivos.** `services/core/aesa_core/models.py`, `db.py`, `schema.py` (reconciliação
aditiva), `audit.py`.

---

## 4. Redis

**Problema.** Coordenação entre réplicas: rate limit, orçamento, leases, DLQ e
transporte de eventos.

**Como funciona internamente.** Estruturas atômicas (ZSET para janela deslizante,
`INCRBYFLOAT` para contadores, hash para reservas, SET NX para lease) e **Lua**
quando a atomicidade precisa cobrir mais de um comando.

**Por que foi escolhida.** Uma ida ao Redis com script Lua resolve
"checar-e-incrementar" sem lock pessimista e sem corrida entre réplicas.

**Alternativas.** Postgres com `SELECT FOR UPDATE` (mais lento no caminho quente),
Memcached (sem estruturas ricas), etcd (consenso, latência maior).

**Erros comuns.** Fazer `GET` e depois `INCRBYFLOAT` em chamadas separadas — foi
exatamente o bug que permitia estourar orçamento entre réplicas. Amarrar TTL de
contador ao TTL da reserva (bug real #36: orçamento mensal expirava em horas).
Assumir que `EVALSHA` funciona após restart do Redis.

**Monitoração.** `redis_commands_processed_total`, `redis_keyspace_hits_total`,
`aesa_budget_reservations`, `aesa_dlq_depth`.

**Troubleshooting.** `NOSCRIPT` → recarregar script (o cliente já faz). Memória
crescendo → chaves de contador sem TTL.

**Escala.** Cluster/sentinel; o AESA usa um Redis por ambiente e caberia em
instância pequena.

**Quando não usar.** Como fonte de verdade para dados que precisam sobreviver a
`flushall` sem perda — no AESA, orçamento é Redis + tabela `llm_usage` no Postgres.

**Arquivos.** `services/core/aesa_core/distributed.py`, `events.py`, `faults.py`,
`governance.py`.

---

## 5. Prometheus + Grafana

**Problema.** Responder "onde está o gargalo agora?" em segundos.

**Como funciona internamente.** Cada processo expõe `/metrics` em texto; o
Prometheus raspa por *scrape*, e o Grafana consulta PromQL.

**Por que foi escolhido.** Modelo pull + PromQL responde pergunta de engenharia
(média por rota, p99, taxa) sem ETL.

**Alternativas.** Datadog/New Relic (pagos), OTLP puro com Tempo/Mimir, logs
agregados.

**Erros comuns.** Métrica global sendo somada entre réplicas (`aesa_concurrent_sessions`
x2) — usar `max()`. Série que nunca é incrementada (o painel fica vazio e ninguém
percebe). Registrar a mesma métrica duas vezes (crash de boot).

**Monitoração.** O próprio `/api/v1/health` + `up` dos alvos.

**Troubleshooting.** Painel vazio → conferir `up`, depois o nome da métrica, depois
os labels.

**Escala.** Prometheus remoto/Thanos acima de ~1M séries; aqui é dezenas.

**Quando não usar.** Como sistema de auditoria — métrica é agregada e efêmera.

**Arquivos.** `observability/`, `services/core/aesa_core/telemetry.py`.

---

## 6. OpenTelemetry Collector + Tempo (traces)

**Problema.** Ligar uma requisição HTTP, uma chamada ao LLM e uma mutação de
ferramenta em uma única linha do tempo.

**Como funciona internamente.** Spans com `trace_id` propagado por contexto;
o pipeline OTLP recebe, processa e exporta para o Tempo.

**Por que foi escolhido.** O `trace_id` vira a chave de correlação entre log,
métrica e incidente.

**Alternativas.** Jaeger (mesma ideia, ecossistema menor hoje), instrumentação
manual em tudo.

**Erros comuns.** Instrumentar só a API e esquecer o worker (trace fica partido);
gerar novo `trace_id` no worker.

**Monitoração.** `tempo_*`, latência por span.

**Troubleshooting.** Trace ausente → collector fora, ou `AESA_OTEL_ENABLED=0`.

**Quando não usar.** Amostragem 100% em volume alto: encarece rápido.

**Arquivos.** `services/core/aesa_core/tracing.py`, `docker-compose.yml`.

---

## 7. Docker Compose (e por que não Kubernetes agora)

**Problema.** Rodar 10 serviços isolados numa máquina compartilhada sem tocar em
outros projetos.

**Como funciona internamente.** Rede bridge própria, volumes nomeados, healthchecks
e limites de recurso por container.

**Por que foi escolhido.** Isolamento suficiente, portas remapeadas
(`18080`, `13000`, `25432`, `26379`) para não colidir com nada do host.

**Alternativas.** Kubernetes (necessário a partir de dezenas de réplicas),
systemd units (menos isolamento), Podman.

**Erros comuns.** Publicar portas administrativas sem proteção; montar o socket do
Docker em container de métricas sem escopo; reiniciar serviço compartilhado.

**Monitoração.** cAdvisor por container, `docker compose ps`, healthchecks.

**Troubleshooting.** Container `unhealthy` → `docker logs`, depois `healthcheck` no
compose.

**Escala.** Compose não orquestra múltiplos hosts: a partir daí, K8s ou ECS.

**Quando não usar.** Auto-scaling real, multi-tenant de verdade, deploy contínuo
com rollback automático.

**Arquivos.** `docker-compose.yml`, `observability/`.

---

## 8. k6 (carga)

**Problema.** Medir vazão e latência sob concorrência sem inventar número.

**Como funciona internamente.** VUs em goroutines executam um script JS; métricas
agregadas com thresholds que abortam a execução.

**Por que foi escolhido.** Thresholds viram guardrails: se o p95 passar do teto, o
teste falha em vez de produzir um gráfico bonito e inútil.

**Alternativas.** Locust (Python, mais lento), JMeter (pesado), Vegeta.

**Erros comuns.** Rodar o gerador no mesmo host da aplicação e chamar o resultado
de capacidade; todos os VUs usando a mesma conta e medindo o rate limit.

**Monitoração.** `aesa_run_completed`, `aesa_run_latency_ms`.

**Troubleshooting.** 429 em massa → limite por principal; `queue_depth` alto →
worker insuficiente.

**Escala.** Gerador distribuído em outro host para >100 VUs.

**Quando não usar.** Para provar corretude funcional — é caro e ruidoso.

**Arquivos.** `benchmarks/k6/`, `benchmarks/RESULTS.md`.

---

## 9. Pydantic Settings

**Problema.** Configuração explícita, validada, com default seguro.

**Como funciona internamente.** Lê `AESA_*` do ambiente, valida tipos no boot e
falha alto se algo estiver incoerente.

**Por que foi escolhido.** Erro de configuração deve derrubar o processo no start,
não em produção às 3h.

**Alternativas.** `os.environ` cru, Dynaconf, arquivos YAML.

**Erros comuns.** Default permissivo em produção (segredo vazio), validar tarde.

**Troubleshooting.** `AttributeError` em settings → nome do campo errado
(`budget_user_day_usd` × `budget_user_usd_day`).

**Arquivos.** `services/core/aesa_core/config.py`.

---

## 10. Provider simulado (e o provider OpenAI-compatível)

**Problema.** Desenvolver e testar a plataforma sem contrato pago — sem que o
resultado seja confundido com inferência real.

**Como funciona internamente.** O simulado é determinístico por intenção. O
`openai_compat` implementa timeout, retry com backoff e jitter, `Retry-After`,
parse estrito e uso real/estimado rotulado.

**Por que foi escolhido.** Determinismo é o que torna a avaliação de 84 casos
reproduzível.

**Alternativas.** Gravar respostas reais (fixtures), mock HTTP simples.

**Erros comuns.** Tratar resposta simulada como evidência de qualidade real;
cachear decisão degradada.

**Monitoração.** `aesa_llm_requests_total{provider}`, `aesa_llm_retries_total`,
`aesa_fault_injections_total`.

**Troubleshooting.** Todos os runs "degradados" → breaker aberto ou provider fora.

**Quando não usar.** Para medir qualidade de prompt: aí é preciso LLM real.

**Arquivos.** `services/agent/aesa_agent/providers/`.

---

## 11. Política determinística (policy engine)

**Problema.** Autorizar ou negar uma mutação sem depender do julgamento do modelo.

**Como funciona internamente.** Regras por papel, risco da ferramenta, tenant e
escopo de alvo; o resultado é `allow` / `requires_approval` / `deny` e é auditado.

**Por que foi escolhido.** Um LLM não deve ser a última linha de defesa de um
`restart` em produção.

**Alternativas.** OPA/Rego (mais poderoso, mais um serviço), permissões ad-hoc.

**Erros comuns.** Colocar a regra no prompt; confiar em `role` vindo do cliente.

**Arquivos.** `services/agent/aesa_agent/policy/`.

---

## 12. Cadeia de auditoria com hash

**Problema.** Provar que o registro do que aconteceu não foi alterado.

**Como funciona internamente.** Cada entrada inclui o hash da anterior; verificar a
cadeia é recalcular do começo. Concorrência por tenant é serializada com
`pg_advisory_xact_lock`.

**Por que foi escolhido.** Custo baixo, verificação trivial, valor alto em auditoria.

**Alternativas.** Log append-only com WORM, Merkle tree, ledger externo.

**Erros comuns.** Duas transações inserindo no fim da cadeia ao mesmo tempo
(corrompe a verificação); retry sem `SAVEPOINT` expirando objetos ORM.

**Monitoração.** `GET /api/v1/audit/verify`.

**Arquivos.** `services/core/aesa_core/audit.py`, `tests/recovery/test_audit_concurrency.py`.
