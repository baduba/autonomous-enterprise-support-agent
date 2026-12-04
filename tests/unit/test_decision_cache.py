"""Cache exato: só classificação, sempre isolado por tenant."""

from __future__ import annotations

from aesa_agent.decision_cache import DecisionCache


def test_hit_returns_the_stored_decision():
    cache = DecisionCache()
    payload = {"intent": "account_locked", "rationale": "conta bloqueada"}
    cache.put("tenant-acme", "classify", "Minha conta está bloqueada", payload)
    assert cache.get("tenant-acme", "classify", "minha conta está  BLOQUEADA") == payload
    assert cache.stats()["hits"] == 1


def test_tenants_never_share_an_entry():
    cache = DecisionCache()
    cache.put("tenant-acme", "classify", "mesma mensagem", {"intent": "app_down"})
    assert cache.get("tenant-globex", "classify", "mesma mensagem") is None
    assert cache.stats()["misses"] == 1


def test_action_stages_are_never_cached():
    cache = DecisionCache()
    for stage in ("plan", "investigate", "compose"):
        cache.put("tenant-acme", stage, "mensagem", {"intent": "app_down"})
        assert cache.get("tenant-acme", stage, "mensagem") is None


def test_expired_entry_is_a_miss():
    cache = DecisionCache(ttl_seconds=-1)
    cache.put("tenant-acme", "classify", "mensagem", {"intent": "app_down"})
    assert cache.get("tenant-acme", "classify", "mensagem") is None


def test_lru_evicts_the_oldest_entry():
    cache = DecisionCache(max_entries=2)
    cache.put("t", "classify", "a", {"intent": "app_down"})
    cache.put("t", "classify", "b", {"intent": "app_down"})
    cache.put("t", "classify", "c", {"intent": "app_down"})
    assert cache.get("t", "classify", "a") is None
    assert cache.get("t", "classify", "c") == {"intent": "app_down"}
