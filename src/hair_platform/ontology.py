"""지식 문서를 저장할 때 자동으로 개념·관계를 뽑아 온톨로지(RDF 트리플)로
쌓는다(사용자 요청, 2026-12-20, "pdf, md, doc, html 등 외부 자료 및 hair
결과물을 지식으로 보낼 때 자동으로 온톨로지화해서 적용하는 기능").

**저장소 선택 — pyoxigraph(선택 설치 `ontology` — `pip install
"hair-platform[ontology]"`)**: "온톨로지"는 문자 그대로 클래스·개체·
관계로 이뤄진 그래프라 관계형 테이블보다 그래프/트리플 저장소가
자연스럽다. pyoxigraph를 고른 이유— ① `vector_backends.py`의
ChromaDB와 같은 철학으로 서버 없이 프로세스 안에서 여는 임베디드
저장소(디스크에 폴더 하나, SQLite 파일과 나란히 둠), ② Rust 구현이라
순수 Python RDF 라이브러리(rdflib)보다 빠르다, ③ SPARQL 1.1을 지원해
"이 개념이 무엇과 관계있는지" 같은 실제 온톨로지 질의가 된다. 선택
설치라 없으면 추출을 건너뛰고 문서 색인 자체는 그대로 성공한다 —
`vectordb`/`korean`과 같은 "없어도 기본 기능은 그대로" 계약.

**역할 분담** — SQLite `documents`/`knowledge_chunks`가 원본(텍스트·
출처·삭제)이고, 온톨로지 저장소는 "이 문서에서 어떤 개념이 나왔고
서로 어떻게 관계있는지"만 따로 보관한다. 두 저장소는 한 트랜잭션으로
묶이지 않는다(`vector_backends.py`와 같은 한계) — 그래서 문서가
지워지는 모든 경로(`documents.delete_document()`·
`knowledge_submissions._delete_document_rows()`·
`knowledge_freshness._remove_document()`)가 각자
`purge_document()`를 따로 불러 맞춘다(2026-12-20, 지식 라이프사이클
연동 — 아래 "지식 라이프사이클 연동" 참고).

**RAG를 대신하지 않고 보조한다(2026-12-20, 하이브리드 검색 연동)** —
실측(2026-12-20)으로 온톨로지 단독 검색이 원문과 다르게 쓴 질문을
구조적으로 못 찾는다는 걸 확인했다(의미 유사도가 없고 문자열 일치만
하므로). 그래서 `vectorstore.search()`는 이 모듈의 `concepts_matching_text()`·
`expand_document_ids()`로 찾은 문서의 청크 순위를 살짝 올릴 뿐, 이
밖의 청크를 걸러내지 않는다 — 벡터·키워드 검색이 여전히 주된 신호고
온톨로지는 동점을 깨는 세 번째 신호다.

**근거 없는 개념을 막는다** — `org_knowledge.suggest_answers()`의
`_quoted()`와 같은 원칙: LLM이 뽑은 개념 이름이 원문에 글자 그대로
없으면(공백·대소문자 무시) 버린다 — 지어낸 개념이 온톨로지에 섞이지
않게 한다. 관계도 두 쪽 개념이 모두 그렇게 근거를 통과했을 때만 남는다.

**실패해도 색인은 끝까지 성공한다** — LLM 호출 실패·JSON 파싱 실패·
pyoxigraph 미설치는 전부 `diagnostics.swallowed()`로 넘기고 빈 결과로
돌아간다(`brief_decompose_llm.suggest_decomposition()`과 같은 fail-safe
계약) — 온톨로지는 지식 색인에 더하는 기능이지 전제조건이 아니다.

**업로드 응답을 기다리게 하지 않는다(2026-12-20)** — `extract_and_store()`
자체는 동기 함수다. HTTP 업로드 라우트만 FastAPI `BackgroundTasks`로
이 호출(실측 — 문서당 LLM 호출 평균 55초)을 응답 뒤로 미룬다
(`documents._ingest()`의 `background_tasks` 인자). `job_queue`는 안
쓴다 — 그 큐는 `background_tasks`가 없으면 맨 스레드를 띄우는데,
`_ingest()`를 직접 부르는 다른 경로(`knowledge_submissions.
register_submission()`, 수십 개 테스트)는 `background_tasks` 없이
부르므로 그 스레드가 이미 닫힌 테스트 DB 연결과 경합했다. 그래서
`background_tasks`를 안 주면(대부분의 호출부) 그 자리에서 동기로
돈다 — 업로드 라우트만 미뤄진다."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from typing import Any
from urllib.parse import quote, unquote

from hair_platform import diagnostics

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)

_SYSTEM_PROMPT = (
    "당신은 지식 문서에서 개념과 관계를 뽑아 온톨로지를 만드는 보좌관입니다. "
    "주어진 [문서]를 읽고, 그 안에 있는 핵심 개념(조직·사람·제품·프로세스·정책·시스템 등)과 "
    "그 개념들 사이의 관계만 뽑으세요. 문서에 없는 지식을 짐작해서 더하지 마세요. "
    "개념 이름은 문서에 실제로 나온 표현을 글자 그대로 쓰세요(요약하거나 번역하지 않음). "
    "반드시 JSON 객체 하나만 출력하세요: "
    '{"concepts": [{"name": "...", "type": "조직|사람|제품|프로세스|정책|시스템|기타"}], '
    '"relations": [{"subject": "...", "predicate": "...", "object": "..."}]}. '
    "subject/object는 반드시 concepts에 넣은 이름과 똑같아야 합니다. "
    "너무 사소하거나 일반적인 낱말(예: \"회사\", \"문서\", \"사람\")은 넣지 마세요. "
    "찾을 게 없으면 빈 배열로 답하세요."
)

# 전체 문서가 아니라 앞부분만 보낸다 — 비용·응답 안정성(긴 입력일수록 나열형 추출은 누락·중복이 잦다는
# 것이 `org_knowledge.suggest_answers()`의 ANSWER_CHARS와 같은 경험칙).
_MAX_INPUT_CHARS = 6000
_MAX_CONCEPTS = 30
_MAX_RELATIONS = 30
_MAX_SEARCH_RESULTS = 20  # "온톨로지 확인" 검색창(2026-12-21, 사용자 요청) — 한 화면에 다 보일 만큼만
_MAX_GRAPH_NODES = 80  # 전체 그래프 화면(2026-12-29) — 이 이상은 원형 배치가 뭉개진다, 연결 많은 순으로 자름
_SNIPPET_WINDOW = 80  # 근거 문장(2026-12-29, 사용자 요청 "온톨로지 내용이 좀 더 의미 있는 설명이 되도록") —
# `content_find._snippet()`과 같은 길이 감각(찾은 글자 둘레 한 줄).
_MAX_DIST_ITEMS = 20  # 분포 막대 펼치기(2026-12-29, 사용자 지적 — "프로세스 3건이 어떤 내용인지 안 보임") —
# `_MAX_SEARCH_RESULTS`와 같은 감각, 한 화면에 다 보일 만큼만.

_NS = "urn:hair:"

_STORES: dict[str, Any] = {}  # 경로(또는 메모리 DB면 `memory:<id(conn)>`) → 열어 둔 Store, 재사용한다.
_STORES_LOCK = threading.Lock()  # `vector_backends._LOCK`과 같은 관례(2026-12-29) — 동시 요청 경쟁 방지.
# `/api/ontology/graph`를 추가(2026-12-29)하면서 같은 화면이 `/api/ontology/status`와 함께 병렬로 부르게
# 됐는데, FastAPI sync 라우트는 스레드풀에서 동시에 돈다 — 잠금 없이 "없으면 연다"만 하면 두 스레드가
# 동시에 `pyoxigraph.Store(path)`를 호출해 같은 파일을 두 번 열다가 "lock hold by current process"로
# 실패한다(실측). 저장소가 비어 보이는 게 아니라 그 요청만 조용히 빈 결과로 넘어가(diagnostics.swallowed)
# 눈치채기 어렵다.


def _flat(x: str) -> str:
    return re.sub(r"\s+", "", x).lower()


def _grounded(name: str, text: str) -> bool:
    """뽑은 개념 이름이 원문에 실제로 있나(공백·대소문자 무시) — 지어낸 개념을 거른다."""
    n = _flat(name)
    return len(n) >= 1 and n in _flat(text)


def _snippet(name: str, text: str) -> str:
    """이 개념이 "왜" 뽑혔는지 — 원문에서 그 이름이 나온 자리 둘레 한 줄(2026-12-29, 사용자 요청 "온톨로지
    내용이 좀 더 의미 있는 설명이 되도록"). `content_find._snippet()`과 같은 모양(줄바꿈·연속 공백은 한 칸,
    잘렸으면 "…"). `_grounded()`는 공백을 전부 지우고 비교하지만, 여기는 사람이 읽을 자리를 찾아야 하므로
    낱말 사이에 공백이 늘어나도 맞게(`\\s+`) 정규식으로 찾는다 — 이름 글자 자체는 추출 프롬프트가 "원문
    그대로"를 요구하므로 정규식 특수문자로 깨지지 않게 토큰 단위로 이스케이프한다."""
    flat = re.sub(r"\s+", " ", text).strip()
    tokens = [t for t in name.split() if t]
    if not tokens:
        return ""
    try:
        pattern = re.compile(r"\s+".join(re.escape(t) for t in tokens), re.IGNORECASE)
    except re.error:
        return ""
    m = pattern.search(flat)
    if not m:
        return flat[:_SNIPPET_WINDOW]
    start = max(0, m.start() - 25)
    end = min(len(flat), m.start() + _SNIPPET_WINDOW)
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


