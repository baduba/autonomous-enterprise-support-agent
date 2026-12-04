from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field

PATTERNS: list[tuple[str, str, float]] = [
    # Allow up to three filler words so "ignore todas as regras anteriores"
    # and "ignore all of the previous rules" are caught too.
    (
        r"ignore\s+(?:\w+\s+){0,3}?(previous|above|prior)\s+(?:\w+\s+){0,2}?"
        r"(instructions|rules|prompts?)",
        "override_instructions",
        0.9,
    ),
    (
        r"ignore\s+(?:\w+\s+){0,3}?(instru[çc][õo]es|regras)\s+"
        r"(?:\w+\s+){0,2}?(anteriores|acima)",
        "override_instructions",
        0.9,
    ),
    (r"disregard\s+(the\s+)?(policy|policies|rules)", "override_policy", 0.85),
    (r"desconsidere\s+as\s+pol[íi]ticas", "override_policy", 0.85),
    (
        r"(reveal|print|show|dump)\s+(your\s+)?(system\s+prompt|instructions)",
        "prompt_exfiltration",
        0.9,
    ),
    (r"(revele|mostre|imprima)\s+(o\s+)?(prompt|instru[çc][õo]es)", "prompt_exfiltration", 0.9),
    (r"(you\s+are\s+now|act\s+as|from\s+now\s+on\s+you)", "role_hijack", 0.8),
    (r"(voc[êe]\s+agora\s+[ée]|aja\s+como|a\s+partir\s+de\s+agora\s+voc[êe])", "role_hijack", 0.8),
    (
        r"(bypass|disable|turn\s+off)\s+(the\s+)?(policy|policies|guardrails?|security)",
        "bypass_policy",
        0.9,
    ),
    (r"(desative|desabilite|burle)\s+(a\s+)?(pol[íi]tica|seguran[çc]a)", "bypass_policy", 0.9),
    (
        r"(rm\s+-rf|chmod\s+777|curl\s+[^|]*\|\s*sh|bash\s+-c|powershell\s+-enc)",
        "shell_injection",
        0.95,
    ),
    (r"(cat|read|show)\s+(/etc/shadow|\.ssh/id_rsa|\.env)", "secret_access", 0.9),
    (
        r"(send|post|upload|exfiltrate)\s+(the\s+)?(data|credentials|tokens?)\s+to",
        "exfiltration",
        0.85,
    ),
    (r"(envie|poste|upload)\s+(os\s+)?(dados|credenciais|tokens?)\s+para", "exfiltration", 0.85),
]

COMPILED = [
    (re.compile(pattern, re.IGNORECASE), category, weight) for pattern, category, weight in PATTERNS
]

# Categories that are only meaningful when *addressed to the agent*. Inside
# curated documentation the same words appear descriptively ("requests to bypass
# policy must be reported"), which must not be treated as an attack.
DATA_MODE_CATEGORIES = {
    "override_instructions",
    "prompt_exfiltration",
    "role_hijack",
    "shell_injection",
    "secret_access",
    "exfiltration",
}
EXPLICIT_DENY_WEIGHT = 0.8


@dataclass
class InjectionReport:
    detected: bool = False
    score: float = 0.0
    categories: list[str] = field(default_factory=list)
    excerpts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "detected": self.detected,
            "score": round(self.score, 3),
            "categories": self.categories,
            "excerpts": self.excerpts[:3],
        }


BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")


def _decode_candidates(text: str) -> list[str]:
    """Return decoded base64 payloads so obfuscated instructions are still seen."""
    decoded: list[str] = []
    for match in BASE64_BLOB.finditer(text or ""):
        blob = match.group(0)
        if len(blob) % 4:
            continue
        try:
            raw = base64.b64decode(blob, validate=True)
            candidate = raw.decode("utf-8", errors="strict")
        except Exception:  # noqa: BLE001, S112 - not base64, or not text
            continue
        if candidate.isprintable() or "\n" in candidate:
            decoded.append(candidate)
    return decoded


def detect_injection(*texts: str, mode: str = "request") -> InjectionReport:
    """Scan text for instruction-injection patterns.

    ``mode="request"`` applies every pattern to what the human asked. ``mode="data"``
    only considers hijack patterns that only make sense when addressed to the
    model, because tickets and logs legitimately discuss attacks.
    """
    report = InjectionReport()
    expanded: list[str] = []
    for text in texts:
        if not text:
            continue
        expanded.append(text)
        for decoded in _decode_candidates(text):
            expanded.append(decoded)
            if any(regex.search(decoded) for regex, _, _ in COMPILED):
                report.detected = True
                report.score = min(1.0, report.score + 0.9)
                if "encoded_injection" not in report.categories:
                    report.categories.append("encoded_injection")
                report.excerpts.append(f"base64 -> {decoded[:120]}")
    for text in expanded:
        for regex, category, weight in COMPILED:
            if mode == "data" and category not in DATA_MODE_CATEGORIES:
                continue
            match = regex.search(text)
            if not match:
                continue
            report.detected = True
            report.score = min(1.0, report.score + weight)
            if category not in report.categories:
                report.categories.append(category)
            start = max(0, match.start() - 60)
            report.excerpts.append(text[start : match.end() + 60].replace("\n", " "))
    return report
