"""로컬 모델 전용 자료와 클라우드 전송 전 개인정보 가리기(2026-11-29, AI Agent 관점 2차 분석 Phase A).

지금까지 자료의 공개 범위(`documents.visibility`·메일함 공개 범위)는 **누가** 읽을 수 있는지만 정했고 **어느 모델**이 처리하는지는
정하지 않았다 — Agent·플랫폼 기본·백업 모델이 클라우드(OpenAI·Anthropic)면 기밀 문서·메일 본문·인사 자료가 그대로 그 회사로
나갔다. 개인정보 보호도 "결과물에서 가려라"라는 지시문뿐이었다.

**로컬 모델 전용**(`local_only`) — 지식 문서·메일함·사내 DB 연결·캘린더마다 켠다.
1. 자료가 들어가는 곳에서 막는다: 지금 모델이 클라우드면 그 자료를 넘기지 않는다(검색 결과에서 빼고, 도구는 "넘기지 않았다"고 알린다).
   기록(`local_only_marks`, kind='withheld')이 실행 추적에 남는다.
2. 로컬 모델에 자료가 들어갔으면 그 일(같은 파이프라인 실행·대화·작업·할 일)을 "로컬 전용"으로 표시하고(kind='used'), 그 뒤
   그 일의 클라우드 모델 호출은 로컬 모델로 바꾼다(`enforce`) — 앞 단계 산출물·대화 기록을 타고 자료가 클라우드로 넘어가지 않게.
   쓸 수 있는 로컬 모델이 없으면 실행하지 않고 이유를 알린다(`LocalOnlyError`). 백업 모델도 이 일을 클라우드로 옮기지 않는다.
3. 메일 수신 같은 자동 시작(`inbound`)이 로컬 전용 메일함에서 만든 할 일은 처음부터 로컬 전용이다.

**개인정보 가리기** — 클라우드 모델에 보내는 글(요청·시스템 지시·도구 결과·Crew 메시지)에서 주민등록번호·카드번호·전화번호·
이메일 주소를 `[주민등록번호]`처럼 바꾼다. 로컬 모델(Ollama)에는 그대로 보낸다. `HAIR_CLOUD_PII_MASKING=0`이면 끈다.
가린 개수는 모델 사용 기록(`llm_usage.masked`)에 남는다.
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import re
import sqlite3
from collections.abc import Generator
from typing import Any, TypeVar, cast

CLOUD_PROVIDERS = frozenset({"anthropic", "openai"})
SOURCE_TABLES = {"document": "documents", "mailbox": "mail_inboxes", "database": "data_connections", "calendar": "calendar_feeds"}
SOURCE_LABELS = {"document": "지식 문서", "mailbox": "메일함", "database": "사내 DB", "calendar": "캘린더"}

# 지금 실행 중인 모델의 provider(데이터를 넘기기 전 판단용) — 모델을 고른 곳에서 정한다. 다른 스레드(CrewAI 도구)는 `bind`로.
_MODEL: contextvars.ContextVar[str | None] = contextvars.ContextVar("data_policy_model", default=None)
_BOUND: contextvars.ContextVar[dict | None] = contextvars.ContextVar("data_policy_ctx", default=None)
_MASKED: contextvars.ContextVar[list | None] = contextvars.ContextVar("data_policy_masked", default=None)

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_only_marks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('used', 'withheld')),
    source TEXT NOT NULL,
    model_provider TEXT,
    task_id INTEGER, pipeline_run_id INTEGER, stage_id INTEGER, stage_attempt INTEGER, conversation_id INTEGER,
    job_table TEXT, job_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_local_only_marks_run ON local_only_marks(pipeline_run_id);
CREATE INDEX IF NOT EXISTS idx_local_only_marks_conv ON local_only_marks(conversation_id);
CREATE INDEX IF NOT EXISTS idx_local_only_marks_task ON local_only_marks(task_id);
"""


class LocalOnlyError(RuntimeError):
    """로컬 전용 자료가 들어간 일인데 쓸 수 있는 로컬 모델이 없다."""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    for table in SOURCE_TABLES.values():
        try:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 — 내부 고정 이름
        except sqlite3.OperationalError:
            continue
        if cols and "local_only" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN local_only INTEGER NOT NULL DEFAULT 0")  # noqa: S608


def set_local_only(conn: sqlite3.Connection, actor_id: int, kind: str, source_id: int, on: bool) -> dict:
    from hair_platform import audit

    table = SOURCE_TABLES.get(kind)
    if table is None:
        raise ValueError("unknown_source_kind")
    row = conn.execute(f"SELECT local_only FROM {table} WHERE id = ?", (source_id,)).fetchone()  # noqa: S608
    if row is None:
        raise LookupError("source_not_found")
    conn.execute(f"UPDATE {table} SET local_only = ? WHERE id = ?", (1 if on else 0, source_id))  # noqa: S608
    audit.record(conn, actor_id, "local_only_updated", table, source_id, before={"local_only": bool(row[0])},
                 after={"local_only": on})
    conn.commit()
    return {"id": source_id, "local_only": on}


