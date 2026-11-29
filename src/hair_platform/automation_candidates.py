"""자동화 후보 — 자주 반복되는 일을 찾아 파이프라인으로 바꾸자고 제안한다(2026-11-29, AI Native 프로세스 혁신 분석 Phase A — 2번).

지금까지 파이프라인은 누군가 설계해야만 생겼다. 사람들이 대화나 업무 요청으로 같은 종류의 일을 몇 번이고 맡겨도 "이건
프로세스로 만들자"는 신호가 없었다 — AI Native 전환은 반복되는 일을 찾는 데서 시작한다.

- 대상: 최근 90일의 **업무 요청**(briefs — 파이프라인으로 실행되지 않은 것)과 **대화의 첫 요청**(파이프라인을 시작하지 않은 대화).
- 묶기: 글자 2개 단위(bigram)의 겹침(Jaccard)으로 비슷한 요청끼리 — 모델을 부르지 않는다(비용 없음, 결과가 늘 같다).
- 후보: 3건 이상이고 요청한 사람이 2명 이상인 묶음(또는 5건 이상). 몇 번·몇 명·최근·기록된 작업 시간·AI 사용(토큰).
- 개인정보: 예시 글은 **업무 요청**에서만 보여 준다(admin·manager가 이미 보는 것). 대화 요청은 건수에만 들어가고 글은 보이지
  않는다 — 묶음 이름은 여러 요청에 공통으로 나온 낱말로 만든다.
- "자동화 안 함"을 누르면 그 묶음의 요청들을 다시 후보로 세지 않는다(같은 종류의 새 요청이 쌓이면 다시 나온다).
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter

WINDOW_DAYS = 90
MIN_SIZE = 3
MIN_SIZE_ONE_PERSON = 5
SIMILARITY = 0.3
MAX_ITEMS = 1500
_PARTICLES = ("에서", "으로", "에게", "까지", "부터", "처럼", "이랑", "하고", "을", "를", "이", "가", "은", "는", "에", "의", "로",
              "와", "과", "도", "만", "랑")
_STOP = {"해주세요", "해줘", "부탁드립니다", "주세요", "좀", "그리고", "관련", "대한", "있는", "하는", "합니다", "정리해", "작성해",
         "해서", "위해", "통해", "이번", "다음", "오늘", "내일"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS automation_candidate_dismissals (
    item_kind TEXT NOT NULL CHECK (item_kind IN ('brief', 'conversation')),
    item_id INTEGER NOT NULL,
    dismissed_by INTEGER NOT NULL,
    dismissed_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (item_kind, item_id)
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # 업무 요청 시각(2026-11-29) — `briefs`에는 언제 들어왔는지 기록이 없었다(최근 요청만 세려면 필요하다). SQLite는 기존 표에
    # `DEFAULT (datetime('now'))` 열을 더할 수 없어, 열을 더하고 넣을 때 트리거로 채운다(요청을 만드는 여섯 곳 모두에 적용).
    # 예전 요청은 그 할 일의 첫 결과물 시각으로 채우고, 그것도 없으면 비워 둔다(시각을 모르는 요청은 최근으로 친다).
    cols = {r[1] for r in conn.execute("PRAGMA table_info(briefs)")}
    if "created_at" not in cols:
        conn.execute("ALTER TABLE briefs ADD COLUMN created_at TEXT")
        conn.execute("UPDATE briefs SET created_at = (SELECT MIN(d.created_at) FROM tasks t JOIN deliverables d ON d.task_id = t.id "
                     "WHERE t.brief_id = briefs.id) WHERE created_at IS NULL")
    conn.execute("CREATE TRIGGER IF NOT EXISTS briefs_created_at AFTER INSERT ON briefs WHEN NEW.created_at IS NULL "
                 "BEGIN UPDATE briefs SET created_at = datetime('now') WHERE id = NEW.id; END")


def _normalize(text: str) -> str:
    text = re.sub(r"@\S+", " ", text or "")  # @멘션
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\d+", " ", text)  # 숫자는 요청마다 다르다
    return re.sub(r"[^\w가-힣]+", " ", text).lower().strip()


def _bigrams(text: str) -> frozenset[str]:
    compact = text.replace(" ", "")[:300]
    return frozenset(compact[i:i + 2] for i in range(len(compact) - 1))


def _words(text: str) -> list[str]:
    out = []
    for w in text.split():
        for p in _PARTICLES:
            if len(w) > len(p) + 1 and w.endswith(p):
                w = w[: -len(p)]
                break
        if len(w) >= 2 and w not in _STOP:
            out.append(w)
    return out


def _items(conn: sqlite3.Connection) -> list[dict]:
    window = f"-{WINDOW_DAYS} days"
    dismissed = {(r[0], r[1]) for r in conn.execute("SELECT item_kind, item_id FROM automation_candidate_dismissals")}
    items: list[dict] = []
    for r in conn.execute(
            "SELECT b.id, b.submitted_by, b.raw_text, b.created_at FROM briefs b "
            "WHERE (b.created_at IS NULL OR b.created_at >= datetime('now', ?)) "
            "AND NOT EXISTS (SELECT 1 FROM tasks t JOIN pipeline_runs r ON r.task_id = t.id WHERE t.brief_id = b.id) "
            "ORDER BY b.id DESC LIMIT ?", (window, MAX_ITEMS)):
        if ("brief", r["id"]) not in dismissed:
            items.append({"kind": "brief", "id": r["id"], "user_id": r["submitted_by"], "text": r["raw_text"] or "",
                          "created_at": r["created_at"]})
    for r in conn.execute(
            "SELECT m.conversation_id AS id, m.author_id AS user_id, m.content AS text, m.created_at FROM conversation_messages m "
            "WHERE m.author_type = 'human' AND m.created_at >= datetime('now', ?) "
            "AND m.id = (SELECT MIN(m2.id) FROM conversation_messages m2 WHERE m2.conversation_id = m.conversation_id "
            "AND m2.author_type = 'human') "
            "AND NOT EXISTS (SELECT 1 FROM pipeline_runs r WHERE r.source_conversation_id = m.conversation_id) "
            "ORDER BY m.id DESC LIMIT ?", (window, MAX_ITEMS)):
        if ("conversation", r["id"]) not in dismissed:
            items.append({"kind": "conversation", "id": r["id"], "user_id": r["user_id"], "text": r["text"] or "",
                          "created_at": r["created_at"]})
    for it in items:
        norm = _normalize(it["text"])
        it["norm"], it["grams"] = norm, _bigrams(norm)
    return [it for it in items if len(it["grams"]) >= 6]  # 너무 짧은 요청("ㅇㅋ", "고마워")은 뺀다


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _cluster(items: list[dict]) -> list[list[dict]]:
    """오래된 요청부터 — 가장 비슷한 묶음(그 묶음 앞쪽 10건과의 평균 겹침)에 넣고, 기준 미만이면 새 묶음."""
    clusters: list[list[dict]] = []
    for it in sorted(items, key=lambda x: x["created_at"] or ""):
        best, best_score = None, 0.0
        for c in clusters:
            sample = c[:10]
            score = sum(_jaccard(it["grams"], m["grams"]) for m in sample) / len(sample)
            if score > best_score:
                best, best_score = c, score
        if best is not None and best_score >= SIMILARITY:
            best.append(it)
        else:
            clusters.append([it])
    return clusters


def candidates(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    """자동화 후보(건수 많은 순)."""
    try:
        items = _items(conn)
    except sqlite3.OperationalError:
        return []
    out = []
    for c in _cluster(items):
        people = {m["user_id"] for m in c if m["user_id"] is not None}
        if len(c) < MIN_SIZE or (len(people) < 2 and len(c) < MIN_SIZE_ONE_PERSON):
            continue
        word_counts = Counter(w for m in c for w in set(_words(m["norm"])))
        keywords = [w for w, n in word_counts.most_common(6) if n >= max(2, len(c) // 3)][:4]
        briefs = [m for m in c if m["kind"] == "brief"]
        convs = [m for m in c if m["kind"] == "conversation"]
        examples = sorted(briefs, key=lambda m: -sum(_jaccard(m["grams"], o["grams"]) for o in c))[:3]
        hours = 0.0
        if briefs:
            marks = ",".join("?" * len(briefs))
            hours = conn.execute(
                f"SELECT COALESCE(SUM(e.hours), 0) FROM task_time_entries e JOIN tasks t ON t.id = e.task_id WHERE t.brief_id IN ({marks})",  # noqa: S608
                [m["id"] for m in briefs]).fetchone()[0] or 0.0
        tokens = 0
        if convs:
            marks = ",".join("?" * len(convs))
            tokens = conn.execute(
                f"SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM llm_usage WHERE conversation_id IN ({marks})",  # noqa: S608
                [m["id"] for m in convs]).fetchone()[0] or 0
        label = " · ".join(keywords) if keywords else (examples[0]["text"][:40] if examples else "비슷한 요청")
        out.append({
            "key": f"{c[0]['kind']}:{c[0]['id']}", "label": label, "keywords": keywords,
            "count": len(c), "briefs": len(briefs), "conversations": len(convs), "people": len(people),
            "first_at": min((m["created_at"] for m in c if m["created_at"]), default=None),
            "last_at": max((m["created_at"] for m in c if m["created_at"]), default=None),
            "hours_logged": round(float(hours), 1), "chat_tokens": int(tokens),
            "examples": [m["text"][:200] for m in examples],
            "items": [{"kind": m["kind"], "id": m["id"]} for m in c],
        })
    out.sort(key=lambda x: (-x["count"], -x["people"]))
    return out[:limit]


def draft_description(candidate: dict) -> str:
    """파이프라인 초안 기능(`pipeline_drafting`)에 넘길 설명 — 공통 낱말과 업무 요청 예시."""
    parts = [f"자주 반복되는 요청({candidate['count']}건, {candidate['people']}명)을 파이프라인으로 만든다."]
    if candidate["keywords"]:
        parts.append("공통 주제: " + ", ".join(candidate["keywords"]) + ".")
    for i, ex in enumerate(candidate["examples"], 1):
        parts.append(f"요청 예시 {i}: {ex}")
    return "\n".join(parts)


def dismiss(conn: sqlite3.Connection, actor_id: int, items: list[dict]) -> int:
    from hair_platform import audit

    n = 0
    for it in items[:500]:
        kind, item_id = str(it.get("kind")), it.get("id")
        if kind not in ("brief", "conversation") or not isinstance(item_id, int):
            continue
        cur = conn.execute("INSERT OR IGNORE INTO automation_candidate_dismissals (item_kind, item_id, dismissed_by) VALUES (?, ?, ?)",
                           (kind, item_id, actor_id))
        n += cur.rowcount
    audit.record(conn, actor_id, "automation_candidate_dismissed", "automation_candidate", None, after={"items": n})
    conn.commit()
    return n
