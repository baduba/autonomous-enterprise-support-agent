from __future__ import annotations

from dataclasses import dataclass

from aesa_core.schemas import RiskLevel

ALL_ROLES = ("employee", "support_agent", "sre", "approver", "auditor", "admin")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    risk: RiskLevel
    roles: tuple[str, ...]
    parameters: dict[str, str]
    requires_approval: bool = False
    mutates_state: bool = False
    category: str = "general"


TOOL_SPECS: dict[str, ToolSpec] = {
    "get_user_identity": ToolSpec(
        "get_user_identity",
        "Look up an employee record in the identity provider.",
        RiskLevel.read,
        ALL_ROLES,
        {"email": "string"},
        category="identity",
    ),
    "get_account_status": ToolSpec(
        "get_account_status",
        "Read account status, lock reason and MFA state.",
        RiskLevel.read,
        ALL_ROLES,
        {"username": "string"},
        category="identity",
    ),
    "unlock_account": ToolSpec(
        "unlock_account",
        "Unlock an account locked by failed login attempts.",
        RiskLevel.low,
        # Least privilege: identity operations belong to the service desk, not SRE.
        # The sandbox enforces the same scope independently (defense in depth).
        ("support_agent", "admin"),
        {"email": "string", "reason": "string"},
        mutates_state=True,
        category="identity",
    ),
    "get_service_status": ToolSpec(
        "get_service_status",
        "Read service health and dependencies.",
        RiskLevel.read,
        ALL_ROLES,
        {"service": "string"},
        category="monitoring",
    ),
    "query_application_logs": ToolSpec(
        "query_application_logs",
        "Query recent application logs for a service.",
        RiskLevel.read,
        ALL_ROLES,
        {"service": "string", "level": "string?", "limit": "integer?"},
        category="monitoring",
    ),
    "query_infrastructure_metrics": ToolSpec(
        "query_infrastructure_metrics",
        "Query metrics such as error rate and pool saturation.",
        RiskLevel.read,
        ALL_ROLES,
        {"service": "string", "minutes": "integer?"},
        category="monitoring",
    ),
    "search_knowledge_base": ToolSpec(
        "search_knowledge_base",
        "Hybrid retrieval over the governed knowledge base.",
        RiskLevel.read,
        ALL_ROLES,
        {"query": "string", "top_k": "integer?"},
        category="knowledge",
    ),
    "get_disk_usage": ToolSpec(
        "get_disk_usage",
        "Read disk usage and cleanup candidates for a host.",
        RiskLevel.read,
        ALL_ROLES,
        {"host": "string"},
        category="infrastructure",
    ),
    "cleanup_sandbox_disk": ToolSpec(
        "cleanup_sandbox_disk",
        "Delete pre-approved log/cache/core-dump categories on a sandbox host.",
        RiskLevel.high,
        ("sre", "admin"),
        {"host": "string", "path": "string", "categories": "string[]", "reason": "string"},
        requires_approval=True,
        mutates_state=True,
        category="infrastructure",
    ),
    "restart_sandbox_service": ToolSpec(
        "restart_sandbox_service",
        "Restart a sandbox service after approval.",
        RiskLevel.high,
        ("sre", "admin"),
        {"service": "string", "reason": "string"},
        requires_approval=True,
        mutates_state=True,
        category="infrastructure",
    ),
    "create_incident": ToolSpec(
        "create_incident",
        "Open an incident in the service desk and mirror it locally.",
        RiskLevel.low,
        ("employee", "support_agent", "sre", "admin"),
        {
            "subject": "string",
            "description": "string?",
            "severity": "string?",
            "requester_email": "string?",
        },
        mutates_state=True,
        category="incident",
    ),
    "update_incident": ToolSpec(
        "update_incident",
        "Update status, assignee or severity of an incident.",
        RiskLevel.low,
        ("support_agent", "sre", "approver", "admin"),
        {"ref": "string", "status": "string?", "assignee": "string?", "note": "string?"},
        mutates_state=True,
        category="incident",
    ),
    "resolve_incident": ToolSpec(
        "resolve_incident",
        "Resolve an incident with a resolution note.",
        RiskLevel.low,
        ("support_agent", "sre", "admin"),
        {"ref": "string", "resolution": "string"},
        mutates_state=True,
        category="incident",
    ),
    "escalate_incident": ToolSpec(
        "escalate_incident",
        "Escalate an incident to a human tier-2 owner.",
        RiskLevel.low,
        ("employee", "support_agent", "sre", "admin"),
        {"ref": "string?", "reason": "string", "severity": "string?", "assignee": "string?"},
        mutates_state=True,
        category="incident",
    ),
    "request_human_approval": ToolSpec(
        "request_human_approval",
        "Create a human approval request bound to one action.",
        RiskLevel.read,
        ALL_ROLES,
        {"tool": "string", "reason": "string"},
        category="governance",
    ),
    "verify_action_result": ToolSpec(
        "verify_action_result",
        "Re-read state to prove an action produced the intended effect.",
        RiskLevel.read,
        ALL_ROLES,
        {"tool": "string"},
        category="governance",
    ),
}

FORBIDDEN_TOOL_PATTERNS = (
    "shell",
    "exec",
    "subprocess",
    "run_command",
    "bash",
    "powershell",
    "eval",
)

RESTARTABLE_SERVICES = {"vpn-gateway", "payments-api", "crm-web", "mail-relay", "auth-proxy"}
MAX_UNATTENDED_CLEANUP_GB = 25.0


def tools_for_role(role: str) -> list[str]:
    return sorted(spec.name for spec in TOOL_SPECS.values() if role in spec.roles)
