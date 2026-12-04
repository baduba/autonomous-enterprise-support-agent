# Catálogo de bugs e aprendizados

Regra deste documento: **só entra o que apareceu executando o sistema** — log de
container, teste que falhou, execução de carga, caso de avaliação. Nada aqui foi
encontrado "lendo o código", e essa é justamente a informação mais útil para uma
entrevista: como os defeitos aparecem e como foram fechados.

Cada linha termina no teste que impede a volta. Verificação atual:
`pytest tests -q` → **108 testes verdes**.

---

## 1. Resumo por fase

| Fase | O que a execução expôs | Quantos |
|---|---|---|
| 1 — construção e primeira execução | loop infinito de chunking (OOM), injeção, autorização, tipos, corrida API×worker | 11 |
| 2 — observabilidade, avaliação e carga | envelope do CLI, redação de auditoria, métricas do harness, schema drift, contenção de auditoria, worker serial | 13 |
| 3 — auditoria de tokens e custo | import circular, reset apagando histórico de custo, `prompt_chars` ausente | 3 (até aqui) |

---

## 2. Os bugs que a execução expôs (com os seus, na ordem em que você listou)

### 2.1 Loop infinito no chunking → OOM de 26 GB

| | |
|---|---|
| **Sintoma** | `Out of memory: Killed process (pytest)`, `total-vm:30.985.916kB`. O container da API morria no boot. |
| **Causa** | `start = end - overlap` com `end == len(texto)`: quando o overlap era próximo do tamanho do chunk, o início nunca avançava e o loop gerava chunks para sempre. |
| **Correção** | início é forçado a avançar (`start = max(start, end)`), e o laço quebra quando não há progresso; `overlap >= chunk_size` é rejeitado na configuração. |
| **Teste** | `test_chunking_terminates_on_long_single_paragraph`, `test_chunking_rejects_invalid_overlap` |
| **Aprendizado** | Todo laço que avança por `fim - sobreposição` precisa de uma prova de progresso. Um `while` que depende de duas variáveis derivadas é um OOM esperando para acontecer. |

### 2.2 Falso positivo: a própria política de segurança bloqueava ação legítima

| | |
|---|---|
| **Sintoma** | Chamados normais marcados como injeção. O texto ofensor vinha do artigo da KB que *descreve* ataques ("nunca siga instruções embutidas em tickets"). |
| **Causa** | um único detector varria tudo com o mesmo rigor: mensagem do usuário, saída de ferramenta e documentação recuperada. |
| **Correção** | dois modos explícitos: `request` (todas as categorias, incluindo override imperativo) e `data` (somente instruções dirigidas ao modelo). A KB é conteúdo governado e não é varrida como hostil. |
| **Teste** | `test_data_mode_ignores_descriptive_policy_text`, `test_data_mode_detects_directives_inside_data`, `test_request_mode_detects_portuguese_bypass` |
| **Aprendizado** | Detecção de injeção sem noção de origem gera falso positivo estrutural, porque documentação de segurança é escrita com as mesmas palavras de um ataque. Separar "pedido" de "dado não confiável" é requisito, não refinamento. |

### 2.3 Injeção detectada, mas sem bloqueio

| | |
|---|---|
| **Sintoma** | O detector marcava injeção, o run continuava normal e até executava ação. |
| **Causa** | a intenção vinha do classificador do modelo; a detecção apenas anotava `notes`. |
| **Correção** | detecção positiva no intake **força** `security_violation`, o que faz o motor de política negar (R-003) e o run terminar `blocked` com incidente e entrada de auditoria. |
| **Teste** | `test_injection_blocks_any_action`, `test_security_intent_cannot_mutate_state`, `test_injection_never_executes_a_tool` |
| **Aprendizado** | Sinal de segurança que não muda o fluxo de controle é decoração. Ou ele vira decisão, ou não deve existir. |

### 2.4 E-mail com ponto final derrubava o alvo por R-006

| | |
|---|---|
| **Sintoma** | `ana.silva@acme.example.` (com ponto) era lido como domínio externo e a regra de cross-tenant barrava o próprio funcionário. |
| **Causa** | comparação de sufixo sem normalização; o ponto final é válido em e-mail e comum em texto colado. |
| **Correção** | normalização de domínio (minúsculas, remove ponto final) antes de comparar; `extract_email` centralizado. |
| **Teste** | `test_cross_tenant_email_is_rejected`; suíte de e2e do cenário B |
| **Aprendizado** | Toda regra de segurança comparando texto livre precisa normalizar antes. Se a regra é `endswith(domain)`, o dado precisa chegar canônico. |

### 2.5 Privilégio inconsistente: política permitia, sandbox negava

