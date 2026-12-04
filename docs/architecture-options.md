# Arquiteturas possíveis para o AESA — comparação A/B/C/D

Nenhuma destas arquiteturas adicionais foi provisionada. Os preços abaixo são de
tabela pública e estão rotulados como **estimados**; os medidos vêm do ambiente
local descrito em [benchmarks/RESULTS.md](../benchmarks/RESULTS.md).

## Resumo

| | A. PoC Cloud Run (atual) | B. Cloud Run + serviços externos | C. Kubernetes gerenciado | D. Sliplane privado |
|---|---|---|---|---|
| Custo/mês (estimado) | US$ 0–15 | US$ 90–170 | US$ 250–600 | US$ 25–60 |
| Complexidade | baixa | média | alta | baixa/média |
| Disponibilidade | baixa (1 instância, sem persistência) | alta | alta | média |
| Persistência | ❌ efêmera | ✅ gerenciada com backup | ✅ | ✅ volume |
| Escalabilidade | 1 container fixo | horizontal real | horizontal + autoscaling | limitada ao servidor |
| Segurança | portão + gate de API | + IAM, VPC, Secret Manager | + NetworkPolicy, IAP | + rede privada |
| DR | inexistente | PITR + failover regional | multi-zone | snapshot manual |
| Manutenção | mínima | média | alta | baixa |
| Uso indicado | demonstração | **produção pequena/média** | produção grande | produção pequena |

## A. PoC econômica atual (Cloud Run)

Dois serviços: `aesa-web` (Next.js) e `aesa-poc` (Postgres + Redis + sandbox +
worker + API num container). `min-instances=0`, `max-instances=1`.

- **Custo**: dentro do free tier para uso de demonstração; `min-instances=1` com
  2 GiB ficaria em ~US$ 10–15/mês (estimado).
- **Limitações**: estado efêmero, sem coordenação entre réplicas, Redis com
  `allkeys-lru` (risco de perder orçamento), sem observabilidade coletada.
- **Para que serve**: entrevista, demonstração, validação de fluxo ponta a ponta.

## B. Cloud Run + PostgreSQL/Redis gerenciados (recomendado)

- `aesa-api` (2–3 réplicas), `aesa-worker` (mínimo 1, CPU sempre alocado),
  `aesa-sandbox`, `aesa-web`.
- **Cloud SQL Postgres** `db-custom-2-7680` com backup automático e PITR.
- **Memorystore Redis** 1 GB com `noeviction` (as chaves de controle não podem
  ser expulsas).
- **Secret Manager** para JWT, token do sandbox e gate.
- Observabilidade: Prometheus gerenciado ou Grafana Cloud + OTel.
- **Vantagem**: mantém a operação simples do Cloud Run e ganha persistência,
  coordenação real (o `RedisBudgetLedger` passa a valer entre réplicas) e backup.
- **Custo estimado**: Cloud SQL ~US$ 50–70, Memorystore ~US$ 35, Cloud Run
  US$ 20–40, observabilidade US$ 10–20 → **US$ 90–170/mês**.
- **Risco**: exige habilitar `sqladmin`/`redis` no projeto (bloqueado hoje; ver
  `fase-4.md` §1).

## C. Kubernetes gerenciado (GKE Autopilot)

- Namespaces separados para API, worker, sandbox; HPA por CPU e por profundidade
  de fila; KEDA para escalar worker por fila.
- Redis e Postgres gerenciados ou operadores (Cloud SQL proxy).
- **Vantagens**: controle de recurso por componente, NetworkPolicy, rollout
  canário, PDB.
- **Custos escondidos**: cluster (~US$ 70–100), nós (2 × e2-standard-4 ≈
  US$ 100–150), storage e egress, mais o custo de **tempo de engenharia** para
  operar.
- **Custo estimado**: US$ 250–600/mês.
- **Quando faz sentido**: múltiplos times, >10 réplicas, requisitos de isolamento
  por tenant, SLA formal.

## D. Sliplane com serviços privados

- Um servidor com volumes persistentes, rede privada, Grafana atrás de proxy com
  autenticação.
- **Vantagem**: controle total, custo fixo, sem cold start.
- **Limitação**: escala vertical; um servidor é um ponto único de falha;
  manutenção (patch, backup, restore) é sua.
- **Custo estimado**: US$ 25–60/mês.
- Plano detalhado em [sliplane-plan.md](sliplane-plan.md).

## O que escala primeiro para 4.000 sessões

1. **SSE** — conexões persistentes consomem file descriptor e memória; o gargalo
   aparece antes de CPU. 4.000 streams exigem réplicas dedicadas e `ulimit`
   ajustado.
2. **Slots de execução** — 200 workflows simultâneos (cenário 100% ativo com LLM
   real) ÷ 8 slots = 25 processos de worker.
3. **Conexões Postgres** — 4 réplicas × 30 conexões = 120; PgBouncer acima disso.
4. **TPM do provedor** — teto prático antes de qualquer limite de máquina.

As contas completas, com cada extrapolação rotulada, estão em
[capacity-4000.md](capacity-4000.md).
