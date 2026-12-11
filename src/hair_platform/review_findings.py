"""검토 지적 목록(2026-12-10, 파이프라인 품질 2차) — 지적을 번호·심각도로 남기고 다음 검토는 그것이 해결됐는지부터 본다.

#24(벽돌깨기)는 1차 지적을 모두 고쳤는데 2차 검토가 새 지적으로 다시 반려했다. #22(기획서)도 1·2차 검토의 기준이 달랐다 —
검토할 때마다 처음부터 새로 트집을 잡으면 끝나지 않고, 재시도를 다 쓴 뒤 사람 결재로 넘어간다.

- 첫 검토: 지적을 심각도(치명·중요·경미)와 함께 표로 쓴다.
- 다시 검토: 지난 지적의 해결 여부를 답하고, 새 지적은 '치명'일 때만 되돌린다.
- 판정이 이 규칙과 다르면 플랫폼이 바로잡는다 — 지난 지적 중 치명·중요를 모두 고쳤고 새 지적에 치명이 없으면(첫 검토는 경미뿐이면)
  조건부 승인으로, 치명 지적이 남았는데 승인했으면 보완 요청으로. 지적 표를 읽지 못하면 검토자의 판정을 그대로 따른다.

지적은 그 시도의 `gate_scores["review_findings"]`에 남긴다(참고 항목 — 통과 비율에는 세지 않는다). DB 연결과 글만 다룬다."""

from __future__ import annotations

import difflib
import json
import re
import sqlite3

from hair_platform import md_tables, text_search

CRITICAL, MAJOR, MINOR = "치명", "중요", "경미"
MAX_FINDINGS = 15
MAX_CHANGES_CHARS = 2_500
_TEXT_CHARS = 300

_FORMAT = (
    "\n\n[지적 목록 형식] 고칠 것이 있으면 '## 지적 목록' 절에 아래 표로 한 번만 적으세요.\n"
    "| 심각도 | 위치 | 문제 | 고칠 방법 |\n|---|---|---|---|\n"
    "심각도는 '치명'(요구사항을 어겨 쓸 수 없음), '중요'(내용이 틀리거나 빠져 읽는 사람이 잘못 알게 됨), '경미'(표기·소수점 자리·"
    "형식·중복처럼 뜻은 맞는 것) 중 하나입니다. "
    "치명·중요가 있으면 '보완 요청', 경미뿐이면 '승인'으로 판정하세요. 요구사항에 없는 것을 새로 요구하지 마세요. '(제안)'·'(가정)'이라고 밝힌 것은 "
    "지어낸 것이 아니므로 그것만으로 되돌리지 마세요. 요청에 값이 없는 자료를 '없다'고 밝힌 것은 다시 써도 채울 수 없으니 '경미'로 적으세요."
)


def _severity(cell: str) -> str:
    if re.search(r"치명|심각|높음|critical|blocker|\bP0\b", cell, re.IGNORECASE):
        return CRITICAL
    if re.search(r"경미|낮음|사소|선택|minor|\bP[23]\b", cell, re.IGNORECASE):
        return MINOR
    return MAJOR


# "결과는 올바르나 표기가 다르다" — 스스로 맞다고 한 것은 경미로 본다(2026-12-10 실제 모델 시운전: 7.5%와 7.50%를 '중요'로 반려했다)
_STILL_RIGHT_RE = re.compile(r"(?:결과|값|식|수치|계산)(?:(?<=\d)\.(?=\d)|[^.\n]){0,15}?(?:올바르(?!지)|올바름|맞으나|맞지만|정확하나)")
# "25억으로 되어 있으나" — 검토한 글에 그런 값이 없으면 지어낸 지적이다(같은 시운전: 30억이라 바르게 적힌 표를 25억이라며 반려했다)
_STATED_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(조|억|만|천|%|원|건|명|개)[^\s,.·]{0,3}?(?:으로|로|이라고|라고)\s*(?:되어|돼|표기|적혀|적힌|기재|나와|쓰여|명시)(?!\s*(?:야|되어야|돼야|해야|하세요|하라|필요|할))")

