"""파이프라인 품질 3차(2026-12-10) — 낱말+벡터 검색, 단계에 조직 지식 넣기, 1단계 질문의 답 찾기."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import documents, knowledge_access, org_knowledge, text_search, vectorstore
from tests.unit.test_phase281_results_are_verified import RUN23, _dev_pipeline
from tests.unit.test_phase283_pipeline_quality import BODY, _run, _uid
from hair_platform import pipeline_runtime as pr

FACT = "H.AI.R는 사람과 AI 에이전트를 같은 조직도에 두는 협업 플랫폼이다. 사내망에서도 쓸 수 있다."


def _vec(text: str) -> list[float]:
    """가짜 임베딩 — '탈모' 글과 나머지를 가른다."""
    return [1.0, 0.0] if "탈모" in text else [0.0, 1.0]


@pytest.fixture
def kb(client_and_conn):
    client, conn = client_and_conn
    vectorstore.set_embedding_config(conn, _uid(conn), "ollama", "bge-m3:latest")
    with patch("hair_platform.vectorstore.embed_text", side_effect=lambda t, p=None, m=None: ("ollama", "bge-m3:latest", _vec(t))):
        yield client, conn


def _add(conn, text, name="소개.md"):
    return documents.ingest_text(conn, _uid(conn), text, name)["document_id"]


# ---------------------------------------------------------------- 검색

def test_korean_words_match_despite_particles():
    assert text_search.overlap("사내망에서만", "사내망에서도 쓸 수 있다") >= 0.6
    assert "hair" in text_search.tokens("H.AI.R란?") and text_search.tokens("값 3") == ["값", "3"]


def test_names_are_found_even_when_meaning_search_misses(kb):
    """임베딩이 '탈모 치료' 자료를 더 가깝다고 해도, 낱말이 맞는 자료가 함께 나온다."""
    _client, conn = kb
    _add(conn, FACT)
    _add(conn, "탈모 치료 신약 시장은 커지고 있다.")
    hits = vectorstore.search(conn, "H.AI.R 협업 플랫폼 탈모 조직도", top_k=2, min_score=0.5)
    assert any("조직도" in h["text"] for h in hits) is False  # 하한에 못 미친다고 잰 것은 낱말로도 넣지 않는다(관리자의 하한)
    hits = vectorstore.search(conn, "H.AI.R 협업 플랫폼 탈모 조직도", top_k=2, min_score=0.0)
    assert {("조직도" in h["text"]) for h in hits} == {True, False}


def test_search_still_works_without_the_embedding_model(kb):
    _client, conn = kb
    _add(conn, FACT)
    with patch("hair_platform.vectorstore.embed_text", side_effect=ValueError("임베딩 모델 없음")):
        assert "조직도" in vectorstore.search(conn, "H.AI.R 조직도 협업 플랫폼")[0]["text"]
        with pytest.raises(ValueError, match="임베딩 모델 없음"):
            vectorstore.search(conn, "zzz")  # 낱말로도 없으면 까닭을 알린다


def test_documents_indexed_with_another_model_are_found_by_words(kb):
    _client, conn = kb
    _add(conn, FACT)
    conn.execute("UPDATE knowledge_chunks SET embedding_model = 'mxbai-embed-large:latest'")
    assert "조직도" in vectorstore.search(conn, "H.AI.R 조직도 협업 플랫폼")[0]["text"]
    conn.execute("DELETE FROM knowledge_chunks")
    assert vectorstore.search(conn, "H.AI.R 조직도 협업 플랫폼") == []


def test_private_documents_stay_private_in_word_search(kb):
    _client, conn = kb
    doc = _add(conn, FACT)
    conn.execute("UPDATE documents SET visibility = 'admin' WHERE id = ?", (doc,))
    with knowledge_access.as_viewer(_uid(conn)):
        assert vectorstore.search(conn, "H.AI.R 조직도 협업 플랫폼")
    member = conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[0]
    with knowledge_access.as_viewer(member):
        assert vectorstore.search(conn, "H.AI.R 조직도 협업 플랫폼") == []


def test_a_missing_embedding_model_says_what_to_do():
    class R:
        status_code = 404

    with patch("httpx.post", return_value=R()), pytest.raises(ValueError, match="ollama pull old-model"):
        vectorstore.embed_text("글", "ollama", "old-model")


def test_chunks_carry_their_headings():
    text = "# 소개\n\n## 제품\n\n### 가격\n\n월 3만 원\n\n## 회사\n\n2020년 설립"
    assert documents.document_chunks(text, "소개서", 2000) == [
        "소개서 > 소개 > 제품 > 가격\n### 가격\n\n월 3만 원", "소개서 > 소개 > 회사\n## 회사\n\n2020년 설립"]
    assert documents.document_chunks("제목 없는 글", "x", 2000) == ["제목 없는 글"]
    assert all(len(c) <= 350 for c in documents.document_chunks(text * 30, "소개서", 350))
    assert all(len(c) <= 900 for c in documents.document_chunks("# 가\n\n" + "글자 " * 2000 + "\n\n## 나\n\n끝", "소개서", 900))


def test_relevance_depends_on_the_model():
    hit = {"text": "전혀 다른 낱말", "score": 0.6}
    assert vectorstore.lexically_relevant_hits("주 사용자는 누구", [{**hit, "model": "bge-m3:latest"}])
    assert not vectorstore.lexically_relevant_hits("주 사용자는 누구", [{**hit, "model": "mxbai-embed-large:latest"}])


# ---------------------------------------------------------------- 단계에 넣기

STAGES = [("요구사항", {"is_requirements_source": True}), ("조사", {}), ("작성", {"is_primary_deliverable": True})]
OUT = {"요구사항": "R1 배경", "조사": "시장 자료", "작성": BODY}


def _stages():
    return [(n, dict(kw)) for n, kw in STAGES]


def test_company_documents_reach_the_first_stages(kb):
    """#23 — "Hair-Platform"이 무엇인지 몰라 탈모 사업 제안서가 나왔다."""
    _client, conn = kb
    _add(conn, FACT, "회사 소개.md")
    _r, _t, seen = _run(conn, _stages(), OUT, brief="H.AI.R 협업 플랫폼 사업 기획서를 작성해줘")
    assert "사람과 AI 에이전트를 같은 조직도에" in seen["요구사항"][0] and "회사 소개.md" in seen["요구사항"][0]
    assert "질문은 참고 자료에 답이 없는 것만" in seen["요구사항"][0]
    assert "우리 회사 문서" in seen["조사"][0] and "질문은" not in seen["조사"][0]
    assert "우리 회사 문서" not in seen["작성"][0]  # 작성은 앞 단계의 결과를 받는다


