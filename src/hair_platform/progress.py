"""실행 중 단계 표시 — 오래 걸리는 Agent 응답이 지금 무엇을 하는지 작업 행에 남긴다.

사용자 요청(2026-11-23, "P0부터 개선 진행해줘" — P0-2 속도·진행 표시). 실측: 로컬 35B 모델로
단일 Agent 1회 응답에 3~19분이 걸렸는데, 대화창은 그동안 "● 실행 중"만 보여 줘 자료 조회 중인지,
도구를 부르는 중인지, 검토·교정 중인지 알 수 없었다.

호출 경로(`agent_runtime`·`tool_calling`·`language_qa`·`numeric_check`)는 작업 ID를 모른다 —
작업 실행기가 `reporting(conn, table, job_id)` 안에서 실행하면 그 안의 `report("...")`가 해당 작업
행의 `progress`·`progress_at`을 갱신한다(`tool_calling.record_calls()`와 같은 contextvar 방식).
작업 밖에서 부르면 아무 일도 하지 않는다. 기록 실패가 실행을 막지 않는다."""

from __future__ import annotations

import contextlib
import contextvars
import sqlite3
import threading
from collections.abc import Callable
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)

_REPORTER: contextvars.ContextVar[Callable[[str], None] | None] = contextvars.ContextVar(
    "progress_reporter", default=None
)
# 도구 호출 단계에 보여 줄 이름 — 함수 호출용 ASCII 이름(`custom_tool_2337`) → 등록 이름
# ("수치 데이터 분석기"). `pool_registry._custom_python_tool()`이 채운다.
TOOL_LABELS: dict[str, str] = {}
# 작업 행에 단계를 기록할 수 있는 테이블(문자열을 SQL에 넣으므로 허용 목록으로 고정).
# CrewAI 이벤트 처리기는 실행기 스레드에서 돌 수 있어(2026-11-24 확인) 같은 연결로 쓰는 것을 직렬화한다.
_WRITE_LOCK = threading.Lock()
_TABLES = ("conversation_jobs", "agent_execution_jobs", "pipeline_runs")  # pipeline_runs: 2026-11-24 P0-2
# 마지막 활동 시각(2026-11-26, P1-7 3단계 — 단계 멈춤 감시 `pipeline_runtime.StageWatchdog`가 읽는다). 진행 문구·작성 중
# 미리보기가 들어올 때마다 갱신한다(미리보기는 DB에 쓰는 간격과 무관하게 매번).
_ACTIVITY: dict[tuple[str, int], float] = {}


def touch(table: str, job_id: int) -> None:
    import time

    _ACTIVITY[(table, job_id)] = time.monotonic()


def last_activity(table: str, job_id: int) -> float | None:
    return _ACTIVITY.get((table, job_id))


def report(text: str) -> None:
    reporter = _REPORTER.get()
    if reporter is None:
        return
    try:
        reporter(text[:200])
    except Exception as _exc:  # noqa: BLE001, S110 — 진행 표시 실패가 실행을 막으면 안 된다
        diagnostics.swallowed("progress.report", _exc)


# 작성 중인 응답 미리보기(2026-11-24, P0-2 "응답 스트리밍") — 작업 안에서 LLM을 스트리밍으로 부르면
# 지금까지 받은 글을 작업 행 `partial_output`에 남긴다. 화면은 기존 폴링으로 그대로 읽는다(SSE 없음).
# 너무 자주 쓰지 않게 간격을 둔다. 작업이 끝나면 비운다(최종 답은 메시지·결과물로 나간다).
_PARTIAL: contextvars.ContextVar[Callable[[str], None] | None] = contextvars.ContextVar(
    "progress_partial", default=None
)
PARTIAL_WRITE_INTERVAL_SECONDS = 1.5
PARTIAL_MAX_CHARS = 20000


def partial_sink() -> Callable[[str], None] | None:
    """스트리밍 호출이 지금까지 받은 전체 글을 넘길 함수 — 작업 밖이면 None(스트리밍 안 함)."""
    return _PARTIAL.get()


_JOB: contextvars.ContextVar[tuple[str, int] | None] = contextvars.ContextVar("progress_job", default=None)


def current_job() -> tuple[str, int] | None:
    """지금 실행 중인 작업 행(테이블, ID) — 도구 사용 기록(`tool_audit`, 2026-11-26)이 붙인다."""
    return _JOB.get()


@contextlib.contextmanager
def job_identity(table: str, job_id: int):
    """진행 기록 없이 실행 식별만 세운다(2026-12-02) — DB 행이 없는 실행(즉석 테스트 Crew)도 로컬 전용 자료 표시·도구 기록이
    그 실행 하나에 묶이게(`data_policy.is_marked`·`tool_audit.capture`가 이 값을 본다)."""
    token = _JOB.set((table, job_id))
    try:
        yield
    finally:
        _JOB.reset(token)


