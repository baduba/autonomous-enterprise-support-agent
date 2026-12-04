# Escalabilidade

Este documento separa três coisas que costumam ser confundidas: o que foi
**medido**, o que os números **implicam** e o que precisa **mudar** antes do alvo de
4.000 sessões concorrentes.

## 1. Linha de base medida

| Métrica | Medido com 10 VUs | Observação |
|---|---|---|
| Workflows concorrentes | 10 | `AESA_RUN_DISPATCH=queue`, 1 worker, `AESA_WORKER_CONCURRENCY=8` |
| Workflows concluídos/s | ~2,4 | 286 conversas em 120 s |
| Requisições HTTP/s | ~9,0 | 1 sessão + 1 mensagem + ~3 polls por conversa |
| Latência da API p95 / p99 | 33 ms / 54 ms | caminho de leitura com workflows rodando |
| Latência do run p95 | ~1,5 s | provider simulado, inclui granularidade de 500 ms do poll |
| Taxa de erro | 0% | depois das três correções em [bugs.md](bugs.md) |
| Runs com falha | 0 de 286 | 5,9% pausaram corretamente para aprovação |

Máquina: 12 vCPU compartilhadas, 31 GiB de RAM, gerador de carga no mesmo host.
Um teste real usa gerador dedicado e host ocioso, então isto é piso, não teto.

Comando: `k6 run -e STAGE=10 -e DURATION=2m benchmarks/k6/load_mock_llm.js`.
Detalhes e as quatro execuções em [benchmarks/RESULTS.md](../benchmarks/RESULTS.md).

## 2. Custo por unidade

| Recurso | Por run concorrente | Base |
|---|---|---|
| Memória do workflow | ~10–25 MB | grafo de 12 estados, um checkpoint, um cliente de sandbox |
| Conexões de banco | 1 ativa + sessões curtas auxiliares | pool 10 + 20 overflow **por processo** |
| Escritas de auditoria | 3–6 por run | cadeia append-only, serializada por tenant |
| Redis | 1 stream + buffer de 500 eventos | buffer hoje em processo |
| Chamadas ao sandbox | 2–5 por run | diagnóstico + mutação + leitura de verificação |

## 3. O que o alvo implica

4.000 sessões concorrentes ≈ 4.000 workflows em voo. Com um modelo real a 3–8 s por
decisão e 3 decisões por run:

- 4.000 × 50 MB (contexto maior, estado maior) ≈ **200 GB de RAM**, viável com
  20–40 pods de worker com 8 slots cada;
- o gargalo **não é CPU**: é a cadeia de auditoria (escritor único por tenant) e o
  orçamento de conexões do banco.

## 4. Gargalos estruturais, na ordem em que aparecem

1. **Serialização da cadeia de auditoria por tenant.** A cadeia precisa ser sem
   lacunas e encadeada por hash, então os appends de um tenant são serializados
   (advisory lock no Postgres; lock em processo no SQLite). Em ~10³ appends/s por
   tenant isso vira teto. *Correção:* particionar a cadeia (tenant + período) e
   manter um verificador que percorre as partições em ordem.
2. **Conexões do Postgres.** 30 por processo × N réplicas precisa caber em
   `max_connections`. *Correção:* PgBouncer em transaction pooling.
3. **Buffer SSE em processo.** Replay só funciona se o mesmo processo atender a
   reconexão. *Correção:* mover para Redis streams atrás da interface `EventBus`.
4. **Réplica única de worker.** A vazão escala linearmente com réplicas porque o
   claim é `UPDATE ... RETURNING` atômico — já comprovado pelo teste de claim.
5. **Rate limiter em processo.** Com N réplicas o limite por principal vira N × 120.
   *Correção:* contadores no Redis.

## 5. Caminho de escala

```mermaid
flowchart TB
  LB["balanceador L7"]
  subgraph api["réplicas api xN"]
    A1[api]
    A2[api]
  end
  subgraph work["réplicas worker xM"]
    K1["worker (8 slots)"]
    K2["worker (8 slots)"]
  end
  PG[("Postgres primário")]
  PGB["PgBouncer"]
  RD[("Redis: fila + SSE + rate limit")]
  SB["sandbox (stateful)"]
  T["Tempo / Prometheus"]
  LB --> A1
  LB --> A2
  A1 --> PGB --> PG
  A2 --> PGB
  A1 --> RD
  K1 --> RD
  K2 --> RD
  K1 --> PGB
  K2 --> PGB
  K1 --> SB
  K2 --> SB
  A1 --> T
  K1 --> T
```

Todo estrato é stateless exceto Postgres, Redis e sandbox — escalar é adicionar
réplicas, **depois** dos quatro itens acima.

## 6. Observabilidade distribuída

```mermaid
flowchart LR
  A["api / worker"] -- OTLP --> OC["otel-collector"]
  OC -- traces --> T["Tempo"]
  OC -- métricas --> P["Prometheus"]
  P --> G["Grafana"]
  A -- "/metrics" --> P
  G -- "trace_id" --> T
```

O `trace_id` fica na run **e** no incidente, para o engenheiro sair do ticket para o
trace exato.

## 7. O que não é afirmado

- Nenhum número para 4.000 VUs: a máquina é compartilhada e o teto autorizado foi 10.
- Nenhuma política de autoscaling: as métricas existem (`aesa_queue_depth`,
  `aesa_worker_active_runs`, `aesa_concurrent_sessions`), mas política sem linha de
  base de produção é chute.
