# 50 perguntas técnicas — respostas ancoradas no código do AESA

Formato de cada item: **resposta curta** (o que eu diria em 20 segundos),
**aprofundamento**, **onde está no código**, **perguntas que puxam**, **erros
comuns** e **alternativas**.

Números citados vêm de [evaluations/RESULTS.md](../../evaluations/RESULTS.md),
[benchmarks/RESULTS.md](../../benchmarks/RESULTS.md) e
[capacity-4000.md](../capacity-4000.md) — com rótulo de medido/estimado.

---

## Engenharia de IA

**1. Como você avalia um agente de suporte sem depender de "parece bom"?**
Resposta: harness determinístico com 84 casos e oráculos objetivos (intenção,
ferramenta, política, execução proibida).
Aprofundamento: cada caso declara a intenção esperada, a ferramenta permitida e se
houve mutação; a nota é pass/fail por oráculo, não por juiz LLM. 12 casos são
adversariais (injeção, escalonamento de privilégio).
Código: `evaluations/runner.py`, `evaluations/cases/`.
Puxa: e o que o oráculo não cobre? → qualidade de texto e casos fora da
distribuição; por isso 24 casos foram rodados em LLM real.
Erro comum: medir média e esconder regressão em caso adversarial.
Alternativa: LLM-as-judge (mais caro e menos reprodutível).

**2. Como você reduz consumo de prompt sem perder qualidade?**
Resposta: −54,2% de caracteres e −26,5% de chamadas com 84/84 de qualidade.
Aprofundamento: compactação de observações, schemas por intenção, early stopping
com evidência declarada e cache exato de classificação.
Código: `services/agent/aesa_agent/prompts.py`, `tools/registry.py`,
`decision_cache.py`.
Puxa: como você sabe que não degradou? → mesmo harness, comparação caso a caso;
kill switch `AESA_PROMPT_OPTIMIZATIONS=0` reproduz o baseline caractere a caractere.
Erro comum: chamar caracteres de tokens.

**3. Quando o agente deve parar de investigar?**
Resposta: quando a evidência é suficiente para decidir e a política já permite.
Aprofundamento: `AESA_MAX_INVESTIGATION_STEPS` limita passos; a suficiência vem de
`retrieve_knowledge` + ferramentas de leitura já executadas.
Código: `orchestrator._step`, `rag/retriever.py`.
Puxa: e se a evidência estiver errada? → o verificador pós-execução
(`verification.py`) checa o resultado antes de fechar.

**4. Como você impede que o modelo autorize uma mutação?**
Resposta: o modelo nunca autoriza; ele propõe, a política decide.
Aprofundamento: `evaluate_policy` produz allow/approve/deny com regras e risco;
`request_approval` exige humano para risco alto; `execute_tool` só roda com
decisão registrada.
Código: `policy/engine.py`, `policy/registry.py`.
Erro comum: colocar a regra no system prompt.

**5. Como você lida com prompt injection vindo de um ticket?**
Resposta: varredura em duas camadas, com dados não confiáveis tratados como dados.
Aprofundamento: mensagem do usuário é autoritativa; tickets/logs são escaneados em
modo "data" (só diretivas ao modelo); a KB não é escaneada porque runbooks
descrevem ataques legitimamente.
Código: `policy/injection.py`, `tests/security/`.

## LangGraph

**6. Por que LangGraph e não uma cadeia linear?**
Resposta: porque recuperação exige estado explícito e retomada de nó.
Aprofundamento: nós recebem estado e devolvem delta; o delta é commitado no
Postgres antes do próximo nó, então um crash não perde progresso.
Código: `workflow/graph.py`, `orchestrator._step`.

**7. Como o estado sobrevive a um restart do worker?**
Resposta: `run.state` é a fonte de verdade e é reescrito a cada passo.
Aprofundamento: `_step` faz merge e commit; o sweeper reenfileira runs presos em
`running` por mais de `AESA_STALE_RUN_SECONDS`.
Código: `orchestrator._step`, `worker.recover_stale_runs`.

**8. Como você evita repetir uma mutação ao recuperar?**
Resposta: intenção persistida antes do efeito + chave idempotente por (run, tool,
args) + replay da intenção.
Aprofundamento: `execution_intent` é gravado antes do sandbox; `select_action`
reproduz a intenção em vez de pedir nova decisão ao modelo (que poderia mudar a
chave). Prova: `restart_count` do sandbox com delta 1.
Código: `orchestrator.execute_tool`, `tools/registry._idempotency_key`.

**9. O que acontece se o worker perder o lease mas continuar vivo?**
Resposta: ele é barrado na hora de mutar, por fencing token.
Aprofundamento: `assert_lease` roda imediatamente antes da ferramenta; o token é
monotônico por run, então o dono antigo vê `is_current == False`.
Código: `distributed.LeaseManager`, `orchestrator.assert_lease`.

