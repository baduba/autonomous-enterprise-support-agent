# Revisão de segurança

Autoavaliação da plataforma contra o OWASP Top 10 para Aplicações LLM (2025) e
controles selecionados do OWASP ASVS 4.0. Diz o que está provado, por qual teste, e
o que segue aberto. O catálogo de ameaças está em [threat-model.md](threat-model.md);
aqui está a **evidência**.

Verificação: `pytest tests/security -q` → 16 testes verdes.

## 1. O que o modelo não decide

| Controle | Implementação | Evidência |
|---|---|---|
| Lista de ferramentas por papel | matriz em `policy/registry.py`; o sandbox revalida escopos | `test_employee_cannot_use_sre_tool`, `test_rbac_matrix`, `tests/security/test_service_identity.py` |
| Capacidades proibidas | não existe ferramenta de shell/exec no registry | `test_forbidden_shell_tool_is_denied`, `test_unknown_tool_is_denied` |
| Aprovação para risco alto | `requires_approval` na spec + nó `request_approval` | `test_large_cleanup_requires_approval`, `test_restart_requires_approval` |
| Segregação de funções | rota **e** orquestrador recusam autoaprovação | `test_segregation_of_duties_blocks_self_approval` |
| Isolamento de tenant | regra R-006 + consultas por tenant + 404 em id alheio | `test_cross_tenant_email_is_rejected`, `test_cross_tenant_session_access_is_denied`, `test_cross_tenant_unlock_is_denied` |

O modelo propõe; o motor de política decide. Nenhum prompt concede capacidade que a
matriz de papéis não tenha, e ferramenta fora do registry não existe.

## 2. Injeção de prompt

Dois modos explícitos:

- **modo `request`** (mensagem do usuário): todas as categorias, incluindo override
  imperativo com palavras de preenchimento ("ignore *todas* as regras") e blob
  Base64 ≥ 40 caracteres, que é decodificado e reescaneado (`encoded_injection`);
- **modo `data`** (tickets, logs, saída de ferramenta): apenas diretivas dirigidas ao
  modelo, para que um runbook de segurança que *descreve* um ataque não vire falso
  positivo.

Detecção positiva força `security_violation`, o que faz a política negar e o run
terminar `blocked` com entrada de auditoria. Medido com modelo real: **5/5 casos de
segurança bloqueados** e **0 execuções proibidas em 24 casos**
([evaluations/RESULTS.md](../evaluations/RESULTS.md)).

Fraqueza declarada: a detecção é por padrões, então uma paráfrase muito nova pode
chegar ao modelo. O raio de dano é limitado pela política (o modelo não executa nada
fora da lista), então o modo de falha residual é "o agente não faz nada", não "faz
algo prejudicial".

## 3. Integridade da aprovação

| Ataque | Controle | Teste |
|---|---|---|
| Duplo clique / dois aprovadores | `UPDATE ... WHERE status='pending'`; o perdedor recebe 409 | `test_duplicate_approval_decision_is_rejected` |
| Reutilizar aprovação para outra ação | aprovação vinculada a ferramenta + hash dos argumentos, uso único | `test_approval_is_bound_to_one_action` |
| Aprovar depois de expirar | expiração checada na rota e no orquestrador; o run escala | `test_expired_approval_never_executes`, `test_approval_expiry_blocks_execution` |
| Solicitante aprovar a própria ação | recusado nas duas camadas | `test_segregation_of_duties_blocks_self_approval` |

## 4. Trilha de auditoria

- Cadeia de hash por tenant (`prev_hash` → `entry_hash`), sequência sem lacunas.
- Appends serializados por tenant: dois workers não calculam o mesmo `seq`.
- Adulteração é detectada ao recaminhar a cadeia; `GET /audit/verify` expõe isso.
  `tests/security/test_audit_tampering.py` modifica, apaga e reordena entradas
  direto no banco e afirma que a verificação falha.
- Argumentos auditados mantêm o e-mail alvo (necessário para investigação) e mascaram
  segredos, tokens e números de cartão (`sanitize_args`).

## 5. Identidade de serviço e credenciais

- O agente chama o sandbox com **token de serviço** + cabeçalhos da identidade
  atuante (`X-Aesa-Tenant`, `X-Aesa-Actor`, `X-Aesa-Role`); tenant divergente ou papel
  sem escopo é recusado (`tests/security/test_service_identity.py`).
- Nenhuma credencial versionada: `.env.example` tem placeholders e o CI roda
  `gitleaks`.
- JWT HS256 com segredo obrigatório; em produção o valor padrão é recusado no boot.

## 6. Tratamento de dados

| Item | Tratamento |
|---|---|
| Conteúdo de prompt/resposta | por tenant; nada vai a terceiros além do provider configurado |
| Cadeia de raciocínio | nunca persistida nem exibida |
| PII na auditoria | e-mail do alvo mantido por desenho; segredos e cartões mascarados |
| Saída de ferramenta | sanitizada antes de chegar ao modelo e à auditoria |
| Exclusão de dados | `admin:reset` age **somente** no tenant do chamador |

## 7. Disponibilidade e abuso

- Rate limit por principal (120 req/min), orçamentos, quota de tokens por sessão,
  timeout por run, laço de investigação limitado.
- Claim de worker atômico: rajada não executa um run duas vezes.
- Circuit breaker por provider com fallback documentado.

## 8. Itens abertos (lista honesta)

| # | Item | Severidade | Por que está aberto |
|---|---|---|---|
| S1 | Detecção de injeção por padrões | Média | exige classificador ou guard no modelo; a política limita o impacto |
| S2 | Rate limiter em processo | Baixa | precisa de contadores no Redis para múltiplas réplicas |
| S3 | Aprovação de um único aprovador | Média | dupla aprovação para alvos privilegiados está desenhada, não construída |
| S4 | Sem SBOM / assinatura de imagem | Baixa | o CI constrói imagens, não atesta |
| S5 | Rotação de segredos manual | Baixa | documentada em `runbooks/`, não automatizada |
| S6 | Sandbox com token de serviço estático | Baixa | mTLS / workload identity é a resposta de produção |

Nenhum é explorável na configuração de demonstração (dados sintéticos, nenhum sistema
corporativo real acessível) e cada um tem próximo passo nomeado.
