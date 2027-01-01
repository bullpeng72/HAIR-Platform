"""Slack 양방향 결재(2027-01-01, 사용성 개선 제안 — "메신저 안에서 바로 승인" 한계 해소).

지금까지 결재 알림(`integrations.py`)은 Slack에 문자만 보내, 결재자가 다시 HAIR 화면을 열어야
했다. 이 모듈은 결재 대기 알림에 Slack 인터랙티브 버튼(승인/반려)을 함께 보내고, 버튼을 누르면
Slack이 호출하는 콜백에서 그 결정을 기존 결재 API(`/api/approvals/{id}/decide`)로 그대로
넘긴다 — 결재 판단 로직(배정 확정·파이프라인 재개·수치 확인 등 300줄 넘는 분기)은 그 라우트
하나에만 있고 여기서는 다시 만들지 않는다. 승인자가 없거나(admin/manager 누구나) 수치 확인처럼
버튼 하나로 끝나지 않는 결재는 Slack에서 실패로 답하고 화면으로 안내한다.

보안:
1. **Slack 서명** — `X-Slack-Signature`/`X-Slack-Request-Timestamp`(Slack 앱의 Signing Secret으로
   admin이 등록해야 검증이 켜진다). 서명이 없거나 5분 넘게 지난 요청은 받지 않는다(재전송 방지).
2. **한 번만 쓰는 토큰** — 버튼 값에는 API 키나 세션이 아니라 무작위 문자열(`secrets.token_urlsafe`)만
   싣는다. 어느 결재를, 누구 자격으로 결정할 것인지는 서버의 `slack_action_tokens` 표에 미리 저장해
   두고, 버튼을 누른 순간 그 표에서 한 번만 찾아 지운다 — Slack 메시지 기록에 실제 자격 증명이
   남지 않고, 같은 버튼을 두 번 눌러도 두 번째는 "이미 처리됨"으로 끝난다.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time

TOKEN_TTL_SECONDS = 86400  # 결재는 하루 넘게 기다리기도 한다 — 세션 유휴 시간(12시간)과는 별개로 넉넉히 둔다.
MAX_SIGNATURE_AGE_SECONDS = 300  # Slack 권장(재전송 방지) — 5분 넘은 요청은 서명이 맞아도 버린다.


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS slack_action_tokens ("
        "token TEXT PRIMARY KEY, approval_id INTEGER NOT NULL, actor_id INTEGER NOT NULL, "
        "decision TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now')), "
        "expires_at TEXT NOT NULL)"
    )


def issue_token(conn: sqlite3.Connection, approval_id: int, actor_id: int, decision: str,
                ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    """`decision`은 "approved"·"rejected" 중 하나 — 버튼 하나가 토큰 하나에 결정까지 같이 묶인다."""
    if decision not in ("approved", "rejected"):
        raise ValueError(f"unsupported_decision:{decision}")
    token = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO slack_action_tokens (token, approval_id, actor_id, decision, expires_at) "
        "VALUES (?, ?, ?, ?, datetime('now', ?))",
        (token, approval_id, actor_id, decision, f"{int(ttl_seconds):+d} seconds"),
    )
    conn.commit()
    return token


def consume_token(conn: sqlite3.Connection, token: str) -> dict | None:
    """한 번만 — 찾으면 그 자리에서 지우고 돌려준다. 없거나 만료됐으면 None(이미 썼거나 버튼이 오래됨)."""
    row = conn.execute(
        "SELECT approval_id, actor_id, decision FROM slack_action_tokens "
        "WHERE token = ? AND expires_at > datetime('now')",
        (token,),
    ).fetchone()
    conn.execute("DELETE FROM slack_action_tokens WHERE token = ?", (token,))
    conn.commit()
    if row is None:
        return None
    return {"approval_id": row["approval_id"], "actor_id": row["actor_id"], "decision": row["decision"]}


def purge_expired(conn: sqlite3.Connection) -> int:
    """오래돼 아무도 안 누른 토큰 정리(2027-01-01) — 승인 대기가 쌓여도 표가 무한히 커지지 않게."""
    cur = conn.execute("DELETE FROM slack_action_tokens WHERE expires_at <= datetime('now')")
    conn.commit()
    return cur.rowcount


def verify_signature(signing_secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    """Slack 문서의 서명 검증 그대로 — `v0:{timestamp}:{raw body}`를 HMAC-SHA256으로. 타임스탬프가
    너무 오래됐으면(재전송) 서명이 맞아도 거부한다."""
    if not signing_secret or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if abs(time.time() - ts) > MAX_SIGNATURE_AGE_SECONDS:
        return False
    basestring = b"v0:" + timestamp.encode() + b":" + body
    expected = "v0=" + hmac.new(signing_secret.encode(), basestring, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def build_blocks(text: str, approve_token: str, reject_token: str) -> list[dict]:
    """Slack Block Kit — 결재 문구 한 줄 + 승인/반려 버튼. `value`에는 토큰만(위 보안 2번)."""
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {
            "type": "actions",
            "elements": [
                {"type": "button", "style": "primary", "text": {"type": "plain_text", "text": "승인"},
                 "action_id": "hair_approve", "value": approve_token},
                {"type": "button", "style": "danger", "text": {"type": "plain_text", "text": "반려"},
                 "action_id": "hair_reject", "value": reject_token},
            ],
        },
    ]
