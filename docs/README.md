# Documentação

| Documento | O que responde |
|---|---|
| [architecture.md](architecture.md) | Como os serviços se encaixam, o workflow de 12 estados, a máquina de estados da aprovação, modelo de escala e limitações |
| [observabilidade.md](observabilidade.md) | Os quatro dashboards, por que worker e sandbox têm endpoint próprio e como achar o gargalo |
| [fase-5.md](fase-5.md) | **Fase 5**: Operations Center, inspetor de nós, Failure Lab, revisão de governança e matriz final |
| [fase-4.md](fase-4.md) | **Fase 4**: auditoria do deploy público no Cloud Run, governança de IA, Business Impact e rastreabilidade |
| [architecture-options.md](architecture-options.md) | Arquiteturas A/B/C/D comparadas (PoC, Cloud Run com serviços externos, K8s, Sliplane) |
| [fase-3-status.md](fase-3-status.md) | **Matriz de rastreabilidade final da fase 3**: requisito → implementação → arquivo → teste → evidência → limitação, com 5 classificações |
| [resilience-drill.md](resilience-drill.md) | 8 cenários de falha executados com containers reais, o que cada um provou e o que não provou |
| [harness.md](harness.md) | Como a avaliação funciona: datasets, modos, métricas exatas, relatório, armadilhas |
| [auditoria-de-tokens.md](auditoria-de-tokens.md) | Onde os tokens são gastos (medido por etapa), o que já foi reduzido (−20% mensurado) e o plano para 70% |
| [bugs.md](bugs.md) | 36 bugs encontrados executando o sistema: sintoma → causa → correção → teste |
| [aprendizados-e-boas-praticas.md](aprendizados-e-boas-praticas.md) | Lições reutilizáveis por tema e checklist para o próximo projeto de agente |
| [scalability.md](scalability.md) | O que foi medido, o que implica e o que precisa mudar para 4.000 sessões |
| [capacity-4000.md](capacity-4000.md) | As 6 grandezas de "4.000", cenários de 1–100% de atividade e cada extrapolação rotulada |
| [security-review.md](security-review.md) | Revisão de evidências OWASP LLM Top 10, integridade de aprovação, itens abertos |
| [failure-scenarios.md](failure-scenarios.md) | 12 exercícios de falha com o teste que prova cada um |
| [finops.md](finops.md) | Atribuição (tenant, usuário, run, etapa, ferramenta), limites, economia unitária |
| [sliplane-plan.md](sliplane-plan.md) | Plano de hospedagem com preços de lista; **não provisionado**, exige autorização |
| [demo.md](demo.md) | Contas e os seis cenários, passo a passo |
| [deployment.md](deployment.md) | Docker Compose, Sliplane e checklist de produção |
| [threat-model.md](threat-model.md) | Ameaças mapeadas para controles e para os testes que provam |
| [interview-guide.md](interview-guide.md) | Roteiro de 15 minutos e perguntas/respostas (PT + EN) |
| [interview/perguntas-tecnicas-50.md](interview/perguntas-tecnicas-50.md) | 50+ perguntas de entrevista com resposta curta, aprofundamento, código, erros comuns e alternativas |
| [interview/](interview/README.md) | Material de entrevista: tecnologia por tecnologia, perguntas ancoradas no código, demos de 5/15/30 min e resumo executivo em inglês |
| [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) | Requisito → status → evidência, com os gaps declarados |
| [adr/](adr) | Por que as decisões principais foram tomadas |
| [runbooks/](runbooks) | O que fazer com escalonamento alto, provider fora, banco saturado, reset da demo |

Artefatos fora de `docs/`:

- `evaluations/RESULTS.md` — simulado vs LLM real, separados, com a ressalva de overfitting
- `evaluations/report-simulated.json` (84 casos), `evaluations/report-real-*.json` (console real)
- `benchmarks/RESULTS.md` — capacidade medida, hardware, configuração e comandos
- `packages/contracts/openapi*.json` — contratos HTTP gerados das aplicações
- `observability/` — regras Prometheus, dashboard Grafana, coletor OTel, Tempo