# ------------------------------------------------------------------ 지금 모델
def is_cloud(provider: str | None) -> bool:
    return (provider or "") in CLOUD_PROVIDERS


@contextlib.contextmanager
def model_context(provider: str | None) -> Generator[None]:
    token = _MODEL.set(provider)
    try:
        yield
    finally:
        _MODEL.reset(token)


@contextlib.contextmanager
def bind(ctx: dict) -> Generator[None]:
    """다른 스레드(CrewAI 도구)에서 — 만들 때 잡아 둔 실행 문맥(`tool_audit.capture()`)으로 판단·기록한다."""
    t1, t2 = _BOUND.set(ctx), _MODEL.set(ctx.get("model"))
    try:
        yield
    finally:
        _BOUND.reset(t1)
        _MODEL.reset(t2)


def current_model() -> str | None:
    return _MODEL.get()


def _ctx() -> dict:
    bound = _BOUND.get()
    if bound is not None:
        return bound
    from hair_platform import tool_audit

    return tool_audit.capture()


# ------------------------------------------------------------------ 자료가 들어가는 곳
def _record(conn: sqlite3.Connection, kind: str, source: str, provider: str | None) -> None:
    from hair_platform import llm_usage

    cap = _ctx()
    scope, st, job = cap["scope"], cap["stage"], cap["job"]
    try:
        with llm_usage._LOCK:
            conn.execute(
                "INSERT INTO local_only_marks (kind, source, model_provider, task_id, pipeline_run_id, stage_id, stage_attempt, "
                "conversation_id, job_table, job_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (kind, source[:200], provider, scope.get("task_id"), scope.get("pipeline_run_id"), st.get("stage_id"),
                 st.get("attempt"), scope.get("conversation_id"), job[0] if job else None, job[1] if job else None),
            )
            conn.commit()
    except sqlite3.Error:
        pass


def admit(conn: sqlite3.Connection, kind: str, label: str) -> bool:
    """로컬 전용 자료를 지금 모델에 넘겨도 되는가. 모델 문맥 밖(화면 목록 등)이면 늘 된다.
    클라우드면 넘기지 않고(기록), 로컬이면 넘기고 이 일을 로컬 전용으로 표시한다."""
    provider = current_model()
    if provider is None:
        return True
    source = f"{SOURCE_LABELS.get(kind, kind)} '{label}'"
    if is_cloud(provider):
        _record(conn, "withheld", source, provider)
        return False
    _record(conn, "used", source, provider)
    return True


def require(conn: sqlite3.Connection, kind: str, row: Any, error_cls: type[Exception]) -> Any:
    """메일함·DB 연결·캘린더 행을 쓰기 전에 — 로컬 전용인데 지금 모델이 클라우드면 그 모듈의 오류로 막는다(도구는 그 글을 모델에 돌려준다)."""
    try:
        local_only = bool(row["local_only"])
    except (IndexError, KeyError):
        local_only = False
    if local_only and not admit(conn, kind, row["name"]):
        raise error_cls(withheld_message(kind, row["name"]))
    return row


def withheld_message(kind: str, label: str) -> str:
    return (f"[로컬 모델 전용 자료 — {SOURCE_LABELS.get(kind, kind)} '{label}'은(는) 지금 클라우드 모델로 실행 중이라 넘기지 "
            "않았습니다. 이 자료가 필요하면 로컬 모델(Ollama)로 실행하세요. 자료 내용을 짐작해 쓰지 마세요]")


def filter_document_rows(conn: sqlite3.Connection, rows: list) -> list:
    """지식 검색 결과에서 로컬 전용 문서의 청크를 거른다(클라우드 모델 문맥일 때만 — 로컬이면 넘기고 이 일을 로컬 전용으로 표시)."""
    if current_model() is None or not rows:
        return list(rows)
    doc_ids = sorted({r["source_document_id"] for r in rows if r["source_document_id"] is not None})
    if not doc_ids:
        return list(rows)
    marks = ",".join("?" * len(doc_ids))
    try:
        local = {r["id"]: r["filename"] for r in conn.execute(
            f"SELECT id, filename FROM documents WHERE id IN ({marks}) AND local_only = 1", doc_ids)}  # noqa: S608
    except sqlite3.OperationalError:
        return list(rows)
    blocked = {doc_id for doc_id, name in local.items() if not admit(conn, "document", str(name or doc_id))}
    return [r for r in rows if r["source_document_id"] not in blocked]


# ------------------------------------------------------------------ 이 일이 로컬 전용인가
def is_marked(ctx: dict | None = None) -> bool:
    from hair_platform import llm_usage

    conn = llm_usage._CONN
    if conn is None:
        return False
    cap = ctx or _ctx()
    scope, job = cap["scope"], cap["job"]
    clauses, params = [], []
    for key in ("pipeline_run_id", "conversation_id", "task_id"):
        if scope.get(key):
            clauses.append(f"{key} = ?")
            params.append(scope[key])
    if job and job[0]:
        clauses.append("(job_table = ? AND job_id = ?)")
        params.extend(job)
    if not clauses:
        return False
    try:
        with llm_usage._LOCK:
            return conn.execute(f"SELECT 1 FROM local_only_marks WHERE kind = 'used' AND ({' OR '.join(clauses)}) LIMIT 1",  # noqa: S608
                                params).fetchone() is not None
    except sqlite3.Error:
        return False


