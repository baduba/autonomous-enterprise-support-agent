# Perguntas de entrevista — respondidas com o código do AESA

Formato: a pergunta, a resposta curta que eu daria, e **onde isso está no código**.
Se eu não souber um número, digo que não sei.

---

### 1. "Como você garante que o agente não faça uma mutação duas vezes?"

Três peças, nesta ordem:

1. A intenção (`tool` + `args`) é persistida em `run.state` **antes** da chamada ao
   sandbox — `orchestrator.execute_tool`.
2. A chave de idempotência é `sha256(run, tool, args)`, calculada dos dados, não do
   número da tentativa — `tools/registry.py::_idempotency_key`. O sandbox devolve a
   resposta original em replay e **não** incrementa o contador do serviço.
3. Ao retomar, `select_action` **reproduz a intenção persistida** em vez de pedir
   nova decisão ao modelo (`detail.replayed=true`).

Prova: `tests/recovery/test_crash_after_mutation.py` mata o processo exatamente
entre a mutação e a confirmação e verifica o `restart_count` do serviço no sandbox.

---

### 2. "E se duas réplicas executarem o mesmo workflow ao mesmo tempo?"

Dois mecanismos independentes:

- **Claim atômico** no Postgres: `UPDATE workflow_runs SET status='running' WHERE
  id IN (...) AND status='queued' RETURNING id`. Quem chega depois não recebe linha
  — `services/worker/aesa_worker/main.py`.
- **Lease com fencing token**: o token é monotônico por run; `assert_lease` roda
  imediatamente antes da mutação e aborta se outro worker já assumiu
  (`distributed.py::LeaseManager`).

Prova: `test_lease_fences_the_previous_owner_across_replicas` (Redis real, duas
instâncias) e o cenário 7 do drill (`exactly_once=true`).

---

### 3. "Como o orçamento não estoura com várias réplicas?"

Porque "checar" e "reservar" são a **mesma** operação: um script Lua que lê os
quatro contadores (usuário/tenant × dia/mês), compara com os tetos e incrementa na
mesma seção crítica (`RedisBudgetLedger._RESERVE`). A alternativa — `GET` e depois
`INCRBYFLOAT` — permite que duas réplicas vejam o mesmo total abaixo do teto.

Prova: 10 reservas de 0,1 contra teto de 0,5 disparadas por duas réplicas
resultam em exatamente 5 aprovações.

Detalhe que eu errei e corrigi: o TTL dos contadores estava amarrado ao TTL da
reserva, então o orçamento mensal expirava horas depois do primeiro uso. Contador
usa TTL do bucket (40 dias).

---

### 4. "O que acontece se o worker morrer com uma reserva aberta?"

A reserva tem ID, prazo e é varrida por `sweep_expired()`. O valor **não volta
como se nada tivesse acontecido**: é cobrado como **custo desconhecido**
(`unknown_usd`). Racional: pode ter havido cobrança no provedor; devolver orçamento
sem evidência é a decisão otimista errada para FinOps.

Prova: `test_abandoned_reservation_is_swept_by_another_replica`.

---

### 5. "Como você prova que a otimização de prompt não degradou a qualidade?"

Rodando os **mesmos 84 casos** antes e depois, com o mesmo provider determinístico,
e comparando caso a caso — não a média. Resultado: −54,2% de caracteres e −26,5% de
chamadas com 84/84. O kill switch `AESA_PROMPT_OPTIMIZATIONS=0` reproduz o prompt
antigo caractere por caractere (verificado: 2.556.845 chars, idêntico).

O que eu **não** afirmo: economia de tokens. Medi que os tokens cobrados pelo
console não são função do tamanho do prompt (1.998 chars → 14.284 tokens; 21.498 →
6.516). Sem isso, chamar caracteres de tokens seria inventar.

---

### 6. "Como você sabe que o cache de classificação não vaza entre usuários?"

A chave inclui tenant, papel, locale, **modelo efetivo** e `PROMPT_VERSION`
(`decision_cache.py`). Decisão degradada nunca é cacheada — senão um outage de 30
segundos contaminaria o cache por 15 minutos.

