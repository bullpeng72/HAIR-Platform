"""파이프라인 틀(2026-12-10, 파이프라인 품질 4차) — 문서형·코드형·분석형. 무엇을 만드는지만 정하면 단계·합격 기준·되돌릴 곳·사람
승인은 틀이 정한다.

틀은 AI를 부르지 않고 `pipeline_drafting`과 같은 모양의 초안을 만든다 — 사람이 고친 뒤 "이대로 만들기"로 저장한다."""

from __future__ import annotations

import re
import sqlite3

from hair_platform import pool_catalog

_REQ = ("요구사항 정리", "업무 요청과 첨부 자료를 번호를 붙인 요구사항으로 정리하고, 요구사항마다 확인할 수 있는 완료 기준을 적으세요. 꼭 확인이 필요한 "
        "것만 '## 확인 필요' 아래에 질문으로 남기고, 답이 없으면 어떻게 가정할지도 적으세요.")
_REQ_WHY = "무엇을 만들지 확정하고 AI의 질문에 답합니다."
_END_WHY = "최종 결과를 내보내기 전 사람이 확인합니다."

# 틀 → (이름, 설명, 단계들). 단계: (종류, 이름, 역할 후보, 지시문). 종류: require·prepare·make·review·polish
FRAMES: dict[str, dict] = {
    "document": {
        "label": "문서형", "hint": "보고서·기획서·제안서·안내문처럼 글을 만드는 일", "domain": "general", "type": "markdown",
        "stages": [
            ("require", *_REQ, ("업무 요구사항 분석가", "요구사항 분석가")),
            ("prepare", "자료 조사·구성", "요구사항에 필요한 사실과 수치를 출처와 함께 모으고, 완성할 문서의 섹션 구성을 표(S1 | 섹션 이름 | 담을 내용 | 쓸 "
             "자료)로 정하세요.", ("외부 자료 조사가", "PM")),
            ("make", "작성", "요구사항과 앞 단계의 자료로 완성된 문서를 쓰세요. 정한 섹션을 모두 실제 내용으로 채우고, 조사한 사실과 출처를 근거로 "
             "쓰세요. 자료에 없는 것은 합리적으로 가정해 '(가정)'이라고 밝히세요.", ("기획서 작성자",)),
            ("review", "검토", "문서를 요구사항과 대조해 빠진 요구사항·틀린 사실과 숫자·근거 없는 주장을 찾으세요. 문서를 다시 쓰지 말고 판정과 고칠 "
             "곳만 적으세요.", ("문서 검토자",)),
            ("polish", "다듬기", "원고의 문장과 표현을 다듬어 바로 쓸 수 있는 최종본을 내세요. 섹션·사실·수치는 빼거나 바꾸지 마세요.", ("문서 교정자",)),
        ],
    },
    "code": {
        "label": "코드형", "hint": "프로그램·웹 화면·게임·자동화 스크립트를 만드는 일", "domain": "software_dev", "type": "code",
        "stages": [
            ("require", *_REQ, ("요구사항 분석가", "업무 요구사항 분석가")),
            ("prepare", "설계", "요구사항을 만족하는 가장 단순한 구조를 정하세요 — 구성 요소, 데이터와 상태의 흐름, 값의 단위와 처음 값, 조작과 반응, "
             "오류 처리를 정하고 요구사항 번호와 연결하세요.", ("AA", "개발 계획 수립가")),
            ("make", "구현", "설계대로 요구사항 전부가 동작하는 전체 코드를 쓰세요. 따로 정하지 않았으면 열면 바로 실행되는 HTML 파일 하나로 만들고, "
             "일부를 생략하거나 빈 함수를 남기지 마세요.", ("풀스택 개발자",)),
            ("review", "검증", "코드가 요구사항을 하나하나 만족하는지, 실행하면 고장 나는 곳이 없는지 확인하세요. 코드를 다시 쓰지 말고 판정과 고칠 "
             "곳만 적으세요.", ("코드 검증가",)),
        ],
    },
    "analysis": {
        "label": "분석형", "hint": "숫자·실적·재무·설문을 분석해 보고하는 일", "domain": "performance_reporting", "type": "markdown",
        "stages": [
            ("require", *_REQ, ("업무 요구사항 분석가", "요구사항 분석가")),
            ("prepare", "분석", "요구사항에 나온 모든 수치를 실제로 계산해 분석하세요. 지표마다 계산식과 결과를 표로 보이고, 계산하지 못한 것은 이유를 "
             "밝히세요.", ("데이터 분석가",)),
            ("make", "보고서 작성", "분석 결과로 보고서를 쓰세요 — 결론을 맨 앞에 두고, 수치표·원인·다음 조치를 담으세요. 수치는 분석 단계의 값을 그대로 "
             "쓰고 새로 만들지 마세요.", ("실적 보고서 작성자", "C-level 보고서 작성자")),
            ("review", "검토", "보고서의 수치를 다시 계산해 분석 결과와 견주고, 결론이 수치에서 나오는지와 빠진 요구사항을 확인하세요. 보고서를 다시 쓰지 "
             "말고 판정과 고칠 곳만 적으세요.", ("재무 검토자", "문서 검토자")),
        ],
    },
}
_WRITER_HINT_RE = re.compile(r"작성|개발|담당|기획|상담|카피|검토자|설계|수립|플래너|요약")


def options() -> list[dict]:
    return [{"id": k, "label": f["label"], "hint": f["hint"], "stages": [s[1] for s in f["stages"]]} for k, f in FRAMES.items()]


def draft(conn: sqlite3.Connection, frame: str, description: str) -> dict:
    """틀로 만든 초안(`pipeline_drafting.create_from_draft`가 받는 모양). 모르는 틀이면 ValueError."""
    spec = FRAMES.get(frame)
    if spec is None:
        raise ValueError("unknown_frame")
    roles = [r[0] for r in conn.execute("SELECT role_name FROM agent_pool WHERE status = 'active' ORDER BY role_name")]
    reviewers = {c for s in spec["stages"] if s[0] == "review" for c in s[3]}
    suggested = [r for r in pool_catalog.suggest_roles(conn, description, limit=4)
                 if r not in reviewers and _WRITER_HINT_RE.search(r) and r not in ("업무 요구사항 분석가", "요구사항 분석가", "문서 교정자")]
    make_at = next(i for i, s in enumerate(spec["stages"]) if s[0] == "make")
    last = len(spec["stages"]) - 1
    stages = []
    for i, (kind, name, instructions, candidates) in enumerate(spec["stages"]):
        pick = [r for r in (suggested[:1] if kind == "make" and frame == "document" else []) if r in roles] or [c for c in candidates if c in roles]
        role = pick[0] if pick else (roles[0] if roles else "")
        stages.append({
            "name": name, "mode": "single", "roles": [role], "instructions": instructions,
            "output_content_type": spec["type"] if kind in ("make", "polish") else "markdown",
            "gate_ids": ["A"] if kind == "review" else ["A", "B", "C", "D", "E", "F", "G"],
            "requires_human_approval": kind == "require" or i == last,
            "why_human": _REQ_WHY if kind == "require" else (_END_WHY if i == last else ""),
            "required_tools": [], "return_to": make_at if kind == "review" else None, "final_output": kind in ("make", "polish"),
        })
    first = re.split(r"[.,·\n]", description.strip())[0].strip() or "새 업무"
    return {"name": f"{first[:24].rstrip()}{'…' if len(first) > 24 else ''} 파이프라인", "domain": spec["domain"],
            "description": description.strip()[:500], "stages": stages}
