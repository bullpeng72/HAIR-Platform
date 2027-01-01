"""활동 기록의 동작·대상 이름(2026-11-28) — 활동 기록 화면이 `approval_transferred`·`human_capacity_set` 같은 내부 코드를
그대로 보여 줬다. 동작 코드는 220개가 넘고 기능을 더할 때마다 늘어나서, 코드마다 이름을 손으로 달면 곧 빠진 것이 생긴다.

코드는 이미 "대상 … 동작" 순서(`human_hourly_rate_set`)라 한국어 어순과 같다 — 단어별로 옮겨 붙인다. 단어 순서만으로
어색한 몇 개는 `ACTION_OVERRIDES`에 통째로 둔다. 모르는 단어가 하나라도 있으면 코드를 그대로 돌려준다(틀린 이름보다
낫다). `tests/unit/test_phase172_activity_log.py`가 소스의 모든 `audit.record(...)` 동작 코드에 모르는 단어가 없는지 본다.
"""

from __future__ import annotations

WORDS: dict[str, str] = {
    # 대상
    "goal": "목표",  # 목표별 성과(2026-12-01)
    "helper": "내 도우미", "promoted": "에이전트로 만듦",  # 내 도우미(2026-12-01)
    "pipeline": "파이프라인", "agent": "에이전트", "conversation": "대화", "team": "팀", "stage": "단계", "model": "모델",
    "task": "할 일", "deliverable": "결과물", "pool": "", "human": "사람", "config": "설정", "trigger": "트리거",
    "registry": "레지스트리", "run": "실행", "execution": "실행", "approval": "결재", "user": "사용자", "tool": "도구",
    "schedule": "정기 실행", "policy": "정책", "knowledge": "지식", "skill": "스킬", "message": "메시지",
    "inbound": "외부 입력", "generation": "생성", "crew": "Crew", "comment": "댓글", "automation": "자동화",
    "slack": "Slack", "signing": "서명", "secret": "시크릿", "github": "GitHub", "issue": "이슈", "exempt": "예외",  # 0.7.0
    "assignment": "배정", "template": "템플릿", "submission": "제출", "resource": "자원", "repository": "저장소",
    "performance": "성과", "participant": "참여자", "mention": "멘션", "mail": "메일", "language": "언어",
    "inbox": "수신함", "document": "문서", "delegation": "위임", "data": "데이터", "calendar": "캘린더",
    "budget": "예산", "brief": "업무 요청", "attachment": "첨부", "status": "상태", "system": "시스템", "reply": "답장", "qa": "검수",
    "process": "프로세스", "password": "비밀번호", "org": "조직", "member": "구성원", "members": "구성원",
    "llm": "LLM", "key": "키", "hourly": "시간당", "feed": "피드", "escalation": "에스컬레이션", "cost": "비용",
    "context": "컨텍스트", "connection": "연결", "code": "코드", "check": "점검", "benchmark": "성능 테스트",
    "auto": "자동", "api": "API", "ai": "AI", "action": "실행 동작", "absence": "부재", "absences": "부재",
    "window": "길이", "weekly": "주간", "warning": "경고", "visibility": "공개 범위", "tuning": "튜닝",
    "tiers": "단계", "self": "본인", "search": "검색", "sampling": "샘플링", "rework": "재작업", "retry": "재시도",
    "retention": "보존 기간", "rate": "단가", "rag": "RAG", "query": "조회", "purge": "정리", "protection": "보호",
    "priority": "우선순위", "pricing": "가격", "platform": "플랫폼", "persona": "페르소나", "output": "출력",
    "options": "옵션", "optimization": "최적화", "numeric": "숫자", "claims": "항목", "sessions": "로그인 기기", "ended": "끊음", "notify": "알림", "notes": "메모",
    "narration": "설명문", "name": "이름", "mode": "방식", "mission": "임무", "max": "최대", "manager": "상사",
    "login": "로그인", "level": "숙련도", "lesson": "배운 점", "lexicon": "낱말", "example": "좋은 결과 예시", "leader": "리더",
    "judgment": "판단", "job": "작업", "hours": "시간", "evaluation": "평가", "embedding": "임베딩",
    "defaults": "기본값", "decision": "결정", "content": "내용", "consent": "동의", "concurrent": "동시 실행",
    "chunk": "조각", "change": "변경", "capacity": "처리 용량", "cancel": "취소", "baseline": "기준선",
    "auxiliary": "보조", "fallback": "백업", "test": "테스트", "case": "요청", "request": "실행 요청", "owner": "책임자", "reviewed": "검토 완료", "results": "끝난 결과", "review": "검토", "cycle": "주기", "candidate": "후보", "step": "작업 단계", "opened": "열림", "experiment": "비교 실행", "adopted": "채택", "stopped": "중단", "overdue": "기한 지남", "reassigned": "다시 맡김", "file": "파일", "semantic": "뜻으로", "grouping": "묶기", "personal": "개인", "feedback": "결과 평가", "to": "→", "target": "목표 시간", "approver": "결재자", "adhoc": "즉석", "active": "사용 여부", "employee": "사번", "id": "",
    "edit": "수정", "first": "처음", "dependency": "선행 관계", "time": "작업 시간", "entry": "항목", "logged": "기록",
    # 동작
    "updated": "수정", "deleted": "삭제", "changed": "변경", "created": "생성", "set": "설정", "started": "시작",
    "removed": "제거", "failed": "실패", "completed": "완료", "added": "추가", "registered": "등록",
    "restyled": "테마 변경", "deck": "발표자료",
    "toggled": "켜기·끄기", "requested": "요청", "invited": "초대", "fired": "실행", "executed": "실행",
    "read": "읽기", "recorded": "기록", "repaired": "고침", "reordered": "순서 변경", "rejected": "반려",
    "reset": "초기화", "transferred": "넘김", "edited": "수정", "deprecated": "사용 중단", "escalated": "에스컬레이션",
    "halted": "긴급정지",  # 킬스위치(2026-12-15)
    "cancelled": "취소", "approved": "승인", "onboarded": "온보딩", "reactivated": "다시 쓰기", "imported": "가져오기", "withdrawn": "철회",
    "used": "사용", "unlinked": "연결 해제", "linked": "연결", "succeeded": "성공", "submitted": "제출",
    "stalled": "멈춤", "saved": "저장", "revoked": "폐기", "reverted": "되돌림", "resumed": "재개",
    "proposed": "제안", "offboarded": "퇴사 처리", "occurred": "발생", "migrated": "전환", "locked": "잠김",
    "left": "나감", "ingested": "등록", "indexed": "색인", "delegated": "위임", "deduplicated": "중복 제거",
    "confirmed": "확정", "committed": "커밋", "applied": "적용", "activated": "켜기", "accepted": "수락", "acked": "확인",
    "changes": "고칠 점", "autonomy": "자율 등급", "personnel": "인사", "order": "발령", "unit": "부서", "closed": "없앰", "placement": "배치", "role": "계정 유형", "hr": "인사 관리자 권한",  # 조직(2026-12-11)
    "dismissed": "무시", "retired": "끄기", "sent": "보냄", "skipped": "건너뜀", "pending": "대기",
}

