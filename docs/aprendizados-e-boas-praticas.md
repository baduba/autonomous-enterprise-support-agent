# Aprendizados e boas práticas

O que este projeto ensinou na prática, organizado para ser reutilizado. Cada item
tem uma regra acionável — não é resumo de teoria, é o que mudou o resultado aqui.

---

## 1. Trabalhar com LLM dentro de um produto

| Aprendizado | Regra prática |
|---|---|
| O modelo inventa argumentos se você mostra só nomes de ferramenta | publique o **contrato** (JSON Schema/Pydantic) e valide antes de executar; uma rodada de reparo com o erro de validação resolve a maioria dos casos |
| Instrução em prompt é sugestão | tudo que precisa ser garantido (permissão, limite, alvo válido) fica em código determinístico |
| Custo escala com o *contexto*, não com a esperteza do prompt | meça caracteres de entrada por etapa antes de otimizar qualquer coisa |
| Modelo pequeno resolve classificação; investigação precisa de mais | roteamento por etapa (complexidade) é a alavanca de custo mais direta |
| Sem critério de parada, o agente investiga para sempre | orçamento de passos (`max_investigation_steps`) e parada antecipada quando a evidência já responde |
| Resposta sem fonte é alucinação elegante | exigir citação de evidência e ter caminho explícito de "não tenho evidência suficiente" |

## 2. Segurança de agente

1. **A política é determinística e vive fora do modelo.** O LLM propõe; o motor de
   regras decide. Ferramenta desconhecida é negada por construção.
2. **Dois modos de varredura de injeção** (`request` vs `data`). Documentação de
   segurança é escrita com as mesmas palavras de um ataque: varrer tudo com o mesmo
   rigor gera falso positivo estrutural.
3. **Sinal de segurança tem que mudar o fluxo de controle.** Detecção que só grava
   `notes` é decoração.
4. **Aprovação é um recurso de uso único, ligado à ação.** `UPDATE ... WHERE
   status='pending'` + 409 para quem perde a corrida + expiração + proibição de
   autoaprovação. Quatro invariantes, quatro testes.
5. **Segregação de funções em duas camadas** (rota e orquestrador): a segunda nunca
   pode ser mais permissiva.
6. **Autorização em profundidade**: o sandbox revalida papel e tenant mesmo depois
   da política. Se a política errar, o alvo ainda recusa.
7. **Auditoria append-only com hash encadeado**, escrita **antes** do status
   terminal — assim `completed` significa "trilha durável".

## 3. Concorrência e estado

| Padrão | Como aplicar |
|---|---|
| Ler-depois-marcar é corrida | `UPDATE ... RETURNING` para claim de fila; um único processo recebe o id |
| Retry que faz `rollback()` global destrói contexto | retry isolado em **savepoint** |
| Escritor único compartilhado (cadeia de auditoria, sequência) | serializar por chave (advisory lock no Postgres) e ter fallback documentado para o modo de teste |
| Não passar objetos ORM para dentro de nós de workflow | passar **snapshot** (`Actor`, `TenantRef`); rollback/expiração deixa de quebrar a execução |
| `create_all` não migra | reconciliação aditiva no boot: adiciona coluna, faz backfill, restaura `NOT NULL`, registra o que fez |
| Pausa que segura socket | fechar o stream em estado pausado e retomar com `Last-Event-ID` |
| Worker serial esconde a capacidade real | concorrência configurável por worker + concorrência de fila visível em métrica |

## 4. Observabilidade

1. **Medir por etapa, não por requisição.** Um total de 20 mil tokens por caso não
   diz se o problema é prompt de sistema, catálogo de ferramentas ou dados.
2. **Span por nó do workflow** + spans filhos (`llm.decide`, `tool.execute`,
   `policy.evaluate`) dão o waterfall de graça.
3. **Correlação de ponta a ponta**: `trace_id` na run **e** no incidente. Sem isso,
   o engenheiro de suporte não sai do ticket para o trace.
4. **Telemetria tem que sobreviver à falha.** Se o run quebra, o trace e o último
   passo ainda precisam existir — é justamente quando são necessários.
5. **Gauges que respondem à pergunta do plantão**: sessões concorrentes, workflows
   ativos, profundidade de fila, pool do banco em uso, aprovações pendentes.
6. **First-token separado de latência total**: são problemas diferentes (fila do
   provider vs trabalho do agente).

## 5. Custo (FinOps)

