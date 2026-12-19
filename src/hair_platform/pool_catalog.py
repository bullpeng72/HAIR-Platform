"""스킬·도구 목록 조회 — "스킬생성" 스킬이 실제로 쓰는 네이티브 도구.

사용자 요청(2026-11-21, 우선순위 1 스킬 추가). "스킬생성"의 지침에는 "기존 스킬과
겹치는지 먼저 확인"·"등록된 도구만 참조"가 있었지만, 연결된 도구가 없어 모델이
스킬 풀을 볼 방법이 없었다. 이 모듈이 현재 등록된 스킬(이름·분류·지침 요약)과
사용 가능한 도구(이름·종류·설명 요약)를 한 덩어리 텍스트로 돌려준다.

- 대화·단일 Agent 경로: `agent_runtime.retrieve_context()`가 정적으로 주입한다.
- Crew 실행 경로: `as_tool()`로 감싼 진짜 Tool을 Agent가 스스로 호출한다.

`pool_registry`를 import하지 않는다(그쪽이 이 모듈을 import하므로 순환 방지).
"""

from __future__ import annotations

import json
import re
import sqlite3

NATIVE_ID = "skill_catalog_lookup"
TOOL_NAME = "스킬·도구 목록 조회"
TOOL_DESCRIPTION = (
    "등록된 스킬(이름·분류·지침 요약)과 사용 가능한 도구 목록을 조회하는 네이티브 Tool — "
    "새 스킬을 설계하기 전에 중복 여부와 연결할 수 있는 도구를 확인한다."
)

_SUMMARY_CHARS = 90
# 영문·숫자와 한글을 따로 끊는다("API설계" → "API", "설계").
_TOKEN_RE = re.compile(r"[0-9A-Za-z]{2,}|[가-힣]{2,}")


def _summary(text: str | None) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= _SUMMARY_CHARS else text[: _SUMMARY_CHARS - 1] + "…"


# 거의 모든 스킬 설명에 나와 후보를 가려내지 못하는 말(어간 두 글자 기준).
_STOP_STEMS = {"스킬", "하는", "업무", "작성", "관련", "위한", "대한", "기능", "만들", "필요", "있는", "결과",
               # 어느 요청에나 나오는 말(2026-12-18, UX 개선 P0-4) — "다음 주 회의 공지 메일 보낼 초안"이 '다음·보낼' 때문에
               # 영업 제안 작성자로 추천됐다. 때·부탁·동작을 가리킬 뿐 무슨 일인지는 말하지 않는 어간.
               "다음", "이번", "지난", "오늘", "내일", "보낼", "보내", "써서", "써줘", "써주", "해줘", "해주", "주세", "부탁",
               "초안", "내용", "알려", "우리"}


def _stems(text: str) -> set[str]:
    """조사·어미가 붙은 한국어 단어를 맞추려고 한글 단어는 앞 두 글자(어간 근사),
    영문·숫자는 소문자 전체로 비교한다."""
    out = set()
    for tok in _TOKEN_RE.findall(text or ""):
        stem = tok[:2] if "가" <= tok[0] <= "힣" else tok.lower()
        if stem not in _STOP_STEMS:
            out.add(stem)
    return out