ACTION_OVERRIDES: dict[str, str] = {
    "user_provisioned_via_sso": "SSO로 계정 자동 생성",  # 2026-12-29
    "human_capacity_set": "사람 업무 한도 설정",
    "local_only_updated": "로컬 모델 전용 설정 수정",
    "tool_approval_updated": "도구 실행 방식(사람 확인) 수정",
    "pipeline_stage_awaiting_approval": "파이프라인 단계 결재 대기",
    "approval_self_decided_sole_approver": "결정할 다른 결재권자가 없어 요청자가 직접 결재",  # 2026-12-03
    "work_job_cancelled": "작업 목록에서 작업 중단",  # 2026-12-06
    "delete_cleanup": "지우기 전 정리(배정 취소·파이프라인 중단)",  # 2026-12-09
    "task_criteria_updated": "할 일 받아들일 조건 수정",  # 2026-12-09
    "deliverable_code_outcome": "코드 결과물의 실제 결과(PR 병합·CI)",  # 2026-12-09
    "pipeline_run_returned_to_stage": "파이프라인을 앞 단계로 되돌려 다시 진행",  # 2026-12-06
    "pipeline_run_stage_edited_and_restarted": "파이프라인 단계 결과물을 직접 고쳐 다음 단계로 진행",  # 2026-12-26
    "work_call_cancelled": "작업 목록에서 모델 호출 중단",  # 2026-12-06
    "task_requires_human_judgment_updated": "할 일 사람 판단 필요 여부 수정",
    "conversation_message_saved_as_deliverable": "대화 메시지를 결과물로 저장",
    "conversation_transferred_to_brief": "대화를 업무 요청으로 전환",
    "deliverable_committed_to_repository": "결과물을 저장소에 커밋",
    "comment_triggered_execution_started": "댓글로 실행 시작",
    "comment_triggered_execution_failed": "댓글로 시작한 실행 실패",
    "agent_created_directly": "에이전트 직접 생성",
    "assignment_requested_with_warning": "배정 요청(경고 있음)",
    "stage_lesson_activated": "배운 점 켜기",
    "stage_lesson_dismissed": "배운 점 무시",
    "stage_lesson_retired": "배운 점 끄기",
    "stage_example_active": "좋은 결과 예시 켜기",
    "stage_example_dismissed": "좋은 결과 예시 무시",
    "stage_example_retired": "좋은 결과 예시 끄기",
    "stage_action_sent": "결재 후 실행 동작 보냄",
    "stage_action_failed": "결재 후 실행 동작 실패",
    "stage_action_set": "결재 후 실행 동작 설정",
    "stage_action_removed": "결재 후 실행 동작 제거",
    "human_pool_updated": "사람 정보 수정",
    "human_pool_imported": "인사 자료 가져오기",
    "retention_purge_executed": "보존 기간 지난 기록 정리",
    "login_locked": "로그인 잠김(여러 번 실패)",
    "audit_log_exported": "활동 기록 내보내기",
    "legal_evidence_package_exported": "법적 증거 패키지 내보내기",  # 2.7(2026-12-15)
    "run_time_reallocation_set": "아낀 시간 재배치 메모 입력",  # 2.9(2026-12-15)
    "morale_check_recorded": "사기·역량유지 분기 점검 기록",  # 2.8(2026-12-15)
    "agent_requalified_passed": "분기 재인증 통과",  # 2.4(2026-12-16)
    "agent_probation_error_reviewed": "수습 중 반려 판정(표기 오류·결과를 바꾸는 오류)",  # LCY-03(2026-12-19)
    "agent_requalified_failed": "재인증 미달 — 자동 강등",  # 2.4(2026-12-16)
    "document_tier_promoted": "지식 문서 티어 승급",  # 1.3(2026-12-16)
    "document_tier_confirmed": "지식 문서 장기 티어 1차 확인",  # 3.3(2026-12-16)
    "agent_level_pending_owner_confirm": "고위험 에이전트 등급 상향 — 책임자 확인 대기",  # 5.2(2026-12-16)
    "agent_level_pending_second_signer": "에이전트 등급 상향 — 다른 관리자 서명 대기",  # ACC-03(2026-12-17)
    "agent_level_pending_self_recheck": "에이전트 등급 상향 — 하루 뒤 본인 재확인 대기",  # ACC-07(2026-12-19)
    "agent_halt_reason_added": "긴급정지 이유 기록",  # ACC-04(2026-12-19)
    "org_policy_retention_changed": "활동 기록 보존 기간 변경",  # 2026-12-19
    "agent_self_signed_sole_admin": "에이전트 자기 서명 예외(관리자 한 명)",  # ACC-03(2026-12-17)
    "agent_owner_lost_demoted": "책임자를 잃어 '검토 후 사용'으로 강등",  # ACC-02(2026-12-17)
    "agent_probation_ended": "에이전트 수습 종료",  # LCY-03(2026-12-17)
    "model_version_changed": "모델 버전 변경",  # LCY-06(2026-12-17)
    "agent_fallback_set": "에이전트 대체 담당자 지정",  # LCY-09(2026-12-17)
    "agent_ops_note_saved": "에이전트 인계 메모 저장",  # ACC-08·LCY-09(2026-12-19)
    "value_card_empty_first_run": "가치 가설 카드가 빈 채 처음 실행",  # VAL-01(2026-12-19)
    "agent_halt_drill": "에이전트 정지 훈련",  # LCY-09(2026-12-17)
    "incident_step_completed": "사고 대응 단계 완료",  # LCY-10(2026-12-17)
    "incident_roles_set": "사고 대응 역할표 변경",  # LCY-10(2026-12-17)
    "value_hypothesis_saved": "가치 가설 카드 저장",  # VAL-01·03(2026-12-17)
    "data_exported_all": "데이터 통째로 내보내기",  # VAL-06(2026-12-17)
    "document_source_set": "지식 원문 출처 지정",  # KNW-01(2026-12-17)
    "knowledge_retention_set": "지식 보존기한 정책 변경",  # KNW-06(2026-12-17)
    "knowledge_retention_expired": "보존기한 지난 지식 만료 처리",  # KNW-06(2026-12-17)
    "knowledge_leaver_policy_applied": "떠난 사람이 남긴 지식 처리",  # KNW-07(2026-12-17)
    "automated_decision_flag_set": "'자동화된 결정' 표시 변경",  # PPL-05(2026-12-17)
    "personnel_reduction_before_requalification": "재인증 전 업무 변경·감축 발령",  # PPL-01(2026-12-17)
    "portfolio_decision_recorded": "월간 포트폴리오 다음 결정 기록",  # GOV-01(2026-12-17)
    "org_policy_oversight_changed": "감독 부하 상한·표본 검토율 변경",  # 2026-12-19
    "decision_rights_set": "결정권 매트릭스 변경",  # ACC-05
    "concurrent_role_confirmed": "겸임자 근거 제3자 확인",  # ACC-06
    "red_line_added": "금지선 지정",  # GOV-04
    "red_line_removed": "금지선 해제",  # GOV-04
    "tool_provenance_reviewed": "도구 출처 확인·검토",  # SEC-04
    "vendor_contract_checked": "벤더 계약 항목 확인",  # GOV-05
    "org_check_recorded": "조직 확인 항목 기록",  # SEC-07·PPL-02·03·10·GOV-05(2026-12-17)
    "decision_objection_filed": "자동화된 결정 거부·설명 요구 접수",  # PPL-05
    "decision_objection_answered": "자동화된 결정 거부·설명 요구 답변",  # PPL-05
    "agent_security_downgraded": "보안 테스트 실패 — '초안만'으로 자동 강등",  # SEC-05(2026-12-17)
    "agent_risk_tier_changed": "에이전트 리스크 등급 변경",  # 1.1(2026-12-16)
    "tool_risk_tier_changed": "도구 리스크 등급 변경",  # 1.1(2026-12-16)
    "model_risk_tier_changed": "모델 리스크 등급 변경",  # 1.1(2026-12-16)
    "inbound_human_handoff_detected": "고객 메일에서 '사람과 통화' 요청 감지",  # 2.6(2026-12-16)
    "agent_action_cross_checked": "킬스위치·재인증 강등 — 다른 사람의 재확인",  # 3.2(2026-12-16)
    "incident_postmortem_created": "사고 포스트모템 작성",  # 3.5(2026-12-16)
    "knowledge_candidate_linked_as_confirmation": "지식 후보를 기존 문서의 독립 확인으로 연결",  # section 6(2026-12-16)
    "pipeline_schedule_paused": "정기 실행 멈춤(만든 사람 점검)",
    "automation_trigger_paused": "이벤트 트리거 멈춤(만든 사람 점검)",
    "inbound_trigger_paused": "외부 입력 트리거 멈춤(만든 사람 점검)",
    "pipeline_schedule_transferred": "정기 실행 넘김",
    "automation_trigger_transferred": "이벤트 트리거 넘김",
    "inbound_trigger_transferred": "외부 입력 트리거 넘김",
    "task_schedule_updated": "할 일 기한·예상 시간 수정",  # schedule = 정기 실행이 아니라 할 일 일정
    "assignment_confirmed_by_boss": "상사가 부하에게 바로 배정",
    "assignment_declined": "맡은 사람이 배정을 돌려줌",
    "brief_updated": "업무 요청 수정",
    "brief_withdrawn": "업무 요청 거둠",
    "brief_declined": "업무 요청 돌려보냄",
    "brief_done": "업무 요청 완료 확인",
    "brief_started": "업무 요청을 파이프라인으로 시작",
    "task_full_approval_line_set": "중요한 업무 설정",
    "agent_start_failed": "맡긴 에이전트를 시작하지 못함",
    "run_limits_changed": "구성원 실행 한도 변경",
    "pipeline_trial_started": "파이프라인 시운전 시작",
    "pipeline_example_added": "예시 업무 추가",
    "pipeline_example_deleted": "예시 업무 삭제",
    "pipeline_examples_started": "예시 업무로 품질 비교 시작",
    "pipeline_examples_stopped": "예시 업무로 품질 비교 중단",
    "pipeline_examples_auto_changed": "예시 업무 자동 비교 설정 변경",
    "pipeline_released_by_exception": "시운전 없이 파이프라인 켬(예외)",
    "assignment_confirmed_by_run": "파이프라인 실행으로 배정 확정",  # 2026-12-10
    "pipeline_schedule_fired": "파이프라인 정기 실행 작동",
}

