"""AI에게 일 맡기기 마법사 — 업무를 한 문장으로 적으면 맞는 방법을 골라 준다(2026-11-24, P2-8).

원래 분석(P2-8 화면 복잡도): 탭 27개(지금 29개), 대화·Agent 멘션·팀·Crew 빌더·파이프라인·정기 실행이
서로 겹쳐 보여 "이 일을 어디서 시작해야 하나"를 사용자가 먼저 알아야 했다. 홈 탭에 방법 4가지를 설명해
뒀지만 고르는 것은 여전히 사람 몫이었다.

여기서는 LLM 없이(무료·즉시) 적은 글만 보고 추천한다.
- 정기 실행: "매주·매일·매월·평일·정기·주간 보고" 같은 반복 표지
- 파이프라인: 기본·등록 파이프라인 템플릿의 업무 영역 낱말(재무·영업·계약·채용·개발·제안서·실적·기획)
- Agent: 기존 Agent의 역할·목표·스킬과 겹치는 정도(`pool_catalog.suggest_roles`, 업무 요청과 같은 기준)
- 빠른 질문: 짧은 질문형이거나 다른 추천이 약하면 대화 기본 AI
추천마다 왜 그런지 적고, 실행은 화면이 기존 API를 이어 부른다(대화 만들기·Agent 초대, 업무 요청·할 일·
파이프라인 실행, 정기 실행 설정 화면). 권한은 그 API들이 그대로 확인한다.
"""

from __future__ import annotations

import re
import sqlite3

_RECURRING_RE = re.compile(r"매주|매일|매월|매달|평일마다|정기(?:적으로)?|주간 ?보고|월간 ?보고|주마다|매 ?분기|반복")
# 자료가 있어야 제대로 되는 일(2026-11-28) — 매출 자료를 요약해 달라면서 자료를 안 붙이는 경우가 많다.
_NEEDS_INPUT_RE = re.compile(r"자료|데이터|매출|실적|파일|엑셀|첨부|문서|보고서|계약서|회의록|견적")
# 개발 요청(2026-11-28, 개발 신입 관점) — 낱말 겹침만으로는 "로그인"→"로그", "비밀번호"→"비밀"처럼 엉뚱한 스킬이 걸렸다.
# 의도별로 맞는 개발 Agent를 먼저 추천한다(그 역할의 Agent가 켜져 있을 때만).
_DEV_INTENTS: tuple[tuple[re.Pattern, str, str], ...] = (
    (re.compile(r"에러|오류|버그|예외|exception|traceback|error|bug|안 ?돼|안 ?됨|왜 .*(나|안)", re.I), "코드베이스 분석가", "오류 원인 찾기"),
    (re.compile(r"리뷰|review|(?<![a-z])pr(?![a-z])|풀 ?리퀘|코드 ?검토", re.I), "코드 검증가", "코드 리뷰"),
    (re.compile(r"(?<![a-z])api(?![a-z])|백엔드|서버|엔드포인트|backend", re.I), "백엔드 개발자", "백엔드·API 구현"),
    (re.compile(r"프론트|화면|(?<![a-z])ui(?![a-z])|컴포넌트|react|vue|frontend|css", re.I), "프론트엔드 개발자", "화면 구현"),
    (re.compile(r"테스트|test|커버리지", re.I), "테스트 계획 수립가", "테스트 계획·케이스"),
    (re.compile(r"(?<![a-z])db(?![a-z])|sql|쿼리|스키마|마이그레이션|테이블|데이터베이스|배포|ci/?cd|인프라", re.I), "데이터/인프라 개발자", "DB·배포·인프라"),
    (re.compile(r"아키텍처|설계|구조|모듈", re.I), "AA", "아키텍처 설계"),
)
# 개발 의도는 분명한 개발 신호가 있을 때만(일반 업무의 "화면·테스트·설계·구조"에 걸리지 않게)
_DEV_SIGNAL_RE = re.compile(r"(?<![a-z])api(?![a-z])|코드|함수|메서드|클래스|버그|에러|exception|traceback|백엔드|프론트|(?<![a-z])sql(?![a-z])|(?<![a-z])db(?![a-z])|배포|리팩터|"
                            r"(?<![a-z])pr(?![a-z])|풀 ?리퀘|(?<![a-z])git(?![a-z])|깃허브|github|서버|엔드포인트|컴포넌트|react|vue|python|파이썬|자바스크립트|"
                            r"javascript|typescript|마이그레이션|ci/?cd|keyerror|typeerror|null ?pointer", re.I)
