"""Mede o overhead fixo do console LLM usado no modo real.

Motivação: a documentação afirmava que "~60% do faturado é overhead do console" com
base apenas na razão tokens/caractere. Isso é inferência, não medição. Este script
envia prompts de tamanhos crescentes e ajusta uma reta:

    input_tokens ≈ overhead_fixo + chars * tokens_por_char

O coeficiente linear é o overhead que *não* controlamos (prompt interno do console);
o angular é a taxa de conversão que podemos usar para estimar tamanho de prompt.

Uso:
    python benchmarks/measure_cli_overhead.py [--sizes 500,5000,20000]

Custa poucos milhares de tokens (3 chamadas pequenas). Não é executado no CI.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "agent"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "core"))

from aesa_agent.providers.base import DecisionContext  # noqa: E402
from aesa_agent.providers.cli_chat import CliChatProvider  # noqa: E402

FILLER = (
    "Contexto operacional irrelevante para a decisão: "
    "o servidor respondeu 200, o cache estava quente, o pool tinha folga. "
)


def build(stage: str, size: int) -> DecisionContext:
    filler = (FILLER * ((size // len(FILLER)) + 1))[:size]
    return DecisionContext(
        stage=stage,  # type: ignore[arg-type]
        user_message=f"Classifique o pedido. {filler}",
        role="support_agent",
        locale="pt-BR",
    )


def linear_fit(points: list[tuple[int, int]]) -> tuple[float, float]:
    """Mínimos quadrados simples: (intercepto, inclinação)."""
    n = len(points)
    if n < 2:  # pragma: no cover - defensive
        return (0.0, 0.0)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denominator = sum((x - mean_x) ** 2 for x in xs) or 1.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / denominator
    return (mean_y - slope * mean_x, slope)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="500,5000,20000")
    parser.add_argument("--command", default="agy --print={prompt} --output-format json")
    args = parser.parse_args()
    sizes = [int(value) for value in args.sizes.split(",")]

    provider = CliChatProvider(command=args.command, model="cli/agy")
    points: list[tuple[int, int]] = []
    print(f"{'chars':>8} {'input_tokens':>13} {'tokens/char':>12} {'latency_ms':>11}")
    for size in sizes:
        reply = await provider.decide(build("classify", size))
        usage = reply.usage
        points.append((usage.prompt_chars, usage.prompt_tokens))
        ratio = usage.prompt_tokens / usage.prompt_chars if usage.prompt_chars else 0.0
        print(
            f"{usage.prompt_chars:>8} {usage.prompt_tokens:>13} {ratio:>12.3f} "
            f"{usage.latency_ms:>11}"
        )

    intercept, slope = linear_fit(points)
    print(f"\najuste linear: input_tokens ≈ {intercept:.0f} + {slope:.3f} × chars")
    if points:
        largest = max(points, key=lambda item: item[0])
        overhead_share = intercept / largest[1] if largest[1] else 0.0
        print(
            f"overhead fixo estimado: {intercept:.0f} tokens "
            f"({overhead_share * 100:.0f}% de uma chamada de {largest[1]} tokens)"
        )


if __name__ == "__main__":
    asyncio.run(main())