| Prática | Detalhe |
|---|---|
| Atribuir por tenant, usuário, run, **etapa** e ferramenta | `llm_usage.stage` é o que permite dizer "plan = 40% do custo" |
| Guardar tamanho da entrada (`prompt_chars`) | distingue prompt inchado de dado inchado |
| Orçamento antes da inferência | reservar/checar antes; estourar depois já gastou |
| Alerta macio em 80% e limite rígido | soft alert + bloqueio com motivo registrado |
| Quota por sessão | impede um usuário curioso de consumir o dia |
| **Histórico não é estado** | reset de demo limpa sessões/runs/incidentes; uso e auditoria ficam |
| Custo zero por configuração é honesto; custo zero inventado não é | tarifa configurável, tarifa 0 explícita, tokens reais |
| Separar medido, estimado, simulado e projetado | quatro rótulos, nunca misturados na mesma soma |

## 6. Testes e avaliação

1. **Cada bug vira teste de regressão**, com nome que descreve o comportamento
   ("duplicate approval é rejeitada"), não o código.
2. **Suíte de resiliência é obrigatória** em sistema com estado: aprovação
   duplicada/expirada, timeout de ferramenta, falha de verificação, Redis fora, banco
   fora, desconexão de SSE, claim concorrente.
3. **Separar simulado de real em arquivos diferentes.** O dublê determinístico serve
   para regressão; o modelo real serve para descobrir o que você não pensou.
4. **Amostra estratificada > `--limit`.** Os N primeiros casos de um dataset são
   sempre da mesma categoria.
5. **Aprovação automática no harness é decisão consciente**: sem ela só se mede a
   pausa; com ela se mede o caminho completo — e é preciso declarar isso ao ler
   `task_completion`.
6. **Rodar avaliação custa tokens**: calibrar com `--limit 2` antes de rodar 24.
7. **Banco de teste diferente do de produção esconde erro** (VARCHAR, JSON, collation).

## 7. Documentação e honestidade técnica

- Rotular todo número como **real**, **sintético**, **estimado** ou **projeção**.
- **Não publicar número não medido.** Foi por isso que o alvo de 4.000 sessões
  virou plano documentado, e não resultado.
- Registrar a configuração junto do resultado (modelo, hardware, commit, limitador).
- Manter um **catálogo de bugs** com sintoma → causa → correção → teste. É o
  artefato que mostra senioridade melhor do que qualquer diagrama.
- Documentar limitações antes que o entrevistador pergunte.
- Diagramas Mermaid valem mais que screenshots: versionam e não envelhecem.

## 8. Processo de trabalho

| Prática | Por quê |
|---|---|
| Executar antes de acreditar | metade dos bugs aqui só apareceu rodando (10 VUs, Postgres, modelo real) |
| Um commit por correção, com o teste junto | permite reverter sem perder contexto |
| Medir antes de otimizar | a auditoria de tokens mostrou que o problema maior não era o modelo |
| Preferir invariante a timeout | retry esconde; invariante corrige |
| Quando o teste falha, investigar o teste antes do código | duas "falhas" eram expectativas erradas do harness |
| Deixar o ambiente igual ao que encontrou | overrides de benchmark ficam fora do repositório |

## 9. Checklist para o próximo projeto de agente

- [ ] contrato de ferramenta publicado ao modelo + validação + reparo
- [ ] política determinística fora do modelo, com regras nomeadas e testadas
- [ ] varredura de injeção separada por origem (pedido vs dado)
- [ ] aprovação de uso único, com expiração e segregação de funções
- [ ] auditoria append-only escrita antes do status terminal
- [ ] claim atômico de fila + concorrência configurável de worker
- [ ] snapshot (não ORM) dentro do workflow
- [ ] reconciliação aditiva de schema no boot
- [ ] `trace_id` correlacionado e waterfall por etapa
- [ ] medição de tokens por etapa e por tamanho de entrada
- [ ] orçamento macio e rígido, antes da inferência, com histórico preservado
- [ ] suíte de resiliência (8 cenários mínimos)
- [ ] harness com modos simulados e reais separados
- [ ] catálogo de bugs vivo no repositório
- [ ] toda afirmação pública com estado medido/projetado explícito

## 10. O que eu faria diferente

1. **Rodar o teste de carga na fase 1.** Três defeitos graves (schema drift,
   contenção de auditoria, worker serial) só apareceram no teste de 10 VUs e são
   baratos de encontrar cedo.
2. **Instrumentar `prompt_chars` desde o primeiro dia.** Sem isso, a auditoria de
   custo vira arqueologia.
3. **Escrever o conjunto adversário antes de ajustar o prompt.** Depois do ajuste
   ele deixa de ser um teste de generalização.
4. **Postgres desde o começo do desenvolvimento**, não só no Compose.
5. **Nunca deixar o endpoint de reset apagar histórico financeiro.**
