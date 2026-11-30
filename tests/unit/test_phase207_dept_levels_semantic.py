"""부서 단계(본부/팀)·자동화 후보 뜻으로 묶기(2026-11-30, 진행 점검 다음 개선 4)."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import ai_adoption, automation_candidates


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_department_paths_roll_up_by_level(client_and_conn):
    client, conn = client_and_conn
    assert ai_adoption.normalize_department(" 영업본부 / / 영업1팀 ") == "영업본부/영업1팀"
    assert ai_adoption.normalize_department("  ") is None
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    for name, dept in (("member1", "영업본부 / 영업1팀"), ("manager1", "영업본부/영업2팀"), ("admin1", "재무")):
        r = client.post("/api/human-pool", json={"name": name + " 사람", "role": "직원", "user_id": _uid(conn, name), "department": dept})
        assert r.status_code in (200, 201), r.text
    assert conn.execute("SELECT department FROM human_pool WHERE user_id = ?", (_uid(conn, "member1"),)).fetchone()[0] == "영업본부/영업1팀"
    full = client.get("/api/reports/ai-adoption").json()
    names = {d["department"] for d in full["departments"]}
    assert {"영업본부/영업1팀", "영업본부/영업2팀", "재무"} <= names and full["max_depth"] == 2
    top = client.get("/api/reports/ai-adoption?level=1").json()
    by = {d["department"]: d for d in top["departments"]}
    assert by["영업본부"]["people"] == 2 and "영업본부/영업1팀" not in by and by["재무"]["people"] == 1
    assert top["total"]["people"] == full["total"]["people"]  # 합쳐도 사람 수는 같다
    assert client.get("/api/reports/ai-adoption?level=9").status_code == 400


QUOTE = ["다음 분기 거래처 견적서를 작성해 주세요 금액 포함", "거래처 견적서 작성 부탁드립니다 금액 포함해서", "이번 달 거래처 견적서 작성해 주세요 금액도"]
PRICE = ["공급업체별 단가 비교표를 만들어서 정리 부탁", "공급업체 단가 비교표 만들어 정리해 주세요", "공급업체별로 단가 비교표 정리 부탁해요"]


def _fake_embed(text, provider=None, model=None):
    same_job = "견적" in text or "단가" in text  # 같은 일(가격 견적)을 다르게 쓴 요청 — 같은 뜻
    return provider, model, [1.0, 0.0, 0.0] if same_job else [0.0, 1.0, 0.0]


def _seed(conn):
    users = [_uid(conn, n) for n in ("admin1", "manager1", "member1")]
    for i, t in enumerate(QUOTE + PRICE):
        conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (users[i % 3], t))
    conn.commit()


def test_wording_grouping_by_default_and_meaning_after_embedding(client_and_conn):
    client, conn = client_and_conn
    _seed(conn)
    words = automation_candidates.candidates(conn)
    assert words and max(c["count"] for c in words) <= 3 and {c["grouping"] for c in words} == {"wording"}  # 다르게 쓴 일은 합쳐지지 않는다
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.get("/api/process-metrics/automation-candidates/grouping").json()["enabled"] is False
    assert client.put("/api/process-metrics/automation-candidates/grouping", json={"semantic": True}).status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    with patch("hair_platform.automation_candidates._embedding_model", return_value=("openai", "text-embedding-3-small")):
        assert client.put("/api/process-metrics/automation-candidates/grouping", json={"semantic": True}).status_code == 400  # 클라우드는 안 됨
    with patch("hair_platform.automation_candidates._embedding_model", return_value=("ollama", "nomic-embed-text")):
        st = client.put("/api/process-metrics/automation-candidates/grouping", json={"semantic": True}).json()
        assert st["enabled"] is True and st["active"] is False and st["embedded"] == 0  # 임베딩 전 — 아직 글자 겹침
        assert {c["grouping"] for c in automation_candidates.candidates(conn)} == {"wording"}
        with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
            assert automation_candidates.embed_pending(conn) == 6
            assert automation_candidates.embed_pending(conn) == 0  # 이미 만든 것은 다시 만들지 않는다
        meaning = automation_candidates.candidates(conn)
        assert [(c["count"], c["grouping"]) for c in meaning] == [(6, "meaning")]  # 다르게 쓴 같은 일이 한 묶음
        assert automation_candidates.grouping_status(conn)["active"] is True
        # 글이 바뀌면 다시 임베딩할 때까지 글자 겹침으로
        conn.execute("UPDATE briefs SET raw_text = raw_text || ' (수정)' WHERE id = (SELECT MIN(id) FROM briefs WHERE raw_text LIKE '%견적서%')")
        conn.commit()
        assert {c["grouping"] for c in automation_candidates.candidates(conn)} == {"wording"}
        with patch("hair_platform.vectorstore.embed_text", side_effect=RuntimeError("ollama down")):
            assert automation_candidates.embed_pending(conn) == 0  # 서버가 꺼져 있으면 조용히 다음 차례에
        with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
            assert automation_candidates.embed_pending(conn) == 1
        assert {c["grouping"] for c in automation_candidates.candidates(conn)} == {"meaning"}
        # 켠 뒤 임베딩 설정이 클라우드로 바뀌면 쓰지 않는다
    with patch("hair_platform.automation_candidates._embedding_model", return_value=("openai", "nomic-embed-text")):
        assert {c["grouping"] for c in automation_candidates.candidates(conn)} == {"wording"}
        assert automation_candidates.embed_pending(conn) == 0
    assert client.put("/api/process-metrics/automation-candidates/grouping", json={"semantic": False}).status_code == 200
    assert "automation_semantic_grouping_set" in {r[0] for r in conn.execute("SELECT action FROM audit_log")}


def test_embed_pending_is_capped_per_tick(client_and_conn):
    _, conn = client_and_conn
    users = [_uid(conn, n) for n in ("admin1", "manager1")]
    for i in range(automation_candidates.EMBED_PER_TICK + 5):
        conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (users[i % 2], f"월간 재고 현황 보고서 작성 요청 {i}번"))
    conn.commit()
    with patch("hair_platform.automation_candidates._embedding_model", return_value=("ollama", "nomic-embed-text")):
        automation_candidates.set_semantic(conn, users[0], True)
        with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
            assert automation_candidates.embed_pending(conn) == automation_candidates.EMBED_PER_TICK
            assert automation_candidates.embed_pending(conn) == 5
