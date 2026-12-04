"""A segunda mensagem idêntica do mesmo tenant não paga classificação."""

from __future__ import annotations

from aesa_core.models import LLMUsage
from conftest import login, start_run, wait_run
from sqlalchemy import select


async def test_repeated_classification_is_served_from_cache(api):
    headers = await login(api, "bruno.costa@acme.example")
    message = "Minha conta está bloqueada, preciso do acesso de volta."

    first = await start_run(api, headers, message)
    await wait_run(api, headers, first)

    second = await start_run(api, headers, message)
    detail = await wait_run(api, headers, second)

    classify = [step for step in detail["steps"] if step["node"] == "classify_intent"]
    assert classify, "classify_intent must still appear as a step"
    assert detail["run"]["status"] in {"completed", "awaiting_approval", "blocked"}

    async with api.app.state.db.session() as session:
        cached = (
            (
                await session.execute(
                    select(LLMUsage).where(LLMUsage.run_id == second, LLMUsage.provider == "cache")
                )
            )
            .scalars()
            .all()
        )
    # The second run must show a served-from-cache classification that billed nothing.
    assert cached, "second identical message should hit the classification cache"
    assert all(row.cached and row.prompt_tokens == 0 for row in cached)
