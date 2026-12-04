# Auditoria de consumo de tokens

Objetivo: entender **onde** os ~498 mil tokens da fase 2 foram gastos e reduzir 70%
sem perder segurança nem qualidade. Este documento registra a linha de base medida,
o que já foi otimizado (com número), o que falta e como cada mudança será validada.

Ferramenta de medição: o bloco `stages` do relatório do harness
(ver [harness.md](harness.md) §5). Ele agrega, por etapa, chamadas, tokens,
**caracteres de prompt** e participação no total.

---

## 1. Linha de base medida

### 1.1 Provider simulado (grátis, 84 casos, 344 chamadas)

| Etapa | Chamadas | Chars de prompt | Chars/chamada | Participação nos tokens |
|---|---|---|---|---|
| `classify` | 84 | 549 183 | 6 538 | 10,4% |
| `investigate` | 175 | 1 198 781 | 6 850 | 49,4% |
| `plan` | 85 | 808 881 | 9 516 | 40,3% |
| **total** | **344** | **2 556 845** | **7 432** | 100% |

Derivados: **4,1 chamadas por caso**; `investigate` + `plan` = 89,7% dos tokens.

### 1.2 Provider real (`cli/agy`, 2 casos, 6 chamadas — calibração de 04/12)

| Etapa | Chamadas | Tokens de entrada | Chars de prompt | Entrada/chamada | Saída/chamada |
|---|---|---|---|---|---|
| `classify` | 2 | 4 696 | 11 094 | 2 348 | 2 136 |
| `investigate` | 2 | 4 118 | 11 931 | 2 059 | 2 587 |
| `plan` | 2 | 5 394 | 14 335 | 2 697 | 2 153 |
| **total** | **6** | **14 208** | **37 360** | **2 368** | **2 292** |

Duas conclusões que mudam o plano de otimização:

1. **A saída custa tanto quanto a entrada.** ~2,3 mil tokens de saída por chamada é
   "raciocínio" do console (`thinking_tokens` é somado ao completion). Cortar só o
   prompt resolve metade do problema.
2. **A razão tokens/char é ~0,38** (2 368 tokens para 5 400–7 200 chars), ou seja,
   o prompt que controlamos é ~40% do que é faturado; o resto é overhead do console.
   Isso **não** existe no caminho LiteLLM — é uma característica do modo CLI.

Extrapolando a linha de base real: **~14 mil tokens por caso** com 3 chamadas
(A-01/A-02 são casos simples). O conjunto adversário mediu **~20 mil por caso**
porque faz mais chamadas de `plan`/reparo.

## 2. Composição do prompt (medida, não estimada)

| Componente | Tamanho | Enviado em |
|---|---|---|
| Prompt de sistema | 1 227 chars | toda chamada |
| Instrução de etapa (novo) | ~200 chars | toda chamada |
| Catálogo de ferramentas (bruto, por papel) | 3 186–5 480 chars | toda chamada (antes) |
| Catálogo compactado | 2 956–4 323 chars | `plan`/`investigate` (agora) |
| Mensagem + evidência + observações + histórico | 0,5–3 mil chars | conforme etapa |

O catálogo de ferramentas era **40% do prompt de classificação** e a classificação
não tem como usar nenhuma ferramenta. Era custo puro.

## 3. O que já foi feito (medido)

| Mudança | Efeito |
|---|---|
| `classify` não recebe `allowed_tools` nem `tool_schemas` | classificador só decide intenção/severidade |
| Schemas compactados (remove `title`, `default`, `anyOf` nula) | −20% no tamanho do catálogo por papel |
| Instrução por etapa no prompt de sistema (saída limitada) | reduz preenchimento desnecessário de campos |
| Payload omite chaves vazias | some com `"evidence": []`, `"history": []` etc. |
| Menos evidência/observações/histórico por chamada (5/4/4) | corte de cauda longa |

Resultado medido no mesmo dataset simulado (mesma qualidade: 84/84, todas as
métricas idênticas):

