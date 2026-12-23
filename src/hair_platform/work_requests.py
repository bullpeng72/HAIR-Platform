"""화면 요청에 이름·요청한 사람을 붙이고, 같은 모델 요청이 겹치면 막는다(2026-12-06, 작업 목록 — `work`).

바꾸기 요청(POST·PUT·PATCH·DELETE)마다 누가 보냈는지 알아 두면:
- 그 요청이 작업 큐에 넣는 작업에 시작한 사람이 남고(`job_queue.enqueue`),
- 모델을 바로 부르는 요청(모델 성능 테스트·AI 의견 보기 등, `work.REQUEST_LABELS`)은 모델 대기열에 이름이 붙는다.

같은 사람이 같은 모델 요청을 끝나기 전에 또 보내면(버튼을 여러 번 누름·새로고침 후 다시 누름) 두 번째는 409로 막는다 —
실측: 35B 로컬 모델은 한 번에 수 분이라, 겹친 요청이 대기열을 채워 파이프라인이 "앞에 5건"으로 오래 기다렸다.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from hair_platform import work

_UNSAFE = ("POST", "PUT", "PATCH", "DELETE")


def _user_id(request: Request) -> int | None:
    from fastapi import HTTPException

    from hair_platform import diagnostics
    from hair_platform.auth import get_current_user

    try:
        return int(get_current_user(request)["id"])
    except HTTPException:  # 로그인 안 함·만료 — 그 엔드포인트가 알아서 401로 답한다
        return None
    except Exception as exc:  # noqa: BLE001 — 누가 보냈는지 몰라도 요청은 그대로 처리한다
        diagnostics.swallowed("work_requests.user_id", exc)
        return None


class WorkRequestMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if request.method not in _UNSAFE or not path.startswith("/api/"):
            return await call_next(request)
        user_id = _user_id(request)
        label = work.request_label(path, getattr(request.app.state, "db", None))
        if label is None:
            with work.context(f"{request.method} {path}", user_id=user_id, kind="request"):
                return await call_next(request)
        if not work.try_begin_request(user_id, path):
            return JSONResponse({"detail": f"같은 작업({label})이 이미 진행 중입니다 — 화면 위 \"작업\" 목록에서 확인하세요"},
                                status_code=409)
        try:
            with work.context(label, user_id=user_id, kind="request"):
                return await call_next(request)
        finally:
            work.end_request(user_id, path)
