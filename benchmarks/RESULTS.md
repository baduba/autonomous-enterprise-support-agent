# Resultados dos benchmarks

Todo número abaixo foi produzido pelo comando escrito ao lado. Nada aqui é estimado;
quando uma cifra é projeção, está dito explicitamente.

## Máquina e configuração

| Item | Valor |
|---|---|
| Host | estação Linux, **12 vCPU**, **31 GiB de RAM**, compartilhada |
| Orquestração | Docker Compose (Postgres, Redis, sandbox, api, worker, web, Prometheus, Grafana, Tempo, OTel) |
| API | 1 processo uvicorn, `AESA_RUN_DISPATCH=queue`, 1 container de worker |
| Worker | `AESA_WORKER_CONCURRENCY=8` |
| Pool do banco | `pool_size=10`, `max_overflow=20` por processo |
| LLM | `llm_mode=simulated` — mede a **plataforma**, não o modelo |
| Gerador | k6 no mesmo host (concorre por CPU; teste real usa host separado) |
| Commit | `291b854` (linhas 1–4), fase 3 (linhas 5–10, após otimizações de prompt) |

Reproduzir:

```bash
k6 run -e BASE_URL=http://localhost:8080/api/v1 -e STAGE=10 -e DURATION=2m \
  benchmarks/k6/load_mock_llm.js
```

## Execuções medidas

| # | Modo | Carga | Duração | Iterações | Requisições | Req/s | Erro | p50 | p95 | p99 | Run p95 | Completed | Pausados |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | inline, limite alto | 10 VUs | 2 min | 293 | 1 079 | 9,0 | 0,0% | 11,4 ms | 29,4 ms | 52,1 ms | 1 546 ms | 96,2% | 3,8% |
| 2 | inline, **limite padrão** | 10 VUs | 60 s | 158 | 559 | 9,3 | 14,1% (429) | — | 27,7 ms | 52,2 ms | 1 051 ms | 96,9% | 3,1% |
| 3 | fila, **antes das correções** | 10 VUs | 2 min | 305 | 1 083 | 9,0 | 0,0% | 13,0 ms | 29,0 ms | 45,1 ms | 1 047 ms | 74,8% | 11,5% |
| 4 | fila, **depois das correções** | 10 VUs | 2 min | 286 | 1 084 | 9,0 | 0,0% | 11,6 ms | 32,6 ms | 54,0 ms | 1 544 ms | 94,1% | 5,9% |

- **Iterações** = conversas completas (criar sessão → enviar mensagem → polling até
  estado terminal). **Run p95** inclui a granularidade de 500 ms do poll, então é
  limite superior. **Pausados** = runs parando corretamente em `awaiting_approval`.
- Linhas 1–2: `AESA_RUN_DISPATCH=inline`. Linhas 3–4: `AESA_RUN_DISPATCH=queue`.

## Fase 3 — matriz de carga (até 50 VUs, com aborto automático)

Máquina no momento da execução: 12 vCPU, 15 GiB disponíveis, load average ~4,3
(outros projetos ativos). AESA em ~540 MB de RSS somando todos os containers.
Limitador por principal **elevado** (senão mede-se o guardrail, não a plataforma);
o aborto automático estava armado (`abortOnFail` em erro e p95, mais guarda de fila).

| # | Dimensão medida | Carga | Iterações | Req/s | Erros | p50 | p95 | p99 | Run p95 | Completed | Pausados |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | Sessões autenticadas + workflows | 10 VUs, 90 s | 262 | 9,6 | 0% | 16,3 ms | 40,8 ms | 63,8 ms | 552 ms | 94,3% | 5,7% |
| 6 | Sessões autenticadas + workflows | rampa 25→50, 90 s | 1 287 | 93 | 0% | 12,6 ms | 46,0 ms | 102,7 ms | 4 767 ms | 94,3% | 5,7% |
| 7 | Conexões SSE simultâneas | 50 streams | 50 streams | — | 0% | — | 4 393 ms | — | — | — | — |
| 8 | Throughput com 1 worker | rampa 25→50, 60 s | 1 009 | 103 | 0% | — | 54,0 ms | — | 4 181 ms | 94,3% | 5,7% |
| 9 | Throughput com 2 workers | rampa 25→50, 60 s | 1 285 | 101 | 0% | — | 74,8 ms | — | 2 646 ms | 95,0% | 5,0% |
| 10 | Guardrail (limitador padrão 120/min) | 10 VUs, 90 s | 137 (abortou) | — | 10,3% (429) | 9,0 ms | 32,0 ms | 55,8 ms | 531 ms | 90,2% | 9,8% |

