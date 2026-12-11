"""v0 테스트 픽스처 — 4개 역할 사용자를 시드한 앱 인스턴스(임시 파일 DB)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from hair_platform.app import create_app
from hair_platform.auth import Role, create_user


@pytest.fixture
def ai_approval_required(monkeypatch):
    """조직 정책 "AI에게 맡길 때도 결재"(2026-12-10부터 기본은 결재 없이) — 결재선 시험이 AI 배정을 예로 쓰는 파일들이 쓴다."""
    from hair_platform import org_policy

    monkeypatch.setattr(org_policy, "DEFAULT_AI_ASSIGNMENT_MODE", "required")
    monkeypatch.setitem(org_policy._STATE, "ai_assignment_approval", "required")


@pytest.fixture
def client_and_conn(tmp_path):
    # 파일 DB(2026-12-01, P0-1) — 운영과 같은 스레드별 연결로 돈다(메모리 DB는 연결 하나를 모든 스레드가 공유).
    app = create_app(str(tmp_path / "hair.db"))
    conn = app.state.db
    create_user(conn, "admin1", "adminpass", Role.ADMIN)
    create_user(conn, "manager1", "managerpass", Role.MANAGER)
    create_user(conn, "member1", "memberpass", Role.MEMBER)
    create_user(conn, "viewer1", "viewerpass", Role.VIEWER)
    with TestClient(app) as client:
        yield client, conn
    conn.close()
