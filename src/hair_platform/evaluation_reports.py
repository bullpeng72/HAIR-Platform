"""Gate A-G 평가 HTML 리포트(2026-11-25, 사용자 요청 "agent-evaluator에 html 리포트 생성 기능이 있어 — 호출해 쓰도록").

Agent-Evaluator SDK의 `agent_evaluator.reporting.generate_comprehensive_html_report(monitor)`는 평가 모니터 하나로
Gate A–G 중심 종합 리포트(점수·지표·RCA 진단·개선 제안)를 외부 자원 없는 HTML 한 장으로 만든다(실측 약 69KB·0.5초).
HAIR는 평가마다 새 `PerformanceMonitor`를 만들고 점수만 읽은 뒤 버려 왔다 — 이제 그 자리에서 리포트를 만들어 둔다.

흐름(평가를 기록하는 호출부 7곳을 고치지 않으려고 이미 그 길을 따라 흐르는 `gate_scores`를 쓴다):
1. `agent_evaluation.run_and_score*()`가 평가 모니터를 이 모듈의 작은 메모리 캐시에 두고 `gate_scores["_eval_report"]`에
   토큰만 넣는다(미측정·참고용 표시라 통과 판정·인박스·요약 집계가 무시한다).
2. `agent_evaluation.record_evaluation()`(대화는 `store_for_message`)이 그 토큰을 빼고 **저장 시점의** Gate 점수로 리포트를
   만든다(2026-12-08, 평가 도구 1.3.2 `extra_findings`) — 평가 뒤에 붙는 이 플랫폼의 점검(코드 테스트·화면 실행·낱말 확인
   등)도 리포트의 "What to check"에 들어가, 화면의 "확인할 점"과 리포트가 같은 목록을 말한다.
3. 결과물 카드의 "평가 리포트"가 `/api/deliverables/{id}/evaluation-report`로 최신 평가의 리포트를 연다 —
   스크립트가 든 HTML이라 CSP `sandbox`로 격리된 출처에서 연다(로그인 세션·API에 접근 못 함).

`HAIR_EVAL_HTML_REPORT=0`이면 만들지 않는다. 리포트 생성이 실패해도 평가는 그대로 진행된다.
"""

from __future__ import annotations

import gzip
import json
import os
import secrets
import sqlite3
import threading
from collections import OrderedDict
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)

REPORT_KEY = "_eval_report"
_CACHE_MAX = 256  # 평가 → 기록 사이에만 머문다(보통 수 초). 기록되지 않은 리포트는 오래된 것부터 버린다.
_CACHE: OrderedDict[str, dict] = OrderedDict()  # 토큰 → {"monitor", "targets"}(렌더 전)

# 평가 도구가 직접 재 리포트에 보이는 점검 — 이번 실행에서 실제로 쟀을 때만 이 플랫폼 목록에서 뺀다(근거 자료를 넘기지 않은
# 경로는 이 플랫폼이 잰 결과를 그대로 넣는다 — 2026-12-08 점검: 파이프라인 단계 리포트에서 숫자 경고가 빠졌다).
_SDK_SIGNAL_OF = {"numeric_grounding": "figures", "quote_grounding": "quotes", "term_consistency": "terms",
                  "slide_count": "format"}


def sdk_measured(monitor) -> set[str]:
    """이번 평가에서 평가 도구가 직접 잰 점검(위 키 이름)."""
    tasks = list(getattr(monitor, "tasks", None) or [])
    signals = ((getattr(tasks[-1], "extra", None) or {}).get("output_signals") or {}) if tasks else {}
    out = set()
    for key, sig in _SDK_SIGNAL_OF.items():
        value = signals.get(sig)
        if key == "slide_count":
            if any(c.get("kind") == "slide_count" for c in value or []):
                out.add(key)
        elif value:
            out.add(key)
    return out
_LOCK = threading.Lock()


