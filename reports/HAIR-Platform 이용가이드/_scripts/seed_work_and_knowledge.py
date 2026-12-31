"""이용가이드 캡처용 — 업무 요청·배정·결재·지식 문서 시연 데이터 시딩.

seed_demo_company.py를 먼저 실행해 둔 상태를 전제로 한다(created_ids.json 사용).
"""
from __future__ import annotations

import json
import sys

import requests

BASE = "http://127.0.0.1:8000"
DEMO_PASSWORD = "Daon2026!"


def login(username: str, password: str) -> requests.Session:
    s = requests.Session()
    r = s.post(f"{BASE}/login", json={"username": username, "password": password}, timeout=15)
    r.raise_for_status()
    return s


def show(label: str, resp: requests.Response) -> dict | None:
    ok = resp.status_code < 300
    print(f"[{'OK' if ok else 'FAIL'}] {label} -> {resp.status_code} {resp.text[:300]}")
    return resp.json() if ok else None


def main() -> int:
    with open("created_ids.json", encoding="utf-8") as f:
        ids = json.load(f)
    human = ids["human_pool"]

    admin = login("demo_admin", "DemoAdmin!2026")
    yura = login("choiYR", DEMO_PASSWORD)      # 최유라(영업고객지원팀장)
    taeho = login("kangTH", DEMO_PASSWORD)     # 강태호(재무팀장)
    minjun = login("kimMJ", DEMO_PASSWORD)     # 김민준(개발팀장)
    sora = login("yoonSR", DEMO_PASSWORD)      # 윤소라(인사팀장)
    dohyun = login("limDH", DEMO_PASSWORD)     # 임도현(인사팀 담당)

    work_ids: dict = {}

    # ===================================================================
    # 브리프 1 — AI 에이전트 실행(제안서 작성자, agent_pool id=28)
    # ===================================================================
    r = show("brief1 submit", yura.post(f"{BASE}/api/briefs", json={
        "raw_text": "다음 주 화요일 미팅 전까지 '스마트리테일 주식회사' 대상 재고관리 SaaS 도입 제안서 초안을 써 주세요. "
                    "핵심 기능 3가지와 예상 도입 효과를 포함해 주세요.",
    }))
    if r:
        brief1_id = r["id"]
        work_ids["brief1_id"] = brief1_id
        r2 = show("brief1 decompose", yura.post(f"{BASE}/api/briefs/{brief1_id}/tasks", json={
            "tasks": [{"role_name": "제안서 작성", "required_skills": ["제안서작성"], "headcount": 1}],
        }))
        if r2:
            task1_id = r2["tasks"][0]["id"]
            work_ids["task1_id"] = task1_id
            show("brief1 assign to AI agent(제안서 작성자) + start", yura.post(
                f"{BASE}/api/tasks/{task1_id}/assignments",
                json={"resource_type": "agent", "resource_id": 28, "start": True},
            ))

    # ===================================================================
    # 브리프 2 — 사람 배정 → 결과물 제출 → 상사 결재 대기
    # ===================================================================
    r = show("brief2 submit", sora.post(f"{BASE}/api/briefs", json={
        "raw_text": "신규 입사자 온보딩 체크리스트를 정리해 주세요. 첫 주 일정과 필요한 서류를 포함해 주세요.",
    }))
    if r:
        brief2_id = r["id"]
        work_ids["brief2_id"] = brief2_id
        r2 = show("brief2 decompose", sora.post(f"{BASE}/api/briefs/{brief2_id}/tasks", json={
            "tasks": [{"role_name": "온보딩 체크리스트 정리", "required_skills": ["채용", "온보딩"]}],
        }))
        if r2:
            task2_id = r2["tasks"][0]["id"]
            work_ids["task2_id"] = task2_id
            show("brief2 assign to 임도현(human)", sora.post(
                f"{BASE}/api/tasks/{task2_id}/assignments",
                json={"resource_type": "human", "resource_id": human["임도현(인사 담당)"]},
            ))
            show("brief2 deliverable by 임도현", dohyun.post(
                f"{BASE}/api/tasks/{task2_id}/deliverables",
                json={"content": "1주차 온보딩 체크리스트\n"
                                  "- 1일차: 사내 계정 발급, 노트북 지급, 사내 교육 안내\n"
                                  "- 2~3일차: 부서 OJT, 사내 시스템(HAIR-Platform) 사용법 교육\n"
                                  "- 4~5일차: 담당 업무 배정, 멘토 1:1 미팅\n"
                                  "필요 서류: 신분증 사본, 통장 사본, 4대보험 자격취득신고서, 근로계약서",
                      "content_type": "text"},
            ))
            # 결재 대기 확인(상사=윤소라)
            show("윤소라 결재함 확인", sora.get(f"{BASE}/api/approvals"))

    # ===================================================================
    # 브리프 3 — 제출만 하고 담당 정하기 전 상태로 둔다
    # ===================================================================
    r = show("brief3 submit(담당 정하기 전 상태 유지)", taeho.post(f"{BASE}/api/briefs", json={
        "raw_text": "이번 분기 부서 예산 집행 실적을 정리해서 알려주세요.",
    }))
    if r:
        work_ids["brief3_id"] = r["id"]

    # ===================================================================
    # 브리프 4 — 선행관계 있는 2개 할 일, 둘 다 배정만 하고 진행 중 상태로 둔다
    # ===================================================================
    r = show("brief4 submit", minjun.post(f"{BASE}/api/briefs", json={
        "raw_text": "지난 스프린트 회고를 정리하고 다음 스프린트 개선 과제를 뽑아주세요.",
    }))
    if r:
        brief4_id = r["id"]
        work_ids["brief4_id"] = brief4_id
        r2 = show("brief4 decompose(선행관계 포함)", minjun.post(f"{BASE}/api/briefs/{brief4_id}/tasks", json={
            "tasks": [
                {"role_name": "회고 내용 정리", "required_skills": ["백엔드"]},
                {"role_name": "개선 과제 도출", "required_skills": ["React"], "depends_on_index": 0},
            ],
        }))
        if r2:
            t_ids = [t["id"] for t in r2["tasks"]]
            work_ids["brief4_task_ids"] = t_ids
            show("brief4 assign 이서연", minjun.post(
                f"{BASE}/api/tasks/{t_ids[0]}/assignments",
                json={"resource_type": "human", "resource_id": human["이서연(백엔드 개발자)"]},
            ))
            show("brief4 assign 박준혁", minjun.post(
                f"{BASE}/api/tasks/{t_ids[1]}/assignments",
                json={"resource_type": "human", "resource_id": human["박준혁(프론트엔드 개발자)"]},
            ))

    # ===================================================================
    # 지식 문서 2건(텍스트로 바로 등록)
    # ===================================================================
    show("지식문서1", admin.post(f"{BASE}/api/documents/text", json={
        "label": "다온테크 휴가 정책 요약",
        "text": "연차는 입사 1년차부터 매년 15일 발생하며 최대 25일까지 가산됩니다. "
                "반차는 0.5일 단위로 신청하고, 경조사 휴가는 별도 규정(결혼 5일, 부모상 5일)을 따릅니다. "
                "휴가 신청은 사용 희망일 3영업일 전까지 상사 결재를 받아야 합니다.",
    }))
    show("지식문서2", admin.post(f"{BASE}/api/documents/text", json={
        "label": "다온테크 영업 제안서 작성 가이드",
        "text": "제안서는 다음 순서를 따른다: 1) 고객사 현황과 문제 정의 2) 핵심 기능 3가지 3) 도입 효과(정량 지표 포함) "
                "4) 도입 일정과 비용 5) 레퍼런스 고객사. 수치는 반드시 출처를 함께 적는다.",
    }))

    with open("work_ids.json", "w", encoding="utf-8") as f:
        json.dump(work_ids, f, ensure_ascii=False, indent=2)
    print("\n완료 — work_ids.json 저장")
    return 0


if __name__ == "__main__":
    sys.exit(main())
