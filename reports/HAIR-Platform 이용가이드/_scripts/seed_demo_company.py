"""이용가이드 캡처용 시연 데이터 시딩 스크립트.

대상: 로컬에 떠 있는 HAIR-Platform(기본 http://127.0.0.1:8000)의 실제 API.
가상의 회사 "다온테크(DAON Tech)"의 조직·인력을 등록한다(허구의 인물·회사 — 실존 인물과 무관).

사전 조건: demo_admin 계정이 이미 있어야 한다(관리자 세션으로 로그인).
실행: conda run -n HAIR python seed_demo_company.py
결과: created_ids.json에 생성된 id를 남겨 다음 단계(업무·지식·파이프라인 시딩)에서 재사용한다.
"""
from __future__ import annotations

import json
import sys

import requests

BASE = "http://127.0.0.1:8000"
ADMIN_USER = "demo_admin"
ADMIN_PASS = "DemoAdmin!2026"
DEMO_PASSWORD = "Daon2026!"  # 모든 데모 계정 공용 비밀번호(시연용 — 운영 계정과 무관)


def login(session: requests.Session, username: str, password: str) -> dict:
    r = session.post(f"{BASE}/login", json={"username": username, "password": password}, timeout=15)
    r.raise_for_status()
    return r.json()


def main() -> int:
    s = requests.Session()
    me = login(s, ADMIN_USER, ADMIN_PASS)
    print("logged in as", me)
    ceo_user_id = me["id"]

    created: dict = {"users": {}, "human_pool": {}, "org_units": {}}

    # ---------------------------------------------------------------
    # 1) CEO의 human_pool 등록(기존 demo_admin 계정에 사람 프로필을 연결)
    # ---------------------------------------------------------------
    r = s.post(f"{BASE}/api/human-pool", json={
        "name": "오세준", "role": "대표이사", "skill_tags": ["경영", "의사결정"],
        "user_id": ceo_user_id,
    })
    r.raise_for_status()
    ceo_human_id = r.json()["id"]
    created["human_pool"]["오세준(CEO)"] = ceo_human_id
    print("CEO human_pool:", ceo_human_id)

    # ---------------------------------------------------------------
    # 2) 매니저 6명 — 계정 생성(상사=CEO) 후 human_pool 등록(부서 지정)
    # ---------------------------------------------------------------
    managers = [
        ("hanDY", "한도윤", "경영기획팀장", "경영기획팀", ["사업기획", "90일계획"]),
        ("kimMJ", "김민준", "개발팀장", "개발팀", ["백엔드", "파이프라인 설계"]),
        ("choiYR", "최유라", "영업고객지원팀장", "영업고객지원팀", ["영업", "고객지원"]),
        ("kangTH", "강태호", "재무팀장", "재무팀", ["재무", "예산"]),
        ("yoonSR", "윤소라", "인사팀장", "인사팀", ["인사", "채용"]),
        ("baeSM", "배성민", "법무팀장", "법무팀", ["계약검토", "컴플라이언스"]),
    ]
    manager_user_id = {}
    manager_human_id = {}
    for username, name, role, dept, tags in managers:
        r = s.post(f"{BASE}/api/users", json={
            "username": username, "password": DEMO_PASSWORD, "role": "manager", "manager_id": ceo_user_id,
        })
        r.raise_for_status()
        uid = r.json()["id"]
        manager_user_id[name] = uid
        created["users"][f"{name}({username})"] = uid

        r = s.post(f"{BASE}/api/human-pool", json={
            "name": name, "role": role, "department": dept, "skill_tags": tags,
            "user_id": uid, "manager_id": ceo_user_id,
        })
        r.raise_for_status()
        hid = r.json()["id"]
        manager_human_id[name] = hid
        created["human_pool"][f"{name}({role})"] = hid
        print("manager ready:", name, "user_id=", uid, "human_id=", hid)

    # 인사팀장 → 인사 관리자 지정
    r = s.patch(f"{BASE}/api/users/{manager_user_id['윤소라']}/hr", json={"is_hr": True})
    r.raise_for_status()
    print("윤소라 인사 관리자 지정 완료")

    # ---------------------------------------------------------------
    # 3) 구성원 5명 — 각자의 팀장을 상사로
    # ---------------------------------------------------------------
    members = [
        ("seoJA", "서지안", "경영기획팀 주임", "경영기획팀", "한도윤", ["보고서 작성"]),
        ("leeSY", "이서연", "백엔드 개발자", "개발팀", "김민준", ["Python", "API 설계"]),
        ("parkJH", "박준혁", "프론트엔드 개발자", "개발팀", "김민준", ["React", "UI"]),
        ("jungHN", "정하늘", "CS 매니저", "영업고객지원팀", "최유라", ["고객응대", "SLA 관리"]),
        ("limDH", "임도현", "인사 담당", "인사팀", "윤소라", ["채용", "온보딩"]),
    ]
    for username, name, role, dept, boss_name, tags in members:
        boss_uid = manager_user_id[boss_name]
        r = s.post(f"{BASE}/api/users", json={
            "username": username, "password": DEMO_PASSWORD, "role": "member", "manager_id": boss_uid,
        })
        r.raise_for_status()
        uid = r.json()["id"]
        created["users"][f"{name}({username})"] = uid

        r = s.post(f"{BASE}/api/human-pool", json={
            "name": name, "role": role, "department": dept, "skill_tags": tags,
            "user_id": uid, "manager_id": boss_uid,
        })
        r.raise_for_status()
        hid = r.json()["id"]
        created["human_pool"][f"{name}({role})"] = hid
        print("member ready:", name, "user_id=", uid, "human_id=", hid)

    # ---------------------------------------------------------------
    # 4) 열람자 1명(사외이사 — 부서 없음)
    # ---------------------------------------------------------------
    r = s.post(f"{BASE}/api/users", json={
        "username": "seoH", "password": DEMO_PASSWORD, "role": "viewer", "manager_id": ceo_user_id,
    })
    r.raise_for_status()
    viewer_uid = r.json()["id"]
    created["users"]["서현(seoH)"] = viewer_uid
    r = s.post(f"{BASE}/api/human-pool", json={
        "name": "서현", "role": "사외이사(감사)", "user_id": viewer_uid,
    })
    r.raise_for_status()
    created["human_pool"]["서현(사외이사)"] = r.json()["id"]
    print("viewer ready: 서현", viewer_uid)

    # ---------------------------------------------------------------
    # 5) 부서장(head_human_id) 지정 — org-units 목록에서 이름으로 찾아 패치
    # ---------------------------------------------------------------
    r = s.get(f"{BASE}/api/org-units")
    r.raise_for_status()
    units = r.json()
    print("org units:", units)
    dept_to_manager_human = {
        "경영기획팀": manager_human_id["한도윤"],
        "개발팀": manager_human_id["김민준"],
        "영업고객지원팀": manager_human_id["최유라"],
        "재무팀": manager_human_id["강태호"],
        "인사팀": manager_human_id["윤소라"],
        "법무팀": manager_human_id["배성민"],
    }
    for unit in units:
        name = unit.get("name")
        if name in dept_to_manager_human:
            uid = unit["id"]
            r = s.patch(f"{BASE}/api/org-units/{uid}", json={"head_human_id": dept_to_manager_human[name]})
            r.raise_for_status()
            created["org_units"][name] = uid
            print("department head set:", name, "->", dept_to_manager_human[name])

    with open("created_ids.json", "w", encoding="utf-8") as f:
        json.dump(created, f, ensure_ascii=False, indent=2)
    print("\n완료 — created_ids.json 저장")
    return 0


if __name__ == "__main__":
    sys.exit(main())
