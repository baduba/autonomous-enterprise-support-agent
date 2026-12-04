# Exercício de resiliência do AESA (resultados medidos)

Este documento registra o que foi **executado de verdade** contra a stack isolada do
AESA (`docker compose` com Redis, PostgreSQL, API, worker, sandbox). Nada aqui é
simulação de papel: os containers foram mortos e reiniciados durante workflows
reais, e o desfecho foi lido da API e do estado do sandbox.

Reprodução:

```bash
python scripts/resilience_drill.py --scenario all
# relatório bruto: docs/resilience-results.json
```

O script só aceita containers cujo nome começa com `aesa-`; qualquer outro nome é
recusado. Ele não reinicia serviços compartilhados, não altera configuração do
host e trabalha com uma sessão por vez (bem abaixo do teto de 50 VUs).

## Como ler a tabela

| Coluna | Significado |
| --- | --- |
| Evidência | o que foi medido, não o que se espera |
| Força | **forte** = oráculo externo ao próprio sistema; **parcial** = só o desfecho do run |

Oráculo externo importa: "o run terminou `completed`" prova pouco, porque o run
pode ter sido recuperado e ter mutado duas vezes. O `restart_count` do serviço no
sandbox é externo ao orquestrador e denuncia mutação duplicada.

## Resultados

| # | Cenário | O que foi feito | Resultado medido | Força |
| --- | --- | --- | --- | --- |
| 1 | Worker morto antes da mutação | `docker stop aesa-worker-1` 2 s após enfileirar; worker reiniciado | run `completed` em 4,2 s após o restart, sem intervenção manual | parcial |
| 2 | Worker morto **depois** da mutação e antes da confirmação | run parado em aprovação, worker morto, aprovação concedida, worker reiniciado | `restart_count` de `payments-api`: 5 → 6, **delta 1** (nenhuma mutação duplicada) | **forte** |
| 5 | Redis reiniciado no meio do workflow | `docker restart aesa-redis-1` durante o run | run `completed`; scripts Lua recarregados via `NOSCRIPT` sem perder orçamento | parcial |
| 6 | PostgreSQL indisponível por 4 s | `docker stop aesa-postgres-1`, espera, `start` | run `completed` após o retorno; nenhuma mutação duplicada | parcial |
| 7 | Disputa pelo mesmo workflow | run mutante com claim atômico + lease/fencing | exatamente **1** passo `execute_tool` (`exactly_once=true`) | **forte** |
| 8 | Reinício após reserva de orçamento | run + leitura de `aesa_budget_reservations` | reservas abertas = 0 ao final (liquidadas, nada preso) | parcial |
| 9 | DLQ | leitura de `aesa_dlq_depth` | profundidade 0 — **não havia item para reprocessar**; ver limitação | fraco |
| 10 | Reconexão SSE | stream interrompida e retomada com `Last-Event-ID` | replay a partir do último id, sem eventos duplicados na reconexão | parcial |

## O que cada cenário ensinou

**2 — matar o worker entre a mutação e a confirmação.** É o cenário que a Fase 3
exigia provar antes de considerar a recuperação segura. A garantia não vem de
"tentar de novo com cuidado": vem de três decisões de projeto.

1. A intenção de execução (`{"tool", "args"}`) é gravada em `run.state` **antes**
   da chamada ao sandbox.
2. A chave de idempotência é derivada de `(run, tool, args)` — não do número da
   tentativa. Um replay produz a mesma chave.
3. Ao retomar, `select_action` **reproduz a intenção persistida** em vez de pedir
   uma nova decisão ao modelo. Sem isso, o modelo poderia escolher outra ação e a
   chave mudaria.

O `restart_count` é o oráculo porque é registrado pelo serviço mutado, não pelo
orquestrador. Delta 1 significa uma execução real, uma vez.

**5 — Redis reiniciado.** Os scripts Lua são carregados por `SCRIPT LOAD` e
chamados por `EVALSHA`. Após um restart, o Redis perde o cache de scripts e
`EVALSHA` falha com `NOSCRIPT`; o cliente recarrega e repete. Sem esse caminho,
todo o controle de orçamento e de concorrência morreria com o Redis.

**7 — disputa pelo mesmo workflow.** O claim é `UPDATE ... WHERE status='queued'
RETURNING id`, então quem chega depois não recebe linha. O lease com fencing é a
segunda barreira: um worker que travou e "voltou" não pode mutar, porque
`assert_lease` é chamado imediatamente antes da ferramenta.

## Limitações (declaradas, não escondidas)

- **Cenário 9 é fraco por construção nesta execução**: não havia run com
  tentativas esgotadas no momento do drill, então a DLQ estava vazia e o cenário
  apenas comprovou que a fila é persistente e observável. Para ter evidência
  forte é preciso provocar três falhas consecutivas no mesmo run (Failure Lab com
  `unavailable` + `AESA_RUN_MAX_ATTEMPTS=3`) e então reprocessar. Ainda **não
  implementado**: endpoint administrativo de reprocessamento com auditoria.
- **Cenário 10 não usa duas réplicas de API**: a stack local roda com uma réplica.
  O teste prova o replay por `Last-Event-ID` (que é a condição necessária para
  reconectar em outra réplica, porque os eventos vivem no Redis, não na memória
  do processo), mas não prova o balanceamento entre réplicas.
- **Cenários 1, 5, 6 e 8 têm evidência parcial**: o desfecho observado é o do
  run. Eles não provam ausência de cobrança duplicada (o custo externo é
  simulado/zero) nem ausência de mutação duplicada em todos os caminhos — só o
  cenário 2 tem oráculo externo.
- O drill usa **provider simulado**. Ele valida a mecânica de recuperação, não o
  comportamento de um LLM real sob falha (que exige gateway pago).

## Próximos passos para fechar as lacunas

1. Endpoint `POST /api/v1/admin/dlq/{run_id}/reprocess` com auditoria, e um teste
   que esgota tentativas de propósito.
2. Subir uma segunda réplica de API na stack local e repetir o cenário 10 medindo
   qual réplica atendeu cada trecho do stream.
3. Repetir 1, 5, 6 e 8 com oráculo de mutação (`restart_count`) e de cobrança.
