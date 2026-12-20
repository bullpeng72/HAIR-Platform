"""개인 알림 — 내 인박스의 일을 내 메일로(2026-11-30, AI Native 재분석 Phase B — 2번).

예전에는 사람에게 닿는 길이 앱 안의 인박스·브라우저 알림(앱을 열어 둔 동안만)·팀 채널 하나(웹훅·메일 목록, 모두에게 같은 내용)뿐이었다
— 계정에 메일 주소가 없었다. 내게 맡겨진 사람 작업, 내 결재 대기, 내게 넘어온 기한 지난 작업도 HAIR를 열어야만 알았고, 기한 지남
알림이 정작 잊은 사람에게 가지 않았다.

- 사람마다(본인이 설정): **메일 주소**(`users.email`), **받는 방식**(`instant` 바로 — 새 일이 생기면 한 통에 모아, `daily` 하루 한 번
  아침 8시 이후 지금 남은 일 요약, `off` 받지 않음), **받을 일**(아래 `CATEGORIES`).
- 무엇을 보낼지는 **그 사람의 인박스**(`inbox.get_inbox`)에서 고른다 — 인박스와 다른 규칙을 따로 두지 않는다(권한·위임·넘김이 그대로).
- 중복 방지: 인박스 항목마다 키(브라우저 알림과 같은 기준 — 기한이 지나거나 넘어오면 키가 바뀌어 다시 보냄)를 `notification_log`에
  `user:<id>:` 접두로 남긴다. 처음 켜거나 주소를 바꾸면 그때 있던 일은 보낸 것으로 친다(밀린 알림이 한꺼번에 가지 않게).
- 보내는 길은 팀 채널 메일과 같은 SMTP(`HAIR_SMTP_*`) — 설정이 없으면 아무것도 보내지 않고 화면이 알려 준다. 메일 본문에는 항목
  제목(프로세스·단계·할 일 이름)만 넣고 결과물·지시문·앞 단계 결과는 넣지 않는다.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime

MODES = ("off", "instant", "daily")
DIGEST_HOUR = 8
MAX_USERS_PER_TICK = 30
MAX_ATTEMPTS = 3  # 보내지 못하면 다음 차례에 다시(같은 일을 3번까지) — 그래도 안 되면 실패로 남긴다(2026-11-30)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# 받을 일 — 인박스 항목 종류를 사람이 고르는 단위로 묶는다
CATEGORIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "human_step": ("내가 할 사람 작업(기한 지남·넘겨받음 포함)", ("human_step", "human_step_escalated")),
    "approval": ("내 결재 대기 — 에이전트 등급 올리기 서명 포함", ("approval_pending", "agent_level_pending_confirm", "agent_level_pending_second_sign")),
    "my_runs": ("내가 맡긴 실행 — 완료·실패·사람 단계 대기·기한 위험", ("pipeline_completed", "pipeline_failed", "pipeline_waiting",
                                                            "execution_failed", "run_deadline_risk")),
    "my_tasks": ("내 할 일 — 새로 배정·기한 다가옴", ("assigned_to_me", "due_soon", "brief_new", "answer_needed", "returned")),
    "process": ("내가 맡은 프로세스 — 주의 신호·비교 판정·주간 요약·안내서 바뀜", ("process_attention", "experiment_ready", "process_weekly", "guide_changed")),
}
DEFAULT_CATEGORIES = ("human_step", "approval", "my_runs")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS user_notify_prefs (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    mode TEXT NOT NULL DEFAULT 'off' CHECK (mode IN ('off', 'instant', 'daily')),
    categories TEXT NOT NULL DEFAULT '[]',
    last_digest_on TEXT,
    last_sent_at TEXT,
    last_error TEXT,
    fail_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    if "email" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
    if "fail_count" not in {r[1] for r in conn.execute("PRAGMA table_info(user_notify_prefs)")}:
        conn.execute("ALTER TABLE user_notify_prefs ADD COLUMN fail_count INTEGER NOT NULL DEFAULT 0")


def _types(categories: list[str]) -> set[str]:
    return {t for c in categories if c in CATEGORIES for t in CATEGORIES[c][1]}


def item_key(i: dict) -> str:
    """인박스 항목의 알림 키 — `inbox.item_key`로 옮겼다(2026-12-02, 계층 정리 #4 2단계 — 서로 부르던 두 모듈의 순환 제거). 예전 이름은 그대로 쓴다."""
    from hair_platform import inbox

    return inbox.item_key(i)

def _with_link(i: dict) -> str:
    """메일 한 줄 + 바로 열기 링크(2026-12-01 — HAIR_PUBLIC_URL을 정했을 때만)."""
    from hair_platform import links

    url = links.for_inbox_item(i)
    return item_line(i) + (f"\n   {url}" if url else "")


def item_line(i: dict) -> str:
    """메일 한 줄 — 제목만(결과물·지시문은 넣지 않는다)."""
    t = i.get("type", "")
    tpl, stage, role = i.get("template_name") or "", i.get("stage_name") or "", i.get("role_name") or i.get("task_role_name") or ""
    if t == "human_step":
        return f"👤 내가 할 단계: {tpl} · {stage}" + (f" — 기한 지남({i.get('due_at')})" if i.get("overdue") else (f" — 기한 {i['due_at']}" if i.get("due_at") else ""))
    if t == "human_step_escalated":
        return f"⏰ 기한 지난 사람 작업이 넘어왔습니다: {tpl} · {stage} — {i.get('assignee_name') or ''}님 작업"
    if t == "approval_pending":
        return "✋ 결재 대기: " + (role or i.get("subject_label") or f"#{i.get('approval_id')}")
    if t in ("agent_level_pending_confirm", "agent_level_pending_second_sign"):
        return f"✍️ 에이전트 등급 올리기 서명: {i.get('name') or ''}" + (f" — {i.get('waited_days')}영업일째 기다리는 중" if i.get("overdue") else "")
    if t == "agent_probation_error":
        return f"🧪 수습 중 반려 확인: {i.get('name') or ''} — {len(i.get('errors') or [])}건"
    if t == "pipeline_completed":
        return f"✅ 실행 완료: {tpl} · {role}"
    if t in ("pipeline_failed", "execution_failed"):
        return f"❌ 실행 실패: {tpl} · {role}".rstrip(" ·")
    if t == "pipeline_waiting":
        return f"🕐 사람 단계 대기: {tpl} · {role}"
    if t == "assigned_to_me":
        return f"📌 새로 맡은 일: {role}"
    if t == "due_soon":
        return f"📅 기한 {'지남' if i.get('overdue') else '다가옴'}: {role} ({i.get('due_date')})"
    if t == "value_card_empty":
        return f"🧾 가치 가설 카드가 빈 파이프라인을 처음 썼습니다: {tpl}"
    if t == "knowledge_candidates":
        return f"💡 지식으로 남길 만한 결과 {i.get('count', 0)}건 — " + ", ".join(c.get("template_name", "") for c in (i.get("candidates") or [])[:3])
    if t == "knowledge_review_due":
        return f"📚 검토할 때가 된 지식 문서 {i.get('count', 0)}건 — " + ", ".join(d.get("filename", "") for d in (i.get("documents") or [])[:3])
    if t == "helper_share_request":
        return f"🤝 함께 쓰자는 도우미: {i.get('name') or ''} — {i.get('owner_name') or ''}님"
    if t == "personnel_confirm":
        return f"🪪 확인할 인사 발령: {i.get('kind_label') or ''} — {i.get('target') or ''}({i.get('requester') or ''}님)"
    if t == "personnel_failed":
        return f"⚠️ 적용하지 못한 인사 발령: {i.get('kind_label') or ''} — {i.get('target') or ''}"
    if t == "head_without_role":
        return f"🪪 결재 권한이 없는 부서장: {i.get('person') or ''}({i.get('unit') or ''})"
    if t == "result_confirm":
        return f"✅ 결과가 나왔습니다 — 확인해 주세요: {i.get('brief_title') or ''}"
    if t == "change_requested":
        return f"↩ 고쳐 달라는 요청: {role} — {i.get('reason') or ''}"
    if t == "agent_without_owner":
        return "🤖 책임자가 없어진 에이전트: " + ", ".join((i.get("agents") or [])[:3])
    if t == "agent_owner_unassigned":
        return f"🤖 책임자를 정하지 않은 에이전트 {len(i.get('ids') or [])}개 — 한 번에 정할 수 있습니다"
    if t == "agent_security_unchecked":
        return f"🛡 보안 점검을 하지 않은 에이전트 {i.get('count') or 0}개"
    if t == "agent_halt_reason_needed":
        return f"⛔ 이유 없이 멈춘 에이전트: {i.get('name') or ''}({i.get('halted_by') or ''}님이 멈춤)"
    if t == "agent_level_lowered_by_other":
        return f"⬇ {i.get('by') or ''}님이 등급을 내렸습니다: {i.get('name') or ''}"
    if t == "retired_account":
        return f"🔒 퇴사했는데 켜져 있는 계정: {i.get('person') or ''}"
    if t == "agent_change_request":
        return f"🔐 에이전트 변경 확인: {i.get('agent_name') or ''} — {i.get('summary') or ''}({i.get('requester') or ''}님 요청)"
    if t == "agent_change_worse":
        return f"📉 바꾼 뒤 나빠진 에이전트: {i.get('role_name') or ''} — {i.get('kind_label') or ''} 변경({i.get('note') or ''})"
    if t == "experiment_ready":
        return f"🧪 비교 실행 판정: {tpl} — {i.get('verdict') or ''}"
    if t == "run_deadline_risk":
        return (f"⏳ {'기한 지남' if i.get('overdue') else '기한 안에 못 끝날 수 있음'}: {tpl} · {role} — {i.get('deadline_kind')} {i.get('deadline')}"
                + (f"(예상 완료 {i['expected_finish']})" if i.get("expected_finish") else ""))
    if t == "process_weekly":
        return f"📊 이번 주 프로세스 요약({i.get('week')}) — 맡은 프로세스 {len(i.get('processes') or [])}개"
    if t == "guide_changed":
        return f"📘 업무 안내서 바뀜: {tpl}"
    if t == "process_attention":
        return f"🧭 내가 맡은 프로세스 확인: {tpl}"
    return f"• {t}"


# ------------------------------------------------------------------ 설정


def get_prefs(conn: sqlite3.Connection, user_id: int) -> dict:
    from hair_platform import integrations

    u = conn.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
    p = conn.execute("SELECT * FROM user_notify_prefs WHERE user_id = ?", (user_id,)).fetchone()
    return {"email": (u["email"] if u else None) or "", "mode": p["mode"] if p else "off",
            "categories": json.loads(p["categories"]) if p else list(DEFAULT_CATEGORIES),
            "last_sent_at": p["last_sent_at"] if p else None, "last_error": p["last_error"] if p else None,
            "available": {k: v[0] for k, v in CATEGORIES.items()}, "modes": list(MODES),
            "smtp_configured": integrations.smtp_settings() is not None}


def _seed(conn: sqlite3.Connection, user_id: int, role: str, categories: list[str]) -> None:
    """지금 있는 일은 보낸 것으로 — 처음 켜거나 주소를 바꿨을 때 밀린 알림이 한꺼번에 가지 않게."""
    from hair_platform import inbox

    want = _types(categories)
    keys = [(f"user:{user_id}:{item_key(i)}",) for i in inbox.get_inbox(conn, user_id, role) if i.get("type") in want]
    conn.executemany("INSERT OR IGNORE INTO notification_log (event_key, ok, error) VALUES (?, 1, 'seeded')", keys)


def set_prefs(conn: sqlite3.Connection, user, email: str | None, mode: str, categories: list[str]) -> dict:
    from hair_platform import audit

    email = (email or "").strip()
    if email and not _EMAIL_RE.match(email):
        raise ValueError("invalid_email")
    if mode not in MODES:
        raise ValueError("invalid_mode")
    if mode != "off" and not email:
        raise ValueError("email_required")
    cats = [c for c in dict.fromkeys(categories or []) if c in CATEGORIES]
    if mode != "off" and not cats:
        raise ValueError("no_categories")
    before = get_prefs(conn, user["id"])
    conn.execute("UPDATE users SET email = ? WHERE id = ?", (email or None, user["id"]))
    conn.execute("INSERT INTO user_notify_prefs (user_id, mode, categories) VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET "
                 "mode = excluded.mode, categories = excluded.categories, updated_at = datetime('now')",
                 (user["id"], mode, json.dumps(cats)))
    if mode != "off" and (before["mode"] == "off" or before["email"] != email or set(before["categories"]) != set(cats)):
        _seed(conn, user["id"], user["role"], cats)
    audit.record(conn, user["id"], "personal_notify_set", "users", user["id"],
                 before={"mode": before["mode"], "categories": before["categories"], "email_set": bool(before["email"])},
                 after={"mode": mode, "categories": cats, "email_set": bool(email)})
    conn.commit()
    return get_prefs(conn, user["id"])


def send_test(conn: sqlite3.Connection, user_id: int) -> tuple[bool, str | None]:
    from hair_platform import integrations

    p = get_prefs(conn, user_id)
    if not p["email"]:
        return False, "메일 주소가 없습니다"
    return integrations.send_email([p["email"]], "[HAIR] 개인 알림 시험", "HAIR 개인 알림이 이 주소로 옵니다.\n"
                                   "받는 방식·받을 일은 HAIR 인박스의 \"메일로도 받기\"에서 바꿀 수 있습니다.")


# ------------------------------------------------------------------ 보내기(자동화 루프)


def _record(conn: sqlite3.Connection, user_id: int, ok: bool, err: str | None) -> None:
    conn.execute("UPDATE user_notify_prefs SET last_sent_at = datetime('now'), last_error = ? WHERE user_id = ?",
                 (None if ok else err, user_id))


def run(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """자동화 루프 — 켠 사람마다 새 일을 한 통에 모아(바로) 또는 아침 요약(하루 한 번) 보낸다. 보낸 메일 수."""
    from hair_platform import inbox, integrations

    if integrations.smtp_settings() is None:
        return 0
    now = now or datetime.now()
    try:
        rows = conn.execute(
            "SELECT p.user_id, p.mode, p.categories, p.last_digest_on, u.email, u.role FROM user_notify_prefs p JOIN users u ON u.id = p.user_id "
            "WHERE p.mode != 'off' AND u.is_active = 1 AND u.email IS NOT NULL AND u.email != '' ORDER BY p.user_id LIMIT ?",
            (MAX_USERS_PER_TICK,)).fetchall()
    except sqlite3.OperationalError:
        return 0
    sent = 0
    today = now.date().isoformat()
    for r in rows:
        want = _types(json.loads(r["categories"]))
        items = [i for i in inbox.get_inbox(conn, r["user_id"], r["role"]) if i.get("type") in want]
        if r["mode"] == "daily":
            if now.hour < DIGEST_HOUR or r["last_digest_on"] == today:
                continue
            conn.execute("UPDATE user_notify_prefs SET last_digest_on = ? WHERE user_id = ?", (today, r["user_id"]))
            conn.commit()
            if not items:
                continue
            body = "\n".join(_with_link(i) for i in items)
            ok, err = integrations.send_email([r["email"]], f"[HAIR] 오늘 확인할 일 {len(items)}건", "HAIR 인박스에 남은 일입니다.\n\n" + body)
        else:
            fresh = [(f"user:{r['user_id']}:{item_key(i)}", i) for i in items]
            fresh = [(k, i) for k, i in fresh if not conn.execute("SELECT 1 FROM notification_log WHERE event_key = ?", (k,)).fetchone()]
            if not fresh:
                continue
            body = "\n".join(_with_link(i) for _, i in fresh)
            subject = item_line(fresh[0][1]) if len(fresh) == 1 else f"새로 확인할 일 {len(fresh)}건"
            ok, err = integrations.send_email([r["email"]], "[HAIR] " + subject[:120], body + "\n\nHAIR 인박스에서 확인하세요.")
            fails = 0 if ok else (conn.execute("SELECT fail_count FROM user_notify_prefs WHERE user_id = ?", (r["user_id"],)).fetchone()[0] + 1)
            if ok or fails >= MAX_ATTEMPTS:  # 보냈거나 3번 실패 — 이 일들은 끝(실패면 다시 보내지 않는다)
                conn.executemany("INSERT OR IGNORE INTO notification_log (event_key, ok, error) VALUES (?, ?, ?)",
                                 [(k, int(ok), err) for k, _ in fresh])
                fails = 0
            conn.execute("UPDATE user_notify_prefs SET fail_count = ? WHERE user_id = ?", (fails, r["user_id"]))
        _record(conn, r["user_id"], ok, err)
        conn.commit()
        sent += 1 if ok else 0
    return sent
