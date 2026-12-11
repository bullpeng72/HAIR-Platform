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
            {"key": "assign", "title": "업무를 나눠 배정하기", "go": "briefs",
             "how": "업무 요청을 할 일로 나누고 사람·AI에게 배정합니다(\"AI로 분해 제안 받기\"로 한 번에).",
             "done": _exists(conn, "SELECT 1 FROM assignments WHERE requested_by = ? LIMIT 1", (user_id,))},
            {"key": "approve", "title": "결재 한 번 해 보기", "go": "approvals",
             "how": "결재 화면의 카드에서 결재 도우미·결과물을 보고 승인하거나 사유를 골라 반려합니다.",
             "done": _exists(conn, "SELECT 1 FROM approvals WHERE approved_by = ? LIMIT 1", (user_id,))},
            {"key": "pipeline", "title": "파이프라인 한 번 돌려 보기", "go": "pipelines",
             "how": "보고서·제안서처럼 단계가 정해진 일은 기본 제공 파이프라인으로 끝까지 진행합니다.",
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
            {"key": "model", "title": "기본 AI 모델 정하기", "go": "modelregistry",
             "how": "모든 실행이 기본으로 쓸 모델을 정합니다(로컬 Ollama 또는 클라우드). 보조·백업 모델도 함께.",
             "done": _exists(conn, "SELECT 1 FROM platform_llm_config WHERE id = 1")},
            {"key": "users", "title": "사용자와 상사 지정", "go": "admin",
             "how": "사용자를 만들고, 사람 인력 관리에서 부서와 상사를 정해야 결재가 조직도 순서대로 올라갑니다.",
             "done": _exists(conn, "SELECT 1 FROM users WHERE manager_id IS NOT NULL LIMIT 1")},
            {"key": "policy", "title": "평가 기준·결재 정책 확인", "go": "evalconfig",
             "how": "품질 점검 통과 기준과 \"AI 배정 결재\"(결과물 결재 한 번) 정책을 조직에 맞게 정합니다.",
             "done": _exists(conn, "SELECT 1 FROM evaluation_config WHERE id = 1")
             or _exists(conn, "SELECT 1 FROM org_policy WHERE id = 1 AND ai_assignment_approval IS NOT NULL")},
            {"key": "notify", "title": "결재 알림 연결", "go": "integrations",
             "how": "결재 대기·실패를 메신저(웹훅)나 메일로 받게 하면 인박스를 열지 않아도 됩니다.",
             "done": notified},
        ]
    return []
