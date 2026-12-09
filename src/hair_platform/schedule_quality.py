"""정기 실행의 품질 흔들림(2026-12-09, 평가 개선 H9).

같은 정기 실행은 같은 요청을 같은 파이프라인으로 되풀이한다 — 그러니 결과물의 "확인할 점" 수도 대개 비슷하다. 마지막 실행의
확인할 점이 지난 실행들(중앙값)보다 눈에 띄게 늘면 모델·자료·외부 시스템이 바뀌었을 수 있으니 만든 사람(과 admin)의 인박스에
알린다. 확인할 점은 화면 배지·결재 도우미·리포트와 같은 규칙(`quality_texts.findings`)으로 센다.

알림은 저장하지 않고 인박스를 열 때 계산한다(2분 재사용) — 다음 실행이 평소로 돌아오면 저절로 사라진다."""

from __future__ import annotations

import json
import sqlite3
import statistics
import time
from collections import Counter

MIN_HISTORY = 4  # 견줄 지난 실행이 이보다 적으면 판단하지 않는다
HISTORY = 8
MIN_RISE = 2  # 중앙값보다 이만큼 넘게 늘고
RISE_FACTOR = 1.5  # 중앙값의 1.5배 이상이어야 알린다(작은 흔들림은 무시)
_TTL = 120.0
_cache: dict[str, tuple[float, list[dict]]] = {}


def _finished_runs(conn: sqlite3.Connection, schedule_id: int) -> list[int]:
    """이 정기 실행이 시작한 실행 중 끝난 것 — 최근 것부터."""
    rows = conn.execute(
        "SELECT after_value FROM audit_log WHERE action = 'pipeline_schedule_fired' AND subject_type = 'pipeline_schedules' "
        "AND subject_id = ? ORDER BY id DESC LIMIT ?", (schedule_id, HISTORY * 2 + 1)).fetchall()
    out = []
    for (raw,) in rows:
        try:
            run_id = (json.loads(raw) or {}).get("run_id")
        except (TypeError, ValueError):
            continue
        if not run_id:
            continue
        st = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
        if st and st[0] in ("completed", "failed"):
            out.append(int(run_id))
        if len(out) > HISTORY:
            break
    return out


def run_findings(conn: sqlite3.Connection, run_id: int) -> list[str]:
    """실행의 각 단계 마지막 시도에서 나온 확인할 점 제목들."""
    from hair_platform import quality_texts

    rows = conn.execute(
        "SELECT s.gate_scores FROM pipeline_run_stages s WHERE s.pipeline_run_id = ? AND s.gate_scores IS NOT NULL "
        "AND s.attempt = (SELECT MAX(attempt) FROM pipeline_run_stages t WHERE t.pipeline_run_id = s.pipeline_run_id "
        "AND t.stage_id = s.stage_id)", (run_id,)).fetchall()
    titles: list[str] = []
    for (raw,) in rows:
        try:
            scores = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(scores, dict):
            titles.extend(str(f.get("title") or f.get("code") or "") for f in quality_texts.findings(scores))
    return titles


def drift(conn: sqlite3.Connection, schedule_id: int) -> dict | None:
    """마지막 실행의 확인할 점이 평소보다 눈에 띄게 늘었으면 그 내용, 아니면 None."""
    runs = _finished_runs(conn, schedule_id)
    if len(runs) < MIN_HISTORY + 1:
        return None
    latest, history = runs[0], runs[1:]
    now = run_findings(conn, latest)
    before = [run_findings(conn, r) for r in history]
    base = statistics.median(len(b) for b in before)
    if len(now) < base + MIN_RISE or len(now) < base * RISE_FACTOR:
        return None
    usual = Counter(t for b in before for t in set(b))
    new = [t for t, _n in Counter(now).most_common() if usual[t] < len(before) / 2][:5]  # 평소엔 드물던 것
    return {"run_id": latest, "issues": len(now), "usual": base, "samples": len(before), "new_findings": new}


def drifting(conn: sqlite3.Connection) -> list[dict]:
    hit = _cache.get("all")
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    out = []
    try:
        schedules = conn.execute("SELECT id, name, created_by, pipeline_template_id FROM pipeline_schedules "
                                 "WHERE is_active = 1").fetchall()
    except sqlite3.OperationalError:
        schedules = []
    for s in schedules:
        d = drift(conn, s["id"])
        if d:
            out.append({"schedule_id": s["id"], "name": s["name"], "owner_id": s["created_by"],
                        "template_id": s["pipeline_template_id"], **d})
    _cache["all"] = (time.monotonic(), out)
    return out


def clear_cache() -> None:
    _cache.clear()


def inbox_items(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """품질이 흔들린 정기 실행 — 만든 사람과 admin에게."""
    return [{"type": "schedule_quality_drift", **d} for d in drifting(conn) if role == "admin" or d["owner_id"] == user_id]
