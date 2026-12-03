"""CSRF 막기 — 쿠키로 인증하는 바꾸기 요청은 같은 출처에서만(2026-12-02, 아키텍처 점검 #11).

화면은 로그인 토큰을 `Authorization: Bearer` 헤더로 보내는데(탭별 로그인 — `auth.py`), 다른 사이트는 그 헤더를 붙일 수 없어
CSRF가 성립하지 않는다. 쿠키 세션만으로 들어오는 POST·PUT·PATCH·DELETE는 브라우저가 붙이는 `Origin`(없으면 `Referer`)이
이 서버(`Host`·`X-Forwarded-Host`)이거나 `HAIR_TRUSTED_ORIGINS`(쉼표로 구분, 예: `https://hair.example.com`)에 있어야 한다.
둘 다 없는 요청(서버 간 호출·명령줄 도구)은 브라우저 요청이 아니라 통과시킨다. 쿠키 SameSite=Lax와 함께 이중으로 막는다.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _trusted_hosts(request: Request) -> set[str]:
    hosts = {h.strip().lower() for h in (request.headers.get("host"), request.headers.get("x-forwarded-host")) if h}
    for origin in (os.environ.get("HAIR_TRUSTED_ORIGINS") or "").split(","):
        netloc = urlsplit(origin.strip()).netloc
        if netloc:
            hosts.add(netloc.lower())
    return hosts


def is_cross_site(request: Request) -> bool:
    if request.method not in UNSAFE_METHODS:
        return False
    if (request.headers.get("authorization") or "").lower().startswith("bearer "):
        return False  # 다른 사이트가 붙일 수 없는 헤더 — CSRF 대상이 아니다
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return source == "null"  # 출처를 숨긴 브라우저 요청("null")은 막고, 출처 헤더가 아예 없으면 브라우저 밖 호출
    netloc = urlsplit(source).netloc.lower()
    return netloc not in _trusted_hosts(request)


class OriginCheckMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if is_cross_site(request):
            return JSONResponse({"detail": "다른 사이트에서 보낸 요청이라 막았습니다(CSRF 보호)"}, status_code=403)
        return await call_next(request)