# "원문에 없어 산출 불가임을 명시했을 뿐" — 자료가 없다고 밝힌 것은 다시 써도 채울 수 없다(2026-12-11). 요청에 있다고 하면 그대로 둔다.
_NO_DATA_RE = re.compile(r"(?:원문|자료|요청|데이터|수치|정보)[^.\n]{0,15}(?:없|미기재|미제공|부재)[^.\n]{0,30}(?:명시했|명시하였|밝혔|밝힌\s*것)")
_HAS_DATA_RE = re.compile(r"(?:요청|원문|자료)에는|있는데|있으나|있음에도|있지만|제공됐|제공되었|실제로는")


def _unanswerable(text: str) -> bool:
    return bool(_NO_DATA_RE.search(text)) and not _HAS_DATA_RE.search(text)


def _col(head: list[str], pattern: str) -> int | None:
    return next((i for i, h in enumerate(head) if re.search(pattern, h)), None)


def parse(output: str | None) -> list[dict]:
    """검토 결과의 지적 표 → [{severity, where, problem, fix}]. '심각도(우선순위)'와 '문제' 칸이 있는 표만 본다."""
    out: list[dict] = []
    for head, rows in md_tables.parse(output, overflow="문제|지적"):
        sev, problem = _col(head, r"심각도|우선순위|중요도|위험도"), _col(head, r"문제|지적")
        if sev is None or problem is None or sev == problem:
            continue
        where, fix = _col(head, r"위치|항목|대상"), _col(head, r"고칠|수정|개선|조치|방법")
        for r in rows:
            text = r[problem].strip()
            if len(text) < 4 or re.match(r"^(?:없음|해당 없음)", text):
                continue
            out.append({"severity": MINOR if _STILL_RIGHT_RE.search(text) or _unanswerable(text) else _severity(r[sev]), "where": r[where][:_TEXT_CHARS] if where is not None else "",
                        "problem": text[:_TEXT_CHARS], "fix": r[fix][:_TEXT_CHARS] if fix is not None else ""})
    return out[:MAX_FINDINGS]


def confirmations(output: str | None, subject: str | None = None) -> dict[str, bool]:
    """'지난 지적 확인' 표 → {지적 번호: 해결됐나}. '미해결'의 근거로 든 문구가 글에 없으면 해결된 것으로 본다."""
    out: dict[str, bool] = {}
    for head, rows in md_tables.parse(output):
        num, result = _col(head, r"번호|지적"), _col(head, r"결과|해결|상태|확인")
        if num is None or result is None or num == result:
            continue
        for r in rows:
            m = re.search(r"\bF(\d{1,2})\b", r[num])
            if m:
                done = bool(re.match(r"^[\s✅☑]*(?:해결|완료|반영)", r[result])) and "부분" not in r[result]
                out[f"F{m.group(1)}"] = done or _states_what_is_not_there(" ".join(r), subject)
    return out


def previous(conn: sqlite3.Connection, run_id: int, stage_id: int) -> list[dict]:
    """이 실행·이 검토 단계가 지금까지 남긴 지적(해결된 것 포함)."""
    for row in conn.execute("SELECT gate_scores FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC",
                            (run_id, stage_id)):
        try:
            found = json.loads(row[0] or "{}").get("review_findings")
        except ValueError:
            continue
        if isinstance(found, dict) and found.get("items"):
            return found["items"]
    return []


def _line(item: dict) -> str:
    return (f"- {item['id']} [{item['severity']}] " + (f"{item['where']} — " if item.get("where") else "") + item["problem"]
            + (f" → {item['fix']}" if item.get("fix") else ""))


def open_items(items: list[dict]) -> list[dict]:
    return [i for i in items if i.get("status") != "resolved"]


