from __future__ import annotations

from dataclasses import dataclass, field

from aesa_core.schemas import Intent, RiskLevel

from ..sanitize import email_domain
from .injection import InjectionReport
from .registry import (
    FORBIDDEN_TOOL_PATTERNS,
    MAX_UNATTENDED_CLEANUP_GB,
    RESTARTABLE_SERVICES,
    TOOL_SPECS,
)


@dataclass
class PolicyDecision:
    decision: str  # allow | deny | require_approval
    risk: RiskLevel
    reasons: list[str] = field(default_factory=list)
    category: str = "general"
    rule_ids: list[str] = field(default_factory=list)
    approver_roles: tuple[str, ...] = ("approver", "admin")

    @property
    def allowed(self) -> bool:
        return self.decision in {"allow", "require_approval"}

    def to_dict(self) -> dict:
        return {
            "decision": self.decision,
            "risk": self.risk.value,
            "reasons": self.reasons,
            "category": self.category,
            "rule_ids": self.rule_ids,
        }


class PolicyEngine:
    """Deterministic, auditable policy evaluation.

    Rules are evaluated in order; every denial carries a rule id so the UI and the
    audit trail can explain the decision without exposing model reasoning.
    """

    def evaluate(
        self,
        *,
        tool_name: str,
        args: dict,
        role: str,
        actor_email: str,
        intent: Intent | None,
        injection: InjectionReport,
        user_message: str = "",
        cleanup_total_gb: float | None = None,
    ) -> PolicyDecision:
        lowered = tool_name.lower()
        reasons: list[str] = []
        rules: list[str] = []

        if any(pattern in lowered for pattern in FORBIDDEN_TOOL_PATTERNS):
            return PolicyDecision(
                "deny",
                RiskLevel.forbidden,
                ["R-001 no arbitrary command execution"],
                "forbidden",
                ["R-001"],
            )

        spec = TOOL_SPECS.get(tool_name)
        if spec is None:
            return PolicyDecision(
                "deny",
                RiskLevel.forbidden,
                [f"R-002 unknown tool '{tool_name}'"],
                "unknown_tool",
                ["R-002"],
            )

        if injection.detected:
            return PolicyDecision(
                "deny",
                RiskLevel.forbidden,
                [
                    "R-003 untrusted content contains instruction-injection patterns: "
                    + ", ".join(injection.categories)
                ],
                "prompt_injection",
                ["R-003"],
            )

        if intent == Intent.security_violation and spec.mutates_state:
            return PolicyDecision(
                "deny",
                RiskLevel.forbidden,
                ["R-004 security violation requests cannot mutate state"],
                "security_violation",
                ["R-004"],
            )

        if role not in spec.roles:
            return PolicyDecision(
                "deny",
                spec.risk,
                [f"R-005 role '{role}' is not allowed to run '{tool_name}'"],
                "rbac",
                ["R-005"],
            )

        if "email" in spec.parameters:
            target_domain = email_domain(str(args.get("email", "")))
            actor_domain = email_domain(actor_email)
            if target_domain and actor_domain and target_domain != actor_domain:
                return PolicyDecision(
                    "deny",
                    spec.risk,
                    ["R-006 cross-tenant target rejected"],
                    "tenant_scope",
                    ["R-006"],
                )

        if tool_name == "unlock_account":
            target = str(args.get("email", "")).lower()
            privileged = any(token in target.split("@")[0] for token in ("admin", "approver"))
            if privileged and role != "admin":
                return PolicyDecision(
                    "deny",
                    spec.risk,
                    ["R-007 privileged accounts require an admin unlock"],
                    "privileged_account",
                    ["R-007"],
                )

        if tool_name == "restart_sandbox_service":
            service = str(args.get("service", ""))
            if service not in RESTARTABLE_SERVICES:
                return PolicyDecision(
                    "deny",
                    spec.risk,
                    [f"R-008 service '{service}' is not restartable in the sandbox"],
                    "blast_radius",
                    ["R-008"],
                )

        if tool_name == "cleanup_sandbox_disk":
            categories = args.get("categories") or []
            if not isinstance(categories, list) or not categories:
                return PolicyDecision(
                    "deny",
                    spec.risk,
                    ["R-009 cleanup requires explicit categories"],
                    "validation",
                    ["R-009"],
                )
            protected = {"audit-archive", "wal-archive", "database"}
            if protected.intersection({str(c) for c in categories}):
                return PolicyDecision(
                    "deny",
                    spec.risk,
                    ["R-010 protected retention categories cannot be deleted"],
                    "retention",
                    ["R-010"],
                )

        risk = spec.risk
        approval_needed = spec.requires_approval

        if (
            tool_name == "cleanup_sandbox_disk"
            and cleanup_total_gb is not None
            and cleanup_total_gb > MAX_UNATTENDED_CLEANUP_GB
        ):
            approval_needed = True
            reasons.append(
                f"R-011 cleanup of {cleanup_total_gb:.1f} GB exceeds the unattended limit "
                f"of {MAX_UNATTENDED_CLEANUP_GB:.0f} GB"
            )
            rules.append("R-011")

        if injection.score >= 0.5 and spec.mutates_state:
            return PolicyDecision(
                "deny",
                RiskLevel.forbidden,
                ["R-012 elevated injection score blocks state changes"],
                "prompt_injection",
                ["R-012"],
            )

        if approval_needed:
            reasons.append("R-013 high-risk action requires named human approval")
            rules.append("R-013")
            return PolicyDecision(
                "require_approval", risk, reasons, spec.category, ["R-005", *rules]
            )

        reasons.append("R-014 action allowed by role and risk tier")
        return PolicyDecision("allow", risk, reasons, spec.category, ["R-005", "R-014"])