def _similar(query: str, rows: list[sqlite3.Row], limit: int = 5) -> list[str]:
    """질의와 어간이 겹치는 스킬 이름(중복 후보) — 의미 검색이 아니라 단순 겹침이라
    후보 제시용이다. 판단은 모델이 목록 전체를 보고 한다. 두 개 이상 겹쳐야 후보."""
    words = _stems(query)
    if not words:
        return []
    scored = []
    for r in rows:
        score = len(words & _stems(f"{r['name']} {r['description'] or ''}"))
        if score >= 2:
            scored.append((score, r["name"]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [name for _, name in scored[:limit]]


def context_for_prompt(conn: sqlite3.Connection, query: str = "") -> str:
    skills = conn.execute(
        "SELECT name, category, description, augmentation_mode FROM skill_pool ORDER BY category, name"
    ).fetchall()
    tools = conn.execute(
        "SELECT name, kind, description FROM tool_pool WHERE is_active = 1 ORDER BY name"
    ).fetchall()
    lines = [f"[스킬·도구 목록 조회 결과] 스킬 {len(skills)}개, 사용 가능한 도구 {len(tools)}개"]
    similar = _similar(query, skills)
    if similar:
        lines.append("요청과 단어가 겹치는 기존 스킬(중복 후보): " + ", ".join(similar))
    lines.append("\n## 등록된 스킬 (이름 | 분류 | 방식 | 지침 요약)")
    lines += [
        f"- {r['name']} | {r['category']} | {r['augmentation_mode']} | {_summary(r['description'])}"
        for r in skills
    ]
    lines.append("\n## 사용 가능한 도구 (이름 | 종류 | 설명 요약) — tool 방식 스킬은 이 이름만 참조한다")
    lines += [f"- {r['name']} | {r['kind']} | {_summary(r['description'])}" for r in tools]
    return "\n".join(lines)


def as_tool(conn: sqlite3.Connection):
    from hair_platform.tool_shim import tool  # CrewAI가 없어도 도구가 동작(2026-12-02, `tool_shim`)

    # 한글 함수명은 crewai가 ASCII로 정규화하며 비워 버린다(graphquery.py 참고).
    @tool("skill_tool_catalog")
    def lookup_skill_tool_catalog(query: str = "") -> str:
        """등록된 스킬과 사용 가능한 도구 목록을 조회한다. 새 스킬을 설계하기 전에
        같은 역할의 스킬이 이미 있는지, 연결할 수 있는 도구가 무엇인지 확인할 때
        호출하라. query에는 만들려는 스킬의 업무 설명을 넣는다."""
        return context_for_prompt(conn, query)

    return lookup_skill_tool_catalog


ROLE_SUGGESTION_MIN_SCORE = 2


# 개발 역할(2026-11-28, 개발 신입 관점) — 사람 인력의 역할 이름으로 "개발자인가"를 가른다(개발 Agent·스킬을 기본으로 보여 줄지).
DEV_ROLE_RE = re.compile(r"개발|엔지니어|developer|engineer|프로그래머|QA|테스터|데브옵스|devops|SRE|아키텍트|프론트|백엔드|풀스택", re.I)
_SKILL_RANK_WORDS = ("구현", "설계", "분석", "검토", "리뷰", "검증", "계획", "작성")


def _representative_skill(role_name: str, tags: list[str]) -> str | None:
    """Agent를 가장 잘 나타내는 스킬(2026-11-28) — 예전엔 첫 스킬을 썼는데, 개발 Agent의 첫 스킬은 내부 작업 절차
    (tdd-ai-workflow-checklist·harness-gate-ci)인 경우가 많았다. 역할 이름과 두 글자가 겹치는 스킬 → 한글 이름 스킬
    (구현·설계·분석… 순) → 나머지."""
    if not tags:
        return None
    first_is_korean = any("가" <= ch <= "힣" for ch in tags[0])
    if first_is_korean:  # 첫 스킬이 업무 스킬이면 예전처럼 그대로(일반 업무 Agent 설명이 바뀌지 않게)
        return tags[0]
    pairs = {role_name[i:i + 2] for i in range(len(role_name or "") - 1)} - {"  "}

    def rank(item: tuple[int, str]) -> tuple:
        i, t = item
        overlap = sum(1 for k in range(len(t) - 1) if t[k:k + 2] in pairs)
        korean = any("가" <= ch <= "힣" for ch in t)
        word = next((n for n, w in enumerate(_SKILL_RANK_WORDS) if w in t), len(_SKILL_RANK_WORDS))
        return (-overlap, not korean, word, i)

    return min(enumerate(tags), key=rank)[1]


def agent_does(conn: sqlite3.Connection, goal: str | None, tags: list[str], limit: int = 120, role_name: str = "") -> str:
    """Agent가 하는 일 한 줄(2026-11-28) — 목표가 있으면 그 첫 줄, 없으면(기본 Agent는 비어 있다) 대표 스킬 설명의 첫 마디."""
    if goal and goal.strip():
        return goal.strip().split("\n")[0][:limit]
    parts = []
    main = _representative_skill(role_name, tags) if role_name else (tags[0] if tags else None)
    for t in ([main] if main else []):  # 한 스킬만 — 여럿이면 오히려 헷갈린다
        r = conn.execute("SELECT description FROM skill_pool WHERE name = ?", (t,)).fetchone()
        d = (r["description"] if r else "") or ""
        first = re.split(r"[:—.]|\s-\s", d.replace("**", "").replace("`", ""), maxsplit=1)[0].strip()  # 마크다운 기호 빼기
        if first:
            parts.append(first)
    return " · ".join(parts)[:limit]


def suggest_roles(conn: sqlite3.Connection, request_text: str, limit: int = 6) -> list[str]:
    """(아래 `suggest_roles_explained`의 역할 이름만 — 업무 요청 등 기존 호출부용)"""
    return [r["role_name"] for r in suggest_roles_explained(conn, request_text, limit)]


def suggest_roles_explained(conn: sqlite3.Connection, request_text: str, limit: int = 6) -> list[dict]:
    """업무 요청 본문과 맞는 기존 Agent 역할을 고른다 — LLM 없이(무료) 역할명·목표·보유 스킬의
    이름·설명과 요청 본문의 어간이 겹치는 정도로 점수를 매긴다(역할명·목표 일치는 2배).
    하드코딩·스텁 점검(2026-11-22) 2순위: 예전에는 요청을 줄바꿈으로 나눈 줄을 "역할 후보"로
    보여 줬다(`app.parse_brief_stub`). 맞는 역할이 없으면 빈 목록 — 호출자가 줄 단위로 폴백한다."""
    query = _stems(request_text)
    if not query:
        return []
    skills = {
        r["name"]: f"{r['name']} {r['description'] or ''}"
        for r in conn.execute("SELECT name, description FROM skill_pool")
    }
    scored: list[tuple[int, str, dict]] = []
    for row in conn.execute(
        "SELECT role_name, goal, skill_tags FROM agent_pool WHERE status = 'active'"
    ):
        try:
            raw_tags = json.loads(row["skill_tags"] or "[]")
        except ValueError:
            raw_tags = []
        # 문자열 태그만 쓴다 — JSON에 null·숫자가 섞여 있으면 join이 TypeError로 깨졌다(2026-11-23).
        tags: list[str] = [t for t in raw_tags if isinstance(t, str)] if isinstance(raw_tags, list) else []
        own = _stems(f"{row['role_name']} {row['goal'] or ''}")
        skill_text = " ".join(skills.get(t) or t for t in tags)
        own_hits = query & own
        skill_hits = query & (_stems(skill_text) - own)
        score = 2 * len(own_hits) + len(skill_hits)
        if score >= ROLE_SUGGESTION_MIN_SCORE:
            # 왜 골랐는지(2026-11-28) — 추천 카드가 모두 같은 문장이었다. 겹친 낱말과 그 Agent가 하는 일을 함께 돌려준다.
            scored.append((score, row["role_name"], {"role_name": row["role_name"], "score": score, "goal": row["goal"] or "",
                                                    "role_hits": sorted(own_hits), "skill_hits": sorted(skill_hits),
                                                    "skills": tags}))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [d for _, _, d in scored[:limit]]
