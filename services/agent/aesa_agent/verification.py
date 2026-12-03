from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aesa_core.models import Incident
from sqlalchemy import select

from .tools.models import ToolContext


@dataclass
class VerificationResult:
    passed: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "checks": self.checks, "summary": self.summary}


def _check(name: str, expected: Any, actual: Any, passed: bool | None = None) -> dict[str, Any]:
    return {
        "check": name,
        "expected": expected,
        "actual": actual,
        "passed": passed if passed is not None else expected == actual,
    }


async def verify_action(
    ctx: ToolContext, tool_name: str, args: dict[str, Any]
) -> VerificationResult:
    """Re-read state after a mutation and prove the intended effect happened.

    Verification is deliberately independent from the action response: the agent
    asks the corporate system again instead of trusting its own tool output.
    """
    try:
        if tool_name == "unlock_account":
            username = str(args.get("email", "")).split("@")[0]
            account = await ctx.sandbox.get(f"/v1/identity/accounts/{username}")
            checks = [
                _check("account.status", "active", account["status"]),
                _check("account.failed_attempts", 0, account["failed_attempts"]),
            ]
            return _result(checks, f"account {username} verified as active")

        if tool_name == "restart_sandbox_service":
            service = await ctx.sandbox.get(f"/v1/monitoring/services/{args.get('service')}")
            metrics = await ctx.sandbox.get(
                f"/v1/monitoring/services/{args.get('service')}/metrics", minutes=10
            )
            error_rate = metrics.get("latest", {}).get("error_rate")
            checks = [_check("service.status", "healthy", service["status"])]
            if error_rate is not None:
                checks.append(
                    _check(
                        "service.error_rate<=0.02",
                        True,
                        float(error_rate) <= 0.02,
                        float(error_rate) <= 0.02,
                    )
                )
            for dep in service.get("dependencies", []):
                checks.append(_check(f"dependency.{dep['name']}", "healthy", dep["status"]))
            return _result(checks, f"{args.get('service')} verified healthy")

        if tool_name == "cleanup_sandbox_disk":
            disk = await ctx.sandbox.get(f"/v1/infra/hosts/{args.get('host')}/disk")
            volume = next(
                (v for v in disk["volumes"] if v["path"] == args.get("path")), disk["volumes"][0]
            )
            checks = [
                _check("disk.used_pct<80", True, volume["used_pct"] < 80, volume["used_pct"] < 80)
            ]
            return _result(checks, f"{args.get('host')}{volume['path']} at {volume['used_pct']}%")

        if tool_name in {
            "create_incident",
            "update_incident",
            "resolve_incident",
            "escalate_incident",
        }:
            ref = args.get("ref") or ctx.db.info.get("last_incident_ref")
            if not ref:
                return VerificationResult(
                    passed=True,
                    checks=[_check("incident.ref", "present", "skipped", True)],
                    summary="no incident reference to verify",
                )
            incident = (
                await ctx.db.execute(
                    select(Incident).where(Incident.tenant_id == ctx.tenant_id, Incident.ref == ref)
                )
            ).scalar_one_or_none()
            if incident is None:
                return VerificationResult(
                    passed=False,
                    checks=[_check("incident.exists", True, False)],
                    summary=f"incident {ref} not found after update",
                )
            expected_status = {
                "create_incident": "open",
                "resolve_incident": "resolved",
                "escalate_incident": "escalated",
                "update_incident": args.get("status") or incident.status,
            }[tool_name]
            checks = [_check("incident.status", expected_status, incident.status)]
            return _result(checks, f"incident {ref} verified as {incident.status}")

        return VerificationResult(
            passed=True,
            checks=[_check("read_only", "no state change expected", "ok")],
            summary="read-only action requires no verification",
        )
    except Exception as exc:  # noqa: BLE001 - verification failure is a first-class outcome
        return VerificationResult(
            passed=False,
            checks=[_check("verification.executed", True, False)],
            summary=f"verification could not complete: {type(exc).__name__}: {exc}",
        )


def _result(checks: list[dict[str, Any]], summary: str) -> VerificationResult:
    passed = all(check["passed"] for check in checks)
    evidence = [
        {
            "kind": "verification",
            "check": check["check"],
            "expected": check["expected"],
            "actual": check["actual"],
            "passed": check["passed"],
        }
        for check in checks
    ]
    return VerificationResult(passed=passed, checks=checks, summary=summary, evidence=evidence)