Prova: `tests/integration/test_classification_cache.py` e o teste de
`route.degraded`.

---

### 7. "Qual o gargalo quando a aplicação degrada?"

Depende do sintoma, e o dashboard existe para isso:

| Sintoma | Primeiro suspeito | Onde olhar |
| --- | --- | --- |
| p95 sobe, CPU baixa | pool do banco, lock | `aesa_db_pool_in_use`, `pg_stat_activity` |
| p95 sobe, CPU alta | JSON/serialização, worker | CPU por container (cAdvisor) |
| fila cresce estável | workers insuficientes | `aesa_queue_depth`, `aesa_worker_active` |
| 429 em massa | rate limit por principal | `aesa_rate_limited_total` |
| run lento sem CPU | latência do provedor | `aesa_llm_latency`, `provider_failures` |

Medido: com 1 worker o run p95 era 4,2 s; com 2, 2,6 s. O ganho é sublinear porque
o gargalo muda de lugar — não porque "escala linearmente".

---

### 8. "Por que não usar Kubernetes?"

Porque o problema que eu tinha era isolamento em máquina compartilhada, não
orquestração multi-host. Compose com rede própria e portas remapeadas resolveu com
10 serviços. K8s entraria quando houvesse múltiplos hosts, auto-scaling e deploy
contínuo — e aí a conversa muda de "roda" para "opera".

---

### 9. "Como você lidou com prompt injection?"

Duas camadas: varredura autoritativa da mensagem do usuário e varredura de **dados
não confiáveis** (tickets, logs) em modo "data", que só casa diretivas dirigidas ao
modelo. A base de conhecimento é intencionalmente **não** varrida: runbooks de
segurança descrevem ataques legitimamente. E a decisão de mutar nunca depende do
modelo — passa pelo motor de política.

Prova: `tests/security/`, 12 casos adversariais no harness.

---

### 10. "O que você faria diferente?"

1. Não teria escrito a documentação de escalabilidade antes de medir — duas
   afirmações minhas estavam erradas (4.000 sessões ≠ 4.000 workflows; "20–40 pods"
   era conta inventada).
2. Teria separado, desde o começo, "custo medido" de "custo projetado"; hoje isso
   está explícito em todo painel, mas foi retrabalho.
3. Teria instrumentado o worker no mesmo commit da API — descobri métricas vazias
   porque só a API expunha `/metrics`.

---

### 11. "Como você testa falha de infraestrutura?"

Com processo de verdade: `scripts/resilience_drill.py` mata container de worker,
reinicia Redis no meio do run, derruba o Postgres por 4 s e lê o desfecho de fora.
O oráculo do cenário crítico é o `restart_count` do serviço mutado — externo ao
orquestrador, então ele não pode "achar" que deu certo.

Limitação que eu declaro: 4 dos 8 cenários têm evidência parcial (só o desfecho do
run), e o cenário de DLQ não tinha item para reprocessar.

---

### 12. "Quanto custa por chamado?"

Não sei com precisão, e digo isso. O que existe: tarifas configuradas, consumo
contabilizado e um painel que separa **custo medido** (quando o provedor devolve
`usage`) de **custo desconhecido** (quando não devolve). A projeção de economia
operacional está marcada como projeção no dashboard executivo.

---

### 13. "Mostre um bug que te ensinou algo."

O bug #36: os contadores de orçamento no Redis tinham `EXPIRE` igual ao TTL da
reserva. Funcionava nos testes (TTL 0 → `EXPIRE 0` **apaga a chave** e o teste
"passava" sem gravar nada) e teria zerado o orçamento mensal em produção depois de
algumas horas. Aprendizado: TTL de dado derivado e TTL de dado de controle não são
a mesma coisa, e teste com TTL zero esconde isso.

Outro: `aesa_http_requests_total` existia e nunca era incrementada — painel vazio
por dias. Métrica declarada não é métrica funcionando.