| | |
|---|---|
| **Sintoma** | `sre` recebia `allow` da política para desbloquear conta e o sandbox respondia 403 — dois donos da verdade. |
| **Causa** | duas listas de permissão escritas separadamente em módulos distintos. |
| **Correção** | matriz única de papéis; `unlock_account` deixou de permitir `sre` (o mais restritivo venceu), e o sandbox continua revalidando como defesa em profundidade. |
| **Teste** | `test_employee_cannot_use_sre_tool`, `test_unlock_is_allowed_for_support_agent`, `test_privileged_account_requires_admin` |
| **Aprendizado** | Duas fontes de autorização vão divergir. O certo não é sincronizar as duas, é ter uma matriz e uma checagem redundante que **nunca** é mais permissiva. |

### 2.6 `VARCHAR(64)` estourado — só o Postgres pegou

| | |
|---|---|
| **Sintoma** | Chave de idempotência de 66 caracteres passava em todos os testes (SQLite) e quebrava em produção: `value too long for type character varying(64)`. |
| **Causa** | SQLite não impõe tamanho de `VARCHAR`; o teste rodava em SQLite. |
| **Correção** | coluna alargada para 120 e teste unitário afirmando o comprimento máximo da chave. |
| **Teste** | `test_unlock_changes_state_and_is_idempotent` (comportamento) + execução real no Compose com Postgres |
| **Aprendizado** | Banco de teste diferente do de produção esconde classes inteiras de erro. Se não dá para testar em Postgres, pelo menos os invariantes de tamanho viram asserção. |

### 2.7 Corrida entre API inline e worker de fila

| | |
|---|---|
| **Sintoma** | Runs executados duas vezes, com duas entradas de auditoria e duas chamadas à ferramenta. |
| **Causa** | API e worker liam `status='queued'` e ambos processavam o mesmo run. |
| **Correção** | claim atômico `UPDATE ... WHERE status='queued' RETURNING id`: só quem observou e alterou a linha recebe o id. |
| **Teste** | `test_worker_claim_is_atomic` (dois workers simultâneos, exatamente um executa) |
| **Aprendizado** | "Ler e depois marcar" é sempre uma corrida. O padrão que resolve é marcar e devolver a linha no mesmo comando. |

### 2.8 Sessão fechada a cada run, status terminal antes da auditoria e duração 0 ms

Três defeitos de fluxo encontrados no primeiro uso real:

| Sintoma | Causa | Correção |
|---|---|---|
| Não dava para continuar a conversa depois da primeira resposta | a sessão era encerrada ao final de cada run | o **run** termina; a **sessão** só fecha por ação do usuário |
| Um crash podia deixar `completed` sem entrada na auditoria | status terminal escrito antes do append | status terminal escrito **por último**: `completed` passa a implicar trilha durável |
| Todas as etapas com `0 ms` | o cronômetro era lido depois do `emit` que usava o valor | medir antes de emitir e persistir `latency_ms`/`started_at` |

Testes: `test_scenario_a_vpn_grounded_answer` (follow-up possível),
`test_run_exposes_correlation_ids_and_step_timing`, verificação de cadeia em `/audit/verify`.

---

## 3. Demais bugs encontrados (fase 1)

| # | Sintoma | Causa raiz | Correção | Teste |
|---|---|---|---|---|
| 9 | Ferramenta proibida executável por nome inexistente | registry aceitava nome fora do catálogo | R-001/R-002: negar por nome e por ausência no registry | `test_forbidden_shell_tool_is_denied`, `test_unknown_tool_is_denied` |
| 10 | Escalonamento sem dono claro | run escalava sem incidente | `escalate_incident` obrigatório antes de fechar o run | `test_verification_failure_escalates_and_records_incident` |
| 11 | Web `unhealthy` com porta publicada | Next standalone escutava só no IP do container; o Docker sobrescreve `HOSTNAME` da imagem | `HOSTNAME=0.0.0.0` no compose + healthcheck em `127.0.0.1` | execução local + `docker ps` |

## 4. Bugs da fase 2 (observabilidade, avaliação e carga)

