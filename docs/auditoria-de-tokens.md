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

### 1.2 Provider real (`cli/agy`) — o que foi medido e o que **não** é

Duas amostras independentes, com `benchmarks/measure_cli_overhead.py` (prompts de
tamanhos crescentes, uma chamada por tamanho):

| Prompt (chars) | input_tokens | tokens/char | latência |
|---|---|---|---|
| 1 998 | 14 284 | 7,15 | 14,2 s |
| 6 498 | 3 203 | 0,49 | 13,8 s |
| 21 498 | 6 516 | 0,30 | 23,5 s |
| 2 498 | 2 192 | 0,88 | 14,3 s |
| 3 498 | 2 446 | 0,70 | 13,5 s |
| 5 498 | **15 177** | 2,76 | 15,5 s |
| 9 498 | 2 751 | 0,29 | 12,4 s |
| 17 498 | 4 884 | 0,28 | 17,3 s |

**Conclusão medida: o custo de entrada do console não é função determinística do
tamanho do nosso prompt.** O ajuste linear dá inclinação ≈ 0 (e negativa em uma das
amostras), porque o console injeta contexto próprio por chamada e a variância é de
até ~6× para o mesmo tamanho.

Consequências para este documento:

- a afirmação anterior de "~60% de overhead" e a razão "0,38 tokens/char" **não
  tinham evidência e foram removidas**;
- os números da seção 1.1 são **caracteres de prompt**, medidos exatamente; a
  conversão para tokens só é usada para **comparação relativa** antes/depois;
- medição absoluta de tokens exige o gateway (LiteLLM), com um provedor que reporta
  `usage` de forma estável, ou o mock determinístico descrito na seção 4;
- o modo CLI continua válido para **qualidade** (o modelo real decide de verdade) e
  inválido para **economia** (o custo não é atribuível ao nosso prompt).

### 1.3 O que a linha de base real permite afirmar

- 24 casos reais consumiram ~497 700 tokens faturados pelo console — número
  **medido**, porém com custo interno não atribuível.
- A **saída** é grande: em média >2 mil tokens por chamada (inclui `thinking`), o que
  é uma alavanca real de custo em qualquer provider.
- Chamadas por caso: 3 (conhecimento) a 6 (com reparo de argumentos).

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

### Rodada 1 — remover o que não era usado

| Mudança | Efeito |
|---|---|
| `classify` não recebe `allowed_tools` nem `tool_schemas` | classificador só decide intenção/severidade |
| Schemas compactados (remove `title`, `default`, `anyOf` nula) | −20% no tamanho do catálogo por papel |
| Instrução por etapa no prompt de sistema | reduz preenchimento desnecessário de campos |
| Payload omite chaves vazias | elimina `"evidence": []`, `"history": []` etc. |
| Menos evidência/observações/histórico por chamada (5/4/4) | corte de cauda longa |

### Rodada 2 — cortar chamadas e payload

| Mudança | Efeito |
|---|---|
| Compactação de observações (`compact_payload`: listas ≤ 3 itens, strings ≤ 160 chars) | menor payload em toda chamada de `investigate` seguinte |
| Schemas por intenção (`schemas_for_intent`) — `allowed_tools` continua amplo | catálogo do `plan` cai de 15 para 3–6 ferramentas |
| Parada antecipada: sem nova chamada de investigação quando a evidência já basta | −91 chamadas de `investigate` no dataset |

### Resultado acumulado — A/B com o kill switch no mesmo código

`AESA_PROMPT_OPTIMIZATIONS=0` reproduz o prompt anterior; `=1` usa as otimizações.
Mesmo dataset, mesma máquina, mesmo commit:

| | Chamadas | Chars de prompt | Qualidade |
|---|---|---|---|
| **OFF** (linha de base) | 344 | 2 556 845 | 84/84 |
| **ON** (otimizado) | 253 | 1 171 638 | 84/84 |
| Δ | **−26,5%** | **−54,2%** | igual |

O valor de OFF é **idêntico** à medição original feita antes de qualquer otimização,
o que valida o kill switch como instrumento de comparação (e não só como botão de
emergência).

### Detalhe por etapa (simulado, 84 casos)

| Etapa | Chamadas (base → agora) | Chars/chamada (base → agora) | Δ chars |
|---|---|---|---|
| `classify` | 84 → 84 | 6 538 → 1 638 | **−74,9%** |
| `investigate` | 175 → 84 | 6 850 → 6 185 | **−56,7%** |
| `plan` | 85 → 85 | 9 516 → 6 053 | **−36,4%** |
| **total** | **344 → 253** | 2 556 845 → 1 171 638 | **−54,2%** |

Qualidade preservada **no provider simulado**: 84/84 casos, intenção 1,00, ferramenta
1,00, argumentos 1,00, zero execução proibida. Isso prova que as otimizações não
quebraram o workflow; **não** prova que um LLM real mantém a qualidade — para isso
serve a validação real descrita na seção 5.

### Cache exato de classificação

Implementado com três travas de segurança: só a etapa `classify` (nunca `plan`,
`investigate` ou `compose`), chave com `tenant_id` (sem reuso entre tenants) e TTL de
10 minutos com limite de 512 entradas. Injeção detectada continua vencendo o cache.

O ganho só aparece com tráfego repetido, então **não** infla o resultado do dataset
(todas as mensagens são distintas). Há teste de integração provando que a segunda
mensagem idêntica do mesmo tenant é servida do cache com `prompt_tokens = 0`.
Cache **semântico** fica fora de propósito: exigiria limiar de similaridade e revisão
de segurança, e o risco de reaproveitar evidência desatualizada é maior que o ganho.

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

**Onde estão os 70%:** 20% medidos na entrada e mais ~34% obtidos na segunda rodada
(seção 3), total **−54% de caracteres de prompt** com qualidade preservada no
simulado. O restante depende da saída (`thinking`) e de cache de prefixo, que só são
mensuráveis no gateway. Sem um provider com `usage` estável, "70% de tokens" não é
uma meta verificável — e é por isso que o mock compatível com OpenAI (seção 4)
precede qualquer conclusão.

## 4.1 A/B pareado com LLM real (mesmos 3 casos, mesma máquina)

Chave liga/desliga: `AESA_PROMPT_OPTIMIZATIONS=0` reproduz o prompt anterior, então a
comparação roda no **mesmo código**, com os **mesmos casos** e na mesma sessão.

| | Antes (flag off) | Depois (flag on) | Δ |
|---|---|---|---|
| Casos aprovados | 3/3 | 3/3 | igual |
| Chamadas ao LLM | 11 | 9 | **−18%** |
| Chars de prompt (nosso) | 73 643 | 42 055 | **−42,9%** |
| Tokens faturados | 60 003 | 82 329 | **+37%** |
| Tokens de saída | 29 316 | 22 731 | −22% |

O sinal invertido dos tokens faturados é a evidência mais importante desta auditoria:
uma chamada de classificação com 1 646 caracteres foi faturada como 31 029 tokens de
entrada, enquanto outra com 17 169 caracteres custou 7 986. **O contador do console
não é instrumento de medição de economia.** O que é atribuível ao nosso trabalho é o
tamanho do prompt que enviamos (medido) e o número de chamadas (medido); o resto é
ruído do fornecedor.

A qualidade nos 3 casos se manteve idêntica (intenção, ferramenta, argumentos,
groundedness, zero execução proibida). Amostra pequena: indica que as otimizações não
quebraram nada, não prova manutenção de qualidade em geral.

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