**10. Como você testa recuperação sem esperar um crash real?**
Resposta: injeção no executor (mata entre mutação e confirmação) + drill com
containers.
Aprofundamento: `tests/recovery/test_crash_after_mutation.py` usa oráculo externo;
`scripts/resilience_drill.py` mata o container de verdade.

## RAG

**11. Como o RAG é montado?**
Resposta: híbrido lexical + vetorial com embeddings determinísticos.
Aprofundamento: `search.py` faz chunking com overlap, índice lexical BM25-like e
vetor; o retriever funde por score e devolve com `doc_key` para auditoria.
Código: `aesa_core/search.py`, `rag/retriever.py`.

**12. Como você evita que evidência desatualizada entre no prompt?**
Resposta: a evidência é recuperada por run e não é cacheada; só a **classificação**
é cacheada.
Aprofundamento: `decision_cache` restringe `CACHEABLE_STAGES = {"classify"}` e
nunca guarda decisão degradada.
Código: `decision_cache.py`, `router.decide`.

**13. Como sabe que a recuperação foi suficiente?**
Resposta: o retriever devolve `sufficient` com base em cobertura de termos e
número de chunks; o nó registra isso no resumo.

**14. O que acontece se o índice estiver vazio?**
Resposta: o run segue com evidência vazia e tende a escalar; não inventa resposta.
Código: `orchestrator._nodes` (nó `retrieve_knowledge`).

## Tool calling

**15. Como você descreve ferramentas para o modelo sem estourar o prompt?**
Resposta: schemas compactos por intenção, com campos obrigatórios preservados.
Aprofundamento: `tool_schemas(names, compact=True)` remove descrições longas e
mantém tipo/required; o kill switch desliga isso.
Código: `tools/registry.py`.

**16. Como argumentos inválidos são tratados?**
Resposta: validação por Pydantic por ferramenta, com feedback para o modelo e
contagem de tentativa.
Código: `TOOL_ARG_MODELS`, `execute_tool` (branch de erro).

**17. Como você garante idempotência em ferramentas?**
Resposta: chave determinística `sha256(run, tool, args)[:48]`; o sandbox devolve a
resposta original em replay e não incrementa contadores.
Código: `tools/registry._idempotency_key`, `aesa_sandbox/main.py`.

**18. E se a ferramenta falhar depois de mutar?**
Resposta: o resultado é verificado (`verify_action`) e o run registra a
divergência em vez de declarar sucesso.

**19. Como evitar que uma ferramenta de risco rode sem aprovação?**
Resposta: risco vive no registro da ferramenta, não no prompt; a política exige
aprovação e a aprovação é vinculada ao tool+args.
Código: `policy/registry.TOOL_SPECS`, `request_approval`.

**20. Como você lida com ferramenta indisponível?**
Resposta: erro tipado, retry limitado e, se esgotar, DLQ; nunca "sucesso" silencioso.

## Python e AsyncIO

**21. Onde você usou concorrência e onde evitou?**
Resposta: concorrência em I/O (LLM, banco, worker com `gather` + semáforo); nunca
em trecho que muta estado compartilhado sem lock.
Código: `worker.consume_once`, `orchestrator._decide`.

**22. Como você evitou condição de corrida em contadores?**
Resposta: operações atômicas (Lua no Redis) e `asyncio.Lock` no modo memória.
Código: `distributed.RedisBudgetLedger`, `MemoryBudgetLedger`.

**23. O que é `contextvars` aqui?**
Resposta: propagação de `trace_id` e `request_id` sem passar parâmetro por toda a
pilha.
Código: `telemetry.current_trace_id`, `main.request_id_ctx`.

**24. Como você evita bloquear o event loop?**
Resposta: SDK síncrono isolado (CLI provider usa subprocess com timeout), I/O
sempre com `await`.

**25. Qual erro de asyncio te custou mais tempo?**
Resposta: `MissingGreenlet` — tocar atributo lazy fora da sessão depois de um
rollback. Correção: retry dentro de `SAVEPOINT` para não expirar objetos do caller.
Código: `audit.py`, `docs/bugs.md` #17.

## FastAPI

**26. Como você organiza dependências e autorização?**
Resposta: `Depends(get_principal)` + `require_permission("...")` por rota; RBAC
por permissão, não por papel.
Código: `deps.py`, `security.ROLE_PERMISSIONS`.

**27. Como você transmite eventos em tempo real?**
Resposta: SSE com `StreamingResponse`, replay por `Last-Event-ID` e evento final
que fecha o stream.
Código: `routes/runs.py`.

**28. Por que SSE e não WebSocket?**
Resposta: o fluxo é unidirecional (servidor→cliente); SSE reconecta sozinho e
passa por proxies sem upgrade.

