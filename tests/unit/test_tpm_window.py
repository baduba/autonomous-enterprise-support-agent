"""TPM distribuído: reserva antes da chamada e acerto depois.

O ponto sutil é a janela entre despachar e receber: sem reservar, N chamadas
concorrentes passam pelo mesmo "used < limit" e estouram o teto do provedor.
"""

from __future__ import annotations

import asyncio

import pytest
from aesa_core.distributed import TokenWindow


async def test_concurrent_reservations_cannot_exceed_the_limit():
    window = TokenWindow()
    key = TokenWindow.key("t", "simulated", "model-a", "202601011200")

    results = await asyncio.gather(
        *(window.reserve(key, tokens=300, limit=1000) for _ in range(10))
    )
    assert sum(1 for allowed in results if allowed) == 3, "3 x 300 = 900; a 4ª estouraria"
    assert await window.used(key) == pytest.approx(900)


async def test_reconcile_gives_back_what_was_not_used():
    window = TokenWindow()
    key = TokenWindow.key("t", "simulated", "model-a", "202601011200")
    await window.reserve(key, tokens=800, limit=1000)
    await window.reconcile(key, delta=150 - 800)  # gastou 150 de 800 reservados
    assert await window.used(key) == pytest.approx(150)


async def test_reconcile_never_goes_negative():
    window = TokenWindow()
    key = TokenWindow.key("t", "p", "m", "202601011200")
    await window.reserve(key, tokens=100, limit=1000)
    await window.reconcile(key, delta=-500)
    assert await window.used(key) == 0


async def test_limit_zero_disables_the_window():
    window = TokenWindow()
    key = TokenWindow.key("t", "p", "m", "202601011200")
    for _ in range(50):
        assert await window.reserve(key, tokens=10_000, limit=0) is True
    assert await window.used(key) == 0, "sem limite, nada é contabilizado"


async def test_windows_are_isolated_per_tenant_and_model():
    window = TokenWindow()
    a = TokenWindow.key("tenant-a", "p", "model-a", "202601011200")
    b = TokenWindow.key("tenant-b", "p", "model-a", "202601011200")
    c = TokenWindow.key("tenant-a", "p", "model-b", "202601011200")
    assert await window.reserve(a, tokens=1000, limit=1000) is True
    assert await window.reserve(a, tokens=1, limit=1000) is False
    assert await window.reserve(b, tokens=1000, limit=1000) is True
    assert await window.reserve(c, tokens=1000, limit=1000) is True