_DEV_INPUT_RE = re.compile(r"함수|코드|에러|오류|버그|예외|exception|traceback|error|로그 ?파일|스택", re.I)
_QUESTION_RE = re.compile(r"\?|알려 ?줘|뭐야|무엇|어떻게|왜 |차이|설명해|요약해 ?줘")

# 템플릿 이름의 핵심어 → 그 영역을 가리키는 낱말. 이름에 핵심어가 든 템플릿에 점수를 준다(관리자가 같은 영역의
# 새 템플릿을 만들어도 이름이 맞으면 함께 후보가 된다).
_DOMAIN_WORDS: dict[str, tuple[str, ...]] = {
    "재무": ("재무", "예산", "집행", "npv", "irr", "투자 타당", "회수기간", "손익", "비용 절감"),
    "영업": ("영업", "고객사", "제안 메일", "후속 메일", "데모", "리드", "구매팀", "세일즈"),
    "계약": ("계약", "조항", "약관", "손해배상", "해지", "갱신", "법무"),
    "채용": ("채용", "공고", "구인", "모집", "면접", "지원자", "인재 채용", "채용 공고"),  # 인사(2026-11-26, P1-9)
    "소프트웨어": ("개발", "구현", "코드", "api", "버그", "앱", "웹사이트", "기능 추가", "리팩터", "테스트 코드"),
    "제안서": ("제안서", "rfp", "입찰", "발주처"),
    "실적": ("실적 보고", "실적보고", "월간 보고", "분기 보고", "kpi", "성과 보고"),
    "사업": ("사업 계획", "기획서", "전략", "시장 분석", "사업성", "신사업"),
}


def _template_scores(conn: sqlite3.Connection, text: str) -> list[tuple[int, dict]]:
    low = text.lower()
    out: list[tuple[int, dict]] = []
    for row in conn.execute("SELECT id, name, description FROM pipeline_templates WHERE is_active = 1"):
        score, hits = 0, []
        for key, words in _DOMAIN_WORDS.items():
            if key not in row["name"]:
                continue
            for w in words:
                if w in low:
                    score += 2 if " " in w or len(w) >= 3 else 1
                    hits.append(w)
        if score:
            out.append((score, {"id": row["id"], "name": row["name"], "hits": hits}))
    out.sort(key=lambda x: (-x[0], x[1]["name"]))
    return out


def suggest_roles(conn: sqlite3.Connection, text: str) -> list[str]:
    """업무 요청에 맞는 역할 셋까지 — 개발 이야기가 없으면 개발 역할은 뺀다(2026-12-10 — 제안서 요청에 "데이터/인프라 개발자"가
    제안되고, 여섯 개를 한 번에 할 일로 만드는 단추까지 있었다)."""
    from hair_platform import pool_catalog

    dev_names = {r[0] for r in conn.execute("SELECT name FROM skill_pool WHERE category = 'sw_dev'")}
    dev_signal = bool(_DEV_SIGNAL_RE.search(text))
    return [s["role_name"] for s in pool_catalog.suggest_roles_explained(conn, text, limit=6)
            if dev_signal or not s["skills"] or sum(t in dev_names for t in s["skills"]) * 2 <= len(s["skills"])][:3]


def best_template(conn: sqlite3.Connection, text: str) -> dict | None:
    """글에 가장 맞는 파이프라인 템플릿 — 없으면 None."""
    scores = _template_scores(conn, text)
    return scores[0][1] if scores else None


# 원하는 결과에 따른 가중치(2026-12-07, UX 개선 P0-2b) — 사람은 "어떤 방법으로"가 아니라 "무엇을 얼마나 확실하게 받고 싶은가"로
# 생각한다. 그 답으로 방법(대화·에이전트·업무 요청·파이프라인)의 순서를 바꾼다.
INTENT_WEIGHTS = {
    "quick": {"chat": 4.0, "agent": 2.0, "pipeline": -3.0, "brief": -4.0},
    "reviewed": {"brief": 6.0, "pipeline": 1.0, "chat": -3.0, "agent": -1.0},
    "process": {"pipeline": 4.0, "brief": 1.0, "chat": -3.0, "agent": -1.0},
}
INTENT_LABELS = {"quick": "빠른 답·초안", "reviewed": "검토받을 결과", "process": "정해진 절차대로"}