**29. Como você evita que o processo morra por métrica?**
Resposta: instrumentação dentro de `contextlib.suppress`; métrica nunca derruba
requisição.

**30. Como você validou o contrato?**
Resposta: OpenAPI gerado e versionado em `packages/contracts/`.

## Redis

**31. Por que Lua e não transação?**
Resposta: porque "checar e incrementar" precisa ser uma seção crítica; `MULTI`
não permite ler o resultado da leitura para decidir a escrita.
Código: `RedisBudgetLedger._RESERVE`.

**32. O que acontece se o Redis reiniciar?**
Resposta: `EVALSHA` falha com `NOSCRIPT`, o cliente recarrega o script e repete.
Testado no drill (`redis-restart`).

**33. Por que `allkeys-lru` é perigoso aqui?**
Resposta: pode expulsar chaves de orçamento/TPM, desligando o controle de custo.
Recomendação: `noeviction`.

**34. Como você faz rate limit distribuído?**
Resposta: ZSET por janela deslizante com remoção atômica por timestamp.

## PostgreSQL

**35. Como você garante que dois workers não peguem o mesmo run?**
Resposta: `UPDATE ... WHERE status='queued' RETURNING id` — claim atômico no MVCC.

**36. Como a auditoria resiste a concorrência?**
Resposta: `pg_advisory_xact_lock(hashtext(tenant))` serializa a cadeia por tenant.

**37. O que você faz com migração de schema?**
Resposta: reconciliação aditiva (adiciona coluna, backfill, set not null) em vez de
Alembic, porque o alvo é SQLite+Postgres em testes.

**38. Como consulta métricas sem varrer tabela?**
Resposta: índices por `tenant_id` e por `status`; agregações com filtro de janela.

**39. Onde o Postgres é gargalo?**
Resposta: pool por processo (10+20) e conexões; PgBouncer acima de ~200 conexões
(estimado).

## Sistemas distribuídos

**40. Como você coordena orçamento entre réplicas?**
Resposta: reserva atômica com quatro tetos (usuário/tenant × dia/mês), ID único,
TTL e reconciliação idempotente.

**41. O que é fencing token e por que ele importa?**
Resposta: contador monotônico que invalida o dono antigo de um lease; sem ele,
"lease" é booleano otimista e o worker travado muta depois de perder a posse.

**42. Como você evita duplicar cobrança?**
Resposta: `settle` idempotente (só liquida o que ainda está no mapa de reservas).

**43. Como trata resposta sem custo informado?**
Resposta: cobra o reservado e marca `unknown_usd`, nunca devolve por padrão.

**44. O que acontece quando a governança está indisponível?**
Resposta: fail-closed por padrão (`AESA_GOVERNANCE_FAIL_CLOSED`), com métrica
`aesa_limit_blocks_total{scope="governance_unavailable"}`.

## Cloud Run

**45. O que não funciona no Cloud Run e por quê?**
Resposta: Postgres/Redis como serviços separados, porque ele só roteia HTTP e não
tem volume persistente. Solução na PoC: tudo no mesmo container.

**46. O workflow continua sem conexão do cliente?**
Resposta: sim — medido: run concluiu com 10 nós após 90 s sem nenhuma requisição.
Ressalva: CPU é throttled entre requisições, então o tempo exato não foi medido.

## Kubernetes

**47. Quando você migraria para K8s?**
Resposta: múltiplos hosts, KEDA por profundidade de fila, isolamento por tenant,
rollout canário. Custo estimado US$ 250–600/mês contra US$ 90–170 do Cloud Run com
serviços gerenciados.

## Segurança

**48. Como o portão de acesso funciona?**
Resposta: middleware exige cookie HMAC (12h); `/portao` valida credencial e emite
o cookie; a API só aceita requisições com `X-AESA-Gate` injetado pelo BFF.

**49. Quais bypasses você testou?**
Resposta: `/login` direto, `x-middleware-subrequest` (CVE-2025-29927), requisição
RSC, cookie forjado/expirado, `next=//evil.com` e chamada direta na API.

## Observabilidade, SRE e FinOps

**50. Como você sabe onde está o gargalo?**
Resposta: sintoma → componente. p95 alto com CPU baixa = pool/lock; fila crescendo =
workers; 429 = rate limit por principal; run lento sem CPU = latência do provedor.
Painéis em `observability/grafana`, runtime em `GET /ops/runtime`.

**51. O que é medido e o que é projetado no Business Impact?**
Resposta: medido = runs, resolução autônoma, P95, tokens; projetado = horas
economizadas e ROI. Com provider simulado o custo por chamado é **estimado** por
tokens medidos × preço assumido, com rótulo.

**52. Como você evita que métrica minta?**
Resposta: gauge global com `max()` em vez de soma entre réplicas; métrica só conta
como pronta se aparece com dado real; `unavailable` explícito no `/ops`.