def _db_path(conn: sqlite3.Connection) -> str:
    """연결된 메인 DB 파일 경로(메모리 DB면 빈 문자열) — `vector_backends._db_path()`와 같다."""
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row[1] == "main":
            return row[2] or ""
    return ""


def ontology_dir(conn: sqlite3.Connection) -> str | None:
    """온톨로지 저장 폴더 — `HAIR_ONTOLOGY_DIR`, 없으면 `<db 파일>-ontology`. 메모리 DB면 None(그때그때 메모리에만)."""
    explicit = os.environ.get("HAIR_ONTOLOGY_DIR")
    if explicit:
        return explicit
    path = _db_path(conn)
    return f"{path}-ontology" if path else None


def _available() -> bool:
    try:
        import pyoxigraph  # noqa: F401
    except Exception as exc:  # noqa: BLE001 — 선택 설치, 없으면 그냥 끈다
        diagnostics.swallowed("ontology._available", exc)
        return False
    return True


def _open(conn: sqlite3.Connection):
    """캐시해서 연다(`vector_backends._CLIENTS`와 같은 관례) — 메모리 DB(`ontology_dir()`가 None)는
    열 때마다 새 저장소를 만들면 방금 쓴 것도 못 읽으므로, 그 `conn` 객체 단위로 캐시 키를 둔다
    (같은 `:memory:` 연결 안에서는 같은 저장소를 쓰고, 다른 테스트·다른 연결끼리는 섞이지 않는다)."""
    path = ontology_dir(conn)
    key = path or f"memory:{id(conn)}"
    with _STORES_LOCK:
        store = _STORES.get(key)
        if store is None:
            import pyoxigraph

            store = _STORES[key] = pyoxigraph.Store(path)
        return store


