from __future__ import annotations

import asyncio
import shlex
import time

from aesa_core.schemas import AgentDecision

from ..prompts import build_prompt_text
from ..sanitize import estimate_tokens
from .base import DecisionContext, LLMReply, ProviderError, Usage
from .litellm_provider import parse_decision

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
    """Bridge to an interactive chat CLI already authenticated on the host.

    Useful when a vendor offers a logged-in console but no API key. The command is
    parsed with ``shlex`` and executed without a shell, so no user-controlled string
    is ever interpreted by ``sh``. The prompt is delivered on stdin, or substituted
    for the literal ``{prompt}`` placeholder when the CLI needs it as an argument.

    The operator must install and authenticate the CLI; AESA never handles the
    vendor credentials.
    """

    name = "cli"

    def __init__(self, command: str, *, timeout: int = 60, model: str = "cli/console"):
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

    async def decide(self, context: DecisionContext) -> LLMReply:
        prompt = build_prompt_text(context)
        started = time.perf_counter()
        argv = [part.replace("{prompt}", prompt) for part in self.argv]
        use_stdin = "{prompt}" not in " ".join(self.argv)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE if use_stdin else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(prompt.encode() if use_stdin else None), timeout=self.timeout
            )
        except TimeoutError as exc:
            raise ProviderError(f"CLI provider timed out after {self.timeout}s") from exc
        except FileNotFoundError as exc:
            raise ProviderError(f"CLI provider binary not found: {argv[0]}") from exc
        if process.returncode != 0:
            raise ProviderError(
                f"CLI provider exited {process.returncode}: {stderr.decode(errors='replace')[:300]}"
            )
        decision: AgentDecision = parse_decision(stdout.decode(errors="replace"))
        latency_ms = int((time.perf_counter() - started) * 1000)
        return LLMReply(
            decision=decision,
            usage=Usage(
                prompt_tokens=estimate_tokens(prompt),
                completion_tokens=estimate_tokens(stdout.decode(errors="replace")),
                cost_usd=0.0,
                latency_ms=latency_ms,
                model=self.model,
                provider=self.name,
                simulated=False,
            ),
            raw={"cli": self.argv[0]},
        )