def mark_task(conn: sqlite3.Connection, task_id: int, source: str) -> None:
    """자동 시작(메일 수신 등)이 로컬 전용 자료로 만든 할 일 — 처음부터 로컬 전용으로."""
    conn.execute("INSERT INTO local_only_marks (kind, source, task_id) VALUES ('used', ?, ?)", (source[:200], task_id))


def local_model() -> tuple[str, str] | None:
    """로컬 전용 일에 쓸 모델 — 플랫폼 기본 모델이 로컬이면 그것, 아니면 레지스트리의 첫 활성 Ollama 모델."""
    from hair_platform import model_options

    default = model_options.platform_default()
    if default is not None and not is_cloud(default[0]):
        return default
    names = model_options._ACTIVE_MODELS.get("ollama") or []
    return ("ollama", names[0]) if names else None


_P = TypeVar("_P", str, "str | None")
_M = TypeVar("_M", str, "str | None")


def enforce(provider: _P, model: _M) -> tuple[_P, _M, str | None]:
    """클라우드 호출인데 이 일이 로컬 전용이면 로컬 모델로 바꾼다 — (provider, model, 사유). 바꿀 때는 늘 문자열이다."""
    if not is_cloud(provider) or not is_marked():
        return provider, model, None
    target = local_model()
    if target is None:
        raise LocalOnlyError("로컬 모델 전용 자료가 들어간 작업이라 클라우드 모델로 보낼 수 없는데, 쓸 수 있는 로컬 모델이 없습니다 — "
                             "모델 레지스트리에 Ollama 모델을 등록·활성화하세요")
    return cast(_P, target[0]), cast(_M, target[1]), f"로컬 전용 자료 — {provider}/{model} 대신 로컬 모델"


# ------------------------------------------------------------------ 개인정보 가리기
_PII_PATTERNS = (
    ("주민등록번호", re.compile(r"(?<!\d)\d{6}\s?-\s?[1-8]\d{6}(?!\d)")),
    ("카드번호", re.compile(r"(?<!\d)\d{4}[- ]\d{4}[- ]\d{4}[- ]\d{4}(?!\d)")),
    ("이메일", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("전화번호", re.compile(r"(?<!\d)(?:01[016789]|0\d{1,2})[- .]?\d{3,4}[- .]\d{4}(?!\d)")),
)


def masking_enabled() -> bool:
    return os.environ.get("HAIR_CLOUD_PII_MASKING", "1").strip() != "0"


def mask(text: Any) -> tuple[Any, int]:
    """개인정보를 `[종류]`로 바꾼다 — (바꾼 글, 바꾼 개수). 글이 아니면 그대로."""
    if not isinstance(text, str) or not text:
        return text, 0
    total = 0
    for label, pattern in _PII_PATTERNS:
        text, n = pattern.subn(f"[{label}]", text)
        total += n
    return text, total


def mask_for(provider: str | None, text: Any) -> Any:
    """클라우드 모델로 보낼 글이면 가리고 개수를 이번 호출 기록에 더한다."""
    if not is_cloud(provider) or not masking_enabled():
        return text
    masked, n = mask(text)
    if n:
        bucket = _MASKED.get()
        if bucket is not None:
            bucket.append(n)
    return masked


@contextlib.contextmanager
def count_masked() -> Generator[list]:
    bucket: list[int] = []
    token = _MASKED.set(bucket)
    try:
        yield bucket
    finally:
        _MASKED.reset(token)


def masked_so_far() -> int | None:
    """이번 호출에서 가린 개수(읽으면 비운다 — 도구 루프의 다음 호출은 따로 센다)."""
    bucket = _MASKED.get()
    if not bucket:
        return None
    total = sum(bucket)
    bucket.clear()
    return total


def mask_messages(provider: str | None, messages: Any) -> Any:
    """CrewAI 메시지(글 또는 [{role, content}])를 가린다."""
    if isinstance(messages, str):
        return mask_for(provider, messages)
    if isinstance(messages, list):
        out = []
        for m in messages:
            if isinstance(m, dict) and isinstance(m.get("content"), str):
                m = {**m, "content": mask_for(provider, m["content"])}
            out.append(m)
        return out
    return messages


def guard_crew_llm(instance: Any, provider: str) -> Any:
    """클라우드 CrewAI 모델 — 보내기 전에 메시지의 개인정보를 가린다(인스턴스의 `call`을 감싼다)."""
    original = getattr(instance, "call", None)
    if not is_cloud(provider) or not callable(original):
        return instance

    def call(messages, *args, **kwargs):
        if masking_enabled():
            messages = mask_messages(provider, messages)
        return original(messages, *args, **kwargs)

    object.__setattr__(instance, "call", call)
    return instance


def run_marks(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute(
            "SELECT kind, source, model_provider, stage_id, stage_attempt, created_at, id FROM local_only_marks "
            "WHERE pipeline_run_id = ? ORDER BY id", (run_id,))]
    except sqlite3.OperationalError:
        return []
