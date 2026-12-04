# Fase 5 — encerramento da PoC do AESA

Documento final. Ele responde: **o que foi entregue, o que foi provado, o que ficou
de fora e quais riscos permanecem.**

Classificações: ✅ implementado e validado · 🟡 parcial · ⬜ pendente ·
🔒 bloqueado por autorização externa.

Ambiente publicado: `aesa-web-00008` e `aesa-poc-00007` no Cloud Run `us-east1`.
Versão do código: commit de encerramento da fase 5.

---

## 1. Operations Center (`/ops`)

Novo endpoint `GET /ops/runtime`, com **fonte declarada para cada número** e campo
`unavailable` quando o dado não existe.

| Indicador | Fonte | Situação |
|---|---|---|
| Workers ativos | heartbeat `aesa:worker:*` (90 s) | ✅ medido (1 worker, 8 slots) |
| Capacidade | workers × `AESA_WORKER_CONCURRENCY` | ✅ derivado |
| Profundidade da fila | `count(workflow_runs.status='queued')` | ✅ |
| Espera na fila p50/p95 | `started_at − queued_at` (novas execuções) | ✅ (coluna criada; runs antigos sem amostra) |
| Dead-letter queue | `aesa:dlq` filtrada por tenant | ✅ |
| Circuit breakers | estado do router | ✅ |
| Workflows recuperados | contador `aesa:stats:recovered_runs` publicado pelo worker | ✅ |
| Estado dos componentes | ping Postgres/Redis + heartbeat do worker | ✅ |

O painel mostra também a tabela "Indicador → Fonte" e um aviso vermelho listando o
que está indisponível naquela execução. Nenhum valor é preenchido por inferência.

## 2. Visualização do agente (`/agent`)

O waterfall passou a ser clicável. Cada nó abre um inspetor com: agente
responsável, responsabilidade (resumo), duração, **modelo**, **tokens (in/out)**,
**custo**, decisão de política, ferramentas, trace id e o detalhe sanitizado (sem
prompt, sem raciocínio interno). Tokens e custo vêm de `usage_by_stage`, agregado
por estágio no backend (`GET /runs/{id}`), com o mapa nó → estágio explícito.

Quando o modelo é simulado, o painel marca **"simulado"** — não há como confundir
com inferência real.

## 3. Failure Lab (`/failure-lab`)

Página com 8 cenários (timeout, rate limit, indisponível, lento, resposta inválida,
falha de ferramenta, orçamento, fila saturada). Para cada um: **quem detecta**, **que
mecanismo é acionado** e **resultado esperado**. O botão aplica a falha ao tenant do
administrador (TTL 300 s), e "Executar experimento" dispara um chamado real,
mostrando o fluxo observado nó a nó e a contagem de sinais de degradação.

Isolamento: o perfil de falha vive em `aesa:faults:{tenant}` no Redis, portanto
ninguém afeta outro tenant. No ambiente público o laboratório exige
`AESA_DEMO_MODE` **e** `AESA_DEMO_FAULTS_ENABLED`; sem as duas, responde 403.

## 4. Revisão final de governança

| Item investigado | Achado | Correção |
|---|---|---|
| Comportamento permissivo com Redis de governança fora | leitura falhava e liberava inferência | **fail-closed** por padrão, com métrica `governance_unavailable` |
| Modo de execução × modelo × provedor efetivo | concorrência usava o modo | chave por `router.model_for(context)`; TPM por provedor+modelo |
| TPM global compartilhado entre tenants | só existia teto por tenant | `AESA_LLM_TPM_GLOBAL` reservando chave `global` e liberando a reserva local quando barra |
| Estimativa de tokens | saída fixa em 800 | usa `AESA_LLM_MAX_OUTPUT_TOKENS` |
| Expiração de configuração administrativa | override sem prazo | `governance_override_ttl_seconds` + descarte de configuração vencida |
| Reconciliação após timeout/retry | reserva de TPM ficava presa | `reconcile(-reserved)` no caminho de erro |
| Aplicação efetiva dos campos da interface | `max_calls`/`max_tokens` só eram salvos | passaram a ser lidos em `_enforce_workflow_limits` |