Leituras que a matriz permite fazer (sem extrapolar):

- **Vazão cresce com VUs até 50**: 262 → 1 287 conversas (+391%) com p95 de API
  subindo de 41 ms para 46 ms. A latência de ponta a ponta do workflow (p95) vai de
  0,55 s para 4,8 s: o custo aparece na **espera de fila**, não no processamento.
- **Duas réplicas de worker**: +27% de conversas e **−37% no p95 do run**
  (4 181 → 2 646 ms). Não é linear porque gerador e API disputam o mesmo host — o
  experimento mostra a direção e o limite do ambiente, não uma constante.
- **SSE**: 50 streams simultâneos, zero falha. A duração do stream é a duração do
  run (mediana ~1 s, p95 ~4,4 s), porque o servidor **fecha a conexão no estado
  terminal** — de propósito. Logo "conexões abertas" não é uma métrica de
  capacidade independente aqui; é consequência da duração do workflow.
- **O guardrail é o primeiro teto real**: com o limitador padrão, 10 VUs já abortam
  em 429 depois de 15 s. Ordem de grandeza: 120 req/min por principal comporta ~1
  conversa a cada 3 s por usuário.
- **Aborto automático funcionou** duas vezes (fila acima de 40 no primeiro teste e
  taxa de 429 na linha 10), sem precisar de intervenção manual.

## O que cada execução mediu

1. **Inline com limite alto** — a plataforma: 10 workflows concorrentes sustentaram
   9 req/s e 2,4 workflows/s com zero erro.
2. **Limite padrão (120 req/min por principal)** — o guardrail, não a plataforma, é o
   primeiro teto: 79 de 559 requisições receberam 429 e essas iterações nem começaram.
3. **Fila antes das correções** — esta execução *encontrou* dois defeitos graves:
   worker serial e contenção de auditoria (13,8% dos runs falhando com
   `MissingGreenlet`). Um terceiro (schema drift) apareceu logo antes. Todos em
   [docs/bugs.md](../docs/bugs.md), com teste de regressão.
4. **Fila depois das correções** — 0 falhas de run, 0 erros HTTP, 94,1% concluídos e
   5,9% pausados corretamente para aprovação humana.

## Capacidade comprovada

No teto autorizado de 10 VUs, em 12 vCPU compartilhadas:

- **10 sessões concorrentes**, **~2,4 workflows/s**, **9 req/s**;
- API p95 ≈ 33 ms e p99 ≈ 54 ms enquanto os workflows rodam;
- zero erro HTTP e zero run com falha depois das correções.

## Por que não existe linha de 4.000 VUs

4.000 sessões concorrentes é **meta do briefing, não resultado medido**. A máquina é
compartilhada e o teto autorizado para carga real foi 10 VUs. Publicar um número para
4.000 seria fabricação; em vez disso:

- [docs/scalability.md](../docs/scalability.md) deriva a *forma* da curva a partir do
  custo por run medido e diz o que precisa mudar;
- os limites próximos são estruturais e já identificados:
  1. **serialização da cadeia de auditoria por tenant** (escritor único);
  2. **conexões do Postgres** (30 por processo → exige PgBouncer);
  3. **API de processo único** (escala por réplicas, o que exige mover o buffer SSE
     em processo para o Redis).

## Interpretação para entrevista

- A plataforma não é a fonte de latência: com modelo determinístico o workflow inteiro
  (auth → classificar → política → ferramenta → verificar → auditar) termina em ~1 s.
- O interessante é o que a carga **quebrou** e que as correções são invariantes
  (`UPDATE` guardado, savepoint, advisory lock, reconciliação de schema) com testes —
  não retries e timeouts maiores.
- Manchete honesta: **10 sessões concorrentes comprovadas, 2,4 workflows/s, zero erro
  após as correções**; acima disso é plano documentado, não resultado.
