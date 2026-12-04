# Plano de deploy no Sliplane (não provisionado)

Status: **somente plano.** Nada foi criado, nenhuma credencial está no repositório e
provisionar exige decisão humana explícita, porque cria **recursos pagos**.

Preços abaixo são os públicos da página de preços do Sliplane (região Alemanha,
**sem VAT**, lidos em dezembro de 2026). São números da plataforma, não medição desta
carga.

## 1. O que precisa rodar

| Componente | Tipo | Público | Por quê |
|---|---|---|---|
| `web` | app runtime (Next.js) | **sim** | única superfície para o usuário |
| `api` | app runtime (FastAPI) | sim (para SSE + CORS) | REST + SSE, auth, aprovações, auditoria |
| `worker` | app runtime | não | consome runs da fila |
| `sandbox` | app runtime | não | sistemas corporativos simulados, token interno |
| `redis` | preset 1-clique | não | fila de runs, barramento, replay |
| `postgres` | **gerenciado** | não | estado durável + cadeia de auditoria |

Opcional para demo com avaliador técnico: Prometheus + Grafana + Tempo + OTel
(profile `observability`).

## 2. Opções de custo

| Tier | Servidores | Postgres gerenciado | Mensal (sem VAT) | O que entrega |
|---|---|---|---|---|
| **Mínimo** | 1 × Base (2 vCPU / 2 GB, €17,80) | PG Starter (1 vCPU / 1 GB, €19,00) | **€36,80** | cabe com aperto; risco de swap sob concorrência |
| **Demo recomendado** | 1 × Large (4 vCPU / 8 GB, €45,00) | PG Base (1 vCPU / 2 GB, €24,70) | **€69,70** | confortável para 10–25 sessões concorrentes, sem observabilidade |
| **Demo + observabilidade** | Large (€45,00) + Medium (3 vCPU / 4 GB, €28,80) | PG Base (€24,70) | **€98,50** | segundo servidor roda sandbox, redis e Prometheus/Grafana/Tempo |
| **Produção pequena** | 2 × X-Large (8 vCPU / 16 GB, €88,20 cada) | PG Medium (2 vCPU / 4 GB, €45,00) | **€221,40** | N réplicas de api e worker, ainda um Postgres e sem HA |

O que muda a conta:

- O Sliplane cobra **por servidor** e serviços no mesmo servidor são gratuitos:
  empacotar é a alavanca. **RAM**, não vCPU, é o limitante (Next + uvicorn + worker +
  sandbox ≈ 1,6–2,2 GB em repouso).
- 20 GB por servidor e 10 GB por Postgres estão inclusos; os dados são sintéticos.
- Egress é gratuito no app runtime e no Postgres.
- O Postgres gerenciado anuncia **100 conexões**; o pool da API é 10 + 20 overflow
  **por processo**, então acima de ~3 réplicas de API já é preciso pool menor ou
  PgBouncer, mesmo no maior plano.
- Fora da conta: domínio (subdomínio e SSL são gratuitos), assinatura do console LLM
  (não cobrada por token aqui) e o tempo do engenheiro.

## 3. Arquitetura alvo

```mermaid
flowchart TB
  U["Navegador / avaliador"] -->|HTTPS + SSE| WEB["web (público)"]
  WEB -->|REST + SSE| API["api (público)"]
  API --> RD[("redis (interno)")]
  WK["worker (interno)"] --> RD
  API --> PG[("Postgres gerenciado")]
  WK --> PG
  WK --> SB["sandbox (interno)"]
  API --> SB
  subgraph s2["segundo servidor (opcional)"]
    SB
    OBS["prometheus + grafana + tempo + otel"]
  end
```

## 4. Passos de provisionamento (quando autorizado)

1. Criar **projeto novo e isolado** `aesa` — nunca reutilizar projeto existente.
2. Adicionar **PostgreSQL gerenciado** (PG Base), guardar a connection string como
   secret; rodar `CREATE EXTENSION IF NOT EXISTS vector;` só se
   `AESA_SEARCH_BACKEND=pgvector`.
3. Adicionar **Redis** pelo preset, interno.
4. Deploy do `sandbox` a partir de `infrastructure/docker/sandbox.Dockerfile`;
   interno; secret `AESA_SANDBOX_SERVICE_TOKEN`.
5. Deploy da `api` a partir de `infrastructure/docker/api.Dockerfile`; definir
   `AESA_JWT_SECRET` (gerado, nunca padrão), `AESA_DATABASE_URL`, `AESA_REDIS_URL`,
   `AESA_SANDBOX_BASE_URL=http://sandbox:8081`, `AESA_RUN_DISPATCH=queue`,
   `AESA_CORS_ORIGINS=https://<dominio-web>`.
6. Deploy do `worker` com `AESA_RUN_DISPATCH=queue` e
   `AESA_WORKER_CONCURRENCY=8`, interno.
7. Deploy do `web` com build arg
   `NEXT_PUBLIC_API_BASE_URL=https://<dominio-api>/api/v1`, domínio anexado aqui.
8. Semear a demo uma vez: `python -m aesa_api.seed_cli` (ou seed no boot com
   `AESA_DEMO_MODE=true`).
9. Verificar: `GET /readyz` 200, `GET /audit/verify` com `valid: true`, rodar o
   cenário A na página `/demo` e depois `POST /admin/demo/reset` para deixar limpo.

Tempo estimado de execução manual: 45–75 minutos (a maior parte em build de imagem).

## 5. O que o tier de demo não faz (dizer na entrevista)

- **Sem HA.** Um servidor por papel; restart derruba streams SSE (o cliente reconecta
  com `Last-Event-ID`) e runs em voo retomam do checkpoint pela fila.
- **Postgres único.** Backup gerenciado, failover não.
- **Não é o alvo de 4.000 sessões.** O envelope medido é 10 sessões concorrentes nesta
  classe de hardware ([benchmarks/RESULTS.md](../benchmarks/RESULTS.md)).
- **Latência real do LLM.** Com o console, cada decisão custa segundos; a página
  `/demo` mostra números reais, então turno longo é medição, não bug.

## 6. Controle de custo se ficar no ar

- `AESA_BUDGET_TENANT_USD_MONTH` e `AESA_SESSION_TOKEN_QUOTA` limitam gasto de modelo.
- Rate limit (120 req/min por principal) limita carga acidental.
- O Sliplane cobra por servidor: demo parada custa igual à usada. Para portfólio, o
  honesto é provisionar na janela da entrevista e desligar depois.
