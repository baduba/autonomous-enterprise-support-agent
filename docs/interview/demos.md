# Demonstrações guiadas — 5, 15 e 30 minutos

Pré-requisito: stack local no ar (`docker compose -f docker-compose.yml -f /tmp/aesa-override.yml up -d`),
UI em `http://127.0.0.1:13000`, API em `http://127.0.0.1:18080`, Grafana em
`http://127.0.0.1:13001` (`admin` / `demo-only-ChangeMe1`).

Regra de ouro: **toda vez que aparecer um número, diga como ele foi medido**. É o
diferencial mais visível para quem entrevista.

---

## 5 minutos — "o agente age, e age com prova"

| Tempo | O que fazer | O que dizer |
| --- | --- | --- |
| 0:00 | Abrir `/demo` | "Este é um agente de suporte que **executa**, não só sugere." |
| 0:30 | Pedir: "O checkout está retornando erro 500 para todos os clientes." | "Ele autentica, classifica como `app_down`, coleta métricas e logs, e propõe reiniciar o serviço." |
| 1:30 | Mostrar a aprovação exigida | "O modelo não decide sozinho: a política determinística exige aprovação humana para mutação de risco." |
| 2:00 | Aprovar e acompanhar o run até `completed` | "Cada passo tem `trace_id`, latência e agente responsável." |
| 3:00 | Abrir `/audit` e verificar a cadeia | "A trilha é encadeada por hash: alterar uma linha quebra todas as seguintes." |
| 4:00 | Abrir o dashboard executivo | "Resolução autônoma, escalonamento e custo por chamado — com os valores projetados marcados como projeção." |
| 4:30 | Fechar com a frase | "A pergunta difícil não é fazer o agente responder; é fazer ele **agir sem duplicar, sem vazar e sem estourar custo**. É nisso que o projeto é forte." |

---

## 15 minutos — arquitetura, recuperação e custo

| Tempo | Bloco | Conteúdo |
| --- | --- | --- |
| 0:00 | Contexto (2 min) | Problema: suporte de TI com runbooks, SLAs e ferramentas de operação. O agente precisa agir, e agir exige prova. |
| 2:00 | Fluxo (4 min) | Mostrar `docs/architecture.md` (diagrama Mermaid) e um run real no `/demo`: nós, política, aprovação, execução, auditoria. |
| 6:00 | Recuperação (4 min) | Abrir `tests/recovery/test_crash_after_mutation.py` e explicar: intenção persistida antes da mutação, chave idempotente derivada de (run, tool, args), replay da intenção. Mostrar `docs/resilience-drill.md`: worker morto entre mutação e confirmação → `restart_count` delta 1. |
| 10:00 | FinOps (3 min) | `docs/finops.md`: reserva atômica em Lua, quatro tetos, liquidação idempotente, custo desconhecido quando não há `usage`. Abrir `/admin/governance` (API) e mostrar override de orçamento e bloqueio. |
| 13:00 | Observabilidade (2 min) | "Onde está o gargalo?" — três dashboards, e o sintoma que aponta para o componente. |

---

## 30 minutos — engenharia completa com evidências

| Tempo | Bloco | Conteúdo |
| --- | --- | --- |
| 0:00 | Problema e escopo (3 min) | Casos de uso, o que está fora do escopo, e as restrições: sem API paga, sem provisionamento, isolamento total. |
| 3:00 | Arquitetura (6 min) | Monorepo, 10 serviços, o porquê de cada um, e o diagrama de concorrência (claim + lease + fencing). |
| 9:00 | Segurança (5 min) | Motor de política determinístico, RBAC por permissão, sandbox isolado, varredura de injeção em dados não confiáveis, auditoria encadeada. |
| 14:00 | Recuperação real (5 min) | Os 8 cenários do drill e **o que cada um provou ou não**. Honestidade sobre os 4 com evidência parcial. |
| 19:00 | Custo e governança (4 min) | Reserva atômica, reconciliação, `unknown_usd`, alertas 50/80/90/100%, kill switch. |
| 23:00 | Medições (4 min) | 84/84 com −54,2% de caracteres; +27% de vazão com 2 workers; os tokens do console não medem economia (variância ~6×). |
| 27:00 | Limitações e próximos passos (3 min) | O que falta: TPM por provedor, reprocessamento de DLQ pela UI, SSE entre réplicas, custo real por chamado. Fechar com a matriz de rastreabilidade. |

---

## Perguntas que **vão** aparecer no meio da demo

- "Isso usa LLM de verdade?" → "O provider é simulado por restrição; a avaliação
  com LLM real foi feita em 24 casos via console e está em `evaluations/RESULTS.md`."
- "Quanto economizou em dólares?" → "Não afirmo em dólares: sem `usage` do provedor,
  só posso afirmar caracteres e chamadas."
- "Aguenta 4.000 usuários?" → "Aguenta 4.000 usuários com 1–5% ativos numa máquina
  modesta; 4.000 inferências simultâneas não cabem em lugar nenhum. A conta está em
  `docs/capacity-4000.md`, com o que é medido e o que é extrapolado."

## Checklist antes de demonstrar

```bash
curl -s http://127.0.0.1:18080/api/v1/health        # API
curl -s http://127.0.0.1:18080/metrics | head -3    # métricas
docker compose ps                                   # 10 serviços up
python scripts/resilience_drill.py --scenario all   # opcional: regenerar evidência
```
