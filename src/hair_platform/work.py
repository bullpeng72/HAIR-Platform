"""지금 돌고 있는 일 — 작업 목록·모델 호출 대기열·중단(2026-12-06, 사용자 요청 "모델 실행 등 작업 중임을 알리는 UI가
거의 노출되지 않아 중복으로 요청하는 경우가 많고, 어떤 작업이 진행 중인지(큐에 남아 있는지) 알 수 없다 — 작업 목록을
보여 주거나 작업 중단 기능").

예전엔 모델 호출 대기열(`llm_gate`)이 개수만 알고 "누가·무엇을" 몰라, 진행 표시에 "앞에 5건"만 나왔고 무엇이 앞에 있는지
아무도 알 수 없었다. 이 모듈이 실행 문맥마다 이름을 붙인다:

- 작업 큐(`job_queue.run_job`)가 작업 하나를 돌리는 동안 — "파이프라인 실행 #19" 같은 이름·작업 id·시작한 사람
- 화면 요청(`WorkRequestMiddleware`)이 모델을 바로 부르는 동안 — "모델 성능 테스트" 같은 이름·요청한 사람

`llm_gate.slot()`이 호출마다 `begin_call()`로 목록에 올리고(기다림·생성 중), 끝나면 내린다. 중단은 협조 방식이다 —
기다리는 호출은 바로 `WorkCancelled`로 빠지고, 이미 모델이 생성 중인 호출은 그 응답이 끝나면 작업이 멈춘다(생성 중인
Ollama 요청을 밖에서 끊지는 않는다).

기반 모듈 — 다른 플랫폼 모듈을 import하지 않는다(`llm_gate`가 부른다, `test_phase235_layering`).
"""

from __future__ import annotations

import contextlib
import contextvars
import itertools
import re
import threading
import time
from dataclasses import dataclass, field


class WorkCancelled(RuntimeError):
    """사람이 작업 목록에서 중단했다 — 메시지는 화면에 그대로 보여 줄 한국어."""


# 작업 종류 → 화면 이름(작업 큐 `job_queue.KINDS`와 같은 키)
KIND_LABELS = {
    "conversation.agent_mention": "대화 답변(@에이전트)",
    "conversation.team_mention": "대화 답변(@팀)",
    "conversation.default_ai": "대화 답변(기본 AI)",
    "conversation.resume_graph_from_approval": "파이프라인 이어서 실행",
    "conversation.pipeline_stage_and_notify": "파이프라인 실행",
    "knowledge.register_submission": "지식 등록",
    "deliverable.agent_execution": "AI 에이전트 실행",
    "deliverable.team_crew": "팀 에이전트 실행",
    "deliverable.adhoc_crew": "즉석 Crew 실행",
    "deliverable.comment_execution": "댓글로 요청한 실행",
    "pipeline.stage": "파이프라인 실행",
    "pipeline.graph": "파이프라인 실행",
    "pipeline.resume_graph": "파이프라인 이어서 실행",
    "agent.test_run": "에이전트 테스트",
    "pipeline.examples": "예시 업무로 품질 비교",
}

