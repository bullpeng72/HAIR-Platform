"""검토·시험 단계가 제대로 검토하게 하는 것들(2026-12-10, 파이프라인 #21·#23).

#21(벽돌깨기)에서 고장 난 게임이 끝까지 간 이유는 검토·시험 단계가 검토를 하지 않았기 때문이다 — 코드 검증은 코드를 그대로
다시 냈고, QA는 실행하지 않은 시험을 "41건 통과"라고 썼다. 두 단계 모두 바로 앞 단계의 글만 받아 요구사항도, 검토할 결과물도
못 보는 경우가 있었다. #23(제안서)은 1단계에서 AI가 "Hair-Platform이 무엇인지" 물었지만 답 없이 승인돼 탈모 사업 제안서가 됐다.

- `context()` — 검토 단계에 요구사항·검토할 결과물·플랫폼이 실제로 실행해 본 결과를 함께 준다.
- `claimed_tests()` — 실행 기록이 없는 "통과" 주장을 잡는다.
- `open_questions()`·`with_answers()` — 1단계 승인 때 AI의 질문에 답하고, 그 답을 다음 단계에 넘긴다.

DB 연결과 글만 다룬다(다른 플랫폼 모듈을 부르지 않는다)."""

from __future__ import annotations

import json
import re
import sqlite3

_FENCE_RE = re.compile(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", re.MULTILINE | re.DOTALL)


# ---------------------------------------------------------------- 검토 단계에 주는 자료

def requirements_output(conn: sqlite3.Connection, run_id: int, stage) -> str | None:
    """이 실행의 요구사항 문서 — '요구사항 정의 단계'로 지정된 단계(없으면 1단계)의 최신 통과 결과물."""
    row = conn.execute(
        "SELECT prs.output FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND prs.status IN ('passed', 'approved') AND ps.is_requirements_source = 1 "
        "AND ps.seq_order < ? ORDER BY ps.seq_order DESC, prs.id DESC LIMIT 1", (run_id, stage["seq_order"]),
    ).fetchone() or conn.execute(
        "SELECT prs.output FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND ps.seq_order = 1 AND ps.seq_order < ? AND prs.status IN ('passed', 'approved') "
        "ORDER BY prs.id DESC LIMIT 1", (run_id, stage["seq_order"]),
    ).fetchone()
    return row[0] if row else None


def _subject(conn: sqlite3.Connection, run_id: int, stage):
    """검토할 결과물 — 이 단계보다 앞선 '최종 결과물' 단계의 최신 통과분."""
    return conn.execute(
        "SELECT prs.output, prs.gate_scores, ps.name, ps.seq_order, ps.output_content_type FROM pipeline_run_stages prs "
        "JOIN pipeline_stages ps ON ps.id = prs.stage_id WHERE prs.pipeline_run_id = ? AND ps.is_primary_deliverable = 1 "
        "AND ps.seq_order < ? AND prs.status IN ('passed', 'approved') ORDER BY prs.id DESC LIMIT 1",
        (run_id, stage["seq_order"])).fetchone()


def execution_facts(gate_scores: dict) -> str:
    """플랫폼이 실제로 실행해 본 결과 — 검토자가 지어내지 않게 사실을 준다."""
    lines = []
    browser = gate_scores.get("browser_execution")
    if isinstance(browser, dict) and not browser.get("not_measured"):
        played = {"start": "시작 버튼", "controls": "조작 반응", "freeze": "진행 중 멈춤"}
        did = ", ".join(played[k] for k in browser.get("played") or [] if k in played)
        lines.append("- 브라우저 실행: " + ("통과" if browser.get("passed") else "실패 — " + str(browser.get("reason") or ""))
                     + (f" (조작해 본 것: {did})" if did else " (열기·버튼 누르기만 확인 — 기능 하나하나는 확인하지 않음)"))
    tests = gate_scores.get("test_execution")
    if isinstance(tests, dict):
        if tests.get("not_measured"):
            lines.append("- 테스트 코드 실행: 하지 않음 — " + str(tests.get("reason") or "실행할 수 없음"))
        else:
            lines.append(f"- 테스트 코드 실행: {'통과' if tests.get('passed') else '실패'} (점수 {tests.get('score')})")
    numbers = gate_scores.get("numeric_grounding")
    if isinstance(numbers, dict) and numbers.get("passed") is False and not numbers.get("not_measured"):
        items = [str(u.get("text") if isinstance(u, dict) else u) for u in numbers.get("unsupported") or []][:6]
        lines.append("- 숫자 확인: 앞 자료로 다시 계산되지 않는 값 — " + (", ".join(items) or "있음") + " (근거를 확인하세요)")
    return "\n".join(lines)


_FIGURE_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:(?:조|억|천만|백만|만|천)(?:\s*(?:원|명|건|개))?|%|원|명|건|개월|개|곳|시간)")