def enabled() -> bool:
    return os.environ.get("HAIR_EVAL_HTML_REPORT", "1") != "0"


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS evaluation_reports ("
        " evaluation_id INTEGER PRIMARY KEY REFERENCES agent_evaluations(id) ON DELETE CASCADE,"
        " html_gz BLOB NOT NULL,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    # 리포트 데이터(2026-12-09, 평가 개선 H12 — 평가 도구 `report_data`) — 결재 화면 안에서 보여 줄 판정·확인할 점·문제 구간
    cols = {r[1] for r in conn.execute("PRAGMA table_info(evaluation_reports)")}
    if "data_json" not in cols:
        conn.execute("ALTER TABLE evaluation_reports ADD COLUMN data_json TEXT")
    # 대화 메시지의 리포트(2026-11-25 — 대화 응답은 `agent_evaluations`를 거치지 않고 Gate 점수를 메시지에 바로 저장한다).
    conn.execute(
        "CREATE TABLE IF NOT EXISTS message_evaluation_reports ("
        " message_id INTEGER PRIMARY KEY REFERENCES conversation_messages(id) ON DELETE CASCADE,"
        " html_gz BLOB NOT NULL,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )


def capture(monitor, targets: dict | None = None) -> dict | None:
    """리포트를 만들 평가 모니터를 캐시에 두고 `gate_scores`에 넣을 토큰 항목을 돌려준다(꺼져 있으면 None). 리포트는 저장할 때
    만든다(`render`). `targets`(`{"gate_default", "gates"}`) — 리포트의 목표선으로 쓸 이 플랫폼의 기준."""
    if not enabled():
        return None
    token = secrets.token_hex(8)
    with _LOCK:
        _CACHE[token] = {"monitor": monitor, "targets": targets}
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return {"score": None, "status": "not_measured", "not_measured": True, "advisory": True, "passed": True,
            "token": token}


def host_findings(gate_scores: dict | None, skip: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """이 플랫폼의 점검 중 "확인할 점"에 오른 것 — 평가 도구 리포트의 `extra_findings`. 규칙·문구는 화면과 같은
    `quality_texts.findings`(평가 도구 `check_findings`). Gate A–G와 `skip`(평가 도구가 이번에 직접 잰 점검)은 리포트에
    이미 있어 뺀다."""
    from hair_platform import quality_texts

    gates = {"A", "B", "C", "D", "E", "F", "G"}
    out = []
    for f in quality_texts.findings(gate_scores, skip=set(skip) | gates):
        detail = {"examples": f["examples"]} if f["examples"] else {}
        if f.get("note"):
            detail["note"] = f["note"]
        out.append({"code": f["code"], "severity": f["severity"], "title": f["title"], "help": f["help"],
                    "measured": f["measured"], "detail": detail})
    return out


def render(token: str | None, gate_scores: dict | None = None) -> bytes | None:
    """토큰의 모니터로 결과물 한 건 리포트를 만들어 압축한다(실패하면 None — 리포트는 부가 기능)."""
    if not token:
        return None
    with _LOCK:
        entry = _CACHE.get(token)
    if entry is None:
        return None
    try:
        from agent_evaluator.reporting import generate_comprehensive_html_report

        targets = entry.get("targets")
        host_targets = {**targets, "note": "HAIR-Platform 평가 기준(설정 → 평가 기준)"} if targets else None
        # 한국어 리포트(평가 도구 1.4.0 `locale="ko"`) — 판정·확인할 점·문제 구간을 표시한 결과물 미리보기·채점 정보가 한국어,
        # Gate별 상세의 제목·표·요약도 한국어(평가 도구 1.5) — 계산식·설정 이름·조언 문장은 원문
        html = generate_comprehensive_html_report(entry["monitor"], targets=host_targets, mode="single",
                                                  extra_findings=host_findings(gate_scores, sdk_measured(entry["monitor"])),
                                                  locale="ko")
    except Exception as _exc:  # noqa: BLE001 — 리포트는 부가 기능: 실패해도 평가·실행은 계속
        diagnostics.swallowed("evaluation_reports.render", _exc)
        return None
    return gzip.compress(html.encode("utf-8"))


def render_data(token: str | None, gate_scores: dict | None = None) -> str | None:
    """토큰의 모니터로 결과물 한 건 리포트 데이터(JSON, 한국어)를 만든다(평가 도구 1.4 `report_data`) — 결재 화면이 새 탭
    없이 보여 준다(H12). 실패하면 None."""
    if not token:
        return None
    with _LOCK:
        entry = _CACHE.get(token)
    if entry is None:
        return None
    try:
        from agent_evaluator.reporting.output_report import report_data

        targets = entry.get("targets")
        data = report_data(entry["monitor"], targets=targets, locale="ko",
                           extra_findings=host_findings(gate_scores, sdk_measured(entry["monitor"])))
        return json.dumps(data, ensure_ascii=False)
    except Exception as _exc:  # noqa: BLE001 — 부가 기능
        diagnostics.swallowed("evaluation_reports.render_data", _exc)
        return None


def summary_for_deliverable(conn: sqlite3.Connection, deliverable_id: int) -> dict | None:
    """결과물의 최신 평가 리포트 데이터와 끼워 넣을 HTML 조각(평가 도구 `render_fragment` — CSS는 `.aer` 안에만)."""
    row = conn.execute(
        "SELECT r.data_json FROM evaluation_reports r JOIN agent_evaluations e ON e.id = r.evaluation_id "
        "WHERE e.deliverable_id = ? ORDER BY e.evaluated_at DESC, e.id DESC LIMIT 1", (deliverable_id,)).fetchone()
    if row is None or not row[0]:
        return None
    from agent_evaluator.reporting.output_report import render_fragment

    data = json.loads(row[0])
    return {"data": data, "fragment": render_fragment(data)}


def public(gate_scores: dict | None) -> dict | None:
    """저장·API 응답용 Gate 점수 — 내부 항목(`_`로 시작, 리포트 토큰 등)을 뺀다. 메모리의 원본은 그대로 둔다(리포트 저장에 쓰임)."""
    if not gate_scores:
        return gate_scores
    return {k: v for k, v in gate_scores.items() if not str(k).startswith("_")}


def split(gate_scores: dict) -> tuple[dict, str | None]:
    """(리포트 토큰을 뺀 Gate 점수, 토큰) — 저장할 점수에는 토큰을 남기지 않는다(호출자 dict는 건드리지 않음)."""
    entry = (gate_scores or {}).get(REPORT_KEY)
    clean = {k: v for k, v in (gate_scores or {}).items() if k != REPORT_KEY}
    return clean, (entry.get("token") if isinstance(entry, dict) else None)


def store(conn: sqlite3.Connection, evaluation_id: int | None, token: str | None,
          gate_scores: dict | None = None) -> bool:
    """캐시의 리포트를 평가 id로 저장한다(커밋은 호출자 — `record_evaluation()`과 같은 트랜잭션). 여러 결과물이
    같은 리포트를 쓰면(Crew 실행의 Agent별 결과물) 캐시에서 빼지 않고 각각 저장한다."""
    # id는 `cursor.lastrowid`(타입상 int | None) — INSERT 직후라 실제로는 늘 있지만 없으면 저장하지 않는다.
    if not token or evaluation_id is None:
        return False
    blob = render(token, gate_scores)
    if blob is None:
        return False
    conn.execute(
        "INSERT OR REPLACE INTO evaluation_reports (evaluation_id, html_gz, data_json) VALUES (?, ?, ?)",
        (evaluation_id, blob, render_data(token, gate_scores)),
    )
    return True


def html_for_deliverable(conn: sqlite3.Connection, deliverable_id: int) -> str | None:
    """결과물의 가장 최근 평가에 딸린 리포트(없으면 None)."""
    row = conn.execute(
        "SELECT r.html_gz FROM evaluation_reports r JOIN agent_evaluations e ON e.id = r.evaluation_id "
        "WHERE e.deliverable_id = ? ORDER BY e.evaluated_at DESC, e.id DESC LIMIT 1",
        (deliverable_id,),
    ).fetchone()
    return gzip.decompress(row[0]).decode("utf-8") if row else None


def has_report(conn: sqlite3.Connection, evaluation_id: int) -> bool:
    return conn.execute("SELECT 1 FROM evaluation_reports WHERE evaluation_id = ?", (evaluation_id,)).fetchone() is not None


def store_for_message(conn: sqlite3.Connection, message_id: int | None, token: str | None,
                      gate_scores: dict | None = None) -> bool:
    """대화 메시지의 리포트 저장(커밋은 호출자). Crew 멘션처럼 메시지 여러 개가 한 평가를 공유하면 각각 저장한다."""
    if not token or message_id is None:
        return False
    blob = render(token, gate_scores)
    if blob is None:
        return False
    conn.execute("INSERT OR REPLACE INTO message_evaluation_reports (message_id, html_gz) VALUES (?, ?)",
                 (message_id, blob))
    return True


def html_for_message(conn: sqlite3.Connection, message_id: int) -> str | None:
    row = conn.execute("SELECT html_gz FROM message_evaluation_reports WHERE message_id = ?", (message_id,)).fetchone()
    return gzip.decompress(row[0]).decode("utf-8") if row else None


def messages_with_report(conn: sqlite3.Connection, message_ids: list[int]) -> set[int]:
    if not message_ids:
        return set()
    ph = ",".join("?" * len(message_ids))
    return {r[0] for r in conn.execute(
        f"SELECT message_id FROM message_evaluation_reports WHERE message_id IN ({ph})", message_ids)}
