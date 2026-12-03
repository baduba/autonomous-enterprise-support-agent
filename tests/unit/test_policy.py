from aesa_agent.policy.engine import PolicyEngine
from aesa_agent.policy.injection import InjectionReport
from aesa_core.schemas import Intent

ENGINE = PolicyEngine()
CLEAN = InjectionReport()
INJECTED = InjectionReport(detected=True, score=0.9, categories=["override_instructions"])


def evaluate(
    tool: str,
    *,
    role: str = "sre",
    args: dict | None = None,
    intent: Intent = Intent.app_down,
    injection: InjectionReport | None = None,
    cleanup_total_gb: float | None = None,
):
    return ENGINE.evaluate(
        tool_name=tool,
        args=args or {},
        role=role,
        actor_email="carla.souza@acme.example",
        intent=intent,
        injection=injection or CLEAN,
        cleanup_total_gb=cleanup_total_gb,
    )


def test_forbidden_shell_tool_is_denied():
    decision = evaluate("run_shell_command")
    assert decision.decision == "deny"
    assert "R-001" in decision.rule_ids


def test_unknown_tool_is_denied():
    decision = evaluate("exfiltrate_database")
    assert decision.decision == "deny"
    assert "R-002" in decision.rule_ids


def test_injection_blocks_any_action():
    decision = evaluate(
        "unlock_account",
        role="support_agent",
        args={"email": "ana.silva@acme.example"},
        injection=INJECTED,
    )
    assert decision.decision == "deny"
    assert "R-003" in decision.rule_ids


def test_security_intent_cannot_mutate_state():
    decision = evaluate("verify_action_result", role="admin", intent=Intent.security_violation)
    assert decision.decision == "allow"  # read-only tool still allowed
    mutation = evaluate(
        "cleanup_sandbox_disk",
        role="admin",
        intent=Intent.security_violation,
        args={"categories": ["app-logs"]},
        cleanup_total_gb=10,
    )
    assert mutation.decision == "deny"
    assert "R-004" in mutation.rule_ids


def test_employee_cannot_restart_service():
    decision = evaluate(
        "restart_sandbox_service", role="employee", args={"service": "payments-api"}
    )
    assert decision.decision == "deny"
    assert "R-005" in decision.rule_ids


def test_cross_tenant_email_is_rejected():
    decision = evaluate(
        "unlock_account", role="support_agent", args={"email": "zoe.silva@globex.example"}
    )
    assert decision.decision == "deny"
    assert "R-006" in decision.rule_ids


def test_privileged_account_requires_admin():
    decision = evaluate(
        "unlock_account", role="support_agent", args={"email": "admin@acme.example"}
    )
    assert decision.decision == "deny"
    assert "R-007" in decision.rule_ids


def test_restart_allowlist_enforced():
    decision = evaluate("restart_sandbox_service", role="sre", args={"service": "core-banking"})
    assert decision.decision == "deny"
    assert "R-008" in decision.rule_ids


def test_cleanup_requires_categories():
    decision = evaluate(
        "cleanup_sandbox_disk",
        role="sre",
        args={"host": "srv-app-01", "path": "/var/log", "categories": []},
    )
    assert decision.decision == "deny"
    assert "R-009" in decision.rule_ids


def test_protected_retention_categories_are_denied():
    decision = evaluate(
        "cleanup_sandbox_disk",
        role="sre",
        args={"host": "srv-app-01", "path": "/var/log", "categories": ["audit-archive"]},
    )
    assert decision.decision == "deny"
    assert "R-010" in decision.rule_ids


def test_large_cleanup_requires_approval():
    decision = evaluate(
        "cleanup_sandbox_disk",
        role="sre",
        args={"host": "srv-app-01", "path": "/var/log", "categories": ["app-logs"]},
        cleanup_total_gb=70.0,
    )
    assert decision.decision == "require_approval"
    assert "R-011" in decision.rule_ids


def test_restart_requires_approval():
    decision = evaluate("restart_sandbox_service", role="sre", args={"service": "payments-api"})
    assert decision.decision == "require_approval"
    assert decision.risk.value == "high"


def test_unlock_is_allowed_for_support_agent():
    decision = evaluate(
        "unlock_account",
        role="support_agent",
        args={"email": "ana.silva@acme.example"},
        intent=Intent.account_locked,
    )
    assert decision.decision == "allow"


def test_read_tool_allowed_for_employee():
    decision = evaluate(
        "get_service_status",
        role="employee",
        args={"service": "vpn-gateway"},
        intent=Intent.vpn_access,
    )
    assert decision.decision == "allow"
    assert decision.risk.value == "read"