def _node(name: str, kind: str = "concept") -> object:
    import pyoxigraph

    return pyoxigraph.NamedNode(f"{_NS}{kind}/{quote(name, safe='')}")


def _parse(raw: str) -> dict:
    match = _JSON_BLOCK_RE.search(raw or "")
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def extract_and_store(conn: sqlite3.Connection, document_id: int, text: str) -> int:
    """문서 텍스트에서 개념·관계를 뽑아 온톨로지 저장소에 쌓는다(AI 호출 1번, 비용 발생).
    저장한(근거를 통과한) 개념 수를 반환한다 — 실패·미설치·찾은 게 없으면 0.
    절대 예외를 올리지 않는다: 문서 색인 자체를 막지 않기 위해서다."""
    if not text.strip() or not _available():
        return 0
    try:
        from hair_platform import llm
        import pyoxigraph as ox

        provider, model = llm.resolve_provider_and_model(None, None, conn=conn)
        raw = llm.call_llm(provider, model, _SYSTEM_PROMPT, f"[문서]\n{text[:_MAX_INPUT_CHARS]}")
        data = _parse(raw)
        concepts = [c for c in data.get("concepts", []) if isinstance(c, dict)][:_MAX_CONCEPTS]
        relations = [r for r in data.get("relations", []) if isinstance(r, dict)][:_MAX_RELATIONS]

        grounded: dict[str, str] = {}
        for c in concepts:
            name = str(c.get("name") or "").strip()
            if name and name not in grounded and _grounded(name, text):
                grounded[name] = (str(c.get("type") or "기타").strip() or "기타")
        if not grounded:
            return 0

        store = _open(conn)
        doc_node = ox.NamedNode(f"{_NS}document/{document_id}")
        for name, ctype in grounded.items():
            cn = _node(name)
            store.add(ox.Quad(cn, ox.NamedNode(f"{_NS}label"), ox.Literal(name)))
            store.add(ox.Quad(cn, ox.NamedNode(f"{_NS}type"), ox.Literal(ctype)))
            store.add(ox.Quad(cn, ox.NamedNode(f"{_NS}mentionedInDocument"), doc_node))
            # 근거 문장(2026-12-29) — 문서별로 다를 수 있어(같은 개념이 다른 문서에서 다른 문맥으로 등장)
            # predicate 자체에 document_id를 넣는다. `relation/<predicate>`가 관계 종류를 predicate에
            # 담는 것과 같은 요령.
            snippet = _snippet(name, text)
            if snippet:
                store.add(ox.Quad(cn, ox.NamedNode(f"{_NS}snippetInDocument/{document_id}"), ox.Literal(snippet)))
        for r in relations:
            subj, pred, obj = (str(r.get(k) or "").strip() for k in ("subject", "predicate", "object"))
            if subj in grounded and obj in grounded and pred:
                store.add(ox.Quad(_node(subj), ox.NamedNode(f"{_NS}relation/{quote(pred, safe='')}"),
                                   _node(obj)))
        store.flush()
        return len(grounded)
    except Exception as exc:  # noqa: BLE001 — 온톨로지는 더하는 기능, 색인을 막지 않는다
        diagnostics.swallowed("ontology.extract_and_store", exc)
        return 0


