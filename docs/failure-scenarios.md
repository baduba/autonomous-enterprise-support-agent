# Cenários de falha

Cada linha é uma falha que a plataforma precisa sobreviver, o que o operador vê e o
teste que prova. Verificação: `pytest tests/recovery -q` → 13 testes verdes.

| # | Cenário | Comportamento esperado | Teste |
|---|---|---|---|
| F1 | Dois aprovadores clicam ao mesmo tempo | um vence, o outro recebe 409 e a ação executa uma única vez | `test_duplicate_approval_decision_is_rejected` |
| F2 | Decisão depois da expiração | nada executa, o run escala, a aprovação fica `expired` | `test_expired_approval_never_executes` |
| F3 | Timeout de ferramenta | não declara sucesso, tenta uma vez para risco baixo, depois escala com incidente | `test_tool_timeout_escalates_without_claiming_success` |
| F4 | Verificação diz que não corrigiu | tenta uma vez, depois escala e grava as checagens que falharam | `test_verification_failure_escalates_and_records_incident` |
| F5 | Redis indisponível | barramento cai para entrega em processo; runs continuam | `test_redis_outage_falls_back_to_in_process_bus` |
| F6 | Banco indisponível | `/readyz` degrada para o balanceador drenar o pod | `test_database_outage_reports_degraded_readiness` |
| F7 | Navegador desconecta no meio (SSE) | o run termina; reconexão com `Last-Event-ID` reproduz sem lacuna | `test_sse_disconnect_does_not_break_the_run` |
| F8 | Dois workers pegam o mesmo run | claim atômico: só um executa | `test_worker_claim_is_atomic` |
| F9 | Imagem nova contra banco antigo | reconciliação aditiva de schema conserta colunas no boot | `test_create_all_adds_columns_missing_from_an_older_release` |
| F10 | Appends de auditoria concorrentes no mesmo tenant | cadeia sem lacuna; sessão do chamador não é envenenada | `test_concurrent_appends_keep_the_chain_gapless`, `test_audit_seq_is_sequential_under_load` |
| F11 | Modelo devolve argumentos inválidos | uma rodada de reparo com feedback de validação, depois fallback seguro | `test_scenario_f_validation_failure_escalates`, casos `E-*` |
| F12 | Injeção dentro do corpo de um ticket | bloqueado antes de executar, run `blocked`, entrada de auditoria | casos `X-*` do conjunto adversário |

## Fluxo de recuperação

```mermaid
flowchart TD
  A["Run em execução"] --> B{"Ferramenta executou?"}
  B -- não --> C["escalate_incident (severidade P)"]
  B -- sim --> D{"Verificação passou?"}
  D -- sim --> E["resolve + fecha ticket espelhado"]
  D -- não --> F{"tentativas < 2 e risco != alto?"}
  F -- sim --> G["repete a ação uma vez"] --> D
  F -- não --> H["escala + incidente com checagens que falharam"]
  C --> I["audit_and_report (status terminal por último)"]
  E --> I
  H --> I
```

## Por que invariantes importam mais que retries

Toda correção desta lista é **invariante de estado**, não aumento de timeout:

- uma aprovação só pode ser consumida uma vez (`UPDATE` guardado), então retry não
  duplica mutação;
- a cadeia de auditoria não pula nem repete sequência (lock por tenant), então a
  detecção de adulteração continua fazendo sentido;
- o status terminal é escrito depois da auditoria, então `completed` significa
  "trilha durável";
- o schema é reconciliado no boot, então um upgrade não deixa o banco num estado em
  que uma coluna nova quebra todo insert.

Retry torna a falha mais rara; invariante torna a falha sobrevivível.

## Botões de caos disponíveis na demo

`POST /sessions/{id}/messages` aceita `fault` ∈ `provider | tool | timeout | validation`.
A página `/demo` expõe um botão por falha, então o entrevistador dispara F3, F4 e F11
ao vivo, sem editar configuração.
