"""업무 현황을 AI에게 묻기(2026-12-01, AI Native Phase L — 2번).

대화창에서 "내 결재 대기 뭐 있어?", "이번 주 기한 넘는 일?", "보고서 프로세스 병목은?"을 물어도 AI는 HAIR의 업무 데이터를 볼 수
없어 답하지 못했다(기본 도구 24개 중 업무 현황을 읽는 것이 없었다). 질문이 내 업무에 관한 것일 때만(낱말로 판정) 묻는 사람의
현황을 짧게 정리해 기본 AI의 시스템 프롬프트에 붙인다.

**새 권한 판정을 만들지 않는다** — 화면이 쓰는 함수를 그 사람 기준으로 그대로 부른다: 인박스(`inbox.get_inbox`), 내 업무
(`deliverables.list_my_work`), 프로세스 성과(`process_metrics.overview` — 그 화면을 볼 수 있는 admin·manager만). 그래서 화면에서
볼 수 없는 것은 여기에도 없다. 결과물 본문·지시문은 넣지 않는다(제목·상태·기한만).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)

# 업무 현황 질문 — 너무 넓으면 매 대화마다 붙고(비용), 너무 좁으면 못 알아듣는다. 내 일·결재·기한·진행·병목 쪽 낱말만.
_WANTS = re.compile(
    r"(결재|승인\s*대기|반려|할\s*일|내\s*일|맡은|맡긴|기한|마감|밀린|늦은|지연|인박스|진행\s*(상황|중|현황)|업무\s*(요청|현황)|"
    r"내\s*업무|병목|오래\s*걸리|실패한|실행\s*실패|대기\s*중|프로세스\s*성과|이번\s*주|오늘\s*(할|처리))"
)
_MAX_LINES = 15


def wants(question: str | None) -> bool:
    return bool(question and _WANTS.search(question))


def context_for_question(conn: sqlite3.Connection, user_id: int, question: str | None) -> str | None:
    """질문이 업무 현황에 관한 것이면 그 사람의 현황 블록, 아니면 None."""
    if not wants(question):
        return None
    user = conn.execute("SELECT id, username, role FROM users WHERE id = ? AND is_active = 1", (user_id,)).fetchone()
    if user is None:
        return None
    from hair_platform import deliverables, inbox, personal_notify

    lines: list[str] = []
    items = inbox.get_inbox(conn, user["id"], user["role"])
    act = [i for i in items if i.get("section") == "act"]
    wait = [i for i in items if i.get("section") == "wait"]
    lines.append(f"■ 인박스 — 지금 내가 할 일 {len(act)}건, 기다리는 중 {len(wait)}건")
    for i in (act + wait)[:_MAX_LINES]:
        lines.append("- " + personal_notify.item_line(i))

    work = deliverables.list_my_work(conn, user["id"], 50, 0)
    today = date.today().isoformat()
    open_work = [w for w in work if w.get("task_status") != "done" and not w.get("has_final_result")]
    overdue = [w for w in open_work if w.get("due_date") and w["due_date"] < today]
    lines.append(f"■ 내 업무 — 진행 중 {len(open_work)}건(기한 지남 {len(overdue)}건), 끝난 것 {len(work) - len(open_work)}건")
    for w in sorted(open_work, key=lambda w: (w.get("due_date") or "9999"))[:_MAX_LINES]:
        due = w.get("due_date")
        lines.append(f"- 할 일 #{w['task_id']} {w.get('role_name') or ''} — 상태 {w.get('task_status') or '-'}"
                     + (f", 기한 {due}{' (지남)' if due < today else ''}" if due else ""))

    if user["role"] in ("admin", "manager"):
        from hair_platform import process_metrics

        try:
            ov = process_metrics.overview(conn, 30)
        except Exception as _exc:  # noqa: BLE001 — 성과 계산이 실패해도 인박스·내 업무는 답한다
            diagnostics.swallowed("work_status.context_for_question", _exc)
            ov = None
        if ov and ov.get("templates"):
            lines.append("■ 프로세스 성과(최근 30일, 실행 많은 순)")
            for t in ov["templates"][:8]:
                sig = "; ".join(s["text"] for s in (t.get("signals") or [])[:2])
                lines.append(f"- {t['name']}: 실행 {t.get('runs', 0)}건" + (f" — {sig}" if sig else ""))
            if ov.get("waiting"):
                lines.append(f"- 지금 사람 결재를 기다리는 실행 {len(ov['waiting'])}건")

    return ("[HAIR 업무 현황 — " + user["username"] + "님 기준, " + today + ". 이 사람이 HAIR 화면에서 볼 수 있는 것만입니다. "
            "업무 현황을 물으면 아래를 근거로 답하고, 아래에 없는 것은 모른다고 말하세요. 항목을 열려면 인박스·내 업무·결재 화면을 "
            "안내하세요.]\n" + "\n".join(lines))