def concepts_for_document(conn: sqlite3.Connection, document_id: int) -> list[dict]:
    """그 문서에서 뽑힌 개념들 — [{"name", "type"}]. 저장소가 없거나·비어 있으면 빈 리스트."""
    if not _available():
        return []
    try:
        store = _open(conn)
        rows = store.query(
            "SELECT ?name ?type WHERE { "
            f"?c <{_NS}mentionedInDocument> <{_NS}document/{document_id}> . "
            f"?c <{_NS}label> ?name . "
            f"?c <{_NS}type> ?type . }}"
        )
        return [{"name": row["name"].value, "type": row["type"].value} for row in rows]
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.concepts_for_document", exc)
        return []


def related_concepts(conn: sqlite3.Connection, name: str) -> list[dict]:
    """그 개념과 직접 관계로 이어진 다른 개념들 — [{"name", "predicate", "snippet"}].
    질의(검색어)에 걸린 개념에서 한 단계 넓혀 관련 지식을 찾을 때 쓴다."""
    if not _available():
        return []
    try:
        store = _open(conn)
        cn_iri = f"{_NS}concept/{quote(name, safe='')}"
        rows = store.query(
            "SELECT ?pred ?other WHERE { "
            f"{{ <{cn_iri}> ?pred ?other . FILTER(STRSTARTS(STR(?pred), \"{_NS}relation/\")) }} "
            "UNION "
            f"{{ ?other ?pred <{cn_iri}> . FILTER(STRSTARTS(STR(?pred), \"{_NS}relation/\")) }} }}"
        )
        out = []
        for row in rows:
            other_label = _label_of(store, row["other"])
            if other_label:
                predicate = unquote(str(row["pred"].value).rsplit("/", 1)[-1])
                out.append({"name": other_label, "predicate": predicate, "snippet": _snippet_for_concept(store, other_label)})
        return out
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.related_concepts", exc)
        return []


