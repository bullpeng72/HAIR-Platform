"""낱말 검색(2026-12-10, 파이프라인 품질 3차) — 지식 베이스의 벡터 검색과 함께 쓴다(`vectorstore.search`).

임베딩은 뜻이 비슷한 글을 찾지만 제품 이름·고유한 말을 자주 놓친다. 한국어는 조사가 붙어("사내망에서만") 낱말 그대로는 안 맞으므로
두 글자씩 잘라(사내·내망) SQLite FTS5(BM25)로 찾는다. AI·네트워크를 쓰지 않는다.

색인은 **메모리에만** 둔다 — 검색은 남의 트랜잭션 안에서도 불려서, 운영 DB에 쓰고 확정하면 남의 변경까지 확정해 버린다.
DB 파일마다 하나씩 두고 검색할 때 바뀐 조각만 맞춘다."""

from __future__ import annotations

import re
import sqlite3
import threading

_LOCK = threading.Lock()
_INDEXES: dict[str, tuple[sqlite3.Connection, dict[int, int]]] = {}  # DB 파일 → (색인, {조각 id: 글자 수})
_MAX_QUERY_TOKENS = 80


def tokens(text: str) -> list[str]:
    """낱말 조각 — 한글은 두 글자씩, 영문·숫자는 낱말째. "H.AI.R"처럼 점·붙임표로 이은 말은 붙인 꼴(hair)도."""
    out: list[str] = []
    low = (text or "").lower()
    for w in re.findall(r"[가-힣]+|[a-z0-9]+", low):
        if "가" <= w[0] <= "힣":
            out.extend([w[i:i + 2] for i in range(len(w) - 1)] or [w])
        else:
            out.append(w)
    out.extend(re.sub(r"[.\-]", "", w) for w in re.findall(r"[a-z0-9]+(?:[.\-][a-z0-9]+)+", low))
    return out


def _path(conn: sqlite3.Connection) -> str:
    return next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "") or ""


def _new() -> tuple[sqlite3.Connection, dict[int, int]]:
    index = sqlite3.connect(":memory:", check_same_thread=False)
    index.execute("CREATE VIRTUAL TABLE f USING fts5(g)")
    return index, {}


def _synced(conn: sqlite3.Connection) -> sqlite3.Connection:
    path = _path(conn)
    index, known = (_INDEXES.get(path) if path else None) or _new()
    now = {r[0]: r[1] for r in conn.execute("SELECT id, LENGTH(text) FROM knowledge_chunks")}
    if any(now.get(i) != n for i, n in known.items()):  # 지워지거나 바뀐 조각이 있으면 새로 만든다(드물다)
        index.close()
        index, known = _new()
    fresh = [i for i in now if i not in known]
    for start in range(0, len(fresh), 500):
        batch = fresh[start:start + 500]
        rows = conn.execute(f"SELECT id, text FROM knowledge_chunks WHERE id IN ({','.join('?' * len(batch))})", batch).fetchall()
        index.executemany("INSERT INTO f (rowid, g) VALUES (?, ?)", [(r[0], " ".join(tokens(r[1]))) for r in rows])
        known.update({r[0]: now[r[0]] for r in rows})
    if path:
        _INDEXES[path] = (index, known)
    return index


def chunk_ids(conn: sqlite3.Connection, query: str, limit: int = 50) -> list[int]:
    """`query`의 낱말과 잘 맞는 지식 조각 id — 잘 맞는 순서."""
    words = list(dict.fromkeys(tokens(query)))[:_MAX_QUERY_TOKENS]
    if not words:
        return []
    with _LOCK:
        index = _synced(conn)
        return [r[0] for r in index.execute("SELECT rowid FROM f WHERE f MATCH ? ORDER BY bm25(f) LIMIT ?",
                                            (" OR ".join(f'"{w}"' for w in words), limit))]


def overlap(query: str, text: str) -> float:
    """`query`의 낱말 조각 중 `text`에 있는 비율."""
    want = set(tokens(query))
    return len(want & set(tokens(text))) / len(want) if want else 0.0
