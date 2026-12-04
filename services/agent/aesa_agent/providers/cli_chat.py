from __future__ import annotations

import asyncio
import json
import shlex
import time
from typing import Any

from aesa_core.schemas import AgentDecision

from ..prompts import build_prompt_text
from ..sanitize import estimate_tokens
from .base import DecisionContext, LLMReply, ProviderError, Usage
from .litellm_provider import parse_decision

# Only agent consoles are allowed. Anything else is refused so a misconfigured
# environment can never turn the provider into arbitrary command execution.
_ALLOWED_PREFIXES = (
    "gemini",
    "claude",
    "codex",
    "ollama",
    "llm",
    "aider",
    "agy",
    "llm-chat",
    "chat-cli",
)


class CliChatProvider:
    """Bridge to an already-authenticated agent CLI (no API key, no shell).

    The command is parsed with ``shlex`` and executed with ``exec`` semantics, so no
    user-controlled string is ever interpreted by a shell. ``{prompt}`` is substituted
    into the argv element that contains it; when absent, the prompt goes to stdin.

    Structured CLIs (``agy --output-format json``) wrap the answer together with usage
    accounting; the wrapper is unwrapped so token counts and cost stay real.
    """

    name = "cli"

    def __init__(
        self,
        command: str,
        *,
        timeout: int = 120,
        model: str = "cli/console",
        input_usd_per_million: float = 0.0,
        output_usd_per_million: float = 0.0,
    ):
        if not command.strip():
            raise ProviderError("AESA_LLM_CLI_COMMAND is empty")
        self.argv = shlex.split(command)
        if not self.argv:
            raise ProviderError("AESA_LLM_CLI_COMMAND could not be parsed")
        binary = self.argv[0].rsplit("/", 1)[-1]
        if not binary.startswith(_ALLOWED_PREFIXES):
            raise ProviderError(
                f"CLI '{binary}' is not in the allowlist {_ALLOWED_PREFIXES}; "
                "refusing to execute arbitrary commands"
            )
        self.timeout = timeout
        self.model = model
        self.input_price = input_usd_per_million
        self.output_price = output_usd_per_million

    @staticmethod
    def _unwrap(payload: Any) -> tuple[str, dict[str, Any]]:
        """Return (answer text, usage dict) from a CLI envelope or raw text."""
        if isinstance(payload, dict):
            text = payload.get("response") or payload.get("result") or payload.get("content")
            usage = payload.get("usage") or {}
            if isinstance(text, str):
                return text, usage if isinstance(usage, dict) else {}
        if isinstance(payload, str):
            return payload, {}
        return json.dumps(payload), {}

    async def decide(self, context: DecisionContext) -> LLMReply:
        prompt = build_prompt_text(context)
        started = time.perf_counter()
        argv = [part.replace("{prompt}", prompt) for part in self.argv]
        use_stdin = "{prompt}" not in " ".join(self.argv)
        # Guard against ARG_MAX when the prompt travels in argv.
        if not use_stdin and len(prompt) > 100_000:
            raise ProviderError("prompt too large for CLI argv; use a provider with stdin")
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE if use_stdin else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(prompt.encode() if use_stdin else None),
                    timeout=self.timeout,
                )
            except TimeoutError as exc:
                process.kill()
                await process.wait()
                raise ProviderError(f"CLI provider timed out after {self.timeout}s") from exc
        except FileNotFoundError as exc:
            raise ProviderError(f"CLI provider binary not found: {argv[0]}") from exc

        raw = stdout.decode(errors="replace").strip()
        if process.returncode != 0:
            raise ProviderError(
                f"CLI provider exited {process.returncode}: "
                f"{stderr.decode(errors='replace')[:300] or raw[:300]}"
            )
        if not raw:
            raise ProviderError("CLI provider returned empty output")

        try:
            envelope = json.loads(raw)
        except json.JSONDecodeError:
            envelope = raw
        answer, usage = self._unwrap(envelope)
        decision: AgentDecision = parse_decision(answer)

        prompt_tokens = int(usage.get("input_tokens") or 0) or estimate_tokens(prompt)
        completion_tokens = int(usage.get("output_tokens") or 0)
        thinking_tokens = int(usage.get("thinking_tokens") or 0)
        if not completion_tokens:
            completion_tokens = estimate_tokens(answer)
        completion_tokens += thinking_tokens
        cost = (
            prompt_tokens / 1_000_000 * self.input_price
            + completion_tokens / 1_000_000 * self.output_price
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        return LLMReply(
            decision=decision,
            usage=Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=round(cost, 8),
                latency_ms=latency_ms,
                model=self.model,
                provider=self.name,
                simulated=False,
                prompt_chars=len(prompt),
            ),
            raw={
                "cli": argv[0],
                "num_turns": (envelope.get("num_turns") if isinstance(envelope, dict) else None),
            },
        )