# 모델을 바로 부르는 화면 요청 → 이름. 같은 사람이 같은 요청을 겹쳐 보내면 막는다(`duplicate_key`).
# 셋째 값은 "어느 테이블의 몇 번"인지(경로의 첫 숫자를 그 표의 id로) — 있으면 `request_label`이 이름을
# 찾아 붙인다(2026-12-23, 사용자 보고 "모든 에이전트가 '에이전트 테스트 #'으로 표시되어 어떤 에이전트인지
# 알지 못함" — 같은 문제가 여기도 있었다: "모델 성능 테스트"·"AI 의견 보기" 등이 어느 모델·에이전트인지
# 안 보임). 없으면(None) 이름만 그대로.
REQUEST_LABELS: list[tuple[re.Pattern[str], str, str | None]] = [(re.compile(p), name, table) for p, name, table in (
    (r"^/api/model-registry/\d+/benchmark$", "모델 성능 테스트", "model_registry"),
    (r"^/api/agent-pool/\d+/optimize-recommendation/refine$", "AI 의견 보기", "agent_pool"),
    (r"^/api/agent-pool/\d+/execute$", "AI 에이전트 실행(관리 화면)", "agent_pool"),
    (r"^/api/briefs/\d+/decompose-suggest$", "할 일 나누기 제안", None),
    (r"^/api/briefs/\d+/generate$", "AI 에이전트 만들기", None),
    (r"^/api/tasks/\d+/match$", "AI 후보 추천", None),
    (r"^/api/pipeline-templates/draft$", "파이프라인 초안 만들기", None),
    (r"^/api/pipeline-templates/from-draft$", "파이프라인 초안 만들기", None),
    (r"^/api/deliverables/\d+/suggest-fix$", "결과물 고칠 점 제안", None),
    (r"^/api/deliverables/\d+/edit-proposals$", "결과물 부분 수정", None),
    (r"^/api/conversations/\d+/brief-draft$", "대화로 업무 요청 초안 만들기", None),
    (r"^/api/conversations/\d+/messages/\d+/suggest-fix$", "대화 메시지 고칠 점 제안", None),
    (r"^/api/tasks/\d+/assist$", "AI 도움으로 결과물 만들기", None),
    (r"^/api/jobs/\d+/items/\d+/retry$", "에이전트 만들기 실패 항목 다시 실행", None),
)]

# 테이블 → (조회 SQL, 행에서 이름 뽑기). `request_label`의 `conn`이 있을 때만 쓴다.
_REQUEST_NAME_LOOKUP = {
    "model_registry": ("SELECT name FROM model_registry WHERE id = ?", lambda r: r["name"]),
    "agent_pool": ("SELECT name, role_name FROM agent_pool WHERE id = ?", lambda r: r["name"] or r["role_name"]),
}


def request_label(path: str, conn=None) -> str | None:
    """`conn`을 주면(화면 요청 미들웨어가 `request.app.state.db`를 넘김) 경로의 id로 실제 이름을 찾아 붙인다
    — 없거나 못 찾으면 이름만(이전과 같은 동작, 하위 호환). `REQUEST_LABELS`의 정규식엔 괄호를 안 둔다 —
    화면 쪽 `AI_REQUEST_LABELS`와 패턴 문자열이 글자 그대로 같아야 하는 테스트(`test_screen_busy_labels_match_server_request_labels`)가 있어서다."""
    for rx, name, table in REQUEST_LABELS:
        if not rx.match(path):
            continue
        if conn is not None and table is not None:
            digits = re.search(r"\d+", path)
            if digits is not None:
                sql, extract = _REQUEST_NAME_LOOKUP[table]
                row = conn.execute(sql, (int(digits.group()),)).fetchone()
                if row is not None:
                    return f"{name} — {extract(row)}"
        return name
    return None


@dataclass
class Context:
    label: str
    user_id: int | None = None
    job_id: int | None = None
    kind: str | None = None  # "job" | "request"


_CTX: contextvars.ContextVar[Context | None] = contextvars.ContextVar("hair_work_ctx", default=None)


@contextlib.contextmanager
def context(label: str, user_id: int | None = None, job_id: int | None = None, kind: str | None = None):
    token = _CTX.set(Context(label, user_id, job_id, kind))
    try:
        yield
    finally:
        _CTX.reset(token)


def current() -> Context | None:
    return _CTX.get()


# ── 모델 호출 목록 ───────────────────────────────────────────────────────────────────
@dataclass
class Call:
    id: int
    provider: str
    model: str
    label: str
    user_id: int | None
    job_id: int | None
    priority: int
    state: str = "waiting"  # waiting | running
    since: float = field(default_factory=time.time)
    cancel: bool = False