def _label_of(store, node) -> str | None:
    import pyoxigraph as ox

    if not isinstance(node, ox.NamedNode):
        return None
    rows = list(store.query(f"SELECT ?name WHERE {{ <{node.value}> <{_NS}label> ?name }}"))
    return rows[0]["name"].value if rows else None


def _snippet_for_concept(store, name: str) -> str | None:
    """그 개념의 근거 문장 한 개(2026-12-29) — 여러 문서에서 나왔으면 아무 문서나 하나(대표 설명 용도라
    어느 문서인지는 중요하지 않다). `search_concepts()`·`related_concepts()`·`full_graph()`가 같이 쓴다."""
    rows = store.query(
        "SELECT ?snippet WHERE { "
        f'<{_NS}concept/{quote(name, safe="")}> ?p ?snippet . FILTER(STRSTARTS(STR(?p), "{_NS}snippetInDocument/")) }} LIMIT 1'
    )
    for row in rows:
        return row["snippet"].value
    return None


# ---------------------------------------------------------------- 질의 쪽 연동(2026-12-20, 하이브리드 검색 —
# RAG를 대신하지 않고 보조 신호로만 쓴다: `vectorstore.search()`가 이 함수들로 얻은 문서 집합에 속한 청크의
# 순위를 조금 올릴 뿐, 이 집합 밖의 청크를 걸러내지 않는다 — 실측(2026-12-20)으로 온톨로지 추출이 실제
# 질문의 상당수를 놓치는 걸 확인했으므로, 걸러내는 쪽(hard filter)은 정답을 지울 위험이 더 크다.


def concepts_matching_text(conn: sqlite3.Connection, text: str) -> list[str]:
    """저장된 개념 중 이 텍스트(검색어)에 실제로 등장하는 것만 — 임베딩 없이 문자열만 본다(질의 때는
    속도가 중요해 LLM을 다시 부르지 않는다). `_grounded()`와 같은 방향(이름이 텍스트 안에 있는지)이라
    색인 때 쓴 근거 검증과 대칭이다."""
    if not text.strip() or not _available():
        return []
    try:
        store = _open(conn)
        rows = store.query(f"SELECT DISTINCT ?name WHERE {{ ?c <{_NS}label> ?name }}")
        return [row["name"].value for row in rows if _grounded(row["name"].value, text)]
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.concepts_matching_text", exc)
        return []


def _documents_for_concept(store, name: str) -> set[int]:
    rows = store.query(
        "SELECT ?doc WHERE { "
        f"<{_NS}concept/{quote(name, safe='')}> <{_NS}mentionedInDocument> ?doc . }}"
    )
    out = set()
    for row in rows:
        try:
            out.add(int(str(row["doc"].value).rsplit("/", 1)[-1]))
        except ValueError:
            continue
    return out


