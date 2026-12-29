"""지식 문서 자동 온톨로지화(2026-12-20, 사용자 요청 "pdf, md, doc, html
등 외부 자료 및 hair 결과물을 지식으로 보낼 때 자동으로 온톨로지화해서
적용하는 기능을 추가해줘") — `documents._ingest()`가 색인 뒤
`ontology.extract_and_store()`를 호출하는 경로와, 근거 없는 개념을
거르는 로직, 실패해도 문서 색인 자체는 그대로 성공하는 fail-safe
계약을 검증한다.

실제 임베딩·LLM 호출은 다른 Phase 테스트와 같은 관례로 대체한다 —
`patch("hair_platform.vectorstore.embed_text", ...)`,
`patch("hair_platform.llm.call_llm", ...)`.

대부분의 테스트는 `background_tasks`를 안 넘긴다 — 그러면 `_ingest()`가
그 자리에서 동기로 추출하므로(예전과 같음) 결과를 바로 확인할 수 있다.
`background_tasks`를 넘기면(HTTP 업로드 라우트가 하는 것) 응답 뒤로
미뤄진다는 것만 `test_ingest_document_defers_ontology_when_background_tasks_given`
하나로 따로 검증한다(2026-12-20, "업로드 지연 없애줘")."""

from __future__ import annotations

import json
from unittest.mock import patch

from hair_platform import data_admin, documents, knowledge_freshness, ontology, vectorstore


def _admin_id(conn):
    return conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]


def _fake_embed(text, provider=None, model=None):
    return (provider or "openai", model or "text-embedding-3-small", [0.1, 0.2, 0.3])


_GROUNDED_JSON = """
{"concepts": [{"name": "HAIR-Platform", "type": "시스템"},
              {"name": "에이전트 거버넌스", "type": "프로세스"},
              {"name": "지어낸개념없음", "type": "기타"}],
 "relations": [{"subject": "HAIR-Platform", "predicate": "포함한다", "object": "에이전트 거버넌스"}]}
"""


def _ingest(conn, admin_id, filename, text, *, llm_return=None, llm_side_effect=None, ontology_available=True):
    """`documents.ingest_document()`를 동기로 부른다(`background_tasks` 없음 — 결과를 바로 확인)."""
    llm_kwargs = {"side_effect": llm_side_effect} if llm_side_effect is not None else {"return_value": llm_return}
    with (
        patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed),
        patch("hair_platform.llm.call_llm", **llm_kwargs),
        patch("hair_platform.ontology._available", return_value=ontology_available),
    ):
        return documents.ingest_document(conn, admin_id, filename, text.encode("utf-8"))