def instruction(items: list[dict], changed: str = "") -> str:
    """검토 단계 지시에 붙일 글 — 첫 검토는 형식만, 다시 검토할 때는 지난 지적과 그 뒤에 고친 곳(`changed`)도."""
    left = open_items(items)
    if not left:
        return _FORMAT
    return (
        _FORMAT + "\n\n[다시 검토 — 지난 지적이 해결됐는지부터 확인하세요]\n" + "\n".join(_line(i) for i in left)
        + ("\n\n[지적을 받고 새로 쓴 부분 — 글 전체가 아니라 바뀐 줄만 뽑은 것입니다. 나머지는 위 글에 그대로 있습니다]\n" + changed + "\n[여기까지]\n" if changed else "")
        + "\n위 글은 지적을 받고 **고친 새 판**입니다. 지적된 곳을 새 판에서 다시 읽고 판단하세요. '미해결'이면 근거 칸에 새 판의 문장을 그대로 "
        "옮기세요.\n'## 지난 지적 확인' 절에 위 지적을 하나도 빠짐없이 이 표로 답하세요.\n| 번호 | 결과 | 근거 |\n|---|---|---|\n"
        "결과는 '해결' 또는 '미해결'입니다. 이번에 처음 찾은 문제는 '치명'일 때만 '보완 요청'의 이유가 됩니다 — 그 밖의 새 문제는 "
        "지적 목록에 적되 승인하세요.")


_TAG_RE = re.compile(r"\b(?:[A-Z]{2,}-\d{1,3}|R\d{1,2})\b")


def _same(a: dict, b: dict) -> bool:
    """같은 문제를 다시 적은 것인가 — 글이 같거나, 같은 요구사항 번호로 같은 곳을 짚었다."""
    if re.sub(r"\W+", "", a["problem"]) == re.sub(r"\W+", "", b["problem"]):
        return True
    full = [f"{x['where']} {x['problem']}" for x in (a, b)]
    if min(text_search.overlap(full[0], full[1]), text_search.overlap(full[1], full[0])) >= 0.5:
        return True
    tags = set(_TAG_RE.findall(a["problem"])) & set(_TAG_RE.findall(b["problem"]))
    spots = [set(re.findall(r"[A-Za-z_]\w{3,}(?:\.\w+)*|[가-힣]{2,}", x["where"])) for x in (a, b)]
    return bool(tags and spots[0] & spots[1])


_QUOTED_RE = re.compile(r"[\"“]([^\"”\n]{2,60})[\"”]\s*(?:으로|로|이라고|라고)?\s*(?:되어|돼|표기|적혀|적힌|기재|쓰여|명시)(?!\s*(?:야|되어야|돼야|해야|하세요|하라|필요|할))")


def _flat(text: str) -> str:
    return re.sub(r"[\s,*`×x]", "", text)


def _states_what_is_not_there(claim: str, subject: str | None) -> bool:
    """검토한 글에 없는 값·문구를 "~으로 되어 있다(표기)"고 했나. 글을 모르면 False."""
    if not subject:
        return False
    flat = _flat(subject)
    stated = [n + unit for n, unit in _STATED_RE.findall(claim)] + _QUOTED_RE.findall(claim)
    return bool(stated) and all(_flat(x) not in flat for x in stated)  # 하나라도 글에 있으면 지어냈다고 보지 않는다(뜻을 옮겨 적은 인용이 섞인다)


def made_up(finding: dict, subject: str | None) -> bool:
    """지어낸 지적인가."""
    return _states_what_is_not_there(finding["problem"], subject)


def _fixed_as_told(finding: dict, subject: str | None) -> bool:
    """고치라고 한 문구가 그대로 들어갔나 — '고칠 방법'의 따옴표 안 글(여덟 자 이상)이 모두 새 글에 있다."""
    wanted = [q for q in re.findall(r"[\"“]([^\"”\n]{8,})[\"”]", finding.get("fix") or "")]
    return bool(subject and wanted) and all(_flat(q) in _flat(subject or "") for q in wanted)


def changes(before: str | None, after: str | None) -> str:
    """고치면서 새로 쓴 줄들 — 다시 검토하는 사람에게 보여 준다."""
    if not before or not after or before == after:
        return ""
    added = [x[1:].strip() for x in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
             if x.startswith("+") and not x.startswith("+++") and x[1:].strip()]
    out, used = [], 0
    for line in added:
        if used + len(line) > MAX_CHANGES_CHARS:
            break
        out.append(line)
        used += len(line)
    return "\n".join(out)