def close_roles(conn: sqlite3.Connection, text: str) -> list[dict]:
    """요청과 정말 가까운 에이전트 역할 — 낱말 하나가 우연히 겹친 것은 뺀다(2026-12-11 — "보안 교육 안내문"에 '메일' 하나로
    고객지원 상담원이 걸렸다). 짧은 요청("회의록 정리해 줘")은 낱말 하나로도 뜻이 분명하다."""
    from hair_platform import pool_catalog

    close = pool_catalog.suggest_roles_explained(conn, text, limit=3)
    words = len(pool_catalog._stems(text)) or 1
    return [s for s in close if s["score"] * 2 >= close[0]["score"]
            and (s["score"] >= 4 or len(s["role_hits"]) + len(s["skill_hits"]) >= words * 0.3)]


def recommend(conn: sqlite3.Connection, text: str, role: str, intent: str | None = None) -> dict:
    from hair_platform import pool_catalog

    text = (text or "").strip()
    if not text:
        raise ValueError("empty_text")
    can_manage = role in ("admin", "manager")
    recs: list[dict] = []

    recurring = _RECURRING_RE.search(text)
    if recurring:
        recs.append({
            "kind": "schedule", "score": 9,
            "title": "정기 실행으로 자동화",
            "why": f"'{recurring.group(0)}'처럼 반복되는 일입니다 — 정해진 시각마다 업무 요청 → 할 일 → 파이프라인 "
                   "실행을 자동으로 만들 수 있습니다.",
            "allowed": can_manage,
            "note": None if can_manage else "정기 실행 설정은 admin·manager가 합니다 — 업무 요청으로 먼저 올려 두세요.",
        })

    templates = _template_scores(conn, text)
    if templates:
        score, best = templates[0]
        recs.append({
            "kind": "pipeline", "score": 5 + score,
            "title": f"파이프라인 — {best['name']}",
            "why": f"요청에 '{', '.join(dict.fromkeys(best['hits']))}'가 있어 이 업무 영역의 여러 단계(요구사항 정리 → 작성 "
                   "→ 검토)를 Gate 기준으로 자동 진행하는 템플릿이 맞습니다. 사람은 처음 계획만 승인합니다.",
            "template_id": best["id"], "template_name": best["name"],
            "allowed": role != "viewer",
            "note": None if role != "viewer" else "열람 전용 계정은 실행할 수 없습니다 — 관리자에게 요청하세요.",
        })

    needs_input = _NEEDS_INPUT_RE.search(text)
    tip = ("자료가 있어야 하는 일 같습니다 — 대화를 연 뒤 📎 자료로 파일(엑셀·PDF·워드 등)을 붙여 보내면 "
           "훨씬 정확합니다.") if needs_input else None
    if _DEV_INPUT_RE.search(text):  # 코드·에러는 붙여 줘야 본다(2026-11-28)
        tip = ("코드나 에러 메시지가 필요한 일 같습니다 — 대화에 관련 코드와 에러 전문(스택 트레이스)을 그대로 붙여 넣거나 "
               "📎로 파일을 올리면 훨씬 정확합니다. 등록된 코드 저장소가 있으면 에이전트가 직접 읽을 수도 있습니다.")
    seen_roles: set[str] = set()
    dev_signal = bool(_DEV_SIGNAL_RE.search(text))
    dev_skill_names = {r[0] for r in conn.execute("SELECT name FROM skill_pool WHERE category = 'sw_dev'")}

    def _is_dev_agent(tags: list[str]) -> bool:
        return bool(tags) and sum(t in dev_skill_names for t in tags) * 2 > len(tags)

    for n, (pattern, role_name, what) in enumerate(_DEV_INTENTS if dev_signal else ()):
        hit = pattern.search(text)
        if not hit or role_name in seen_roles:
            continue
        agent = conn.execute("SELECT id, goal, skill_tags FROM agent_pool WHERE role_name = ? AND status = 'active' ORDER BY id LIMIT 1",
                             (role_name,)).fetchone()
        if agent is None:
            continue
        seen_roles.add(role_name)
        import json as _json

        try:
            tags = [t for t in _json.loads(agent["skill_tags"] or "[]") if isinstance(t, str)]
        except ValueError:
            tags = []
        does = pool_catalog.agent_does(conn, agent["goal"], tags, role_name=role_name)
        recs.append({
            "kind": "agent", "score": 7.5 - n * 0.1 - len(seen_roles) * 0.5,
            "title": f"@{role_name}에게 맡기기",
            "why": f"개발 요청({what}) — '{hit.group(0)}'." + (f" 하는 일: {does}." if does else "") +
                   " 대화에서 바로 결과를 받고, 필요하면 업무 요청으로 전환해 결재를 붙일 수 있습니다.",
            "agent_id": agent["id"], "role_name": role_name, "allowed": True, "matched": [hit.group(0)], "does": does,
        })
        if len(seen_roles) >= 2:
            break
    for i, s in enumerate(close_roles(conn, text)):
        role_name = s["role_name"]
        if role_name in seen_roles:  # 개발 의도로 이미 추천한 Agent
            continue
        # 개발 신호가 없는 요청에는 개발 Agent를 낱말 겹침만으로 추천하지 않는다(2026-11-28 — "시장 테스트 결과 요약"에
        # 백엔드 개발자가 걸렸다). 누구에게 맡길까 목록과 같은 기준(스킬 절반 넘게 소프트웨어 개발).
        if not dev_signal and _is_dev_agent(s["skills"]):
            continue
        agent = conn.execute(
            "SELECT id FROM agent_pool WHERE role_name = ? AND status = 'active' ORDER BY id LIMIT 1", (role_name,)
        ).fetchone()
        if agent is None:
            continue
        hits = list(dict.fromkeys(s["role_hits"] + s["skill_hits"]))[:4]
        does = pool_catalog.agent_does(conn, s["goal"], s["skills"], role_name=role_name)
        # 근거를 사람 말로(2026-12-18, UX 개선 P0-4) — "요청과 맞는 낱말: 다음·메일·보낼"은 왜 맞는지 말하지 않았다.
        where = "역할" if s["role_hits"] else "스킬"
        why = (f"요청의 '{'·'.join(hits)}'이(가) 이 에이전트의 {where}과 겹칩니다." if hits else "이 에이전트의 역할·스킬이 요청과 맞습니다.")
        if does:
            why += f" 하는 일: {does}."
        # 역할·목표와는 겹치지 않고 스킬 낱말만 겹친 것은 약한 근거다 — 대화 기본 AI(1점)보다 뒤에 둔다. 무료·즉시라는 설계는 그대로.
        weak = not s["role_hits"] and s["score"] < 4
        recs.append({
            "kind": "agent", "score": (0.5 - i * 0.1) if weak else 6 - i,
            "title": f"@{role_name}에게 맡기기",
            "why": why + " — 대화에서 바로 결과를 받고, 필요하면 업무 요청으로 전환해 결재를 붙일 수 있습니다.",
            "agent_id": agent["id"], "role_name": role_name, "allowed": True, "matched": hits, "does": does,
        })

    # 검토받을 결과(결재·품질 점검 기록)를 원하면 정식 업무 요청을 함께 보인다(2026-12-07, P0-2b).
    if intent in ("reviewed", "process"):
        recs.append({
            "kind": "brief", "score": 4,
            "title": "정식 업무로 맡기기(결재·기록)",
            "why": "결과를 결재받고 이력·품질 점검 기록을 남깁니다 — 업무 요청 → 할 일 → 배정 → 결과물 결재로 이어집니다.",
            "allowed": role != "viewer",
        })

    question = len(text) <= 80 and _QUESTION_RE.search(text)
    # 짧은 질문은 빠른 대화가 먼저다 — 영역 낱말이 하나 걸린 정도("KPI 차이가 뭐야?")로 파이프라인을 앞세우지
    # 않는다(파이프라인 점수 5+2=7 < 8). 영역 낱말이 여럿 걸린 본격 업무면 파이프라인이 앞선다.
    recs.append({
        "kind": "chat", "score": 8 if question else 1,
        "title": "대화에서 빠르게 묻기(기본 AI)",
        "why": ("짧은 질문이라 결재 없이 대화에서 바로 답을 받는 것이 가장 빠릅니다." if question else
                "다른 방법이 맞지 않으면 대화 기본 AI로 먼저 시작해 보세요 — 나중에 업무 요청으로 전환할 수 있습니다."),
        "allowed": True,
    })
    weights = INTENT_WEIGHTS.get(intent or "", {})
    for r in recs:
        r["score"] += weights.get(r["kind"], 0.0)
    recs.sort(key=lambda r: -r["score"])
    for i, r in enumerate(recs):
        r["recommended"] = i == 0
        r.pop("score", None)
    return {"text": text, "recommendations": recs, "tip": tip, "intent": intent}