def missing_figures(request: str | None, body: str) -> list[str]:
    """요청에 적힌 수치 중 결과물에 없는 것 — 빠뜨렸을 수 있다(검토자에게 알리기만 한다)."""
    flat = re.sub(r"[\s,*]", "", body)
    out = []
    for m in _FIGURE_RE.finditer(request or ""):
        figure = m.group(0).strip()
        number = re.sub(r"[\s,]", "", re.match(r"[\d,]+(?:\.\d+)?", figure).group(0))  # type: ignore[union-attr]
        if not re.search(rf"(?<!\d)(?<!\d\.){re.escape(number)}(?!\d)", flat) and figure not in out:
            out.append(figure)
    return out[:8]


_GROUNDING_MARKER_RE = re.compile(r"\(?(?:제안|가정|추정)\)?")


def unverified_figures(source: str, body: str) -> list[str]:
    """결과물에만 있고 자료(요청·앞 단계 산출물)엔 없는 수치 — `missing_figures()`의 반대 방향(2026-12-25,
    파이프라인 품질 테스트 실측·제안 C1). GROUNDING_NOTE가 모델 스스로 '(제안)'·'(가정)'·'(추정)'을
    붙이라고 지시해도, 출처를 인용했지만 그 출처 자체가 불확실한 경우("바로양식 [2]")처럼 놓치는
    사례가 있었다 — 기계적으로 뽑은 후보를 검토 단계에 덧붙여 검토자가 놓치지 않게 돕는다. 계산식·
    문맥으로 유도되는 값도 자료에 없으면 걸릴 수 있어(오탐 가능) 차단 사유로 쓰지 않고 참고만 준다."""
    flat_source = re.sub(r"[\s,*]", "", source or "")
    out = []
    for m in _FIGURE_RE.finditer(body or ""):
        figure = m.group(0).strip()
        if figure in out:
            continue
        number = re.sub(r"[\s,]", "", re.match(r"[\d,]+(?:\.\d+)?", figure).group(0))  # type: ignore[union-attr]
        if re.search(rf"(?<!\d)(?<!\d\.){re.escape(number)}(?!\d)", flat_source):
            continue  # 자료에 있음 — 근거 있음
        window = body[max(0, m.start() - 15):m.end() + 15]
        if _GROUNDING_MARKER_RE.search(window):
            continue  # 이미 스스로 '(제안)'·'(가정)'·'(추정)' 표시함
        out.append(figure)
    return out[:8]