_LOCK = threading.Lock()
_CALLS: dict[int, Call] = {}
_IDS = itertools.count(1)
_CANCELLED_JOBS: set[int] = set()


def begin_call(provider: str, model: str, priority: int) -> Call:
    ctx = current()
    call = Call(next(_IDS), provider or "", model or "", ctx.label if ctx else "기타 모델 호출",
                ctx.user_id if ctx else None, ctx.job_id if ctx else None, priority)
    with _LOCK:
        _CALLS[call.id] = call
        if call.job_id is not None and call.job_id in _CANCELLED_JOBS:
            call.cancel = True
    return call


def mark_running(call: Call) -> None:
    with _LOCK:
        call.state, call.since = "running", time.time()


def end_call(call: Call) -> None:
    with _LOCK:
        _CALLS.pop(call.id, None)


def check(call: Call | None = None) -> None:
    """중단됐으면 `WorkCancelled`. 호출 하나 또는 지금 실행 문맥의 작업을 본다."""
    ctx = current()
    if (call is not None and call.cancel) or (ctx is not None and ctx.job_id is not None and ctx.job_id in _CANCELLED_JOBS):
        raise WorkCancelled("작업 목록에서 중단했습니다")


def calls() -> list[dict]:
    """지금 모델 호출 — 모델별로 생성 중 먼저, 기다리는 것은 우선순위·도착 순서(=실제 차례)대로."""
    with _LOCK:
        items = list(_CALLS.values())
    items.sort(key=lambda c: (c.provider, c.model, c.state != "running", c.priority, c.id))
    out, position = [], {}
    for c in items:
        key = (c.provider, c.model)
        pos = None
        if c.state == "waiting":
            position[key] = position.get(key, 0) + 1
            pos = position[key]
        out.append({"id": c.id, "provider": c.provider, "model": c.model, "label": c.label, "user_id": c.user_id,
                    "job_id": c.job_id, "state": c.state, "position": pos, "cancel_requested": c.cancel,
                    "seconds": int(time.time() - c.since)})
    return out


def cancel_call(call_id: int) -> dict | None:
    with _LOCK:
        c = _CALLS.get(call_id)
        if c is None:
            return None
        c.cancel = True
        if c.job_id is not None:
            _CANCELLED_JOBS.add(c.job_id)
        return {"id": c.id, "state": c.state, "job_id": c.job_id}


def cancel_job(job_id: int) -> None:
    """실행 중인 작업을 멈추게 한다 — 그 작업의 기다리는 모델 호출은 바로, 생성 중인 호출은 끝난 뒤 멈춘다."""
    with _LOCK:
        _CANCELLED_JOBS.add(job_id)
        for c in _CALLS.values():
            if c.job_id == job_id:
                c.cancel = True


def forget_job(job_id: int) -> None:
    with _LOCK:
        _CANCELLED_JOBS.discard(job_id)


def job_cancel_requested(job_id: int) -> bool:
    with _LOCK:
        return job_id in _CANCELLED_JOBS


# ── 같은 화면 요청 겹치기 막기 ─────────────────────────────────────────────────────────
_ACTIVE_REQUESTS: dict[tuple[int | None, str], float] = {}


def try_begin_request(user_id: int | None, path: str) -> bool:
    key = (user_id, path)
    with _LOCK:
        if key in _ACTIVE_REQUESTS:
            return False
        _ACTIVE_REQUESTS[key] = time.time()
        return True


def end_request(user_id: int | None, path: str) -> None:
    with _LOCK:
        _ACTIVE_REQUESTS.pop((user_id, path), None)


def active_requests(conn=None) -> list[dict]:
    with _LOCK:
        items = list(_ACTIVE_REQUESTS.items())
    return [{"user_id": u, "path": p, "label": request_label(p, conn) or p, "seconds": int(time.time() - t)}
            for (u, p), t in items]
