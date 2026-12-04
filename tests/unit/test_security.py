from aesa_core.config import Settings
from aesa_core.security import (
    Principal,
    create_access_token,
    decode_access_token,
    has_permission,
    hash_password,
    redact,
    verify_password,
)


def test_password_hash_is_salted_and_verifiable():
    first = hash_password("correct horse battery staple")
    second = hash_password("correct horse battery staple")
    assert first != second
    assert verify_password("correct horse battery staple", first)
    assert not verify_password("wrong", first)


def test_jwt_roundtrip_and_issuer():
    settings = Settings(jwt_secret="x" * 40, jwt_ttl_seconds=60)
    principal = Principal(
        user_id="u1", tenant_id="t1", email="a@b.example", full_name="A B", role="sre"
    )
    token, ttl = create_access_token(principal, settings)
    decoded = decode_access_token(token, settings)
    assert decoded.user_id == "u1"
    assert decoded.tenant_id == "t1"
    assert decoded.role == "sre"
    assert ttl == 60


def test_rbac_matrix():
    assert has_permission("employee", "session:write")
    assert not has_permission("employee", "approval:decide")
    assert has_permission("approver", "approval:decide")
    assert not has_permission("auditor", "session:write")
    assert has_permission("admin", "admin:reset")


def test_redact_keeps_last_characters_only():
    masked = redact("super-secret-token")
    assert masked.endswith("oken")
    assert masked.count("*") >= 10


def test_sanitize_keeps_action_target_but_masks_secrets():
    from aesa_agent.sanitize import sanitize_args

    clean = sanitize_args(
        {
            "email": "ana.silva@acme.example",
            "password": "hunter2",
            "access_token": "abc123",
            "card": "4111 1111 1111 1111",
            "reason": "identity verified",
        }
    )
    assert clean["email"] == "ana.silva@acme.example"
    assert clean["password"] == "***REDACTED***"
    assert clean["access_token"] == "***REDACTED***"
    assert clean["card"] == "***CARD***"
    assert clean["reason"] == "identity verified"
