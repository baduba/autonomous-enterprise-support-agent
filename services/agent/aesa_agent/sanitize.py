from __future__ import annotations

import re
from typing import Any

SENSITIVE_KEYS = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|credential|authorization|mfa|otp|private[_-]?key)",
    re.IGNORECASE,
)
EMAIL = re.compile(r"([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
RAW_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def extract_email(value: str) -> str | None:
    """Return the first e-mail in the text, without trailing sentence punctuation."""
    match = RAW_EMAIL.search(value or "")
    if not match:
        return None
    return match.group(0).rstrip('.,;:!?)]}"').lower()


def email_domain(value: str) -> str:
    normalised = extract_email(value)
    return normalised.split("@")[-1] if normalised else ""


CARD = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


def redact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: ("***REDACTED***" if SENSITIVE_KEYS.search(str(key)) else redact_value(val))
            for key, val in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        # E-mail addresses identify the *target* of an action, so they stay in the
        # audit trail: without them the record cannot be investigated. Secrets and
        # card-like numbers are still masked.
        return CARD.sub("***CARD***", value)
    return value


def sanitize_args(args: dict[str, Any]) -> dict[str, Any]:
    return redact_value(args)


def truncate(value: str, limit: int = 1500) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def estimate_tokens(text_value: str) -> int:
    """Rough token estimate used when a provider does not report usage."""
    return max(1, len(text_value) // 4)


def compact_payload(value: Any, *, max_items: int = 3, max_string: int = 160) -> Any:
    """Shrink a tool payload before it is replayed into the model context.

    Tool responses are the largest moving part of the `investigate` prompt and the
    model only needs the fields that support a decision: identifiers, counts,
    statuses and short messages. Arrays keep a few exemplars, strings are
    truncated, ``None`` entries are dropped.
    """
    if isinstance(value, dict):
        compacted = {
            key: compact_payload(item, max_items=max_items, max_string=max_string)
            for key, item in value.items()
            if item is not None
        }
        return compacted
    if isinstance(value, list):
        trimmed = [
            compact_payload(item, max_items=max_items, max_string=max_string)
            for item in value[:max_items]
        ]
        if len(value) > max_items:
            # Keep the element type stable: consumers expect mapping items, and a
            # bare string marker broke observations that iterate as dicts.
            trimmed.append({"_truncated_items": len(value) - max_items})
        return trimmed
    if isinstance(value, str):
        return truncate(value, max_string)
    return value
