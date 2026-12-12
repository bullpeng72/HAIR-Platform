"""역할별 첫날 점검표(2026-12-07, UX 개선 P2-12).

구성원은 홈의 "처음이라면 — 세 가지만"(대화로 묻기·일 맡기기·결과를 내 문서로)이 있었지만, 매니저·관리자는 처음에 무엇을
준비해야 하는지 알려 주는 곳이 없었다(매니저: 팀·배정·결재, 관리자: 모델·사용자·평가 기준·알림). 화면이 아니라 **기록**으로
체크한다 — 한 번 해 본 일은 저절로 체크된다.
"""

from __future__ import annotations

import sqlite3


def _exists(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> bool:
    try:
        return conn.execute(sql, params).fetchone() is not None
    except sqlite3.OperationalError:  # 아직 없는 표(예전 DB) — 안 한 것으로 본다
        return False


def role_steps(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """`[{key, title, how, done, go}]` — manager·admin만(구성원·열람자는 빈 목록). `go`는 그 일을 하는 화면."""
    if role == "manager":
        return [
            {"key": "team", "title": "팀 준비하기", "go": "teams",
             "how": "자주 함께 일하는 사람·에이전트를 팀으로 등록해 두면 같은 구성으로 계속 맡길 수 있습니다.",
             "done": _exists(conn, "SELECT 1 FROM teams WHERE is_active = 1 LIMIT 1")},
            {"key": "assign", "title": "담당 정하기", "go": "match",
             "how": "사람·AI 배정에 모인 담당 없는 업무를 골라 사람·AI 에이전트·파이프라인·팀 중 맡길 곳을 정합니다(여럿이면 할 일로 나눔).",
             "done": _exists(conn, "SELECT 1 FROM assignments WHERE requested_by = ? LIMIT 1", (user_id,))},
            {"key": "approve", "title": "결재 한 번 해 보기", "go": "approvals",
             "how": "홈 → 결재의 카드에서 결재 도우미·결과물을 보고 승인하거나 사유를 골라 반려합니다.",
             "done": _exists(conn, "SELECT 1 FROM approvals WHERE approved_by = ? LIMIT 1", (user_id,))},
            {"key": "pipeline", "title": "파이프라인 한 번 돌려 보기", "go": "home",
             "how": "보고서·제안서처럼 단계가 정해진 일은 홈의 \"AI에게 일 맡기기\"에서 \"정해진 절차대로\"를 골라 기본 제공 파이프라인으로 끝까지 진행합니다.",
             "done": _exists(conn, "SELECT 1 FROM pipeline_runs WHERE actor_id = ? LIMIT 1", (user_id,))},
        ]
    if role == "admin":
        from hair_platform import integrations

        try:
            notify = integrations.get_notify_config(conn)
            notified = bool(notify.get("webhook_url") or notify.get("emails"))
        except sqlite3.Error:
            notified = False
        return [
            {"key": "model", "title": "기본 AI 모델 정하기", "go": "agentoptimize",
             "how": "모델 추천·최적화의 \"공통 모델 설정\"에서 모든 실행이 기본으로 쓸 모델(로컬 Ollama 또는 클라우드)과 보조·백업 모델을 정합니다. 쓸 모델은 먼저 모델 목록에 등록합니다.",
             "done": _exists(conn, "SELECT 1 FROM platform_llm_config WHERE id = 1")},
            {"key": "users", "title": "사용자와 부서 정하기", "go": "admin",
             "how": "사용자 관리에서 계정을 만들고, 조직 관리에서 부서와 부서장을 정한 뒤 사람 인력 관리에서 사람을 부서에 배치합니다. 그러면 결재와 새 업무 요청이 직속 상사(부서장)에게 갑니다.",
             "done": _exists(conn, "SELECT 1 FROM users WHERE manager_id IS NOT NULL LIMIT 1")},
            {"key": "policy", "title": "평가 기준·결재 정책 확인", "go": "evalconfig",
             "how": "평가 기준에서 품질 점검 통과 기준을, 사용자 관리의 조직 정책에서 \"AI에게 맡길 때 결재\"(기본: 결재 없이 바로 시작)를 조직에 맞게 정합니다.",
             "done": _exists(conn, "SELECT 1 FROM evaluation_config WHERE id = 1")
             or _exists(conn, "SELECT 1 FROM org_policy WHERE id = 1 AND ai_assignment_approval IS NOT NULL")},
            {"key": "notify", "title": "결재 알림 연결", "go": "integrations",
             "how": "내 설정 → 외부 알림에서 결재 대기·실패를 메신저(웹훅)나 메일로 받게 하면 HAIR를 열어 두지 않아도 됩니다.",
             "done": notified},
        ]
    return []