SUBJECT_LABELS: dict[str, str] = {
    "personnel_order": "인사 발령", "org_unit": "부서", "job_level": "직급·직책", "goal": "목표", "personal_helpers": "내 도우미",
    "agent_pool": "에이전트", "agent_execution_jobs": "에이전트 실행 작업", "ai_budget_config": "AI 사용 한도",
    "api_keys": "API 키", "approval": "결재", "assignment": "배정", "automation_triggers": "이벤트 트리거",
    "auxiliary_llm_config": "보조 모델 설정", "fallback_llm_config": "백업 모델 설정", "briefs": "업무 요청", "calendar_feeds": "캘린더",
    "code_repositories": "코드 저장소", "config_check": "설정 점검", "conversation_jobs": "대화 작업",
    "conversation_messages": "대화 메시지", "conversation_participants": "대화 참여자", "conversations": "대화",
    "crew_run": "Crew 실행", "data_connections": "사내 DB 연결", "deliverable": "결과물", "deliverables": "결과물",
    "deliverable_comments": "결과물 댓글", "documents": "문서", "embedding_config": "임베딩 설정",
    "evaluation_config": "평가 기준", "human_pool": "사람", "inbound_triggers": "외부 입력 트리거", "job": "작업",
    "job_item": "작업 항목", "knowledge_chunks": "지식 조각", "knowledge_submissions": "지식 제출",
    "language_qa": "언어 검수", "mail_inboxes": "메일 수신함", "model_registry": "모델 등록",
    "numeric_check": "숫자 점검", "org_policy": "조직 정책", "pipeline_run": "파이프라인 실행",
    "pipeline_runs": "파이프라인 실행", "pipeline_run_stage": "파이프라인 단계 실행",
    "pipeline_schedules": "정기 실행", "pipeline_stage": "파이프라인 단계", "pipeline_stages": "파이프라인 단계",
    "pipeline_template": "파이프라인", "platform_llm_config": "기본 모델 설정", "process_change": "프로세스 변경",
    "process_value_settings": "프로세스 비용 설정", "rag_search_config": "검색 설정",
    "resource_settings": "자원 설정", "skill_pool": "스킬", "stage_example": "좋은 결과 예시",
    "stage_lesson": "배운 점", "system": "시스템", "task": "할 일", "tasks": "할 일",
    "task_dependencies": "할 일 선행 관계", "task_participants": "할 일 참여자", "team": "팀", "tool_pool": "도구", "tool_call_request": "도구 실행 요청",
    "user": "사용자", "users": "사용자",
}


def unknown_words(code: str) -> list[str]:
    if code in ACTION_OVERRIDES:
        return []
    return [w for w in code.split("_") if w not in WORDS]


def action_label(code: str) -> str:
    """동작 코드 → 한국어 이름. 모르는 단어가 있으면 코드 그대로."""
    if code in ACTION_OVERRIDES:
        return ACTION_OVERRIDES[code]
    if unknown_words(code):
        return code
    return " ".join(w for w in (WORDS[p] for p in code.split("_")) if w)


def subject_label(subject_type: str) -> str:
    return SUBJECT_LABELS.get(subject_type, subject_type)