def context(conn: sqlite3.Connection, run_id: int, stage, base_input: str) -> str:
    """검토 단계 입력에 덧붙일 자료. 이미 입력에 들어 있는 것은 다시 넣지 않는다."""
    parts = []
    requirements = (requirements_output(conn, run_id, stage) or "").strip()
    if requirements and requirements[:300] not in base_input:
        parts.append("[요구사항 — 이 기준으로 검토하세요]\n" + requirements)
    subject = _subject(conn, run_id, stage)
    facts = ""
    if subject is not None:
        body = (subject["output"] or "").strip()
        if body and body[:300] not in base_input:
            parts.append(f"[검토할 결과물 — {subject['seq_order']}단계 '{subject['name']}']\n{body}")
        try:
            facts = execution_facts(json.loads(subject["gate_scores"] or "{}"))
        except ValueError:
            facts = ""
        brief = conn.execute("SELECT b.raw_text FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id JOIN briefs b ON b.id = t.brief_id "
                             "WHERE r.id = ?", (run_id,)).fetchone()
        left_out = missing_figures(brief["raw_text"] if brief else "", body)
        if body and left_out:
            facts = "\n".join(x for x in (facts, "- 요청에는 있는데 결과물에 없는 수치: " + ", ".join(left_out) + " (빠뜨렸는지 확인하세요)") if x)
        unverified = unverified_figures((brief["raw_text"] if brief else "") + "\n" + base_input, body)
        if body and unverified:
            facts = "\n".join(x for x in (facts, "- 결과물에만 있고 자료엔 없는 수치(자동 추출 — 오탐 가능, 참고만): "
                                               + ", ".join(unverified) + " (근거가 있는지, '(제안)'·'(가정)'·'(추정)' 표시가 "
                                                 "필요한지 확인하세요)") if x)
        if body and subject["output_content_type"] == "code":
            from hair_platform import code_pitfall_checks

            pitfalls = code_pitfall_checks.check(body)
            if pitfalls:
                facts = "\n".join(x for x in (facts, *pitfalls) if x)
    parts.append("[플랫폼이 실제로 실행해 본 결과 — 사실로 다루세요]\n" + (facts or "- 실행해 본 기록 없음")
                 + "\n직접 실행하지 않은 시험을 통과했다고 쓰지 마세요. 실행하지 못한 것은 '실행 필요'로 적으세요. "
                   "결과물을 고쳐 다시 쓰지 말고, 문제와 고칠 방법만 적으세요.")
    return "\n\n".join(parts)


def requirements_note(stage) -> str:
    """요구사항을 정하는 단계의 지시 끝에 붙일 글(2026-12-11) — 실적 보고 예시에서 요청에 없는 "제품별 영업이익"을 요구사항으로 만들어,
    작성하는 쪽이 자료가 없다고 밝혀도 두 번 다 반려됐다. 시장 규모처럼 조사해서 찾을 값은 막지 않는다."""
    if stage["is_primary_deliverable"] or not (stage["is_requirements_source"] or stage["seq_order"] == 1):
        return ""
    return ("\n\n회사 내부 수치(매출·이익·비용·인원 등)는 요청과 자료에 값이 있는 것과 그 값으로 계산되는 것만 요구사항에 넣으세요. "
            "값이 없는 내부 수치가 필요하면 '확인 필요' 절에 질문으로 적으세요.")


# ---------------------------------------------------------------- 실행하지 않은 시험을 통과했다는 주장

# "41건 통과", "모든 테스트 통과", "12 passed" — 앞으로의 기준·계획("통과해야", "통과 기준", "통과 시")은 빼고.
_LATER = r"(?!\s*(?:해야|하면|할|하도록|시|여부|기준|조건|예정|못|되어야|돼야|되면))"
_CLAIM_RE = re.compile(
    r"\d+\s*(?:건|개|케이스|항목)?\s*(?:모두|전부|전체)?\s*통과" + _LATER
    + r"|(?:모든|전체)\s*(?:단위|통합|기능)?[^\n.]{0,12}(?:테스트|케이스|시험)[^\n.]{0,8}통과" + _LATER
    + r"|\b\d+\s+(?:tests?\s+)?passed\b", re.IGNORECASE)


