"""알림에서 바로 열기 링크(2026-12-01, AI Native Phase L — 1번).

메일·Slack/Teams 알림이 "HAIR 인박스에서 확인하세요"로 끝나, 결재 한 건을 보려면 HAIR를 열고 메뉴를 찾아 들어가야 했다(프로세스
성과의 가장 큰 병목이 결재 대기). `HAIR_PUBLIC_URL`(사람들이 브라우저로 여는 주소)을 정하면 알림마다 그 항목으로 바로 가는 링크를
붙인다 — `<주소>/#approval-12`. 화면이 주소의 `#` 뒤를 읽어 그 결재·할 일·대화를 연다(로그인 안 돼 있으면 로그인 뒤에).

링크에는 번호만 들어 있고 권한은 화면이 늘 하던 대로 본다 — 링크를 받은 사람이 볼 수 없는 항목이면 그 화면이 평소처럼 막는다.
주소를 정하지 않으면 링크를 붙이지 않는다(예전과 같다).
"""

from __future__ import annotations

import os
import re

ENV_KEY = "HAIR_PUBLIC_URL"
KINDS = frozenset({"approval", "task", "conversation", "brief", "tab"})
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def public_url() -> str | None:
    """`HAIR_PUBLIC_URL`을 정리해 돌려준다(끝의 `/` 제거). http(s)가 아니면 None — `hair check`가 경고한다."""
    raw = (os.environ.get(ENV_KEY) or "").strip().rstrip("/")
    if not raw or not re.match(r"^https?://[^\s/]+", raw):
        return None
    return raw


def link(kind: str, ident: str | int | None) -> str | None:
    """항목으로 바로 가는 주소. 주소를 안 정했거나 알 수 없는 종류·번호면 None."""
    base = public_url()
    if base is None or kind not in KINDS or ident is None or not _ID.match(str(ident)):
        return None
    return f"{base}/#{kind}-{ident}"


def suffix(kind: str, ident: str | int | None) -> str:
    """알림 문장 끝에 붙일 한 줄("\\n바로 열기: …") — 링크가 없으면 빈 문자열."""
    url = link(kind, ident)
    return f"\n바로 열기: {url}" if url else ""


def for_inbox_item(item: dict) -> str | None:
    """인박스 항목(personal_notify 메일)에서 가장 알맞은 링크."""
    t = item.get("type", "")
    if t == "approval_pending" and item.get("approval_id"):
        return link("approval", item["approval_id"])
    if item.get("task_id"):
        return link("task", item["task_id"])
    if t == "agent_change_worse":
        return link("tab", "agentpool")
    if t == "knowledge_review_due":
        return link("tab", "knowledgebase")
    if t == "knowledge_candidates":
        return link("tab", "inbox")
    if t in ("process_weekly", "experiment_ready", "process_review", "process_attention"):
        return link("tab", "processmetrics")
    return link("tab", "inbox")