def test_ingest_document_extracts_grounded_concepts_only(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    text = "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."

    result = _ingest(conn, admin_id, "note.md", text, llm_return=_GROUNDED_JSON)

    # 원문에 글자 그대로 없는 "지어낸개념없음"은 버려지고, 둘만 남는다.
    assert result["concept_count"] == 2
    concepts = {c["name"]: c["type"] for c in ontology.concepts_for_document(conn, result["document_id"])}
    assert concepts == {"HAIR-Platform": "시스템", "에이전트 거버넌스": "프로세스"}

    related = ontology.related_concepts(conn, "HAIR-Platform")
    assert related == [{"name": "에이전트 거버넌스", "predicate": "포함한다", "snippet": text}]


def test_ingest_document_drops_relation_when_either_side_not_grounded(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    text = "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."
    raw = (
        '{"concepts": [{"name": "HAIR-Platform", "type": "시스템"}],'
        ' "relations": [{"subject": "HAIR-Platform", "predicate": "포함한다", "object": "없는개념"}]}'
    )

    result = _ingest(conn, admin_id, "note2.md", text, llm_return=raw)

    assert result["concept_count"] == 1
    assert ontology.related_concepts(conn, "HAIR-Platform") == []


def test_ingest_document_succeeds_even_if_llm_call_fails(client_and_conn):
    """온톨로지 추출이 실패해도(LLM 오류) 문서 색인 자체는 그대로 끝난다 —
    `brief_decompose_llm.suggest_decomposition()`과 같은 fail-safe 계약."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    text = "아무 문서나."

    result = _ingest(conn, admin_id, "note3.md", text, llm_side_effect=RuntimeError("boom"))

    assert result["concept_count"] == 0
    doc_row = conn.execute(
        "SELECT * FROM documents WHERE id = ?", (result["document_id"],)
    ).fetchone()
    assert doc_row["filename"] == "note3.md"
    assert ontology.concepts_for_document(conn, result["document_id"]) == []


def test_ingest_document_succeeds_when_ontology_backend_unavailable(client_and_conn):
    """선택 설치(`pyoxigraph`)가 없어도 문서 색인은 그대로 된다."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    text = "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."

    result = _ingest(conn, admin_id, "note4.md", text, llm_return=_GROUNDED_JSON, ontology_available=False)

    assert result["concept_count"] == 0
    assert result["chunk_count"] >= 1


# ---------------------------------------------------------------- 업로드 지연 제거(2026-12-20, 사용자
# 요청 "백그라운드 잡 큐로 돌려서 업로드 지연 없애줘") — HTTP 업로드 라우트만 FastAPI `BackgroundTasks`를
# 넘기고, 그때만 온톨로지 추출이 응답 뒤로 미뤄진다는 것을 검증한다. `job_queue`는 쓰지 않는다 — 그 큐는
# `background_tasks`가 없으면 맨 스레드를 띄워, `background_tasks` 없이 `_ingest()`를 직접 부르는 다른
# 경로(`register_submission()`, 위 테스트들)의 DB 연결과 경합했다(실측 — pytest 스레드 경고).


class _FakeBackgroundTasks:
    """FastAPI `BackgroundTasks`의 테스트용 더미 — `.add_task()`로 쌓고 `.run()`으로 원할 때 돌린다."""

    def __init__(self):
        self.tasks = []

    def add_task(self, func, *args, **kwargs):
        self.tasks.append((func, args, kwargs))

    def run(self):
        for func, args, kwargs in self.tasks:
            func(*args, **kwargs)


def test_ingest_document_defers_ontology_when_background_tasks_given(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    text = "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."
    bt = _FakeBackgroundTasks()

    with (
        patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed),
        patch("hair_platform.llm.call_llm", return_value=_GROUNDED_JSON),
    ):
        result = documents.ingest_document(
            conn, admin_id, "note5.md", text.encode("utf-8"), background_tasks=bt
        )
        # 응답이 왔는데도(아직 bt.run()을 안 불렀으므로) 온톨로지는 비어 있다 — concept_count도 모른다.
        assert "concept_count" not in result
        assert ontology.concepts_for_document(conn, result["document_id"]) == []

        bt.run()  # FastAPI가 응답을 보낸 뒤 실제로 돌리는 것과 같다

    assert ontology.concepts_for_document(conn, result["document_id"]) != []


# ---------------------------------------------------------------- 지식 라이프사이클 연동(2026-12-20,
# 사용자 요청 "지식의 라이프사이클 관리가 되도록 개선해줘") — 문서가 지워지는 경로마다
# `ontology.purge_document()`가 실제로 불리는지, 두 문서가 같이 쓰던 개념은 남기고 한쪽만 쓰던 개념은
# 지우는지 검증한다.


def test_delete_document_purges_only_concepts_not_shared_with_other_documents(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    shared_json = (
        '{"concepts": [{"name": "HAIR-Platform", "type": "시스템"}, {"name": "전용개념", "type": "기타"}],'
        ' "relations": [{"subject": "HAIR-Platform", "predicate": "포함한다", "object": "전용개념"}]}'
    )
    other_json = '{"concepts": [{"name": "HAIR-Platform", "type": "시스템"}], "relations": []}'

    doc_a = _ingest(conn, admin_id, "a.md", "HAIR-Platform은 전용개념을 포함한다.", llm_return=shared_json)
    doc_b = _ingest(conn, admin_id, "b.md", "HAIR-Platform 관련 다른 문서.", llm_return=other_json)

    documents.delete_document(conn, admin_id, doc_a["document_id"])

    # 문서 A만 쓰던 "전용개념"은 통째로 지워진다(관계도 함께).
    assert ontology.concepts_for_document(conn, doc_a["document_id"]) == []
    assert ontology.related_concepts(conn, "HAIR-Platform") == []
    # 두 문서가 같이 쓰던 "HAIR-Platform"은 문서 B가 아직 쓰므로 남는다.
    assert ontology.concepts_for_document(conn, doc_b["document_id"]) == [
        {"name": "HAIR-Platform", "type": "시스템"}
    ]


def test_knowledge_freshness_remove_document_also_purges_ontology(client_and_conn):
    """`knowledge_freshness._remove_document()`(만료·퇴사 정책 삭제 경로)도 같은 정리를 한다."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)

    doc = _ingest(conn, admin_id, "c.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    assert ontology.concepts_for_document(conn, doc["document_id"]) != []
    knowledge_freshness._remove_document(conn, admin_id, doc["document_id"])
    assert ontology.concepts_for_document(conn, doc["document_id"]) == []


def test_reset_to_factory_state_clears_ontology_store(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)

    doc = _ingest(conn, admin_id, "d.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)
    assert ontology.concepts_for_document(conn, doc["document_id"]) != []

    data_admin.reset_to_factory_state(conn)

    assert ontology.concepts_for_document(conn, doc["document_id"]) == []


# ---------------------------------------------------------------- 하이브리드 검색 연동(2026-12-20,
# 사용자 요청 "기업 지식 축적 및 강화를 위해 하이브리드 방식을 적용") — 온톨로지는 RAG를 대신하지 않고
# 벡터·낱말 검색이 동점일 때만 순위를 살짝 올린다는 것을 검증한다.


def test_concepts_matching_text_and_expand_document_ids(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    doc = _ingest(conn, admin_id, "e.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    matched = ontology.concepts_matching_text(conn, "HAIR-Platform이 궁금합니다")
    assert "HAIR-Platform" in matched
    assert ontology.expand_document_ids(conn, matched) == {doc["document_id"]}
    # 질의에 없는 말로는 아무 것도 안 걸린다.
    assert ontology.concepts_matching_text(conn, "전혀 관계없는 질문") == []


def test_search_ontology_boost_breaks_tie_between_equally_scored_chunks(client_and_conn):
    """두 문서가 코사인·낱말 점수가 똑같을 때, 온톨로지 개념이 걸린 문서의 조각이 앞선다 — 걸러내는 게
    아니라 동점을 깨는 보조 신호라는 걸 실제 `search()` 경로로 검증한다."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    same_text = "결제 시스템 운영 안내서입니다. 여기에 공통 설명이 있습니다."

    # 먼저 들어간 문서가 자연 순위(삽입 순서로 동점 깨짐)에서 앞선다 — 온톨로지 개념은 안 붙인다.
    doc_b = _ingest(conn, admin_id, "b.md", same_text, llm_return='{"concepts": [], "relations": []}')
    # 나중에 들어간 문서에만 질의에 걸릴 개념을 붙인다 — 자연 순위로는 뒤진다.
    doc_a = _ingest(
        conn, admin_id, "a.md", same_text,
        llm_return='{"concepts": [{"name": "결제 시스템", "type": "시스템"}], "relations": []}',
    )

    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        results = vectorstore.search(
            conn, "결제 시스템이 어떻게 동작하나요", top_k=2, min_score=0.0,
            provider="openai", model="text-embedding-3-small",
        )

    assert len(results) == 2
    assert results[0]["source_document_id"] == doc_a["document_id"]
    assert results[1]["source_document_id"] == doc_b["document_id"]


# ---------------------------------------------------------------- 온톨로지 확인(2026-12-21, 사용자 요청
# "지식 베이스에 온톨로지 확인 기능을 추가") — 지금까지 API도 화면도 없어 "되고 있나?"를 알 방법이 없었다.
# `stats()`(상태 줄)·`search_concepts()`(검색창)와 그 위의 `/api/ontology/*` 라우트를 검증한다.


def _login(client, username, password):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def test_ontology_stats_reports_unavailable_when_backend_missing(client_and_conn):
    _, conn = client_and_conn
    with patch("hair_platform.ontology._available", return_value=False):
        assert ontology.stats(conn) == {
            "available": False, "concept_count": 0, "relation_count": 0, "document_count": 0,
        }


def test_ontology_stats_counts_concepts_relations_and_documents(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    doc_a = _ingest(conn, admin_id, "f.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)
    _ingest(conn, admin_id, "g.md", "HAIR-Platform 관련 다른 문서.",
            llm_return='{"concepts": [{"name": "HAIR-Platform", "type": "시스템"}], "relations": []}')

    stats = ontology.stats(conn)
    assert stats["available"] is True
    # f.md: HAIR-Platform·에이전트 거버넌스(관계 1) / g.md: HAIR-Platform(같은 개념, 새로 안 늘어남)
    assert stats["concept_count"] == 2
    assert stats["relation_count"] == 1
    assert stats["document_count"] == 2
    assert doc_a["concept_count"] == 2


def test_search_concepts_matches_substring_ignoring_case_and_spaces(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    doc = _ingest(conn, admin_id, "h.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    hits = ontology.search_concepts(conn, "hair-platform")  # 대소문자·공백 무시(_flat, 하이픈은 그대로 비교)
    assert len(hits) == 1
    assert hits[0]["name"] == "HAIR-Platform"
    assert hits[0]["type"] == "시스템"
    assert hits[0]["document_ids"] == [doc["document_id"]]

    assert ontology.search_concepts(conn, "전혀 없는 개념") == []
    assert ontology.search_concepts(conn, "") == []


def test_full_graph_returns_all_nodes_and_edges_with_degree(client_and_conn):
    """"찾기 방법 이외의 시각화" 제안 1번(2026-12-29) — 전체 그래프 API."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    _ingest(conn, admin_id, "j.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    graph = ontology.full_graph(conn)
    assert graph["truncated"] is False
    names = {n["name"]: n for n in graph["nodes"]}
    assert set(names) == {"HAIR-Platform", "에이전트 거버넌스"}
    assert names["HAIR-Platform"]["type"] == "시스템"
    assert names["HAIR-Platform"]["degree"] == 1
    assert names["에이전트 거버넌스"]["degree"] == 1
    assert names["HAIR-Platform"]["snippet"] == "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."
    assert graph["edges"] == [{"source": "HAIR-Platform", "target": "에이전트 거버넌스", "predicate": "포함한다"}]


def test_snippet_shows_where_the_concept_came_from_and_truncates_long_context(client_and_conn):
    """"온톨로지 내용이 좀 더 의미 있는 설명이 되도록"(2026-12-29, 사용자 요청) — 개념이 왜 뽑혔는지 원문
    근거를 보여준다. 문맥이 길면 개념 이름 둘레 한 줄로 잘린다(`_SNIPPET_WINDOW`)."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    prefix = "앞쪽 설명이 아주 길게 이어진다. " * 5
    text = prefix + "HAIR-Platform은 핵심 시스템이다. " + "뒤쪽 설명도 길게 이어진다. " * 5
    result = _ingest(conn, admin_id, "snip.md", text, llm_return=json.dumps({
        "concepts": [{"name": "HAIR-Platform", "type": "시스템"}], "relations": [],
    }))
    assert result["concept_count"] == 1

    found = ontology.search_concepts(conn, "HAIR-Platform")
    assert len(found) == 1
    snippet = found[0]["snippet"]
    assert snippet is not None
    assert "HAIR-Platform" in snippet
    assert snippet.startswith("…")  # 앞쪽이 잘렸다
    assert snippet.endswith("…")  # 뒤쪽도 잘렸다
    assert len(snippet) < len(text)


def test_full_graph_truncates_to_highest_degree_nodes(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    _ingest(conn, admin_id, "k.md", "허브는 가지1과 가지2와 가지3에 이어진다.", llm_return=json.dumps({
        "concepts": [{"name": "허브", "type": "기타"}, {"name": "가지1", "type": "기타"},
                     {"name": "가지2", "type": "기타"}, {"name": "가지3", "type": "기타"}],
        "relations": [{"subject": "허브", "predicate": "이어진다", "object": "가지1"},
                      {"subject": "허브", "predicate": "이어진다", "object": "가지2"},
                      {"subject": "허브", "predicate": "이어진다", "object": "가지3"}],
    }))

    with patch("hair_platform.ontology._MAX_GRAPH_NODES", 2):
        graph = ontology.full_graph(conn)
    assert graph["truncated"] is True
    names = {n["name"] for n in graph["nodes"]}
    assert names == {"허브", "가지1"}  # 가장 연결 많은 허브(3) + 그다음(동률 중 먼저 만난 가지1)
    assert len(graph["edges"]) == 1  # 양끝이 다 남은 간선만


def test_ontology_endpoints_require_admin_or_manager_and_search_enriches_results(client_and_conn):
    client, conn = client_and_conn
    admin_id = _admin_id(conn)
    doc = _ingest(conn, admin_id, "i.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    _login(client, "member1", "memberpass")
    assert client.get("/api/ontology/status").status_code == 403
    assert client.get("/api/ontology/search", params={"q": "HAIR"}).status_code == 403

    _login(client, "admin1", "adminpass")
    status = client.get("/api/ontology/status")
    assert status.status_code == 200, status.text
    assert status.json() == {"available": True, "concept_count": 2, "relation_count": 1, "document_count": 1}

    resp = client.get("/api/ontology/search", params={"q": "HAIR"})
    assert resp.status_code == 200, resp.text
    results = resp.json()
    assert len(results) == 1
    assert results[0]["name"] == "HAIR-Platform"
    assert results[0]["documents"] == ["i.md"]  # 문서 ID가 아니라 파일명으로 풀어줌
    assert results[0]["snippet"] == "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."
    assert results[0]["related"] == [{"name": "에이전트 거버넌스", "predicate": "포함한다",
                                       "snippet": "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다."}]
    assert doc["document_id"]  # 위에서 쓴 doc 참조(lint용)

    _login(client, "manager1", "managerpass")
    assert client.get("/api/ontology/status").status_code == 200


def test_ontology_graph_endpoint_requires_admin_or_manager(client_and_conn):
    client, conn = client_and_conn
    admin_id = _admin_id(conn)
    _ingest(conn, admin_id, "l.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    _login(client, "member1", "memberpass")
    assert client.get("/api/ontology/graph").status_code == 403

    _login(client, "admin1", "adminpass")
    resp = client.get("/api/ontology/graph")
    assert resp.status_code == 200, resp.text
    graph = resp.json()
    assert {n["name"] for n in graph["nodes"]} == {"HAIR-Platform", "에이전트 거버넌스"}
    assert graph["edges"] == [{"source": "HAIR-Platform", "target": "에이전트 거버넌스", "predicate": "포함한다"}]


def test_distribution_groups_by_type_and_predicate_not_truncated_by_max_graph_nodes(client_and_conn):
    """"찾기 방법 이외의 시각화" 제안 2번(2026-12-29) — full_graph()가 상위 N개만 그려도 분포는 안 잘린다."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    _ingest(conn, admin_id, "m.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)
    _ingest(conn, admin_id, "n.md", "별도 정책 문서.", llm_return=json.dumps({
        "concepts": [{"name": "별도 정책", "type": "정책"}], "relations": [],
    }))

    with patch("hair_platform.ontology._MAX_GRAPH_NODES", 1):
        graph = ontology.full_graph(conn)
    assert graph["truncated"] is True
    assert len(graph["nodes"]) == 1  # 그래프는 잘렸지만

    dist = ontology.distribution(conn)
    types = {t["label"]: t["count"] for t in dist["types"]}
    assert types == {"시스템": 1, "프로세스": 1, "정책": 1}  # 분포는 안 잘린다
    predicates = {p["label"]: p["count"] for p in dist["predicates"]}
    assert predicates == {"포함한다": 1}


def test_ontology_distribution_endpoint_requires_admin_or_manager(client_and_conn):
    client, conn = client_and_conn
    admin_id = _admin_id(conn)
    _ingest(conn, admin_id, "o.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    _login(client, "member1", "memberpass")
    assert client.get("/api/ontology/distribution").status_code == 403

    _login(client, "admin1", "adminpass")
    resp = client.get("/api/ontology/distribution")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert {t["label"] for t in data["types"]} == {"시스템", "프로세스"}
    assert data["predicates"] == [{"label": "포함한다", "count": 1,
                                    "items": [{"source": "HAIR-Platform", "target": "에이전트 거버넌스"}],
                                    "truncated": False}]


def test_distribution_items_show_which_concepts_and_relations_make_up_each_bucket(client_and_conn):
    """사용자 지적(2026-12-29) — "프로세스 3건이 어떤 내용인지 표시 안 됨". 막대 옆 숫자뿐 아니라 그 버킷의
    실제 멤버(개념 이름·관계 양끝)까지 돌려줘야 펼쳐서 확인할 수 있다."""
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    _ingest(conn, admin_id, "p.md", "HAIR-Platform은 에이전트 거버넌스 기능을 제공한다.", llm_return=_GROUNDED_JSON)

    dist = ontology.distribution(conn)
    types = {t["label"]: t for t in dist["types"]}
    assert types["프로세스"]["items"] == ["에이전트 거버넌스"]
    assert types["프로세스"]["truncated"] is False
    predicates = {p["label"]: p for p in dist["predicates"]}
    assert predicates["포함한다"]["items"] == [{"source": "HAIR-Platform", "target": "에이전트 거버넌스"}]


def test_distribution_items_truncate_past_max_dist_items(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    concepts = [{"name": f"개념{i}", "type": "기타"} for i in range(5)]
    _ingest(conn, admin_id, "q.md", "개념0 개념1 개념2 개념3 개념4", llm_return=json.dumps({
        "concepts": concepts, "relations": [],
    }))

    with patch("hair_platform.ontology._MAX_DIST_ITEMS", 2):
        dist = ontology.distribution(conn)
    row = dist["types"][0]
    assert row["count"] == 5
    assert len(row["items"]) == 2
    assert row["truncated"] is True