@contextlib.contextmanager
def reporting(conn: sqlite3.Connection, table: str, job_id: int):
    if table not in _TABLES:
        raise ValueError(f"unsupported_progress_table:{table}")

    def write(text: str) -> None:
        touch(table, job_id)
        with _WRITE_LOCK:
            conn.execute(
                f"UPDATE {table} SET progress = ?, progress_at = datetime('now') WHERE id = ?",
                (text, job_id),
            )
            conn.commit()

    last = {"at": 0.0}

    def write_partial(text: str) -> None:
        import time

        now = time.monotonic()
        touch(table, job_id)
        if now - last["at"] < PARTIAL_WRITE_INTERVAL_SECONDS:
            return
        last["at"] = now
        try:
            with _WRITE_LOCK:
                conn.execute(f"UPDATE {table} SET partial_output = ? WHERE id = ?",
                             (text[-PARTIAL_MAX_CHARS:], job_id))
                conn.commit()
        except Exception as _exc:  # noqa: BLE001, S110 — 미리보기 실패가 실행을 막으면 안 된다
            diagnostics.swallowed("progress.reporting.write_partial", _exc)

    token = _REPORTER.set(write)
    partial_token = _PARTIAL.set(write_partial)
    job_token = _JOB.set((table, job_id))
    try:
        yield
    finally:
        _JOB.reset(job_token)
        _PARTIAL.reset(partial_token)
        _REPORTER.reset(token)
        try:
            conn.execute(f"UPDATE {table} SET partial_output = NULL WHERE id = ?", (job_id,))
            conn.commit()
        except Exception as _exc:  # noqa: BLE001, S110
            diagnostics.swallowed("progress.reporting", _exc)


class Abandoned(RuntimeError):
    """멈춤 감시가 이미 이 실행을 정리했다 — 뒤늦게 끝난 결과는 쓰지 않는다."""


class StallWatchdog:
    """실행 멈춤 감시(2026-12-22, AI 실행 엔진 점검 P0-3). `pipeline_runtime.StageWatchdog`(2026-11-26, P1-7
    3단계)와 같은 생각이다 — 그 watchdog는 실측 사고(그래프 엔진 **+ 직접 실행**에서 도구 호출 직후 멈춤) 뒤에
    파이프라인 단계에만 붙었는데, 바로 그 "직접 실행" 경로(임시 팀 실행·팀 실행·단독 Agent 실행)에는 끝내
    이식되지 않아 같은 사고가 나도 그 업무의 모든 새 실행을 서버 재시작 전까지 영구히 막을 수 있었다. 이 쪽은 표
    구조가 저마다 달라(`pipeline_runs`의 "이어서 실행" 재개 열과 달리 `agent_execution_jobs`는 그냥 실패로
    끝난다) `pipeline_runtime`의 것을 그대로 재사용하지 않고, 실패 처리만 호출자가 `on_abandon`으로 준다 — 감시
    자체(활동 추적·스택 덤프·정리)는 `progress.last_activity`를 쓰는 테이블이라면 공통이다."""

    def __init__(self, table: str, job_id: int, stall_seconds: float, poll_seconds: float,
                 on_abandon: Callable[[float, str], None]):
        self.table, self.job_id = table, job_id
        self.stall_seconds, self.poll_seconds = stall_seconds, poll_seconds
        self.on_abandon = on_abandon
        self.abandoned = False
        self._stop = threading.Event()
        self._started: float | None = None
        self._thread = threading.Thread(target=self._watch, name=f"hair-stall-watchdog-{table}-{job_id}", daemon=True)

    def start(self) -> None:
        import time

        self._started = time.monotonic()
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _idle_seconds(self) -> float:
        import time

        last = last_activity(self.table, self.job_id) or 0.0
        return time.monotonic() - max(last, self._started or 0.0)

    def _watch(self) -> None:
        while not self._stop.wait(self.poll_seconds):
            idle = self._idle_seconds()
            if idle >= self.stall_seconds:
                self._abandon(idle)
                return

    def _abandon(self, idle: float) -> None:
        import faulthandler
        import tempfile

        self.abandoned = True
        stacks = ""
        try:
            with tempfile.TemporaryFile("w+") as f:
                faulthandler.dump_traceback(file=f, all_threads=True)
                f.seek(0)
                stacks = f.read()[-30000:]
        except Exception as _exc:  # noqa: BLE001 — 스택을 못 남겨도 정리는 한다
            diagnostics.swallowed("progress.StallWatchdog._abandon", _exc)
            stacks = "(스택을 남기지 못했습니다)"
        try:
            self.on_abandon(idle, stacks)
        except Exception as _exc:  # noqa: BLE001 — 멈춤을 기록하는 마지막 시도가 실패해도 흔적은 남긴다
            diagnostics.swallowed("progress.StallWatchdog._abandon.on_abandon", _exc)


@contextlib.contextmanager
def stall_watchdog(table: str, job_id: int, on_abandon: Callable[[float, str], None], *,
                    stall_seconds: float, poll_seconds: float = 30.0):
    """`reporting(conn, table, job_id)` 블록 바깥을 감싼다(그 안에서 들어오는 `touch()`를 본다). `on_abandon(idle_seconds,
    stacks)`가 실행을 실패로 기록한다. 멈춘 스레드는 강제로 끝낼 수 없으므로, 나중에 깨어나도 결과를 쓰지 못하게
    `Abandoned`를 올린다 — 호출자는 이 블록을 나온 뒤 결과를 저장하기 전에 걸러야 한다."""
    if stall_seconds <= 0:
        yield
        return
    watchdog = StallWatchdog(table, job_id, stall_seconds, poll_seconds, on_abandon)
    watchdog.start()
    try:
        yield
    finally:
        watchdog.stop()
    if watchdog.abandoned:
        raise Abandoned(f"{table} {job_id}: 멈춤 감시가 정리한 실행 — 결과를 쓰지 않습니다")
