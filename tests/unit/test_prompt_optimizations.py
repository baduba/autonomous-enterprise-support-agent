"""Revisão crítica das otimizações de prompt.

Cada teste aqui existe por causa de um risco concreto: chave de cache incompleta,
early stopping prematuro, compactação que apaga evidência, filtro de schema que
derruba uma intenção mal classificada, cache envenenado por fallback degradado ou
kill switch que não restaura a linha de base.
"""

from __future__ import annotations

from aesa_agent.decision_cache import DecisionCache
from aesa_agent.orchestrator import (
    ALWAYS_INCLUDED_TOOLS,
    TOOLS_BY_INTENT,
    schemas_for_intent,
)
from aesa_agent.policy.registry import tools_for_role
from aesa_agent.prompts import build_prompt_text
from aesa_agent.providers.base import DecisionContext
from aesa_agent.sanitize import compact_payload
from aesa_agent.tools.registry import tool_schemas


def _context(**overrides) -> DecisionContext:
    base = {
        "stage": "classify",
        "user_message": "minha conta está bloqueada",
        "role": "support_agent",
        "locale": "pt-BR",
    }
    base.update(overrides)
    return DecisionContext(**base)  # type: ignore[arg-type]


# --------------------------------------------------------------- chave de cache
def test_cache_key_changes_with_every_decision_dimension():
    cache = DecisionCache()
    dimensions = {"role": "support_agent", "locale": "pt-BR", "model": "cli", "prompt": "v1"}
    cache.put("tenant-acme", "classify", "mensagem", {"intent": "x"}, **dimensions)

    for changed in ("role", "locale", "model", "prompt"):
        other = dict(dimensions)
        other[changed] = "outro"
        assert cache.get("tenant-acme", "classify", "mensagem", **other) is None, changed


def test_same_message_for_another_role_is_not_reused():
    cache = DecisionCache()
    cache.put(
        "tenant-acme",
        "classify",
        "preciso de acesso",
        {"intent": "account_locked"},
        role="employee",
        locale="pt-BR",
        model="cli",
        prompt="v1",
    )
    assert (
        cache.get(
            "tenant-acme",
            "classify",
            "preciso de acesso",
            role="sre",
            locale="pt-BR",
            model="cli",
            prompt="v1",
        )
        is None
    )


# ------------------------------------------------------- kill switch de baseline
def test_kill_switch_restores_the_pre_optimization_prompt():
    names = tools_for_role("sre")
    legacy = _context(
        optimise=False,
        allowed_tools=names,
        tool_schemas=tool_schemas(names, compact=False),
    )
    optimised = _context(
        optimise=True,
        tool_schemas=schemas_for_intent("app_down", names),
    )
    legacy_prompt = build_prompt_text(legacy)
    optimised_prompt = build_prompt_text(optimised)

    assert len(legacy_prompt) > len(optimised_prompt)
    # O caminho legado mantém o catálogo na classificação e não injeta instrução de etapa.
    assert "tool_schemas" in legacy_prompt and "STAGE=classify" not in legacy_prompt
    assert "STAGE=classify" in optimised_prompt


def test_schema_compaction_only_shrinks_the_payload():
    names = tools_for_role("sre")
    full = tool_schemas(names, compact=False)
    compact = tool_schemas(names, compact=True)
    assert set(full) == set(compact)
    for name in full:
        assert set(full[name]["required"]) == set(compact[name]["required"])
        assert full[name]["parameters"].keys() == compact[name]["parameters"].keys()
    assert len(str(compact)) < len(str(full))


# ---------------------------------------------- filtro de schema por intenção
def test_intent_filter_never_removes_tools_from_the_role_catalogue():
    """O filtro é de payload, não de autorização: a política continua ampla."""
    sre_tools = set(tools_for_role("sre"))
    for intent in (*TOOLS_BY_INTENT.keys(), "intent_que_nao_existe"):
        filtered = schemas_for_intent(intent, list(sre_tools))
        assert set(filtered) <= sre_tools
    # Uma ferramenta fora do mapa continua existindo no papel; se o modelo a nomear,
    # a política decide — o filtro não a proíbe.
    assert "cleanup_sandbox_disk" not in schemas_for_intent("vpn_access", list(sre_tools))
    assert "cleanup_sandbox_disk" in sre_tools


def test_always_included_tools_survive_the_filter():
    schemas = schemas_for_intent("vpn_access", list(tools_for_role("sre")))
    for name in ALWAYS_INCLUDED_TOOLS:
        if name in tools_for_role("sre"):
            assert name in schemas


# ---------------------------------------------------------- compactação de dados
def test_compaction_keeps_the_fields_verification_needs():
    payload = {
        "service": "payments-api",
        "status": "healthy",
        "restart_count": 1,
        "error_rate": 0.0,
        "logs": [{"line": "x" * 500} for _ in range(10)],
    }
    compacted = compact_payload(payload)
    assert compacted["status"] == "healthy"
    assert compacted["restart_count"] == 1
    assert compacted["error_rate"] == 0.0
    assert len(compacted["logs"]) == 4  # 3 itens + marcador
    assert isinstance(compacted["logs"][-1], dict)


def test_compaction_marks_truncation_instead_of_silently_dropping():
    compacted = compact_payload({"items": list(range(10))})
    assert compacted["items"][-1] == {"_truncated_items": 7}