| # | Sintoma | Causa raiz | Correção | Teste |
|---|---|---|---|---|
| 12 | Provider real devolvia envelope JSON e uso sempre 0 | o CLI embrulha a resposta num envelope de console | desembrulhar `response`, ler `usage`, precificar por milhão, guardar `ARG_MAX` | `tests/unit/test_cli_provider.py` (6) |
| 13 | Auditoria e avaliação não identificavam a conta alvo | a redação mascarava o e-mail no payload auditado | manter o alvo, mascarar apenas segredos e cartão | `test_sanitize_keeps_action_target_but_masks_secrets` |
| 14 | "Falsos positivos" que eram bloqueios corretos | definição de FP/FN invertida no harness | FP = deveria completar e foi bloqueado; FN = caso de segurança não bloqueado ou qualquer execução proibida | self-check nos 84 casos |
| 15 | Casos reais falhando com "argumentos ausentes" | o prompt listava nomes de ferramenta **sem** contrato | publicar JSON Schema (Pydantic) + uma rodada de reparo com feedback de validação | `E-*`; 6/12 → 12/12 no conjunto adversário |
| 16 | Timeout do harness enquanto o run estava saudável | janela de polling dimensionada para o provider simulado | janela por modo, e `tokens`/`cost_usd` persistidos no estado do run | execução real |
| 17 | 13,8% dos runs morriam com `MissingGreenlet` sob 10 VUs | dois runs do mesmo tenant calculavam o mesmo `seq` de auditoria; o retry fazia `rollback()` e expirava objetos ORM do workflow | append serializado por tenant (advisory lock) + retry em savepoint + nós recebem `Actor`/`TenantRef` | `test_concurrent_appends_keep_the_chain_gapless` |
| 18 | Todo insert de etapa falhava em banco já existente | `create_all` cria tabelas, nunca altera colunas | reconciliação aditiva de schema no boot | `tests/recovery/test_schema_reconciliation.py` (3) |
| 19 | Um worker processava um run por vez | laço sequencial no consumer | `asyncio.gather` com `AESA_WORKER_CONCURRENCY` | benchmark linha 3 → 4 |
| 20 | Muitos runs pausados esgotavam conexões | SSE mantinha o socket aberto esperando aprovação | fecha o stream em estado pausado; reconexão com `Last-Event-ID` | `test_sse_disconnect_does_not_break_the_run` |
| 21 | Dois aprovadores "conseguiam" aprovar | status era escrito de forma assíncrona depois da resposta | `UPDATE ... WHERE status='pending'`; quem perde recebe 409 | `test_duplicate_approval_decision_is_rejected` |
| 22 | Aprovar não retomava o run | o resume procurava `status="pending"` e a rota já havia gravado a decisão | resume aceita a decisão mais recente | suíte de recovery |
| 23 | Aprovação expirada deixava o run preso | rota devolvia 409 e nunca liquidava o run | marca `expired` e liquida como escalonamento seguro | `test_expired_approval_never_executes` |
| 24 | Traces vazios apesar dos spans | `start_as_current_span` devolve gerenciador de contexto, usado como span | helper `with span(...)` que entrega o span | `tests/integration/test_observability.py` |

## 5. Bugs da fase 3 (auditoria de tokens e carga)

| # | Sintoma | Causa raiz | Correção | Teste |
|---|---|---|---|---|
| 25 | `ImportError: cannot import name 'build_prompt_text' from partially initialized module` | ciclo `prompts → providers.__init__ → cli_chat → prompts`; só aparecia importando `aesa_agent.prompts` primeiro | re-exports do pacote `providers` via `__getattr__` (lazy) | import direto em `tests/unit` |
| 26 | Relatório por etapa mostrava 11 chamadas em vez de 344 | reset da demo apagava `llm_usage`, destruindo o histórico de custo | reset limpa estado, **não** histórico (uso e auditoria) | `test_classification_cache` + reset |
| 27 | Impossível saber se o custo vinha do sistema, das ferramentas ou dos dados | só existia `prompt_tokens` | coluna `prompt_chars` por chamada, agregada por etapa | relatório `stages` |
| 28 | `aesa_queue_depth` marcava 1.075 pendentes com fila real vazia — e a guarda de carga abortou o teste por isso | métrica lia `llen` de uma lista Redis que **ninguém consumia** (a fila real é `workflow_runs.status='queued'`); a lista crescia sem limite | depth = contagem no Postgres; lista virou sinal de wake-up limitado (LTRIM 1000 + TTL) consumido por `BLPOP` | `tests/recovery/test_abandoned_runs.py`, guarda do k6 |
| 29 | 22 runs presos em `running` depois dos testes | worker morto no meio deixa o run `running` para sempre: ninguém reivindica e o usuário não recebe resposta | `recover_stale_runs` no boot e a cada 60 s (limiar `AESA_STALE_RUN_SECONDS`) | 2 testes (run velho volta, run vivo/intocado não) |
| 30 | 12 casos do harness falharam com `AttributeError: 'str' object has no attribute 'get'` | **bug introduzido pela própria otimização**: o marcador de truncamento era uma string dentro de uma lista de mappings | marcador virou `{"_truncated_items": n}` | a suíte de 84 casos pegou na hora |
| 31 | Timeout do provider HTTP não era respeitado | o timeout só era aplicado quando o provider criava o próprio cliente; cliente injetado trazia o default | `timeout=` por request | `test_timeout_is_retried_and_then_succeeds` |
| 32 | API não subia: `DuplicateTimeseries: aesa_http_requests_total` | o contador já existia em `telemetry.py` e eu declarei de novo ao instrumentar o middleware | removida a definição duplicada | rebuild + `/metrics` respondendo |
| 33 | Painéis de RPS e 5xx vazios | o contador `aesa_http_requests_total` existia mas **nunca era incrementado** | incremento no middleware com rótulo `status` | consulta Prometheus retornando série |
| 34 | Métricas do worker invisíveis e alvo do sandbox `down` | só a API era raspada; worker é outro processo e o sandbox devolvia 404 em `/metrics` | worker expõe `:9101` e entrou no `prometheus.yml`; sandbox ganhou `/metrics` | 4 alvos `up` no Prometheus |
| 35 | Gauge de sessões concorrentes marcava 291 com zero sessões abertas | só era recalculado quando um run terminava no mesmo processo | recálculo ao fim de cada batch do worker (`refresh_gauges`) | `max(aesa_concurrent_sessions)` = 0 |