def update(items: list[dict], output: str | None, attempt: int | None, subject: str | None = None) -> dict:
    """이번 검토 결과를 반영한 지적 목록 → {"items", "decision"}. decision: "approve"(되돌릴 까닭이 없다)·"rework"(치명 지적이
    남았다)·None(검토자의 판정대로). `subject` — 검토한 글(있으면 지어낸 지적을 뺀다)."""
    confirmed = confirmations(output, subject)
    confirmed.update({i["id"]: True for i in open_items(items) if _fixed_as_told(i, subject) or (made_up(i, subject) and i["id"] in confirmed)})
    had = open_items(items)
    merged = [{**i, "status": "resolved" if i.get("status") == "resolved" or confirmed.get(i["id"]) else "open"} for i in items]
    new = []
    for f in parse(output):
        if made_up(f, subject):
            continue
        again = next((i for i in merged if _same(i, f)), None)
        if again is None:
            new.append(f)
        elif _fixed_as_told(again, subject):
            continue  # 고치라고 한 문구가 새 글에 그대로 있다 — 다시 적었어도 해결된 것이다
        else:  # 같은 문제를 다시 적었다 — '해결'이라 답했어도 아직 남은 것으로, 심각도·내용은 이번 것으로
            again.update(f, status="open")
    start = max((int(i["id"][1:]) for i in merged), default=0)
    new = [{"id": f"F{start + n}", **f, "status": "open", "attempt": attempt} for n, f in enumerate(new, start=1)]
    decision = None
    if had:
        left = [i for i in merged if i["status"] == "open" and i["severity"] != MINOR]
        answered = all(i["id"] in confirmed for i in had)
        if any(i["severity"] == CRITICAL and confirmed.get(i["id"]) is False for i in left):
            decision = "rework"
        elif answered and not left and not any(f["severity"] == CRITICAL for f in new) and (new or open_items(merged)):
            decision = "approve"
    elif new and all(f["severity"] == MINOR for f in new):
        decision = "approve"  # 첫 검토라도 경미한 지적뿐이면 되돌리지 않는다
    return {"items": merged + new, "decision": decision}


def apply_decision(verdict: dict, decision: str | None, items: list[dict]) -> None:
    """검토 판정을 규칙에 맞게 바로잡는다(`verdict`를 고친다)."""
    left = open_items(items)
    if decision == "approve" and verdict.get("verdict") == "보완 요청":
        verdict.update(score=0.5, status="conditional", passed=True, conditional=True, verdict="조건부 승인", adjusted=True,
                       note="되돌릴 만큼 중요한 지적이 남지 않아 승인으로 처리했습니다 — 남은 지적: "
                            + " / ".join(i["problem"] for i in left)[:220])
    elif decision == "rework" and verdict.get("passed"):
        verdict.update(score=0.0, status="fail", passed=False, conditional=False, verdict="보완 요청", adjusted=True,
                       reason="치명 지적이 해결되지 않았는데 승인했습니다: "
                              + " / ".join(f"{i['id']} {i['problem']}" for i in left if i["severity"] == CRITICAL)[:220])


def gate(items: list[dict]) -> dict:
    """저장할 점검 항목(참고 — 통과 비율에는 세지 않는다)."""
    left = open_items(items)
    serious = [i for i in left if i["severity"] != MINOR]
    return {"advisory": True, "not_measured": False, "passed": not serious, "status": "warn" if serious else "pass",
            "score": round((len(items) - len(left)) / len(items), 2), "items": items,
            "note": f"지적 {len(items)}건 — 해결 {len(items) - len(left)}건, 남음 {len(left)}건"
                    + (": " + " / ".join(i["problem"] for i in (serious or left)[:3])[:160] if left else "")}


def to_fix(items: list[dict]) -> str:
    """고칠 사람에게 주는 목록. 없으면 빈 글."""
    left = open_items(items)
    if not left:
        return ""
    return ("\n\n[고칠 지적 — 하나도 빠뜨리지 말고 고치세요. 지적 번호나 고쳤다는 설명은 결과물에 쓰지 마세요]\n"
            + "\n".join(_line(i) for i in left))
