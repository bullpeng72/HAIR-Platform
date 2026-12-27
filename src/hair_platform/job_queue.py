"""백그라운드 작업 큐 + 별도 작업 프로세스(2026-11-26, P1-6 2단계 — "서버를 재시작하면 실행 중이던 파이프라인이 멈춘다").

지금까지 대화 응답·Agent 실행·Crew·파이프라인·지식 등록은 웹 서버 안의 스레드(FastAPI `BackgroundTasks`·`threading`)로
돌았다. 1단계(`pipeline_runtime.resume_interrupted_run`)로 재시작 뒤 **이어서 실행**은 되지만, 재시작하는 순간 실행 중이던
LLM 호출은 버려진다. 이 모듈은 실행을 **기록된 작업**으로 바꾸고, 원하면 웹 서버와 **다른 프로세스**(`hair worker`)에서 돌린다.

**두 가지 모드**(`HAIR_WORKER_MODE`)
- `embedded`(기본) — 지금과 같다. 웹 서버가 작업을 기록하고 곧바로 자기 스레드에서 실행한다. 명령 하나(`hair serve`)로 끝.
- `external` — 웹 서버는 작업을 **기록만** 하고, `hair worker`가 가져가 실행한다. 웹 서버를 재시작해도 실행 중인 작업은
  계속 돈다. 웹 서버는 기동 때 "실행 중" 작업을 정리하지 않는다(작업 프로세스의 것이므로) — 작업 프로세스가 자기 기동 때
  정리한다(이전 작업 프로세스가 죽으며 남긴 작업 = 1단계와 같은 "중단됨 → 이어서 실행").

**작업 프로세스는 하나만** — 작업 프로세스는 `worker_heartbeats`에 몇 초마다 살아 있음을 남기고, 살아 있는 다른 작업
프로세스가 있으면 시작을 거부한다(같은 실행을 두 곳에서 돌리지 않게). 상태는 "기본 구성 점검"·`hair check`에서 보인다.

작업 함수는 `KINDS`에 이름으로 등록한다(인자는 JSON으로 저장할 수 있는 값 — ID·문자열·dict). 함수 첫 인자는 DB 연결이다.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import socket
import sqlite3
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

# 이름 → "모듈:함수". 지연 import(순환 import 방지·안 쓰는 모듈은 불러오지 않음).
KINDS: dict[str, str] = {
    "conversation.agent_mention": "hair_platform.conversation_jobs:run_agent_mention_job",
    "conversation.team_mention": "hair_platform.conversation_jobs:run_team_mention_job",
    "conversation.default_ai": "hair_platform.conversation_jobs:run_default_ai_job",
    "conversation.resume_graph_from_approval": "hair_platform.conversation_jobs:resume_pipeline_graph_from_approval_and_notify",
    "conversation.pipeline_stage_and_notify": "hair_platform.conversation_jobs:run_pipeline_stage_job_and_notify",
    "knowledge.register_submission": "hair_platform.knowledge_submissions:register_submission",
    "deliverable.agent_execution": "hair_platform.deliverable_execution:run_agent_execution_job",
    "deliverable.team_crew": "hair_platform.deliverable_execution:run_team_crew_job",
    "deliverable.adhoc_crew": "hair_platform.deliverable_execution:run_adhoc_crew_job",
    "deliverable.comment_execution": "hair_platform.deliverables:run_comment_triggered_execution_job",
    "pipeline.stage": "hair_platform.execution_graph:continue_pipeline_graph_job",  # 실행 엔진은 LangGraph 하나
    "pipeline.graph": "hair_platform.execution_graph:run_pipeline_graph_job",
    "pipeline.resume_graph": "hair_platform.execution_graph:resume_interrupted_graph_job",
    "agent.test_run": "hair_platform.agent_tests:run_tests_job",  # Agent 테스트(2026-11-29, Phase D)
    "pipeline.examples": "hair_platform.pipeline_examples:run_batch_job",  # 예시 업무로 품질 비교(2026-12-10)
}

# 실행 행을 가리키는 첫 인자 — 작업 프로세스 기동 정리가 아직 대기 중인 작업의 행을 건드리지 않게(`protected_ids`).
_ROW_TABLE: dict[str, str] = {
    "conversation.agent_mention": "conversation_jobs",
    "conversation.team_mention": "conversation_jobs",
    "conversation.default_ai": "conversation_jobs",
    "conversation.resume_graph_from_approval": "pipeline_runs",
    "conversation.pipeline_stage_and_notify": "pipeline_runs",
    "deliverable.agent_execution": "agent_execution_jobs",
    "deliverable.comment_execution": "agent_execution_jobs",
    "deliverable.team_crew": "agent_execution_jobs",   # 첫 인자가 {agent_id: job_id}
    "deliverable.adhoc_crew": "agent_execution_jobs",
    "pipeline.stage": "pipeline_runs",
    "pipeline.graph": "pipeline_runs",
    "pipeline.resume_graph": "pipeline_runs",
}


def _int_keys(d: Any) -> Any:
    return {int(k): v for k, v in d.items()} if isinstance(d, dict) else d


# JSON은 dict의 정수 키를 문자열로 바꾼다 — Crew 작업의 `job_by_agent_id`({agent_id: job_id})는 `.get(int)`로 찾으므로 되돌린다.
_ARG_DECODERS: dict[str, Callable[[list], list]] = {
    "deliverable.team_crew": lambda a: [_int_keys(a[0]), *a[1:]] if a else a,
    "deliverable.adhoc_crew": lambda a: [_int_keys(a[0]), *a[1:]] if a else a,
}

MODES = ("embedded", "external")
HEARTBEAT_SECONDS = 5.0
STALE_SECONDS = 30.0  # 이 시간 넘게 소식이 없는 작업 프로세스는 죽은 것으로 본다
POLL_SECONDS = 1.0
MAX_CONCURRENT = 4

# embedded 모드 전용 동시 실행 상한(2026-12-22, AI 실행 엔진 점검 P0-2) — `MAX_CONCURRENT`는 원래 external 모드
# `Worker`에서만 지켜졌다. embedded(기본 모드)의 `enqueue()`는 들어오는 즉시 스레드를 새로 띄워 상한이 전혀 없었다 —
# 몰리면(대화 멘션 폭주·지식 일괄 등록·파이프라인의 연쇄 후속 작업) 스레드가 무제한으로 쌓일 수 있었다.
_EMBEDDED_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT)


def mode() -> str:
    m = (os.environ.get("HAIR_WORKER_MODE") or "embedded").strip().lower()
    return m if m in MODES else "embedded"


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS background_jobs ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " kind TEXT NOT NULL,"
        " args TEXT NOT NULL DEFAULT '[]',"
        " kwargs TEXT NOT NULL DEFAULT '{}',"
        " status TEXT NOT NULL DEFAULT 'queued',"   # queued | running | done | failed | interrupted
        " worker TEXT,"
        " attempts INTEGER NOT NULL DEFAULT 0,"
        " error TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " started_at TEXT,"
        " finished_at TEXT)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_background_jobs_status ON background_jobs(status, id)")
    # 우선순위(2026-11-27, 개선 계획 3-1 — `llm_gate.kind_priority`: 0 대화 응답, 1 기본, 2 파이프라인·Crew·지식 등록)
    if not any(r[1] == "priority" for r in conn.execute("PRAGMA table_info(background_jobs)")):
        conn.execute("ALTER TABLE background_jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 1")
    # 시작한 사람(2026-12-06, 작업 목록 — `work`) — 구성원은 자기가 시작한 작업만 보고 멈춘다.
    if not any(r[1] == "requested_by" for r in conn.execute("PRAGMA table_info(background_jobs)")):
        conn.execute("ALTER TABLE background_jobs ADD COLUMN requested_by INTEGER")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS worker_heartbeats ("
        " worker TEXT PRIMARY KEY,"
        " pid INTEGER NOT NULL,"
        " host TEXT NOT NULL,"
        " started_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " beat_at REAL NOT NULL,"            # time.time() — 프로세스 사이에서 비교하므로 벽시계
        " running INTEGER NOT NULL DEFAULT 0)"
    )


def _load(target: str) -> Callable[..., Any]:
    module, _, func = target.partition(":")
    return getattr(importlib.import_module(module), func)


def _resolve(kind: str) -> Callable[..., Any]:
    target = KINDS.get(kind)
    if target is None:
        raise KeyError(f"등록되지 않은 작업 종류: {kind}")
    return _load(target)


# 작업 프로세스 기동 정리(이전 프로세스가 죽으며 남긴 실행 행) — 작업 종류(`KINDS`)처럼 "모듈:함수" 이름으로 둔다(2026-12-02,
# #4 순환 제거: 예전엔 이 모듈이 `pipeline_runtime` 등을 직접 import했고, 그 모듈들은 작업을 넣으려 이 모듈을 import했다).
# (정리 결과 이름, 정리 함수, `protected_ids`의 보호할 행 키)
_REAPERS: tuple[tuple[str, str, str], ...] = (
    ("execution_jobs", "hair_platform.deliverable_execution:reap_orphaned_execution_jobs", "agent_execution_jobs"),
    ("pipeline_runs", "hair_platform.pipeline_runtime:reap_orphaned_pipeline_runs", "pipeline_runs"),
    ("conversation_jobs", "hair_platform.conversations:reap_orphaned_conversation_jobs", "conversation_jobs"),
)


# ------------------------------------------------------------------ 넣기(웹 서버)

def enqueue(conn: sqlite3.Connection, kind: str, *args: Any, background_tasks: Any = None, **kwargs: Any) -> int:
    """작업을 기록한다. embedded 모드면 이 프로세스에서 곧바로 실행을 시작한다 — 요청 처리 중이면 FastAPI
    `BackgroundTasks`로(응답 뒤 실행, 지금까지와 같은 순서·테스트 동작), 아니면(정기 실행·이벤트 트리거) 스레드로.
    external 모드면 기록만 하고 `hair worker`가 가져간다."""
    if kind not in KINDS:
        raise KeyError(f"등록되지 않은 작업 종류: {kind}")
    payload = json.dumps(list(args), ensure_ascii=False)  # JSON으로 못 바꾸는 인자면 여기서 TypeError
    kw = json.dumps(kwargs, ensure_ascii=False)
    from hair_platform import llm_gate, work

    ctx = work.current()
    cur = conn.execute("INSERT INTO background_jobs (kind, args, kwargs, priority, requested_by) VALUES (?, ?, ?, ?, ?)",
                       (kind, payload, kw, llm_gate.kind_priority(kind), ctx.user_id if ctx else None))
    conn.commit()
    job_id = int(cur.lastrowid or 0)
    if mode() == "embedded":
        if background_tasks is not None:
            background_tasks.add_task(_run_job_embedded, conn, job_id, _server_worker_name(), reraise=True)
        else:
            threading.Thread(target=_run_job_embedded, args=(conn, job_id, _server_worker_name()),
                             kwargs={"reraise": True}, name=f"hair-job-{job_id}", daemon=True).start()
    return job_id


def _server_worker_name() -> str:
    return f"server-{os.getpid()}"


def _run_job_embedded(conn: sqlite3.Connection, job_id: int, worker: str, *, reraise: bool) -> str:
    """embedded 모드 전용 진입점 — `_EMBEDDED_SLOTS` 자리를 잡은 뒤에만 실제로 돈다. 몰린 나머지는 여기서 자리가
    빌 때까지 기다린다(그동안도 '대기 중' 작업으로 보인다 — `queued` 상태 그대로)."""
    with _EMBEDDED_SLOTS:
        return run_job(conn, job_id, worker, reraise=reraise)


# ------------------------------------------------------------------ 실행(공통)

def _commit(conn: sqlite3.Connection) -> None:
    """작업 스레드들이 연결 하나를 같이 쓴다(`db.get_connection` — 앱 전체 공유). 두 작업이 동시에 시작하면 다른 스레드의
    `commit()`이 이 스레드의 변경까지 이미 확정해, 여기서 "no transaction is active"가 난다(CI 실측 2026-11-27 — 이 예외로
    작업 스레드가 죽어 작업이 '실행 중'으로 영원히 남고 자리만 비었다). 변경은 이미 확정된 것이므로 성공으로 본다."""
    try:
        conn.commit()
    except sqlite3.OperationalError as exc:
        if "no transaction is active" not in str(exc):
            raise


def _claim(conn: sqlite3.Connection, job_id: int, worker: str) -> sqlite3.Row | None:
    cur = conn.execute(
        "UPDATE background_jobs SET status = 'running', worker = ?, attempts = attempts + 1, started_at = datetime('now') "
        "WHERE id = ? AND status = 'queued'",
        (worker, job_id),
    )
    _commit(conn)
    if cur.rowcount != 1:
        return None
    return conn.execute("SELECT * FROM background_jobs WHERE id = ?", (job_id,)).fetchone()


def _finish(conn: sqlite3.Connection, job_id: int, status: str, error: str | None = None) -> None:
    conn.execute(
        "UPDATE background_jobs SET status = ?, error = ?, finished_at = datetime('now') WHERE id = ?",
        (status, (error or None) and error[-4000:], job_id),
    )
    _commit(conn)


# 이 프로세스가 지금 돌리고 있는 작업(2026-12-10) — DB에는 '실행 중'인데 여기 없으면 죽은 작업이다(`reconcile`).
_ACTIVE: set[int] = set()
_ORPHAN_GRACE_SECONDS = 300
_DIED = "작업이 예기치 않게 끝났습니다"


def _targets(kind: str, args_json: str | None) -> tuple[str | None, list[int]]:
    """작업이 가리키는 실행 행 — (표, id들)."""
    table = _ROW_TABLE.get(kind)
    try:
        first = (json.loads(args_json or "[]") or [None])[0]
    except (ValueError, IndexError):
        return table, []
    values = first.values() if isinstance(first, dict) else [first]
    return table, [int(v) for v in values if isinstance(v, int) or (isinstance(v, str) and v.isdigit())]


def _rows_with_work(conn: sqlite3.Connection, table: str) -> set[int]:
    """대기·실행 중인 작업이 맡고 있는 실행 행."""
    out: set[int] = set()
    for r in conn.execute("SELECT kind, args FROM background_jobs WHERE status IN ('queued', 'running')"):
        t, ids = _targets(r["kind"], r["args"])
        if t == table:
            out.update(ids)
    return out


def _fail_targets(conn: sqlite3.Connection, table: str | None, ids: list[int], message: str) -> None:
    """작업이 죽었는데 아직 '실행 중'인 실행 행을 실패로(2026-12-10) — 파이프라인은 "이어서 실행"할 수 있게 중단 표시까지.
    다른 작업이 이미 이어받은 행은 건드리지 않는다(멈춤 감시가 정리한 옛 시도가 뒤늦게 끝나는 경우)."""
    if table is None:
        return
    busy = _rows_with_work(conn, table)
    for row_id in ids:
        if row_id in busy:
            continue
        if table == "pipeline_runs":
            conn.execute("UPDATE pipeline_runs SET status = 'failed', finished_at = datetime('now'), interrupted_at = datetime('now'), "
                         "progress = ? WHERE id = ? AND status = 'running'", (f"{message} (이어서 실행 가능)", row_id))
        elif table in ("agent_execution_jobs", "conversation_jobs"):
            conn.execute(f"UPDATE {table} SET status = 'failed', finished_at = datetime('now'), error = ? "  # noqa: S608 — 고정 표 이름
                         "WHERE id = ? AND status = 'running'", (message, row_id))
    _commit(conn)


def reconcile(conn: sqlite3.Connection) -> int:
    """'진행 중'인데 실제로는 아무도 돌리지 않는 실행을 찾아 실패로 표시한다(2026-12-10, 파이프라인 #22 — 작업 스레드가 죽은 뒤
    하루 가까이 '진행 중'으로 남았다). 자동화 루프가 30초마다 부른다. 고친 수를 돌려준다."""
    fixed = 0
    grace = f"-{_ORPHAN_GRACE_SECONDS} seconds"
    # 1) 이 서버가 맡았다고 적혀 있지만 돌리고 있지 않은 작업
    for r in conn.execute("SELECT id, kind, args FROM background_jobs WHERE status = 'running' AND worker = ? "
                          "AND started_at <= datetime('now', ?)", (_server_worker_name(), grace)).fetchall():
        if r["id"] in _ACTIVE:
            continue
        _finish(conn, r["id"], "failed", _DIED)
        _fail_targets(conn, *_targets(r["kind"], r["args"]), _DIED)
        log.warning("죽은 작업 정리 — #%s(%s)", r["id"], r["kind"])
        fixed += 1
    # 2) 맡은 작업이 하나도 없는데 '진행 중'인 파이프라인
    busy = _rows_with_work(conn, "pipeline_runs")
    for r in conn.execute("SELECT id FROM pipeline_runs WHERE status = 'running' AND "
                          "COALESCE(progress_at, stage_started_at, created_at) <= datetime('now', ?)", (grace,)).fetchall():
        if r["id"] not in busy:
            _fail_targets(conn, "pipeline_runs", [r["id"]], _DIED)
            log.warning("맡은 작업이 없는 파이프라인 실행 정리 — #%s", r["id"])
            fixed += 1
    return fixed


def run_job(conn: sqlite3.Connection, job_id: int, worker: str, reraise: bool = False) -> str:
    """작업 하나를 가져가 실행한다 — 이미 다른 곳이 가져갔으면 아무것도 하지 않는다. 결과 상태를 돌려준다.
    `reraise`: 실패를 기록한 뒤 예외를 다시 올린다(embedded — 예전 `BackgroundTasks`·스레드와 같은 동작)."""
    _ACTIVE.add(job_id)  # 가져가기 전에 — 가져간 순간과 표시 사이에 `reconcile`이 끼지 않게
    try:
        row = _claim(conn, job_id, worker)
        return "skipped" if row is None else _run_claimed(conn, row, job_id, reraise)
    finally:
        _ACTIVE.discard(job_id)


def _run_claimed(conn: sqlite3.Connection, row: sqlite3.Row, job_id: int, reraise: bool) -> str:
    from hair_platform import llm_gate, work

    try:
        func = _resolve(row["kind"])
        args = json.loads(row["args"] or "[]")
        decode = _ARG_DECODERS.get(row["kind"])
        # 이 작업의 모델 호출 우선순위(2026-11-27, 3-1) — 대화 응답이 파이프라인 호출보다 먼저 모델 자리를 받는다.
        # MCP 도구 접속(2026-12-03) — 작업 하나 동안 연다. 예전엔 대화·워크스페이스 실행 작업만 열어, 파이프라인 단계·
        # 팀·Crew 실행에서는 MCP 도구(기본 "일반웹검색" 등)와 에이전트별 MCP 서버가 조용히 빠졌다(안쪽에서 다시 열어도 무해).
        from hair_platform import tool_calling

        requested_by = row["requested_by"] if "requested_by" in row.keys() else None
        with llm_gate.priority(llm_gate.kind_priority(row["kind"])), tool_calling.mcp_session(), \
                work.context(job_label(row["kind"], args), user_id=requested_by, job_id=job_id, kind="job"):
            func(conn, *(decode(args) if decode else args), **json.loads(row["kwargs"] or "{}"))
    except work.WorkCancelled as exc:  # 작업 목록에서 중단(2026-12-06)
        _finish(conn, job_id, "cancelled", str(exc))
        work.forget_job(job_id)
        return "cancelled"
    except Exception as exc:  # noqa: BLE001 — 작업 함수가 자기 실패를 기록하지만, 큐 기록도 남긴다
        if not reraise:
            log.exception("background job %s (%s) failed", job_id, row["kind"])
        _record_death(conn, row, job_id, exc)
        if reraise:
            raise
        return "failed"
    except (KeyboardInterrupt, SystemExit, GeneratorExit):
        raise
    except BaseException as exc:  # Rust panic 등 `Exception`이 아닌 오류(2026-12-10) — 새어 나가면 '실행 중'으로 영원히 남는다
        log.error("background job %s (%s) died: %s: %s", job_id, row["kind"], type(exc).__name__, exc)
        _record_death(conn, row, job_id, exc)
        return "failed"
    finished = "cancelled" if work.job_cancel_requested(job_id) else "done"
    _finish(conn, job_id, finished, "작업 목록에서 중단했습니다" if finished == "cancelled" else None)
    work.forget_job(job_id)
    return finished


def _record_death(conn: sqlite3.Connection, row: sqlite3.Row, job_id: int, exc: BaseException) -> None:
    _finish(conn, job_id, "failed", f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=8)}")
    _fail_targets(conn, *_targets(row["kind"], row["args"]), f"오류로 멈췄습니다 — {type(exc).__name__}: {str(exc)[:200]}")


def job_label(kind: str, args: list | None = None) -> str:
    """작업 이름 — "파이프라인 실행 #19"처럼 대상 번호를 붙인다(작업 목록·모델 대기 문구)."""
    from hair_platform import work

    name = work.KIND_LABELS.get(kind, kind)
    first = (args or [None])[0]
    return f"{name} #{first}" if isinstance(first, int) else name


def cancel_queued(conn: sqlite3.Connection, job_id: int) -> bool:
    """아직 시작하지 않은 작업을 빼낸다 — 실행되지 않는다(`_claim`은 queued만 가져간다)."""
    cur = conn.execute("UPDATE background_jobs SET status = 'cancelled', error = ?, finished_at = datetime('now') "
                       "WHERE id = ? AND status = 'queued'", ("작업 목록에서 중단했습니다", job_id))
    _commit(conn)
    return cur.rowcount == 1


# ------------------------------------------------------------------ 기동 정리

def mark_interrupted(conn: sqlite3.Connection, worker_prefix: str) -> int:
    """이 종류의 프로세스가 죽으며 남긴 실행 중(running) 작업을 interrupted로(실제 실행 행은 각 모듈의 기동 정리가 처리).
    대기 중(queued) 작업은 남긴다 — embedded는 기동 때 `resume_queued`가, external은 작업 프로세스가 실행한다."""
    cur = conn.execute(
        "UPDATE background_jobs SET status = 'interrupted', finished_at = datetime('now'), "
        "error = COALESCE(error, '프로세스가 재시작돼 중단됐습니다') "
        "WHERE status = 'running' AND worker LIKE ?",
        (worker_prefix + "%",),
    )
    conn.commit()
    return cur.rowcount


def protected_ids(conn: sqlite3.Connection) -> dict[str, set[int]]:
    """대기 중(queued) 작업이 가리키는 실행 행 ID — 테이블별."""
    out: dict[str, set[int]] = {"pipeline_runs": set(), "agent_execution_jobs": set(), "conversation_jobs": set()}
    for r in conn.execute("SELECT kind, args FROM background_jobs WHERE status = 'queued'"):
        table = _ROW_TABLE.get(r["kind"])
        try:
            first = (json.loads(r["args"] or "[]") or [None])[0]
        except (ValueError, IndexError):
            continue
        if table is None or first is None:
            continue
        values = first.values() if isinstance(first, dict) else [first]
        out[table].update(int(v) for v in values if isinstance(v, int) or (isinstance(v, str) and v.isdigit()))
    return out


def live_workers(conn: sqlite3.Connection) -> list[dict]:
    now = time.time()
    return [dict(r) | {"age": round(now - r["beat_at"], 1)}
            for r in conn.execute("SELECT * FROM worker_heartbeats ORDER BY beat_at DESC")
            if now - r["beat_at"] <= STALE_SECONDS]


def status(conn: sqlite3.Connection) -> dict:
    counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) AS n FROM background_jobs GROUP BY status")}
    oldest = conn.execute(
        "SELECT MIN(created_at) FROM background_jobs WHERE status = 'queued'").fetchone()[0]
    from hair_platform import llm_gate

    # models: 이 프로세스의 모델별 실행·대기 수(2026-11-27, 3-1) — external 모드면 작업 프로세스 쪽 값은 여기 안 보인다.
    return {"mode": mode(), "workers": live_workers(conn), "counts": counts, "oldest_queued_at": oldest,
            "models": llm_gate.snapshot()}


def warnings(conn: sqlite3.Connection) -> list[str]:
    """관리 점검에 보일 경고 — external인데 작업 프로세스가 없으면 작업이 실행되지 않고 쌓이기만 한다."""
    st = status(conn)
    queued = st["counts"].get("queued", 0)
    out = []
    if st["mode"] == "external" and not st["workers"]:
        out.append("작업 프로세스(hair worker)가 실행되고 있지 않습니다 — 대화 응답·에이전트 실행·파이프라인이 시작되지 않고 "
                   f"쌓입니다(대기 {queued}건). 서버 PC에서 'HAIR_WORKER_MODE=external hair worker'를 실행하세요.")
    elif st["mode"] == "external" and queued and st["oldest_queued_at"]:
        row = conn.execute("SELECT (julianday('now') - julianday(?)) * 86400", (st["oldest_queued_at"],)).fetchone()
        if row and row[0] and row[0] > 600:
            out.append(f"10분 넘게 시작하지 못한 작업이 있습니다(대기 {queued}건) — 작업 프로세스 동시 실행 수(--concurrency)를 "
                       "늘리거나 오래 걸리는 실행을 확인하세요.")
    return out


def failure_report(conn: sqlite3.Connection, hours: int = 24) -> dict:
    """최근 N시간 작업 실패율(2026-12-27, 관제 개선 — `/api/work`는 `queued`·`running`만 보여줘서
    실패·중단된 작업은 어디에도 집계되지 않았다). `cancelled`(사람이 작업 목록에서 직접 중단)는
    실패가 아니라 정상적인 사람 조작이므로 분모·분자 모두에서 뺀다 — `failed`(예외로 죽음)와
    `interrupted`(서버 재시작으로 끊김)만 실패로 센다."""
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM background_jobs "
        "WHERE created_at >= datetime('now', ?) AND status IN ('done', 'failed', 'interrupted', 'cancelled') "
        "GROUP BY status",
        (f"-{int(hours)} hours",),
    ).fetchall()
    counts = {r["status"]: r["n"] for r in rows}
    failed = counts.get("failed", 0) + counts.get("interrupted", 0)
    outcomes = counts.get("done", 0) + failed  # cancelled는 분모에서 뺀다(성공도 실패도 아님)
    recent = conn.execute(
        "SELECT id, kind, status, error, finished_at FROM background_jobs "
        "WHERE created_at >= datetime('now', ?) AND status IN ('failed', 'interrupted') "
        "ORDER BY id DESC LIMIT 5",
        (f"-{int(hours)} hours",),
    ).fetchall()
    return {
        "hours": hours,
        "done": counts.get("done", 0),
        "failed": failed,
        "cancelled": counts.get("cancelled", 0),
        "failure_rate": round(failed / outcomes, 4) if outcomes else None,
        "recent": [{"id": r["id"], "kind": job_label(r["kind"]), "status": r["status"],
                    "error": (r["error"] or "")[:200], "finished_at": r["finished_at"]} for r in recent],
    }


def resume_queued(conn: sqlite3.Connection) -> int:
    """embedded 기동 때 — 이전 서버가 기록만 하고 시작하지 못한 대기 작업을 이어서 실행한다."""
    ids = [r[0] for r in conn.execute("SELECT id FROM background_jobs WHERE status = 'queued' ORDER BY id")]
    for job_id in ids:
        threading.Thread(target=run_job, args=(conn, job_id, _server_worker_name()), name=f"hair-job-{job_id}",
                         daemon=True).start()
    return len(ids)


def configure_runtime(conn: sqlite3.Connection) -> None:
    """작업 실행에 필요한 프로세스 전역 설정 — 웹 서버(`create_app`)와 작업 프로세스(`hair worker`)가 같이 쓴다."""
    from hair_platform import ai_budget, evaluation_config, llm_usage

    llm_usage.configure(conn)
    evaluation_config.configure(conn)  # 평가 기준 설정(2026-11-25) — 평가 경로가 읽을 연결
    ai_budget.configure(conn)  # AI 사용 한도(2026-11-25, P2-14)


# ------------------------------------------------------------------ 작업 프로세스(`hair worker`)

class Worker:
    """external 모드 작업 프로세스. DB 파일 경로로 자기 연결을 연다(웹 서버와 같은 파일, WAL)."""

    def __init__(self, db_path: str, *, max_concurrent: int = MAX_CONCURRENT, poll_seconds: float = POLL_SECONDS,
                 connect: Callable[[str], sqlite3.Connection] | None = None, name: str | None = None):
        from hair_platform import db

        self.db_path = db_path
        self._connect = connect or db.get_connection
        self.name = name or f"worker-{socket.gethostname()}-{os.getpid()}"
        self.max_concurrent = max(1, int(max_concurrent))
        self.poll_seconds = poll_seconds
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.conn = self._connect(db_path)
        self._beat_conn = self._connect(db_path)  # 하트비트는 별도 연결 — 작업 연결의 트랜잭션을 건드리지 않는다

    # -- 시작·정리
    def start(self) -> dict:
        others = [w for w in live_workers(self.conn) if w["worker"] != self.name]
        if others:
            w = others[0]
            raise RuntimeError(f"다른 작업 프로세스가 이미 실행 중입니다({w['worker']}, pid {w['pid']}) — 하나만 실행하세요")
        self._beat()
        # 이전 작업 프로세스가 죽으며 남긴 것 정리 — 각 실행 행은 1단계와 같은 "중단됨 → 이어서 실행" 상태가 된다.
        # 작업 프로세스가 꺼져 있는 동안 쌓인 대기 작업(queued)은 정리하지 않고 이어서 실행한다 — 그 실행 행도 남긴다.
        keep = protected_ids(self.conn)
        cleaned = {"jobs": mark_interrupted(self.conn, "worker-")}
        for key, target, keep_key in _REAPERS:
            cleaned[key] = _load(target)(self.conn, keep[keep_key])
        threading.Thread(target=self._beat_loop, name="hair-worker-heartbeat", daemon=True).start()
        return cleaned

    def _beat(self) -> None:
        running = sum(1 for t in self._threads if t.is_alive())
        self._beat_conn.execute(
            "INSERT INTO worker_heartbeats (worker, pid, host, beat_at, running) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(worker) DO UPDATE SET beat_at = excluded.beat_at, running = excluded.running",
            (self.name, os.getpid(), socket.gethostname(), time.time(), running),
        )
        self._beat_conn.commit()

    def _beat_loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_SECONDS):
            try:
                self._beat()
            except sqlite3.Error:
                log.warning("worker heartbeat failed", exc_info=True)

    # -- 한 바퀴: 빈자리만큼 가져가 실행
    def tick(self) -> int:
        self._threads = [t for t in self._threads if t.is_alive()]
        free = self.max_concurrent - len(self._threads)
        started = 0
        if free <= 0:
            return 0
        # 우선순위 순(2026-11-27, 3-1). 오래 걸리는 작업(파이프라인·Crew·지식 등록)은 자리를 모두 차지하지 않게 하나를
        # 대화 응답용으로 남긴다(자리가 하나뿐이면 그대로).
        running_bg = sum(1 for t in self._threads if getattr(t, "hair_priority", 1) >= 2)
        bg_cap = max(1, self.max_concurrent - 1) - running_bg
        rows = self.conn.execute(
            "SELECT id, priority FROM background_jobs WHERE status = 'queued' ORDER BY priority, id LIMIT ?",
            (free + 50,)).fetchall()
        ids = []
        for job_id, prio in rows:
            if len(ids) >= free:
                break
            if prio >= 2:
                if bg_cap <= 0:
                    continue
                bg_cap -= 1
            ids.append((job_id, prio))
        for job_id, prio in ids:
            t = threading.Thread(target=self._run_one, args=(job_id,), name=f"hair-job-{job_id}", daemon=True)
            t.hair_priority = prio  # type: ignore[attr-defined]
            t.start()
            self._threads.append(t)
            started += 1
        return started

    def _run_one(self, job_id: int) -> None:
        """작업 하나를 자기 DB 연결로 실행한다(2026-11-27). 예전엔 작업 스레드들이 작업 프로세스의 연결 하나를 같이 써,
        한 스레드의 commit이 다른 스레드의 변경까지 확정하거나 실패하는 경쟁이 CI에서 간헐적으로 드러났다(작업이 '실행 중'에
        남거나 시작이 늦음). SQLite WAL은 여러 연결을 잘 다룬다(읽기는 동시에, 쓰기는 busy_timeout만큼 기다림)."""
        conn = self._connect(self.db_path)
        try:
            run_job(conn, job_id, self.name)
        finally:
            conn.close()

    def run_forever(self) -> None:
        try:
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(self.poll_seconds)
        finally:
            self.stop()

    def stop(self, wait_seconds: float = 0.0) -> None:
        self._stop.set()
        deadline = time.monotonic() + wait_seconds
        for t in self._threads:
            t.join(max(0.0, deadline - time.monotonic()))
        try:
            self._beat_conn.execute("DELETE FROM worker_heartbeats WHERE worker = ?", (self.name,))
            self._beat_conn.commit()
        except sqlite3.Error:
            pass
