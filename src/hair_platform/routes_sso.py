"""SSO/OIDC 로그인 라우트(2026-12-29) — 설정 모듈은 `oidc.py`. 세 환경변수(ISSUER·CLIENT_ID·CLIENT_SECRET)가
없으면 `/auth/oidc/*`는 전부 404 — 기존 비밀번호 로그인(`app.py` `/login`)에는 영향이 없다.

`state`·`nonce`는 쿠키 세션(`request.session`, `/auth/oidc/login` 응답에서 이미 발급돼 브라우저가 들고 있다)에
잠깐 보관했다가 콜백에서 대조한다 — IdP를 거쳐 돌아오는 요청도 같은 브라우저의 top-level GET 이동이라
SameSite=Lax 쿠키가 그대로 실려 온다(`app.py`의 SessionMiddleware 설정과 같은 전제)."""

from __future__ import annotations

import sqlite3

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse

from hair_platform import oidc
from hair_platform.auth import establish_session


def register(app: FastAPI, conn: sqlite3.Connection) -> None:
    @app.get("/api/sso/status")
    def sso_status():
        """로그인 화면이 "SSO로 로그인" 버튼을 보여줄지 정하는 공개 정보(비밀 없음) — 로그인 전에도 조회 가능."""
        return {"enabled": oidc.enabled()}

    @app.get("/auth/oidc/login")
    def oidc_login(request: Request):
        cfg = oidc.config()
        if cfg is None:
            raise HTTPException(status_code=404, detail="SSO가 설정되어 있지 않습니다")
        redirect_uri = cfg.redirect_uri or str(request.url_for("oidc_callback"))
        try:  # IdP 메타데이터 조회 실패(주소 오타·네트워크 문제) — 실측 보안 라운드(2027-01-02), 그전엔 500으로 죽었다
            url, state, nonce = oidc.build_authorize_url(cfg, redirect_uri)
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"SSO 서버(IdP)에 연결할 수 없습니다 — 서버 설정(HAIR_OIDC_ISSUER)을 확인하세요: {exc}") from exc
        request.session["oidc"] = {"state": state, "nonce": nonce, "redirect_uri": redirect_uri}
        return RedirectResponse(url, status_code=302)

    @app.get("/auth/oidc/callback")
    def oidc_callback(request: Request, code: str | None = None, state: str | None = None,
                       error: str | None = None):
        cfg = oidc.config()
        if cfg is None:
            raise HTTPException(status_code=404, detail="SSO가 설정되어 있지 않습니다")
        if error:
            raise HTTPException(status_code=401, detail=f"IdP가 로그인을 거부했습니다: {error}")
        pending = request.session.pop("oidc", None)
        if code is None or not pending or state != pending.get("state"):
            raise HTTPException(status_code=401, detail="SSO 로그인 요청이 유효하지 않습니다(state 불일치) — 다시 시도하세요")
        try:
            tokens = oidc.exchange_code(cfg, code, pending["redirect_uri"])
            claims = oidc.verify_id_token(cfg, tokens["id_token"], pending["nonce"])
        except (KeyError, oidc.IdTokenInvalid) as exc:
            raise HTTPException(status_code=401, detail=f"SSO 로그인에 실패했습니다: {exc}") from exc
        user = oidc.provision_or_match_user(conn, cfg, claims)
        if not user["is_active"]:
            raise HTTPException(status_code=401, detail="비활성화된 계정입니다")
        establish_session(conn, request, request.app.state.secret_key, user)
        # 리다이렉트 흐름이라(JSON fetch가 아니다) 탭별 Bearer 토큰은 발급하지 않는다 — 쿠키 세션만으로 로그인된다.
        return RedirectResponse("/", status_code=302)
