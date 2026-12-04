"""The CLI provider must stay a thin, safe bridge to an authenticated console."""

from __future__ import annotations

import json

import pytest
from aesa_agent.providers.base import DecisionContext, ProviderError
from aesa_agent.providers.cli_chat import CliChatProvider


def context() -> DecisionContext:
    return DecisionContext(
        stage="classify",
        user_message="minha conta está bloqueada",
        role="support_agent",
        allowed_tools=["unlock_account"],
    )


def test_rejects_binaries_outside_the_allowlist():
    with pytest.raises(ProviderError):
        CliChatProvider("rm -rf /tmp/x --print={prompt}")
    with pytest.raises(ProviderError):
        CliChatProvider("bash -c 'echo hi'")


def test_rejects_empty_command():
    with pytest.raises(ProviderError):
        CliChatProvider("   ")


def test_parses_console_envelope_with_usage():
    envelope = {
        "status": "SUCCESS",
        "response": json.dumps(
            {
                "intent": "account_locked",
                "severity": "P3",
                "confidence": 0.8,
                "rationale": "locked account",
                "action_tool": "unlock_account",
                "action_args": {"email": "ana.silva@acme.example"},
            }
        ),
        "usage": {"input_tokens": 12000, "output_tokens": 40, "thinking_tokens": 10},
        "num_turns": 1,
    }
    answer, usage = CliChatProvider._unwrap(envelope)
    assert json.loads(answer)["action_tool"] == "unlock_account"
    assert usage["input_tokens"] == 12000


def test_plain_text_output_is_treated_as_the_answer():
    answer, usage = CliChatProvider._unwrap('```json\n{"intent": "unknown"}\n```')
    assert "intent" in answer
    assert usage == {}


def test_cost_uses_configured_price(monkeypatch):
    provider = CliChatProvider(
        "agy --print={prompt}",
        model="cli/agy",
        input_usd_per_million=2.0,
        output_usd_per_million=8.0,
    )
    assert provider.input_price == 2.0
    assert provider.output_price == 8.0
    assert provider.model == "cli/agy"


async def test_prompt_placeholder_is_substituted_not_shell_expanded(tmp_path):
    script = tmp_path / "agy"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json,sys\n"
        "prompt = sys.argv[1]\n"
        "print(json.dumps({'response': json.dumps({'intent': 'unknown', 'severity': 'P4',"
        " 'confidence': 0.1, 'rationale': prompt[:20], 'action_tool': None}),"
        " 'usage': {'input_tokens': 5, 'output_tokens': 7}}))\n"
    )
    script.chmod(0o755)
    provider = CliChatProvider(f"{script} {{prompt}}", timeout=20)
    reply = await provider.decide(context())
    assert reply.decision.intent.value == "unknown"
    assert reply.usage.prompt_tokens == 5
    assert reply.usage.completion_tokens == 7
    assert reply.usage.simulated is False
