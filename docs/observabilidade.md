# Observabilidade

Quatro dashboards provisados no Grafana, todos a partir do Prometheus local. O
objetivo é responder "onde está o gargalo?" em segundos, não acumular painéis.

| Dashboard | UID | Para quem | Pergunta que responde |
|---|---|---|---|
| **Executive** | `aesa-executive` | gestão | quantos chamados entraram, quantos foram resolvidos sozinhos, quanto custa cada um |
| **Engineering** | `aesa-engineering` | engenharia/plantão | onde está degradando: fila, worker, banco, SSE, provider |
| **AI & FinOps** | `aesa-ai-finops` | dono do produto/FinOps | para onde vão os tokens e o dinheiro, e quanto o cache economiza |
| Operations (legado) | `aesa-operations` | visão geral | taxa de erro, latência, política, aprovações |

## Executive

Chamados recebidos · resolvidos autonomamente · taxa de resolução · taxa de
escalonamento humano · tempo médio de resolução · custo por chamado · consumo por
tenant · disponibilidade · aprovações pendentes.

O painel **"Economia operacional PROJETADA"** é rotulado como projeção na descrição
e no título: é `chamados resolvidos × custo humano por chamado` (premissa
configurável), não economia comprovada. A regra do projeto é nunca apresentar
projeção como resultado.

## Engineering

Sessões simultâneas · conexões SSE abertas · workflows ativos · workflows
enfileirados · requisições/s · latência p50/p95/p99 · **espera em fila p95** ·
slots de worker em uso · conexões do pool PostgreSQL · profundidade da DLQ · runs
recuperados · falhas de provider · circuit breakers · erros 5xx · memória do
processo · bloqueios por limite.

### Por que existem dois endpoints de métricas

API, worker e sandbox são **processos distintos**. O Prometheus raspa os três:

```mermaid
flowchart LR
  A["api :8080/metrics"] --> P["Prometheus :9090"]
  W["worker :9101/metrics"] --> P
  S["sandbox :8081/metrics"] --> P
  P --> G["Grafana :3000"]
  A -- OTLP --> OC["otel-collector"] --> T["Tempo"]
  G -- trace_id --> T
```

Antes dessa correção só a API era raspada: tokens, ferramentas e fila processados
pelo worker **não existiam** no Prometheus, e o alvo do sandbox ficava `down`
(404). Agora os três alvos ficam `up`.

Duas armadilhas encontradas no caminho, ambas documentadas em
[bugs.md](bugs.md):

- gauges **globais** aparecem em mais de um processo (api e worker calculam
  `aesa_concurrent_sessions`); painel deve usar `max()`, nunca somar instâncias;
- gauge recalculado só "quando um run termina" envelhece: 291 sessões com zero
  abertas. O worker recalcula ao fim de cada batch.

Verificação real desta página (Prometheus, último ciclo): `runs 30m ≈ 2,8`,
`tokens por etapa` classify 4 · investigate 392 · plan 989 e
`aesa_llm_cache_hits_total` = **4** acertos do cache exato em conversas repetidas.

## AI & FinOps

Tokens de entrada/saída por segundo · tokens por etapa · consumo por modelo · custo
por etapa · chamadas por provider e cache · **cache hit rate** · latência do LLM p95
por modelo · tokens por workflow · rejeições por limite (RPM/TPM/orçamento) · custo
por chamado resolvido · time-to-first-token p95.

O rótulo `stage` (`classify`, `investigate`, `plan`, `compose`) é o que torna o custo
acionável: "o agente é caro" não diz onde mexer; "`plan` consome 284 tokens por run"
diz.

## Como identificar o gargalo

```mermaid
flowchart TD
  A["Latência p95 subiu?"] -->|não| B["Verificar erro 5xx / provider failures"]
  A -->|sim| C{"Espera em fila p95 subiu?"}
  C -->|sim| D{"Slots de worker no limite?"}
  D -->|sim| E["Escalar worker (medido: +27% vazão, -37% p95 com 2 réplicas)"]
  D -->|não| F["Fila crescendo sem worker livre: ver DLQ e runs recuperados"]
  C -->|não| G{"Pool do Postgres no teto?"}
  G -->|sim| H["PgBouncer / reduzir pool por processo"]
  G -->|não| I["Latência do LLM ou do sandbox: ver p95 por modelo e tool calls"]
```

## Gráficos que ainda dependem de infraestrutura

- **CPU e memória por componente**: exige cAdvisor (ou `docker stats` exportado).
  Hoje o dashboard mostra a memória do processo da API (`process_resident_memory_bytes`)
  e isso está declarado no painel.
- **Utilização do Redis**: exige `redis_exporter`.
- Ambos são opcionais e não bloqueiam a leitura de gargalo feita pelas métricas da
  aplicação (fila, slots, pool, latência).

## Alertas

`observability/prometheus/alerts.yml` cobre erro 5xx, fila crescente, orçamento
macio, breaker aberto e DLQ não vazia. O alerta de DLQ é o mais importante: ele
significa que um run falhou mais vezes do que a política de retry permite e precisa
de um humano.
