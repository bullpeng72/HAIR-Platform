"""에이전트 프로필 기본값 — 목표·배경·기대 산출물(2026-12-02, #14 E3: CrewAI 실행기 `crew_runtime`에서 옮김).

Agent 설정에 목표(`goal`)·배경(`backstory`)·기대 산출물(`expected_output`)을 비워 두면 이 자동 문구를 쓴다. 직접 호출 엔진
(`agent_runtime`)은 저장값이 있으면 시스템 프롬프트에 넣고, 설정 화면은 "지금 적용되는 값"으로 이 문구를 미리 보여 준다.
"""

from __future__ import annotations

import sqlite3

from hair_platform import pool_registry

DEFAULT_EXPECTED_OUTPUT = "실무에 바로 쓸 수 있는 구체적인 산출물"


def agent_goal(role_name: str, skills: list[str]) -> str:
    """사용자 요청(2026-10-13, "goal도 skill 기반으로 보강") — 지금까지
    모든 Agent가 역할명만 다를 뿐 완전히 동일한 목표 문장을 썼다(스킬이
    몇 개든, 어떤 스킬이든 goal에는 전혀 반영되지 않았다). `backstory`
    (`_agent_backstory()`)는 이미 스킬 "설명 전문"을 그대로 옮겨 "각
    스킬이 구체적으로 무엇을 하라는 것인지"를 전달하므로, `goal`에
    같은 텍스트를 또 넣는 건 프롬프트만 불리고 새 정보가 없다(CrewAI의
    role/goal/backstory 관례상 goal은 "무엇을 달성해야 하는가"라는
    목표 자체를 말하는 자리다). 그래서 goal에는 스킬 "설명"이 아니라
    "스킬이 정한 완료 기준·절차를 반드시 지키라"는 목표를 얹는다 —
    예: 절차 스킬을 가진 Agent가 HITL 승인 단계를 임의로 건너뛰는 것을
    막는 효과."""
    base = f"'{role_name}' 역할로서 주어진 업무를 실무에 바로 쓸 수 있는 수준으로 완수한다."
    if not skills:
        return base
    skill_text = ", ".join(skills)
    return (
        f"{base} 보유 스킬({skill_text})이 요구하는 절차와 완료 기준을 "
        "정확히 따르고, 산출물 형식이나 승인(HITL) 단계를 임의로 생략하지 않는다."
    )


def agent_backstory(
    conn: sqlite3.Connection, role_name: str, skills: list[str]
) -> str:
    """`conn`(2026-10-13, "skill을 적극 활용") — `llm.
    system_prompt_for_role()`과 같은 이유로 스킬 "이름"만 나열하던 것에
    `skill_pool.description`(절차/지식 안내문)을 덧붙인다 — CrewAI
    Agent 루프에서는 이게 `backstory`로 들어가 매 Task마다 참고된다."""
    # 스킬 활용·품질 개선(2026-11-21, `skill_prompting.py`) — "소프트웨어 개발팀"
    # 고정 문구를 빼고(전략·보고 Agent에도 붙었다), 직접 호출 경로와 같은 스킬 활용
    # 원칙·결과 품질 기준을 붙인다. Crew 실행은 진짜 Tool 루프가 있어 도구 안내는
    # 붙이지 않는다(CrewAI가 Tool 목록을 따로 준다).
    from hair_platform import skill_prompting

    skill_text = ", ".join(skills) if skills else "특별히 명시된 스킬 없음"
    backstory = f"'{role_name}' 역할의 숙련자로서 보유 역량은 {skill_text}이다."
    knowledge = pool_registry.skill_knowledge_text(conn, skills)
    from hair_platform import org_policy

    language = org_policy.output_language_instruction()
    text = (
        f"{backstory}\n\n보유 역량 상세({pool_registry.SKILL_KNOWLEDGE_GUIDANCE})\n"
        f"{knowledge}\n\n{skill_prompting.SKILL_USAGE_PRINCIPLES}\n\n{skill_prompting.QUALITY_BAR}"
        if knowledge
        else backstory
    )
    tail = "\n\n".join(x for x in (language, org_policy.today_instruction()) if x)
    return f"{text}\n\n{tail}"