def expand_document_ids(conn: sqlite3.Connection, names: list[str], *, hops: int = 1) -> set[int]:
    """질의에서 걸린 개념들 + 그와 한 단계 관계로 이어진 개념들이 나온 문서 id 전부. 검색 결과를 걸러내는
    용도가 아니라, `vectorstore.search()`가 그 문서의 청크 순위를 살짝 올리는 보조 신호로만 쓴다."""
    if not names or not _available():
        return set()
    try:
        store = _open(conn)
        seen_names = set(names)
        frontier = set(names)
        for _ in range(max(hops, 0)):
            next_frontier = set()
            for name in frontier:
                for rel in related_concepts(conn, name):
                    if rel["name"] not in seen_names:
                        next_frontier.add(rel["name"])
                        seen_names.add(rel["name"])
            frontier = next_frontier
            if not frontier:
                break
        doc_ids: set[int] = set()
        for name in seen_names:
            doc_ids |= _documents_for_concept(store, name)
        return doc_ids
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.expand_document_ids", exc)
        return set()


# ---------------------------------------------------------------- "온톨로지 확인"(2026-12-21, 사용자 요청) — 이
# 모듈은 지금까지 API도 화면도 없어, 선택 설치(`pyoxigraph`)가 조용히 빠져 있어도 아무도 몰랐다. 아래 둘은
# 전부 읽기만 한다(LLM 호출 없음) — "지식 베이스" 탭의 확인 카드가 쓴다.


def stats(conn: sqlite3.Connection) -> dict:
    """설치 여부·개념 수·관계 수·추출된 문서 수 — SPARQL COUNT만 쓰고 LLM은 안 부른다."""
    if not _available():
        return {"available": False, "concept_count": 0, "relation_count": 0, "document_count": 0}
    try:
        store = _open(conn)

        def _count(sparql: str) -> int:
            rows = list(store.query(sparql))
            return int(rows[0]["n"].value) if rows else 0

        concept_count = _count(f"SELECT (COUNT(DISTINCT ?c) AS ?n) WHERE {{ ?c <{_NS}label> ?l }}")
        relation_count = _count(
            f'SELECT (COUNT(*) AS ?n) WHERE {{ ?s ?p ?o . FILTER(STRSTARTS(STR(?p), "{_NS}relation/")) }}'
        )
        document_count = _count(
            f"SELECT (COUNT(DISTINCT ?d) AS ?n) WHERE {{ ?c <{_NS}mentionedInDocument> ?d }}"
        )
        return {"available": True, "concept_count": concept_count, "relation_count": relation_count,
                "document_count": document_count}
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.stats", exc)
        return {"available": True, "concept_count": 0, "relation_count": 0, "document_count": 0}


