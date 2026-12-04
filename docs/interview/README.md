# Material de entrevista — AESA

Este diretório existe para uma coisa: explicar, em 5, 15 ou 30 minutos, **o que foi
construído, por que cada peça existe e onde ela está no código**. Tudo aqui aponta
para arquivos reais; nenhum número aparece sem etiqueta de evidência.

| Arquivo | Para que serve |
| --- | --- |
| [tecnologias.md](tecnologias.md) | uma seção por tecnologia: problema, funcionamento interno, por que foi escolhida, alternativas, erros comuns, monitoração, troubleshooting, escala e quando **não** usar |
| [perguntas.md](perguntas.md) | perguntas de entrevista com respostas ancoradas no código do AESA |
| [demos.md](demos.md) | roteiros de demonstração de 5, 15 e 30 minutos |
| [executive-summary-en.md](executive-summary-en.md) | resumo executivo em inglês |

## A narrativa em três frases

1. Um agente de suporte autônomo só é útil se **puder agir** — então o projeto
   começa pela ferramenta e pela política, não pelo prompt.
2. Agir exige **prova**: mutação idempotente, aprovação humana auditada, cadeia de
   auditoria verificável e recuperação que não repete a mutação.
3. Custo de IA é o risco operacional real — então orçamento é reservado
   atomicamente antes da inferência, e o que não pode ser medido é declarado como
   desconhecido em vez de estimado como se fosse fato.

## Números que eu sei defender (e os que eu não defendo)

| Afirmação | Tipo | Onde está a evidência |
| --- | --- | --- |
| 84/84 casos de avaliação preservados com −54,2% de caracteres de prompt | medido | `evaluations/RESULTS.md` |
| −26,5% de chamadas ao LLM | medido | idem |
| Tokens do console **não** são proporcionais ao prompt (variância ~6×) | medido | `docs/auditoria-de-tokens.md` §1.2 |
| 2 workers = +27% de vazão e −37% no p95 do run | medido | `benchmarks/RESULTS.md` |
| Reserva de orçamento atômica entre réplicas (5 de 10 aprovadas) | medido | `tests/integration/test_distributed_real_redis.py` |
| Mutação não duplicada com worker morto entre mutação e confirmação | medido | `tests/recovery/test_crash_after_mutation.py` + `docs/resilience-drill.md` |
| Economia de X% em dólares | **não defendido** | exige gateway pago; só existe projeção |
| 4.000 sessões = 4.000 workflows | **não defendido** | `docs/capacity-4000.md` mostra que são 33–200 |

Declarar o que não se sabe é parte do trabalho. Em entrevista, isso vale mais do
que um número inflado que não sobrevive à segunda pergunta.
