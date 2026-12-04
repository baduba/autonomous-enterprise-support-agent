# Capacidade para 4.000 usuários — estudo com extrapolações declaradas

Este documento responde "o AESA aguenta 4.000?" separando **o que foi medido** do
que é **extrapolado**. A regra é simples: um número sem etiqueta é um número
inventado. Todas as medições vêm de [benchmarks/RESULTS.md](../benchmarks/RESULTS.md)
(host de 12 vCPU / 31 GiB, k6 no mesmo host, `llm_mode=simulated`).

Etiquetas usadas:

| Etiqueta | Significado |
| --- | --- |
| **medido** | observado nesta máquina, com o comando registrado |
| **derivado** | aritmética direta sobre um número medido (ex.: req/s × 60) |
| **estimado** | modelo com premissas explícitas, não observado |
| **projetado** | cenário futuro condicionado a decisão não tomada |
| **simulado** | produzido pelo provider simulado do AESA |

## 1. As seis grandezas que "4.000" esconde

| Grandeza | O que consome recurso | Cenário típico |
| --- | --- | --- |
| 4.000 usuários autenticados | só linha em `users` + JWT | empresa inteira cadastrada |
| 4.000 sessões abertas | conexão de banco por request, memória de UI | ninguém digitando |
| 4.000 conexões SSE | 1 conexão HTTP persistente + 1 worker de leitura cada | painel aberto em todas as máquinas |
| 4.000 usuários enviando mensagem | fila + workflow por mensagem | pico de incidente |
| 4.000 workflows simultâneos | slot de execução + memória do run | caos simultâneo |
| 4.000 inferências simultâneas | conexão ao provedor + TPM/RPM | todos no mesmo segundo |

O erro mais comum é tratar a primeira como a última. Elas diferem por duas ordens
de grandeza em consumo.

## 2. Percentuais de atividade

Premissa de produto (**estimada**): cada usuário ativo envia uma mensagem a cada
**10 minutos** e o workflow dura **~5 s** com o provider simulado; com LLM real,
a mesma conversa leva **20–40 s** por causa da latência do provedor.

`workflows_simultâneos ≈ usuários_ativos × (duração_do_run / intervalo_entre_mensagens)`

| % ativo | Usuários ativos | Workflows simultâneos (simulado, 5 s/600 s) | Workflows simultâneos (LLM real, 30 s/600 s) |
| --- | --- | --- | --- |
| 1% | 40 | 0,3 | 2 |
| 5% | 200 | 1,7 | 10 |
| 10% | 400 | 3,3 | 20 |
| 25% | 1.000 | 8,3 | 50 |
| 100% | 4.000 | 33 | 200 |

Conclusão honesta: **4.000 usuários não geram 4.000 workflows**. Geram no
pior caso 200 workflows simultâneos, e a diferença entre 33 e 200 é a diferença
entre uma máquina média e um cluster.

## 3. Capacidade de execução

Medido: 1 worker com `AESA_WORKER_CONCURRENCY=8` sustentou **103 req/s** de API e
**1.009 iterações** em 60 s, com run p95 de 4,2 s. Com 2 workers, 1.285
iterações e run p95 de 2,6 s (**+27%** de vazão, **−37%** no p95) — ganho real,
mas **sublinear**: o gargalo migra para o banco e para a CPU do host.

Projeção de slots para 200 workflows simultâneos com LLM real:

- 200 slots ÷ 8 por worker = **25 processos de worker** (derivado).
- A 50 MB por run com LLM real (**estimado**; 10–25 MB medido no simulado
  seria otimista): 200 × 50 MB = **10 GB** só de runs.

## 4. O que cada camada aguenta (medido vs. extrapolado)