Testes: `tests/unit/test_governance_enforcement.py` (8 casos) e
`tests/unit/test_tpm_window.py` (5 casos). Cada campo configurável tem um teste que
falha sem o enforcement.

## 5. Matriz final de requisitos

| Requisito | Implementação | Evidência | Classificação | Risco residual |
|---|---|---|---|---|
| Portão de acesso antes do login | `apps/web/src/middleware.ts`, `/portao` | 401/307 medidos; bypasses testados | ✅ | credencial compartilhada, não identidade |
| Login e seleção de usuário | `/login` + contas demo | Playwright + curl | ✅ | senha demo pública (dados sintéticos) |
| Chat e execução do agente | `/agent` + SSE | run com 10 nós e eventos | ✅ | — |
| Aprovação humana | `/approvals` | teste de recuperação com aprovação | ✅ | — |
| Governança | `/admin` + API | bloqueio, modelo desabilitado, kill switch | ✅ | UI sem campos de provedor por usuário completos |
| Bloqueio por orçamento | reserva atômica | `aesa_limit_blocks_total{scope="budget"}` | ✅ | demo com custo zero |
| Failure Lab | `/failure-lab` + `/admin/failures` | ativação/limpeza medidas no Cloud Run | ✅ | cenários de infra (worker/fila) não automatizados |
| Operations Center | `/ops` + `/ops/runtime` | runtime com fonte declarada | ✅ | métricas Prometheus não integradas na UI |
| Business Impact | `/impact` | 3 cenários + premissas | ✅ | projeção, não resultado auditado |
| Auditoria | `/governance` + `/audit` | cadeia verificável | ✅ | — |
| Idiomas PT/EN | i18n em todas as páginas | verificado nas páginas | ✅ | textos de conteúdo técnico só em PT |
| Arquitetura de produção | `architecture-options.md` | comparação A/B/C/D | ✅ | não provisionada |
| Validação com Playwright | fluxos principais | ver seção 6 | 🟡 | cobertura não é 100% dos cliques |
| 4.000 sessões | estudo de capacidade | extrapolações rotuladas | 🟡 | **não comprovado** |

## 6. Validação do ambiente publicado

Executado contra o Cloud Run com dados sintéticos:

- portão sem credencial → 307; credencial errada → 401; correta → cookie e `/login` 200;
- `/ops`, `/agent`, `/admin`, `/impact`, `/failure-lab` → 200 com sessão autenticada;
- `GET /ops/runtime` → workers 1, capacidade 8, componentes `up`, `queue_wait`
  indisponível (explicitado);
- API direta sem `X-AESA-Gate` → 401; com o header (via BFF) → 200;
- ativação de `rate_limit` no Failure Lab → estado `active` com TTL;
- limpeza → `active: false`;
- run completo com 10 nós, SSE e auditoria.

Não é possível listar "quantos testes passaram" na UI sem repetir toda a suíte; o
número reportado é o da suíte automatizada: **188 passando, 10 ignorados**.

## 7. Riscos conhecidos

1. **Estado efêmero** — deploy zera banco, auditoria e orçamento consumido.
2. **Redis `allkeys-lru`** — pode expulsar chaves de controle sob pressão.
3. **Postgres com `fsync=off`** — não durável a crash.
4. **Um processo de worker** — sem coordenação distribuída na PoC pública.
5. **`/metrics` e `/readyz` públicos** — decisão consciente para sonda/coleta.
6. **Custo de abuso** — limitado por `max-instances=1`, rate limit e orçamento.
7. **Cold start ~20 s** após 15 min ocioso.
8. **Sem observabilidade coletada** no Cloud Run (Prometheus/Grafana só local).

## 8. O que não fazer a seguir sem autorização

- Escalar réplicas com Postgres/Redis embutidos (quebra a coerência).
- Habilitar `sqladmin`/`redis` no projeto compartilhado.
- Contratar provider pago (muda a natureza de custo e as evidências).
- Rodar benchmarks acima de 50 VUs.