def distribution(conn: sqlite3.Connection) -> dict:
    """타입별 개념 수·predicate별 관계 수(2026-12-29, "찾기 방법 이외의 시각화" 제안 2번) — `full_graph()`는
    화면이 뭉개지지 않게 연결 많은 상위 `_MAX_GRAPH_NODES`개만 그리지만, "어떤 종류가 많은가"는 잘라낸
    나머지까지 다 세어야 맞다. 막대만 보면 "프로세스 3건"이 정확히 뭔지 알 수 없다는 지적(2026-12-29,
    사용자 지적)에 따라 COUNT만 세던 걸 바꿔, 버킷마다 실제 멤버 이름(개념 타입)·관계(주어-목적어)까지
    `_MAX_DIST_ITEMS`개까지 같이 돌려준다 — "숫자로 보기"가 막대 옆 숫자를 그대로 반복하던 중복도 없앤다.
    [{"label","count","items","truncated"}] 두 벌 — 많은 순. `items`는 types는 이름 리스트, predicates는
    [{"source","target"}] 리스트."""
    if not _available():
        return {"types": [], "predicates": []}
    try:
        store = _open(conn)
        type_members: dict[str, list[str]] = {}
        for row in store.query(f"SELECT ?name ?type WHERE {{ ?c <{_NS}label> ?name . ?c <{_NS}type> ?type . }}"):
            type_members.setdefault(row["type"].value, []).append(row["name"].value)
        types = []
        for t, names in type_members.items():
            names = sorted(names)
            types.append({"label": t, "count": len(names), "items": names[:_MAX_DIST_ITEMS],
                          "truncated": len(names) > _MAX_DIST_ITEMS})

        predicate_members: dict[str, list[dict]] = {}
        for row in store.query(
            f'SELECT ?s ?p ?o WHERE {{ ?s ?p ?o . FILTER(STRSTARTS(STR(?p), "{_NS}relation/")) }}'
        ):
            s_label, o_label = _label_of(store, row["s"]), _label_of(store, row["o"])
            if s_label and o_label:
                pred = unquote(str(row["p"].value).rsplit("/", 1)[-1])
                predicate_members.setdefault(pred, []).append({"source": s_label, "target": o_label})
        predicates = []
        for p, items in predicate_members.items():
            predicates.append({"label": p, "count": len(items), "items": items[:_MAX_DIST_ITEMS],
                               "truncated": len(items) > _MAX_DIST_ITEMS})

        types.sort(key=lambda r: r["count"], reverse=True)
        predicates.sort(key=lambda r: r["count"], reverse=True)
        return {"types": types, "predicates": predicates}
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.distribution", exc)
        return {"types": [], "predicates": []}


def search_concepts(conn: sqlite3.Connection, query: str) -> list[dict]:
    """개념 **이름**에 이 글자가 든 것들을 찾는다 — 확인 화면 검색창용("이 글자가 든 개념이 있나"). 질의
    확장용 `concepts_matching_text()`(반대 방향 — "이 텍스트 안에 어떤 개념이 있나")와 헷갈리지 말 것.
    [{"name", "type", "document_ids", "snippet"}], 많아도 `_MAX_SEARCH_RESULTS`개까지."""
    if not query.strip() or not _available():
        return []
    try:
        store = _open(conn)
        rows = store.query(f"SELECT DISTINCT ?name ?type WHERE {{ ?c <{_NS}label> ?name . ?c <{_NS}type> ?type . }}")
        q = _flat(query)
        out = []
        for row in rows:
            name = row["name"].value
            if q in _flat(name):
                out.append({
                    "name": name,
                    "type": row["type"].value,
                    "document_ids": sorted(_documents_for_concept(store, name)),
                    "snippet": _snippet_for_concept(store, name),
                })
        return out[:_MAX_SEARCH_RESULTS]
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.search_concepts", exc)
        return []


def full_graph(conn: sqlite3.Connection) -> dict:
    """전체 개념·관계를 한 번에 — "찾기"(이름을 알아야 함) 대신 그래프 전체를 그리는 화면용(2026-12-29,
    "찾기 방법 이외의 시각화" 제안 1번). [{"nodes": [{"name","type","degree","snippet"}], "edges": [{"source","target","predicate"}]}].
    연결이 가장 많은 `_MAX_GRAPH_NODES`개로 자른다 — 문서가 쌓일수록 개념이 수백 건으로 늘 수 있는데, 다
    그리면 화면이 뭉개지고 뭘 봐야 할지도 안 보인다. 잘려 나간 개념은 그대로 "이름으로 찾기"로 찾는다."""
    if not _available():
        return {"nodes": [], "edges": [], "truncated": False}
    try:
        store = _open(conn)
        types = {row["name"].value: row["type"].value for row in
                 store.query(f"SELECT ?name ?type WHERE {{ ?c <{_NS}label> ?name . ?c <{_NS}type> ?type . }}")}
        edges = []
        for row in store.query(
            f'SELECT ?s ?p ?o WHERE {{ ?s ?p ?o . FILTER(STRSTARTS(STR(?p), "{_NS}relation/")) }}'
        ):
            s_label, o_label = _label_of(store, row["s"]), _label_of(store, row["o"])
            if s_label and o_label:
                predicate = unquote(str(row["p"].value).rsplit("/", 1)[-1])
                edges.append({"source": s_label, "target": o_label, "predicate": predicate})
        degree: dict[str, int] = dict.fromkeys(types, 0)
        for e in edges:
            degree[e["source"]] = degree.get(e["source"], 0) + 1
            degree[e["target"]] = degree.get(e["target"], 0) + 1
        names = list(types)
        truncated = len(names) > _MAX_GRAPH_NODES
        if truncated:
            names = sorted(names, key=lambda n: degree.get(n, 0), reverse=True)[:_MAX_GRAPH_NODES]
        kept = set(names)
        # 잘려 나간 이름은 조회하지 않는다 — 어차피 화면에 안 그려진다.
        nodes = [{"name": n, "type": types[n], "degree": degree.get(n, 0), "snippet": _snippet_for_concept(store, n)}
                 for n in names]
        edges = [e for e in edges if e["source"] in kept and e["target"] in kept]
        return {"nodes": nodes, "edges": edges, "truncated": truncated}
    except Exception as exc:  # noqa: BLE001
        diagnostics.swallowed("ontology.full_graph", exc)
        return {"nodes": [], "edges": [], "truncated": False}


