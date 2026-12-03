from aesa_core.config import Settings
from aesa_core.finops import compute_cost, financial_impact


def test_compute_cost_uses_price_table():
    cost = compute_cost("openai/gpt-4o-mini", 1_000_000, 1_000_000)
    assert cost == 0.75
    assert compute_cost("simulated/deterministic", 1000, 1000) == 0.0


def test_financial_impact_separates_measured_and_projected():
    impact = financial_impact(
        Settings(),
        sessions_total=100,
        autonomous_resolutions=70,
        inference_cost_usd=0.5,
        escalations=30,
    )
    assert impact["measured"]["autonomous_resolution_rate"] == 0.7
    assert impact["measured"]["inference_cost_usd"] == 0.5
    assert "net_savings_usd" in impact["estimated"]
    assert "not audited" in impact["disclaimer"]