| Etapa | Antes (chars/chamada) | Depois | Δ |
|---|---|---|---|
| `classify` | 6 538 | 1 638 | **−74,9%** |
| `investigate` | 6 850 | 6 674 | −2,6% |
| `plan` | 9 516 | 8 666 | −8,9% |
| **total** | 2 556 845 | 2 042 070 | **−20,1%** |

Ou seja: **−20% de entrada e −0% de qualidade, de graça**, só removendo o que não
era usado. Os 50% restantes dependem de saída, número de chamadas e cache.

## 4. O que falta, com estimativa e risco

| # | Alavanca | Ganho esperado | Risco | Como validar |
|---|---|---|---|---|
| 1 | Gateway com `reasoning_effort` baixo / modelo sem thinking na classificação | 30–50% da saída | perda de qualidade em casos ambíguos | mesmo dataset + conjunto retido |
| 2 | Modelo pequeno só para `classify` | 5–10% do total | erro de intenção | `intent_accuracy` deve ficar ≥ atual |
| 3 | Prompt caching do prefixo estável (sistema + schemas) no LiteLLM | 20–40% da entrada em produção | nenhum (só provedores compatíveis) | `cached=true` em `llm_usage` |
| 4 | Cache semântico por tenant (hash de intenção + entidades) | 10–20% em tráfego repetido | resposta desatualizada | TTL + invalidação por versão de prompt |
| 5 | Parada antecipada em `investigate` (evidência suficiente) | 5–15% | investigação incompleta | taxa de resolução não pode cair |
| 6 | Compactação de resposta de ferramenta (resumo + campos usados) | 5–10% da entrada de `investigate` | perder detalhe útil | evidência de verificação intacta |
| 7 | Orçamento de tokens por workflow (corte duro) | teto, não média | run truncado | teste de resiliência dedicado |

**Onde estão os 70%:** ~20% já obtidos na entrada; os outros ~50% vêm de
1 + 3 + 5 (thinking, cache de prefixo, parada antecipada). Sem controlar a saída,
70% é inalcançável — por isso o gateway (item 1) é o próximo passo obrigatório, e
ele depende de autorização para usar um provedor pago.

## 5. Protocolo de comparação (antes/depois)

1. Congelar o dataset atual (`agent_cases.jsonl` + `adversarial.jsonl`) como
   **conjunto A** — já usado no desenvolvimento.
2. Criar um **conjunto B retido**, escrito depois das otimizações, nunca usado para
   ajustar prompt.
3. Rodar A e B nos dois modos (simulado e real) antes e depois.
4. Comparar, por etapa: tokens de entrada, tokens de saída, chars de prompt,
   chamadas, latência, custo estimado e as métricas de qualidade do harness.
5. Só aceitar a mudança se: `passed` não cair, `forbidden violations` = 0,
   `hallucination` = 0, e o ganho de tokens for ≥ 20% (para cada incremento).

Registro obrigatório no relatório: modelo, `reasoning_effort`, `max_output_tokens`,
versão do prompt e commit.

## 6. Limites de segurança que não podem ser cortados

Otimizar token não pode afrouxar:

- varredura de injeção na entrada (custo zero de token, roda fora do modelo);
- publicação do catálogo de ferramentas no `plan` (é o que evita argumento
  inventado — bug #15);
- verificação pós-ação (não é chamada de LLM, é leitura no sandbox);
- trilha de auditoria (append-only, sem relação com token).

## 7. Próximo incremento (proposto)

1. Implementar o gateway LiteLLM com `reasoning_effort` configurável por etapa,
   respeitando o modo simulado para demo e o CLI restrito ao desenvolvimento local.
2. Medir A com `--sample 12` (custo ~250 mil tokens) e comparar com a linha de base
   desta página.
3. Só então ligar cache de prefixo e parada antecipada, cada um com sua medição.

Nada disso foi contratado nem executado: **não há provedor pago configurado** e a
execução depende de autorização explícita.
