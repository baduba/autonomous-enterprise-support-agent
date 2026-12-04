# FinOps

Custo é parte do desenho, não um painel colado no fim: cada chamada ao modelo é
atribuída, cada run informa seus tokens e seu custo, e a plataforma se recusa a
gastar sem limite.

## 1. O que é atribuído

| Dimensão | Campo | Onde aparece |
|---|---|---|
| Tenant | `llm_usage.tenant_id` | `/finops/summary`, Grafana |
| Usuário | `llm_usage.user_id` | gasto por usuário vs orçamento mensal |
| Sessão | `llm_usage.session_id` | quota de tokens por sessão |
| Run | `llm_usage.run_id` | detalhe do run, página `/demo` |
| **Etapa** | `llm_usage.stage` (`classify`, `investigate`, `plan`, `compose`) | tabela de custo por etapa |
| **Ferramenta** | atribuição por tool call | tabela de custo por ferramenta |
| **Tamanho do prompt** | `llm_usage.prompt_chars` | auditoria de tokens |

`stage` existe porque "o agente está caro" não é acionável; "`plan` é 40% do gasto
porque carrega o catálogo de ferramentas em toda chamada" é.

## 2. Limites e alertas

| Controle | Configuração | Comportamento |
|---|---|---|
| Orçamento mensal por usuário | `AESA_BUDGET_USER_USD_MONTH` (5) | o run escala em vez de chamar o modelo |
| Orçamento mensal por tenant | `AESA_BUDGET_TENANT_USD_MONTH` (50) | idem, agregado |
| Limiar macio | `AESA_BUDGET_SOFT_RATIO` (0.8) | `aesa_budget_soft_alert` = 1 em 80%, registrado e visível na UI |
| Quota de tokens por sessão | `AESA_SESSION_TOKEN_QUOTA` (250 000) | novas chamadas naquela sessão são recusadas com nota visível |
| Profundidade de investigação | `AESA_MAX_INVESTIGATION_STEPS` (3) | limita o laço autônomo, principal vetor de gasto descontrolado |
| Tamanho de saída | `AESA_LLM_MAX_OUTPUT_TOKENS` | limita o lado da conclusão |

Testes: `tests/integration/test_finops_budget.py` (4) — atribuição por etapa, alerta
macio em 80%, recusa por quota, separação de projeção.

## 3. Economia unitária (medida neste repositório)

| Métrica | Valor | Fonte |
|---|---|---|
| Tokens por caso com LLM real | ~14 000 (casos simples) a ~20 000 (adversário) | `report-real-*.json` |
| Tokens da fase real (24 casos) | 497 698 | soma dos dois relatórios |
| Tokens do simulado (84 casos, 344 chamadas) | 66 917 (contabilidade sintética) | `report-simulated.json` |
| Custo por ticket resolvido | `cost_usd / runs resolvidos` | `/finops/summary` → `cost_per_resolved` |
| Iterações médias do agente | medido por janela | `/finops/summary` → `avg_agent_iterations` |

### Por que o custo aparece zerado

O provider real é um **console por assinatura, sem cobrança por token**. A plataforma
registra **tokens reais** e tarifa **configurada em 0**. Isso é deliberado e está na
UI e em [auditoria-de-tokens.md](auditoria-de-tokens.md): publicar uma tarifa
inventada geraria curva de custo falsa. Definir
`AESA_LLM_CLI_INPUT_USD_PER_MILLION` e `..._OUTPUT...` liga o custo monetário sem
tocar em código; a tabela de preços de modelos hospedados (`PRICE_TABLE`) já existe
para o caminho LiteLLM.

## 4. Alavancas de custo, por impacto

1. **Menos chamadas de `plan`** — o prompt de decisão domina o custo; cachear o
   catálogo por sessão já remove o maior bloco repetido.
2. **Schemas compactos** — medido: −20% no catálogo, −75% no prompt de classificação.
3. **Modelo menor para classificação** — tarefa pequena e bem delimitada.
4. **Limitar a investigação** — já em 3 passos; cair para 2 corta a cauda.
5. **Parada antecipada quando a evidência basta** — próximo incremento.

## 5. Projeção versus medição

`financial_impact()` devolve `measured` e `projected` como **objetos separados**, e a
UI nunca mistura. Projeções carregam suas premissas no payload (`assumptions`), então
o interlocutor pode discordar da aritmética em vez de adivinhar de onde veio o número.

## 6. O que não está medido

- Preço real de API hospedada (nenhuma chave paga foi usada).
- Economia por deflexão de atendimento humano: a demo não tem volume base de
  chamados, então qualquer "R$ economizados" seria fabricado. A plataforma reporta
  volume e custo por ticket resolvido — que é justamente o que uma base real
  multiplicaria.
