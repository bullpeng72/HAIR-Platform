"""SSO/OIDC 로그인(2026-12-29, 경쟁 제품 벤치마크 — README "SSO/OIDC 연동은 아직 없음" 한계 해소)."""

from __future__ import annotations

import time
from unittest.mock import patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from hair_platform import env_setup, oidc
from hair_platform.auth import Role, create_user

ISSUER = "https://idp.example.com"
CLIENT_ID = "hair-platform-client"
CLIENT_SECRET = "s3cr3t"


@pytest.fixture
def oidc_env(monkeypatch):
    monkeypatch.setenv("HAIR_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("HAIR_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("HAIR_OIDC_CLIENT_SECRET", CLIENT_SECRET)


@pytest.fixture
def rsa_keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key, key.public_key()


def _jwk_for(public_key, kid: str) -> dict:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(public_key, as_dict=True)
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return jwk


def _sign(private_key, kid: str, claims: dict) -> str:
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": kid})


def test_config_and_enabled_require_all_three_values(monkeypatch):
    monkeypatch.delenv("HAIR_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("HAIR_OIDC_CLIENT_ID", raising=False)
    monkeypatch.delenv("HAIR_OIDC_CLIENT_SECRET", raising=False)
    assert oidc.config() is None
    assert oidc.enabled() is False
    monkeypatch.setenv("HAIR_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("HAIR_OIDC_CLIENT_ID", CLIENT_ID)
    assert oidc.enabled() is False  # client_secret 없음
    monkeypatch.setenv("HAIR_OIDC_CLIENT_SECRET", CLIENT_SECRET)
    assert oidc.enabled() is True
    cfg = oidc.config()
    assert cfg is not None
    assert cfg.scope == "openid email profile"  # 기본값
    assert cfg.default_role == "viewer"  # 기본값


def test_build_authorize_url_includes_state_and_nonce(oidc_env):
    cfg = oidc.config()
    assert cfg is not None
    with patch.object(oidc, "_discover", return_value={"authorization_endpoint": f"{ISSUER}/authorize"}):
        url, state, nonce = oidc.build_authorize_url(cfg, "https://hair.example.com/auth/oidc/callback")
    assert url.startswith(f"{ISSUER}/authorize?")
    assert f"client_id={CLIENT_ID}" in url
    assert f"state={state}" in url
    assert f"nonce={nonce}" in url
    assert state != nonce  # 서로 다른 무작위 값


def test_verify_id_token_accepts_correctly_signed_token(oidc_env, rsa_keys):
    private_key, public_key = rsa_keys
    cfg = oidc.config()
    assert cfg is not None
    now = int(time.time())
    token = _sign(private_key, "key-1", {
        "iss": ISSUER, "aud": CLIENT_ID, "sub": "user-sub-123",
        "nonce": "the-nonce", "exp": now + 300, "iat": now,
        "email": "alice@example.com", "email_verified": True,
    })
    jwks = {"keys": [_jwk_for(public_key, "key-1")]}
    with patch.object(oidc, "_discover", return_value={"jwks_uri": f"{ISSUER}/jwks"}), \
         patch.object(oidc, "_fetch_jwks", return_value=jwks):
        claims = oidc.verify_id_token(cfg, token, "the-nonce")
    assert claims["sub"] == "user-sub-123"
    assert claims["email"] == "alice@example.com"


def test_verify_id_token_rejects_nonce_mismatch(oidc_env, rsa_keys):
    private_key, public_key = rsa_keys
    cfg = oidc.config()
    now = int(time.time())
    token = _sign(private_key, "key-1", {
        "iss": ISSUER, "aud": CLIENT_ID, "sub": "user-sub-123",
        "nonce": "the-real-nonce", "exp": now + 300, "iat": now,
    })
    jwks = {"keys": [_jwk_for(public_key, "key-1")]}
    with patch.object(oidc, "_discover", return_value={"jwks_uri": f"{ISSUER}/jwks"}), \
         patch.object(oidc, "_fetch_jwks", return_value=jwks):
        with pytest.raises(oidc.IdTokenInvalid):
            oidc.verify_id_token(cfg, token, "a-different-nonce")


def test_verify_id_token_rejects_wrong_audience(oidc_env, rsa_keys):
    private_key, public_key = rsa_keys
    cfg = oidc.config()
    now = int(time.time())
    token = _sign(private_key, "key-1", {
        "iss": ISSUER, "aud": "some-other-client", "sub": "user-sub-123",
        "nonce": "n", "exp": now + 300, "iat": now,
    })
    jwks = {"keys": [_jwk_for(public_key, "key-1")]}
    with patch.object(oidc, "_discover", return_value={"jwks_uri": f"{ISSUER}/jwks"}), \
         patch.object(oidc, "_fetch_jwks", return_value=jwks):
        with pytest.raises(oidc.IdTokenInvalid):
            oidc.verify_id_token(cfg, token, "n")


def test_verify_id_token_rejects_unknown_kid(oidc_env, rsa_keys):
    private_key, public_key = rsa_keys
    cfg = oidc.config()
    now = int(time.time())
    token = _sign(private_key, "key-not-in-jwks", {
        "iss": ISSUER, "aud": CLIENT_ID, "sub": "x", "nonce": "n", "exp": now + 300, "iat": now,
    })
    jwks = {"keys": [_jwk_for(public_key, "key-1")]}
    with patch.object(oidc, "_discover", return_value={"jwks_uri": f"{ISSUER}/jwks"}), \
         patch.object(oidc, "_fetch_jwks", return_value=jwks):
        with pytest.raises(oidc.IdTokenInvalid):
            oidc.verify_id_token(cfg, token, "n")


def test_provision_creates_new_user_with_default_role(client_and_conn, oidc_env):
    _client, conn = client_and_conn
    cfg = oidc.config()
    row = oidc.provision_or_match_user(conn, cfg, {
        "sub": "idp-sub-1", "email": "new.person@example.com", "email_verified": True,
    })
    assert row["role"] == "viewer"
    assert row["auth_provider"] == "oidc"
    assert row["sso_subject"] == "idp-sub-1"
    assert row["is_active"] == 1


def test_provision_matches_existing_sso_subject_on_repeat_login(client_and_conn, oidc_env):
    _client, conn = client_and_conn
    cfg = oidc.config()
    first = oidc.provision_or_match_user(conn, cfg, {"sub": "idp-sub-2", "email": "a@example.com", "email_verified": True})
    second = oidc.provision_or_match_user(conn, cfg, {"sub": "idp-sub-2", "email": "a@example.com", "email_verified": True})
    assert first["id"] == second["id"]
    count = conn.execute("SELECT COUNT(*) AS n FROM users WHERE sso_subject = 'idp-sub-2'").fetchone()["n"]
    assert count == 1  # 두 번째 로그인이 새 계정을 또 만들지 않는다


def test_provision_links_verified_email_to_existing_local_account(client_and_conn, oidc_env):
    _client, conn = client_and_conn
    local_id = create_user(conn, "manager1_email_match", "managerpass", Role.MANAGER)
    conn.execute("UPDATE users SET email = ? WHERE id = ?", ("manager@example.com", local_id))
    conn.commit()
    cfg = oidc.config()
    row = oidc.provision_or_match_user(conn, cfg, {
        "sub": "idp-sub-manager", "email": "manager@example.com", "email_verified": True,
    })
    assert row["id"] == local_id
    assert row["role"] == "manager"  # 기존 local 계정 role 유지(default_role로 덮어쓰지 않는다)
    assert row["sso_subject"] == "idp-sub-manager"


def test_provision_does_not_link_unverified_email(client_and_conn, oidc_env):
    _client, conn = client_and_conn
    local_id = create_user(conn, "viewer_unverified", "viewerpass", Role.VIEWER)
    conn.execute("UPDATE users SET email = ? WHERE id = ?", ("unverified@example.com", local_id))
    conn.commit()
    cfg = oidc.config()
    row = oidc.provision_or_match_user(conn, cfg, {
        "sub": "idp-sub-unverified", "email": "unverified@example.com", "email_verified": False,
    })
    assert row["id"] != local_id  # 검증 안 된 이메일은 신뢰하지 않고 새 계정을 만든다


def test_sso_status_endpoint_reflects_env(client_and_conn, monkeypatch):
    client, _conn = client_and_conn
    monkeypatch.delenv("HAIR_OIDC_ISSUER", raising=False)
    assert client.get("/api/sso/status").json() == {"enabled": False}
    monkeypatch.setenv("HAIR_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("HAIR_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("HAIR_OIDC_CLIENT_SECRET", CLIENT_SECRET)
    assert client.get("/api/sso/status").json() == {"enabled": True}


def test_oidc_login_route_404_when_disabled(client_and_conn, monkeypatch):
    client, _conn = client_and_conn
    monkeypatch.delenv("HAIR_OIDC_ISSUER", raising=False)
    resp = client.get("/auth/oidc/login", follow_redirects=False)
    assert resp.status_code == 404


def test_oidc_login_route_redirects_to_idp_when_enabled(client_and_conn, oidc_env):
    client, _conn = client_and_conn
    with patch.object(oidc, "_discover", return_value={"authorization_endpoint": f"{ISSUER}/authorize"}):
        resp = client.get("/auth/oidc/login", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].startswith(f"{ISSUER}/authorize?")


def test_oidc_login_route_returns_502_not_500_when_idp_unreachable(client_and_conn, oidc_env):
    """실측 보안 라운드(2027-01-02) — `HAIR_OIDC_ISSUER`가 오타거나 네트워크 문제로 IdP discovery
    (`_discover`)가 실패하면 예전엔 처리 안 된 httpx 예외가 그대로 500으로 샜다."""
    import httpx

    client, _conn = client_and_conn
    with patch.object(oidc, "_discover", side_effect=httpx.ConnectError("name resolution failed")):
        resp = client.get("/auth/oidc/login", follow_redirects=False)
    assert resp.status_code == 502, resp.text
    assert "IdP" in resp.json()["detail"]


def test_oidc_callback_rejects_state_mismatch(client_and_conn, oidc_env):
    client, _conn = client_and_conn
    with patch.object(oidc, "_discover", return_value={"authorization_endpoint": f"{ISSUER}/authorize"}):
        client.get("/auth/oidc/login", follow_redirects=False)  # 세션에 state·nonce를 심어 둔다
    resp = client.get("/auth/oidc/callback", params={"code": "abc", "state": "not-the-real-state"},
                       follow_redirects=False)
    assert resp.status_code == 401


def test_oidc_callback_full_flow_logs_in_and_sets_session(client_and_conn, oidc_env, rsa_keys):
    client, conn = client_and_conn
    private_key, public_key = rsa_keys
    with patch.object(oidc, "_discover", return_value={"authorization_endpoint": f"{ISSUER}/authorize"}):
        login_resp = client.get("/auth/oidc/login", follow_redirects=False)
    state = login_resp.headers["location"].split("state=")[1].split("&")[0]
    nonce = login_resp.headers["location"].split("nonce=")[1].split("&")[0]
    now = int(time.time())
    id_token = _sign(private_key, "key-1", {
        "iss": ISSUER, "aud": CLIENT_ID, "sub": "idp-sub-full-flow", "nonce": nonce,
        "exp": now + 300, "iat": now, "email": "full.flow@example.com", "email_verified": True,
    })
    jwks = {"keys": [_jwk_for(public_key, "key-1")]}
    with patch.object(oidc, "_discover", return_value={"jwks_uri": f"{ISSUER}/jwks"}), \
         patch.object(oidc, "_fetch_jwks", return_value=jwks), \
         patch.object(oidc, "exchange_code", return_value={"id_token": id_token}):
        callback_resp = client.get("/auth/oidc/callback", params={"code": "abc", "state": state},
                                    follow_redirects=False)
    assert callback_resp.status_code == 302
    assert callback_resp.headers["location"] == "/"
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["username"] == "full.flow@example.com"
    row = conn.execute("SELECT * FROM users WHERE sso_subject = 'idp-sub-full-flow'").fetchone()
    assert row is not None
    assert row["role"] == "viewer"


def test_cross_check_warns_on_partial_sso_config():
    issues = env_setup.cross_check({"HAIR_OIDC_ISSUER": ISSUER})
    assert any("일부만" in msg for _level, msg in issues)


def test_cross_check_accepts_complete_sso_config():
    issues = env_setup.cross_check({
        "HAIR_OIDC_ISSUER": ISSUER, "HAIR_OIDC_CLIENT_ID": CLIENT_ID, "HAIR_OIDC_CLIENT_SECRET": CLIENT_SECRET,
    })
    assert not any("일부만" in msg for _level, msg in issues)


def test_cross_check_warns_on_non_https_issuer():
    issues = env_setup.cross_check({
        "HAIR_OIDC_ISSUER": "http://idp.example.com",
        "HAIR_OIDC_CLIENT_ID": CLIENT_ID, "HAIR_OIDC_CLIENT_SECRET": CLIENT_SECRET,
    })
    assert any("https://" in msg for _level, msg in issues)


def test_sso_vars_are_registered_in_env_setup():
    keys = {v.key for v in env_setup.ENV_VARS}
    assert {"HAIR_OIDC_ISSUER", "HAIR_OIDC_CLIENT_ID", "HAIR_OIDC_CLIENT_SECRET",
            "HAIR_OIDC_REDIRECT_URI", "HAIR_OIDC_SCOPE", "HAIR_OIDC_DEFAULT_ROLE"} <= keys


def test_oidc_callback_blocks_inactive_user(client_and_conn, oidc_env, rsa_keys):
    client, conn = client_and_conn
    private_key, public_key = rsa_keys
    cfg = oidc.config()
    existing = oidc.provision_or_match_user(conn, cfg, {
        "sub": "idp-sub-inactive", "email": "inactive@example.com", "email_verified": True,
    })
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (existing["id"],))
    conn.commit()
    with patch.object(oidc, "_discover", return_value={"authorization_endpoint": f"{ISSUER}/authorize"}):
        login_resp = client.get("/auth/oidc/login", follow_redirects=False)
    state = login_resp.headers["location"].split("state=")[1].split("&")[0]
    nonce = login_resp.headers["location"].split("nonce=")[1].split("&")[0]
    now = int(time.time())
    id_token = _sign(private_key, "key-1", {
        "iss": ISSUER, "aud": CLIENT_ID, "sub": "idp-sub-inactive", "nonce": nonce,
        "exp": now + 300, "iat": now, "email": "inactive@example.com", "email_verified": True,
    })
    jwks = {"keys": [_jwk_for(public_key, "key-1")]}
    with patch.object(oidc, "_discover", return_value={"jwks_uri": f"{ISSUER}/jwks"}), \
         patch.object(oidc, "_fetch_jwks", return_value=jwks), \
         patch.object(oidc, "exchange_code", return_value={"id_token": id_token}):
        resp = client.get("/auth/oidc/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert resp.status_code == 401