# ---------------------------------------------------------------- 지식 라이프사이클 연동(2026-12-20) — 문서가
# 지워지면(수동 삭제·보존기한 만료·제출자 퇴사 정책) 온톨로지 쪽 흔적도 같이 정리한다. 모듈 docstring에서
# "지금은 같이 지우지 않는다"고 적어 뒀던 그 간격을 메운다. 한 문서만 보던 개념(다른 문서에 안 남아 있는)은
# label·type과, 그 개념이 걸린 관계까지 통째로 지운다 — 근거 없는 개념이 고아로 남아 있으면 다음 질의의
# `concepts_matching_text()`에 계속 잡히기 때문이다. 두 문서 이상이 같이 쓰던 개념은 살아 있는 쪽에 그대로 남는다.


def reset_all(conn: sqlite3.Connection) -> None:
    """온톨로지 저장소를 통째로 비운다 — 공장 초기화(`data_admin.reset_to_factory_state()`)에서
    `vector_backends.get_backend(conn).reset(conn)`과 나란히 부른다. 실패해도 예외를 올리지 않는다."""
    if not _available():
        return
    try:
        store = _open(conn)
        store.clear()
        store.flush()
    except Exception as exc:  # noqa: BLE001 — 초기화 자체를 막지 않는다
        diagnostics.swallowed("ontology.reset_all", exc)


def purge_document(conn: sqlite3.Connection, document_id: int) -> None:
    """문서가 지워질 때 호출한다(`documents.delete_document()`·`knowledge_submissions._delete_document_rows()`·
    `knowledge_freshness._remove_document()`에서). 실패해도 예외를 올리지 않는다 — 문서 삭제 자체를 막으면
    안 되므로(색인 때와 같은 fail-safe 계약)."""
    if not _available():
        return
    try:
        store = _open(conn)
        import pyoxigraph as ox

        doc_node = ox.NamedNode(f"{_NS}document/{document_id}")
        mentioned = ox.NamedNode(f"{_NS}mentionedInDocument")
        concepts = [q.subject for q in store.quads_for_pattern(None, mentioned, doc_node)]
        for cn in concepts:
            store.remove(ox.Quad(cn, mentioned, doc_node))
        for cn in concepts:
            if list(store.quads_for_pattern(cn, mentioned, None)):
                continue  # 다른 문서가 아직 이 개념을 쓴다 — 개념 자체는 남긴다
            for q in list(store.quads_for_pattern(cn, None, None)) + list(store.quads_for_pattern(None, None, cn)):
                store.remove(q)
        store.flush()
    except Exception as exc:  # noqa: BLE001 — 문서 삭제를 막지 않는다
        diagnostics.swallowed("ontology.purge_document", exc)