def test_unrelated_documents_are_not_forced_in(kb):
    _client, conn = kb
    _add(conn, "탈모 치료 신약 시장은 커지고 있다.")
    _r, _t, seen = _run(conn, _stages(), OUT, brief="벽돌깨기 게임 개발")
    assert "우리 회사 문서" not in seen["요구사항"][0]


def test_without_documents_nothing_is_embedded(client_and_conn):
    _client, conn = client_and_conn
    with patch("hair_platform.vectorstore.embed_text", side_effect=AssertionError("부르면 안 된다")):
        _r, _t, seen = _run(conn, _stages(), OUT)
    assert "우리 회사 문서" not in seen["요구사항"][0]


@pytest.mark.parametrize("cloud", [True, False])
def test_local_only_documents_do_not_go_to_the_cloud(kb, cloud):
    _client, conn = kb
    doc = _add(conn, FACT)
    conn.execute("UPDATE documents SET local_only = 1 WHERE id = ?", (doc,))
    with patch("hair_platform.org_knowledge._uses_cloud", return_value=cloud):
        run, _t, seen = _run(conn, _stages(), OUT, brief="H.AI.R 협업 플랫폼 사업 기획서")
    assert ("같은 조직도" in seen["요구사항"][0]) is (not cloud)
    marked = conn.execute("SELECT COUNT(*) FROM local_only_marks WHERE kind = 'used' AND pipeline_run_id = ?", (run,)).fetchone()[0]
    assert bool(marked) is (not cloud)  # 로컬로 넘겼으면 그 실행 전체가 로컬 전용이 된다


# ---------------------------------------------------------------- 질문의 답 찾기

def _answers(conn, *items):
    chunk = conn.execute("SELECT id FROM knowledge_chunks").fetchone()[0]
    raw = "```json\n" + json.dumps([{"question": 1, "source": chunk, **i} for i in items], ensure_ascii=False) + "\n```"
    with patch("hair_platform.llm.resolve_provider_and_model", return_value=("ollama", "m")), \
         patch("hair_platform.language_qa._call", return_value=raw) as call:
        return org_knowledge.suggest_answers(conn, _uid(conn), ["H.AI.R가 무엇인가요?"]), call


def test_answers_need_evidence_in_the_document(kb):
    _client, conn = kb
    _add(conn, FACT, "회사 소개.md")
    good = {"answer": "사람과 AI 에이전트를 같은 조직도에 두는 협업 플랫폼", "quote": "같은 조직도에 두는 **협업 플랫폼**이다"}
    found, call = _answers(conn, good)
    assert found[0]["question"] == "H.AI.R가 무엇인가요?" and "회사 소개.md" in found[0]["source"] and call.call_count == 1
    for bad in ({**good, "quote": "탈모 치료제를 파는 회사이다"}, {**good, "answer": "2030년 매출 목표가 천억인 탈모 치료제"},
                {**good, "source": 999_999}, {**good, "question": 7}, {**good, "quote": ""}):
        assert _answers(conn, bad)[0] == [], bad


def test_answer_suggestions_are_for_people_who_may_answer(kb):
    client, conn = kb
    _admin, tid, task = _dev_pipeline(conn)
    run = pr.start_pipeline_run(conn, _uid(conn), tid, task)
    stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = 1", (tid,)).fetchone()[0]
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) VALUES (?, ?, 1, 'passed', ?)",
                      (run, stage, RUN23)).lastrowid
    approval = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status) VALUES (?, 'pipeline_run_stage', ?, "
                            "'pending')", (_uid(conn), rs)).lastrowid
    conn.commit()
    url = f"/api/approvals/{approval}/answer-suggestions"

    def login(name):
        token = client.post("/login", json={"username": name + "1", "password": name + "pass"}).json()["token"]
        client.headers["Authorization"] = "Bearer " + token

    for name in ("viewer", "member"):
        login(name)
        assert client.post(url).status_code == 403, name
    login("admin")
    r = client.post(url).json()
    assert r["items"] == [] and "등록된 자료가 없습니다" in r["message"]
    _add(conn, FACT)
    with patch("hair_platform.org_knowledge.suggest_answers", return_value=[{"question": "q", "answer": "a"}]) as find:
        assert client.post(url).json()["items"] == [{"question": "q", "answer": "a"}]
    assert len(find.call_args.args[2]) >= 2  # 그 단계 결과물에 있는 질문들
    with patch("hair_platform.org_knowledge.suggest_answers", side_effect=RuntimeError("down")):
        assert client.post(url).status_code == 503
    assert client.post("/api/approvals/999999/answer-suggestions").status_code == 404
    conn.execute("UPDATE approvals SET status = 'approved' WHERE id = ?", (approval,))
    conn.commit()
    assert client.post(url).status_code == 409