| Camada | Medido | Extrapolação para 4.000 |
| --- | --- | --- |
| API HTTP | p95 46 ms a 50 VUs, 93 req/s | **estimado**: ~4 réplicas para 400 req/s, mantendo p95 < 100 ms |
| SSE | 50 streams simultâneas, 0 falhas | **estimado**: 4.000 streams ≈ 4.000 sockets; ~8–16 GB de RAM em asyncio e limites de `ulimit -n`; exige réplicas dedicadas |
| PostgreSQL | `pool_size=10, max_overflow=20` por processo | **estimado**: 4 réplicas × 30 = 120 conexões; PgBouncer necessário acima de ~200 |
| Redis | rate limit + orçamento + lease por chamada | **estimado**: ~6 comandos por inferência; 400 req/s ≈ 2.400 ops/s, dentro de um Redis pequeno |
| Worker | 8 runs concorrentes por processo | **derivado**: 200 runs = 25 processos |
| Provedor LLM | nenhum número real medido (sem contrato) | **projetado**: TPM é o teto prático; 200 runs × ~4 chamadas × ~2.500 tokens ≈ 2M tokens/min, acima do TPM típico de planos iniciais |
| Custo | tarifas configuradas, consumo 0 | **projetado**: ver [finops.md](finops.md); não declarar economia real sem `usage` do provedor |

## 5. Cenário de 4.000 sessões abertas com 1% ativo

Configuração mínima defensável (**estimada**, não provisionada):

| Recurso | Quantidade | Racional |
| --- | --- | --- |
| API | 2 réplicas × 1 vCPU / 1 GiB | 40 usuários ativos ≈ 4 req/s, folga de 10× |
| Worker | 1 processo × 2 vCPU / 2 GiB, concorrência 8 | 0,3–2 runs simultâneos |
| PostgreSQL | 1 instância 2 vCPU / 4 GiB | poucas conexões, dados pequenos |
| Redis | 1 instância 0,5 vCPU / 512 MiB | orçamento, lease, rate limit |
| Total | ~4 vCPU / 6 GiB | muito abaixo do host de 12 vCPU usado nos testes |

Ou seja: o cenário **realista** de 4.000 usuários com 1–5% de atividade cabe numa
máquina modesta. O cenário de **4.000 inferências simultâneas** não cabe em
nenhuma máquina única e é limitado pelo TPM do provedor antes de ser limitado por
CPU.

## 6. Scripts preparados e não executados

A matriz de carga está em [`benchmarks/k6/`](../benchmarks/k6/) com os estágios
de 100, 250, 500, 1.000, 2.000 e 4.000 VUs já escritos. **Executar exige nova
autorização** (a autorização atual cobre até 50 VUs). Antes de rodar:

```bash
# 1. conferir capacidade real do host
nproc && free -g && df -h /

# 2. teto de arquivos abertos para SSE (não alterar globalmente sem autorização)
ulimit -n

# 3. subir apenas com provider simulado, um estágio por vez e com opt-in
AESA_ALLOW_HIGH_LOAD=1 AESA_STAGE=100 k6 run benchmarks/k6/stages_high.js
```

O arquivo se recusa a iniciar sem `AESA_ALLOW_HIGH_LOAD=1` **e** sem um
`AESA_STAGE` válido (100, 250, 500, 1.000, 2.000, 4.000), para que um comando
copiado por engano não derrube o host.

O script já aborta sozinho se `http_req_failed > 10%`, se o p95 passar de 8 s ou se
a profundidade da fila passar de `MAX_QUEUE`, o que aconteceu duas vezes durante
os testes de 50 VUs — os guardrails funcionam.

## 7. Limitações deste estudo

- Nenhum número envolve um LLM real; a latência e o custo do provedor são
  **projetados**, não medidos.
- O k6 roda no mesmo host da aplicação nos testes de 10–50 VUs, o que
  **subestima** a capacidade real (gerador e aplicação competem por CPU).
- Não há teste entre réplicas de API; o SSE foi medido com uma réplica.
- 4.000 conexões SSE não foram testadas em nenhum estágio — o limite de `ulimit`
  do host e o comportamento de reconexão em massa continuam **não validados**.