def claimed_tests(output: str, gate_scores: dict) -> dict | None:
    """실행 기록이 없는데 시험을 통과했다고 쓴 검토 결과 → 불통과 항목. 없으면 None."""
    tests = gate_scores.get("test_execution")
    if isinstance(tests, dict) and not tests.get("not_measured"):
        return None  # 실제로 실행했다
    prose = _FENCE_RE.sub("", output or "")
    hits = [m.group(0).strip() for m in _CLAIM_RE.finditer(prose) if not m.group(0).lstrip().startswith("0")]
    if not hits:
        return None
    return {"score": 0.0, "status": "fail", "passed": False, "not_measured": False, "claims": hits[:5],
            "reason": f"실행한 기록이 없는데 시험을 통과했다고 적었습니다(\"{hits[0]}\") — 실행하지 않은 시험은 '실행 필요'로 적으세요"}


# ---------------------------------------------------------------- 1단계에서 AI가 확인을 요청한 것

_QUESTION_HEADING_RE = re.compile(r"^#{1,4}[^\n]*(?:확인\s*(?:필요|요청|사항)|NEEDS\s+CLARIFICATION|미해결|미확정|질문)[^\n]*$",
                                  re.MULTILINE | re.IGNORECASE)
_ITEM_RE = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*•])\s+(.+)$")
ANSWERS_HEADING = "## 승인자 답변"
MAX_QUESTIONS = 12


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`]+", "", text)).strip(" |")


def open_questions(output: str | None) -> list[str]:
    """결과물의 '확인 필요' 절에 있는 질문들(목록·표). 이미 답한 문서면 빈 목록."""
    text = output or ""
    if ANSWERS_HEADING in text:
        return []
    found: list[str] = []
    for m in _QUESTION_HEADING_RE.finditer(text):
        section = text[m.end():]
        end = re.search(r"^#{1,4}\s", section, re.MULTILINE)
        rows_seen = 0
        for line in (section[: end.start()] if end else section).splitlines():
            if line.lstrip().startswith("|"):
                cells = [_plain(c) for c in line.strip().strip("|").split("|")]
                rows_seen += 1
                if rows_seen > 1 and not set("".join(cells)) <= set("-: "):  # 머리글·구분선은 빼고
                    found.append(" — ".join(c for c in cells if c))
            elif item := _ITEM_RE.match(line):
                found.append(_plain(item.group(1)))
    out = [q for q in dict.fromkeys(found) if len(q) >= 4 and not re.match(r"^(?:없음|해당 없음)", q)]
    return out[:MAX_QUESTIONS]


def pending_questions(conn: sqlite3.Connection, run_id: int) -> dict | None:
    """1단계 결재를 기다리는 실행에서 아직 답하지 않은 질문 → {"approval_id", "questions"}."""
    row = conn.execute(
        "SELECT a.id, s.output FROM pipeline_run_stages s JOIN pipeline_stages p ON p.id = s.stage_id "
        "JOIN approvals a ON a.subject_type = 'pipeline_run_stage' AND a.subject_id = s.id AND a.status = 'pending' "
        "WHERE s.pipeline_run_id = ? AND (p.is_requirements_source = 1 OR p.seq_order = 1) ORDER BY s.id DESC LIMIT 1", (run_id,)).fetchone()
    questions = open_questions(row["output"]) if row is not None else []
    return {"approval_id": row["id"], "questions": questions} if row is not None and questions else None


def with_answers(output: str, answers: list[tuple[str, str]]) -> str:
    """승인자의 답을 결과물 끝에 붙인 글 — 다음 단계가 이 글을 받는다."""
    given = [(q, a.strip()) for q, a in answers if a.strip()]
    if not given:
        return output
    lines = "\n".join(f"- **{q}**\n  → {a}" for q, a in given)
    return (f"{output.rstrip()}\n\n{ANSWERS_HEADING}\n\n승인하면서 확정한 내용입니다 — 위 '확인 필요' 항목보다 이 답을 따르세요.\n\n{lines}\n")
