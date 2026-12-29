"""SSO/OIDC 로그인 연동(2026-12-29, 경쟁 제품 벤치마크 — README "신뢰 인프라" 비교에서 "SSO/OIDC 연동은 아직
없음(알려진 한계)"로 적어 둔 갭을 닫는다).

표준 Authorization Code Flow(+ `state`로 CSRF 방지, `nonce`로 id_token 재생 방지)만 구현한다. Implicit·Hybrid
flow, SAML, SCIM 프로비저닝은 범위 밖이다 — 조직이 이미 쓰는 IdP(Okta·Azure AD·Google Workspace 등)가 전부
OIDC Authorization Code Flow를 지원하므로 이것만으로 충분하다.

설정은 전부 환경변수(기존 `HAIR_PLATFORM_SECRET_KEY`·`HAIR_COOKIE_SECURE`와 같은 자리, `.env`에 둘 수 있다):
- `HAIR_OIDC_ISSUER` — IdP의 issuer URL(예: `https://your-org.okta.com`). 끝에 `/.well-known/openid-configuration`를
  붙여 메타데이터를 가져온다.
- `HAIR_OIDC_CLIENT_ID` / `HAIR_OIDC_CLIENT_SECRET` — IdP에 등록한 클라이언트 자격증명.
- `HAIR_OIDC_REDIRECT_URI` — 콜백 URL(예: `https://hair.example.com/auth/oidc/callback`). 비우면 요청의
  origin으로 자동 구성한다(로컬 개발용).
- `HAIR_OIDC_SCOPE`(기본 `openid email profile`), `HAIR_OIDC_DEFAULT_ROLE`(기본 `viewer` — 처음 로그인하는
  SSO 사용자에게 줄 최소 권한. 조직 배정은 관리자가 나중에 올린다).

세 값(ISSUER·CLIENT_ID·CLIENT_SECRET)이 모두 있어야 `enabled()`가 True — 하나라도 없으면 SSO 로그인 경로는
전부 404(기존 비밀번호 로그인에는 영향 없음).
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import time
from dataclasses import dataclass

import httpx
import jwt

_DISCOVERY_CACHE_SECONDS = 3600  # IdP 메타데이터·JWKS는 자주 안 바뀐다 — 매 로그인마다 다시 받을 필요 없음
_discovery_cache: dict[str, tuple[float, dict]] = {}
_jwks_cache: dict[str, tuple[float, dict]] = {}


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str | None
    scope: str
    default_role: str


def config() -> OidcConfig | None:
    issuer = (os.environ.get("HAIR_OIDC_ISSUER") or "").strip().rstrip("/")
    client_id = (os.environ.get("HAIR_OIDC_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("HAIR_OIDC_CLIENT_SECRET") or "").strip()
    if not (issuer and client_id and client_secret):
        return None
    return OidcConfig(
        issuer=issuer,
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=(os.environ.get("HAIR_OIDC_REDIRECT_URI") or "").strip() or None,
        scope=(os.environ.get("HAIR_OIDC_SCOPE") or "").strip() or "openid email profile",
        default_role=(os.environ.get("HAIR_OIDC_DEFAULT_ROLE") or "").strip() or "viewer",
    )


def enabled() -> bool:
    return config() is not None


def _discover(issuer: str) -> dict:
    """IdP 메타데이터(`/.well-known/openid-configuration`) — authorize/token/jwks 엔드포인트 위치."""
    cached = _discovery_cache.get(issuer)
    if cached and time.monotonic() - cached[0] < _DISCOVERY_CACHE_SECONDS:
        return cached[1]
    resp = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=10)
    resp.raise_for_status()
    metadata = resp.json()
    _discovery_cache[issuer] = (time.monotonic(), metadata)
    return metadata


def _fetch_jwks(jwks_uri: str) -> dict:
    cached = _jwks_cache.get(jwks_uri)
    if cached and time.monotonic() - cached[0] < _DISCOVERY_CACHE_SECONDS:
        return cached[1]
    resp = httpx.get(jwks_uri, timeout=10)
    resp.raise_for_status()
    jwks = resp.json()
    _jwks_cache[jwks_uri] = (time.monotonic(), jwks)
    return jwks


def build_authorize_url(cfg: OidcConfig, redirect_uri: str) -> tuple[str, str, str]:
    """authorize URL, `state`, `nonce`를 반환 — 호출한 쪽이 state·nonce를 세션에 저장해 뒀다가 콜백에서 대조한다."""
    metadata = _discover(cfg.issuer)
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": redirect_uri,
        "scope": cfg.scope,
        "state": state,
        "nonce": nonce,
    }
    url = httpx.URL(metadata["authorization_endpoint"], params=params)
    return str(url), state, nonce


def exchange_code(cfg: OidcConfig, code: str, redirect_uri: str) -> dict:
    """authorization code를 토큰으로 교환(`token_endpoint`, client_secret은 본문으로만 — HTTPS 전제)."""
    metadata = _discover(cfg.issuer)
    resp = httpx.post(
        metadata["token_endpoint"],
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
        },
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json()


class IdTokenInvalid(ValueError):
    """id_token 서명·발급자·대상·nonce 중 하나라도 안 맞으면."""


def verify_id_token(cfg: OidcConfig, id_token: str, nonce: str) -> dict:
    """서명(JWKS)·`iss`·`aud`·`exp`·`nonce`를 모두 확인한 뒤 클레임을 돌려준다."""
    metadata = _discover(cfg.issuer)
    jwks = _fetch_jwks(metadata["jwks_uri"])
    try:
        unverified_header = jwt.get_unverified_header(id_token)
        key = next(k for k in jwks["keys"] if k.get("kid") == unverified_header.get("kid"))
        signing_key = jwt.PyJWK.from_dict(key).key
        claims = jwt.decode(
            id_token,
            key=signing_key,
            algorithms=[unverified_header.get("alg", "RS256")],
            audience=cfg.client_id,
            issuer=cfg.issuer,
            options={"require": ["exp", "iat", "sub"]},
        )
    except (jwt.PyJWTError, StopIteration, KeyError) as exc:
        raise IdTokenInvalid(f"id_token 검증 실패: {exc}") from exc
    if claims.get("nonce") != nonce:
        raise IdTokenInvalid("nonce가 일치하지 않습니다(재생 공격 가능성)")
    return claims


def provision_or_match_user(conn: sqlite3.Connection, cfg: OidcConfig, claims: dict) -> sqlite3.Row:
    """클레임으로 기존 계정을 찾거나 새로 만든다.

    1순위: `sub`(변하지 않는 IdP 신원)로 이미 연결된 계정 — 이메일이 바뀌어도 그대로 같은 사람.
    2순위: 이메일이 검증됐고(`email_verified`) 그 이메일을 쓰는 기존 local 계정이 있으면 이번에 `sub`를 연결한다
    (관리자가 미리 만들어 둔 계정에 SSO를 나중에 연결하는 경우).
    3순위: 둘 다 없으면 새 계정을 `default_role`로 만든다 — 조직 배정(manager_id 등)은 관리자가 나중에 한다.
    """
    sub = claims["sub"]
    row = conn.execute("SELECT * FROM users WHERE sso_subject = ?", (sub,)).fetchone()
    if row is not None:
        return row
    email = claims.get("email")
    if email and claims.get("email_verified"):
        row = conn.execute(
            "SELECT * FROM users WHERE email = ? AND auth_provider = 'local'", (email,)
        ).fetchone()
        if row is not None:
            conn.execute("UPDATE users SET sso_subject = ? WHERE id = ?", (sub, row["id"]))
            conn.commit()
            return conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
    from hair_platform import audit
    from hair_platform.auth import hash_password

    username = email or f"sso:{sub}"
    # 비밀번호 로그인이 불가능해야 하므로 아무도 모르는 무작위 문자열을 해시해 둔다(컬럼은 NOT NULL).
    unusable_hash = hash_password(secrets.token_urlsafe(32))
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, role, is_active, email, sso_subject, auth_provider) "
        "VALUES (?, ?, ?, 1, ?, ?, 'oidc')",
        (username, unusable_hash, cfg.default_role, email, sub),
    )
    conn.commit()
    assert cur.lastrowid is not None
    new_id = cur.lastrowid
    audit.record(conn, new_id, "user_provisioned_via_sso", "user", new_id,
                 after={"username": username, "role": cfg.default_role})
    conn.commit()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (new_id,)).fetchone()
    assert row is not None
    return row
