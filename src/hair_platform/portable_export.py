"""통째로 내보내기(2026-12-17, 운영 표준 VAL-06).

운영 도구를 바꾸거나 감사를 받을 때 결정 기록·지식·스킬·평가 이력·에이전트 목록·감사 기록을 **열린 형식**으로 한 번에
꺼낼 수 있어야 한다(특정 도구에 묶이지 않게). zip 하나에 표마다 JSON Lines(한 줄에 한 행) 파일, 스킬은 마크다운, 그리고
각 파일의 뜻·열 이름을 적은 README.md를 넣는다.

- 비밀번호 해시·API 키·토큰처럼 비밀로 보이는 열은 넣지 않는다(`_SECRET_HINTS`). 사람 계정은 이름·역할·상태만.
- 결정 기록은 저장된 표가 아니라 `run_outcomes.decision_record`가 재구성한 6필드(+검토한 다른 안·호출 사슬)다.
- 백업(`backup.py`)과 다르다 — 백업은 이 플랫폼으로 되돌리기 위한 DB 사본, 이것은 다른 도구가 읽을 수 있는 내보내기다.
"""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from datetime import datetime, timezone

_SECRET_HINTS = ("password", "secret", "token", "api_key", "apikey", "credential", "private_key")

# (파일 이름, 표, 설명)
TABLES: list[tuple[str, str, str]] = [
    ("agents.jsonl", "agent_pool", "에이전트 목록 — 역할·모델·자율 등급·책임자·상태·수습·대체 담당자"),
    ("agent_changes.jsonl", "agent_changes", "에이전트 설정 변경 이력(전·후 값)"),
    ("agent_evaluations.jsonl", "agent_evaluations", "자동 평가(Gate A~G) 이력"),
    ("agent_test_runs.jsonl", "agent_test_runs", "에이전트 테스트 실행(반복 벤치마크 포함)"),
    ("agent_test_results.jsonl", "agent_test_results", "테스트 요청별 결과"),
    ("knowledge_documents.jsonl", "documents", "지식 문서 — 출처 구분·검토 담당·검토 주기·마지막 검토"),
    ("knowledge_chunks.jsonl", "knowledge_chunks", "지식 본문(검색 단위로 나눈 조각)"),
    ("knowledge_submissions.jsonl", "knowledge_submissions", "지식 제출·결재 이력"),
    ("pipelines.jsonl", "pipeline_templates", "파이프라인(업무 절차)"),
    ("pipeline_stages.jsonl", "pipeline_stages", "파이프라인 단계"),
    ("value_hypotheses.jsonl", "value_hypotheses", "가치 가설 카드"),
    ("incident_postmortems.jsonl", "incident_postmortems", "사고 포스트모템"),
    ("incident_steps.jsonl", "incident_steps", "사고 대응 단계 기록"),
    ("automated_decision_templates.jsonl", "automated_decision_templates", "'자동화된 결정'으로 표시한 파이프라인"),
    ("decision_objections.jsonl", "decision_objections", "자동화된 결정에 대한 거부·설명 요구와 답변"),
    ("audit_log.jsonl", "audit_log", "감사 기록(지우거나 고칠 수 없는 기록) — 누가·언제·무엇을·전후 값"),
]


def _secret(column: str) -> bool:
    c = column.lower()
    return any(h in c for h in _SECRET_HINTS)


def _rows(conn: sqlite3.Connection, table: str) -> tuple[list[str], list[dict]]:
    try:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]  # noqa: S608 — 고정 이름
    except sqlite3.Error:
        return [], []
    cols = [c for c in cols if not _secret(c)]
    if not cols:
        return [], []
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY rowid").fetchall()  # noqa: S608 — 고정 이름
    return cols, [{c: r[c] for c in cols} for r in rows]


def _jsonl(rows: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows)


def build(conn: sqlite3.Connection) -> tuple[bytes, dict]:
    """zip 바이트와 요약({파일: 행 수})."""
    from hair_platform import pool_registry, run_outcomes, skill_markdown

    buf = io.BytesIO()
    counts: dict[str, int] = {}
    readme = ["# HAIR 플랫폼 데이터 내보내기", "",
              f"만든 시각(UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}", "",
              "모든 표는 JSON Lines(한 줄에 한 행, UTF-8)다. 시각은 UTC 'YYYY-MM-DD HH:MM:SS'. 비밀로 보이는 열(비밀번호·키·토큰)은 뺐다.", "",
              "## 파일", ""]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, table, desc in TABLES:
            cols, rows = _rows(conn, table)
            if not cols:
                continue
            z.writestr(name, _jsonl(rows))
            counts[name] = len(rows)
            readme.append(f"- `{name}` — {desc} ({len(rows)}행). 열: {', '.join(cols)}")
        users = [dict(r) for r in conn.execute("SELECT id, username, role, is_active FROM users ORDER BY id")]
        z.writestr("users.jsonl", _jsonl(users))
        counts["users.jsonl"] = len(users)
        readme.append(f"- `users.jsonl` — 사람 계정(이름·역할·상태만, {len(users)}행). 다른 파일의 *_by·*_user_id·actor_id가 이 id를 가리킨다")
        records = []
        for (did,) in conn.execute("SELECT id FROM deliverables ORDER BY id"):
            try:
                records.append(run_outcomes.decision_record(conn, did))
            except LookupError:
                continue
        z.writestr("decision_records.jsonl", _jsonl(records))
        counts["decision_records.jsonl"] = len(records)
        readme.append(f"- `decision_records.jsonl` — 결과물마다 결정 기록({len(records)}행): 위임된 목표·수행한 행동·근거·책임 소유자·"
                      "에스컬레이션 결과·예외·검토한 다른 안·호출 사슬")
        agent_decisions = [{"agent_id": aid, "decisions": run_outcomes.agent_decisions(conn, aid, limit=10_000)}
                           for (aid,) in conn.execute("SELECT id FROM agent_pool ORDER BY id")]
        z.writestr("agent_decisions.jsonl", _jsonl(agent_decisions))
        counts["agent_decisions.jsonl"] = len(agent_decisions)
        readme.append("- `agent_decisions.jsonl` — 에이전트마다 등급 변경·정지·해제·수습 종료·퇴역·재인증 결정")
        skills = pool_registry.list_skills(conn)
        for s in skills:
            z.writestr(f"skills/{s['id']:04d}.md", skill_markdown.export_skill_markdown(conn, s))
        counts["skills/*.md"] = len(skills)
        readme.append(f"- `skills/NNNN.md` — 스킬 {len(skills)}개(마크다운 — 다시 가져올 수 있는 형식)")
        z.writestr("README.md", "\n".join(readme) + "\n")
    return buf.getvalue(), counts