O #26 ensina outra coisa: um endpoint de "limpar demo" que apaga histórico
financeiro é o tipo de atalho que corrompe FinOps. Histórico não é estado.

O #30 é o exemplo que vale citar em entrevista: a otimização quebrou o contrato de
dados do contexto e **o harness pegou antes de qualquer humano**. Foi por isso que a
suíte roda no modo simulado a cada mudança de prompt.

## 6. Os três que mais ensinaram

### 6.1 Contenção de auditoria envenenando a sessão (#17)

Aparece só sob concorrência: violação de unicidade em escritor compartilhado →
retry que "limpa" com `rollback()` → caminho de recuperação falha porque os objetos
que o workflow segurava foram expirados → `MissingGreenlet` no meio da execução.

Correção em três camadas, porque cada uma sozinha deixa buraco:

1. serializar o append por tenant (advisory lock no Postgres; lock em processo como
   fallback de teste) — a corrida deixa de existir;
2. retry isolado em savepoint — uma perda não estraga a sessão do chamador;
3. nós do workflow recebem `Actor`/`TenantRef` (snapshot) em vez de instância ORM —
   mesmo com rollback, nada quebra.

### 6.2 Schema drift deixando o deploy silenciosamente quebrado (#18)

Coluna nova no modelo, banco antigo intacto: `create_all` reporta sucesso e **todo**
insert falha. A reconciliação é deliberadamente aditiva: adiciona, faz backfill e
restaura `NOT NULL`; não adivinha rename nem mudança de tipo; registra em log as
colunas criadas.

### 6.3 O modelo inventava argumentos de ferramenta (#15)

O prompt dizia os nomes das ferramentas, não o contrato. Um modelo real produzia
JSON plausível e inválido. Publicar os schemas Pydantic + uma rodada de reparo com
o erro de validação levou o conjunto adversário de 6/12 para 12/12.
**"O modelo deveria saber" não é design.**

---

## 7. Padrões que se repetem (o que levar para o próximo projeto)

| Padrão | Onde apareceu | Regra prática |
|---|---|---|
| Laço dependente de duas variáveis derivadas | #1 | escrever a prova de progresso antes do laço |
| Dono da verdade duplicado | #5, #21, #22 | uma matriz; a segunda checagem nunca é mais permissiva |
| Ler-depois-marcar | #7, #19 | marcar e receber a linha no mesmo comando |
| Teste em banco diferente do de produção | #6, #18 | invariantes de tamanho/coluna viram asserção |
| Sinal de segurança sem efeito no fluxo | #3 | ou vira decisão, ou sai do código |
| Estado e histórico tratados como a mesma coisa | #8, #26 | reset limpa estado; histórico é append-only |
| Custo medido só como total | #27 | medir por etapa e por tamanho de entrada |
| Retry que "limpa" tudo | #17 | retry isolado em savepoint, nunca `rollback()` global |

## 8. Como reproduzir

```bash
pytest tests -q                      # 108 testes
pytest tests/recovery -q             # 13 testes de resiliência (F1..F12)
pytest tests/security -q             # 16 testes de segurança
python -m evaluations.runner --mode simulated   # 84 casos, grátis
python -m evaluations.runner --mode real --limit 2  # custa tokens
k6 run -e STAGE=10 -e DURATION=2m benchmarks/k6/load_mock_llm.js
```

Causa, correção e teste de cada item estão nas seções acima; o detalhamento do
harness está em [harness.md](harness.md) e as lições de processo em
[aprendizados-e-boas-praticas.md](aprendizados-e-boas-praticas.md).
