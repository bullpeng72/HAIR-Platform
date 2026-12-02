"""Phase 42 — "goal도 skill 기반으로 보강하고, CrewAI Agent가 최대 효과를
발휘하도록 추가적으로 필요한 부분이 있는지 분석하고 개선해줘"(2026-10-13).

Phase 41에서 `backstory`/시스템 프롬프트에는 스킬 설명을 주입했지만,
`goal`은 모든 Agent가 역할명만 다를 뿐 완전히 동일한 문장을 썼다 —
스킬이 몇 개든 전혀 반영되지 않았다. CrewAI 소스(`agent/core.py`)를
직접 읽고 확인한 두 가지를 반영한다:

1. `_agent_goal()`이 스킬을 받아 "완료 기준·절차·HITL 승인을 임의로
   생략하지 말라"는 목표를 덧붙인다(backstory와 내용이 겹치지 않게 —
   backstory는 스킬 설명 "전문", goal은 그걸 반드시 지키라는 목표).
2. `reasoning=True`의 짝 필드 `max_reasoning_attempts`를 tuning_config에
   추가한다 — CrewAI 기본값(`None`)이 "준비될 때까지 무제한 재시도"라서,
   `reasoning`만 켜고 이 값을 비워두면 계획 수립 단계가 끝없이 반복될
   위험이 있다(`reasoning_handler.py` 확인).
"""

from __future__ import annotations

import json



def _make_active_agent(conn, role_name, skill_tags):
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, ?, 'active')",
        (role_name, json.dumps(skill_tags, ensure_ascii=False)),
    )
    conn.commit()
    return cur.lastrowid


def _admin_id(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[
        "id"
    ]


# ---------- 1) goal의 skill 기반 보강 ----------


# ---------- 2) max_reasoning_attempts가 실제 crewai.Agent()까지 전달되는지 ----------


# ---------- 3) Ollama + reasoning — 단계별 LLM 관찰을 끈다(2026-11-24 실측 회귀) ----------


def _reasoning_agent(conn):
    agent_id = _make_active_agent(conn, "백엔드 개발자", [])
    conn.execute(
        "UPDATE agent_pool SET tuning_config = ? WHERE id = ?",
        (json.dumps({"reasoning": True, "max_reasoning_attempts": 2}), agent_id),
    )
    conn.commit()
    return agent_id


