"""Pydantic v2 요청 모델 — v4(전체) 범위까지 다룬다."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


# 사용자 요청(2026-10-27, "사람의 경우 ID는 향후 사번 적용 예정으로
# 8자리~12자리 입력 및 표시 가능해야 함") — HumanPoolCreate/Update
# 둘 다 쓰는 검증. 아직 전사 사번 체계가 없는 사람도 많아(비워두면
# 통과) 선택 필드고, 값을 주면 형식만 확인한다(실제 사번 발급 여부는
# 이 플랫폼이 알 수 없음).
# 2026-11-21 설정화("사번 형식 … 설정화 진행해줘") — 형식은 `org_policy`(admin이 "운영
# 관리"에서 바꿈)가 정한다. 기본값은 위 결정 그대로 숫자 8~12자리.
def _validate_employee_id(value: str | None) -> str | None:
    from hair_platform import org_policy

    return org_policy.validate_employee_id(value)


def _validate_nonblank_username(value: str) -> str:
    """실측 버그(2027-01-02, 직접 테스트 — `POST /api/users`에 `""`나 공백만 있는
    username을 보내도 201로 계정이 만들어졌다). 로그인 자체가 뜻이 없는 빈 계정을
    막는다 — 앞뒤 공백은 잘라 저장한다(로그인 때 입력한 공백도 같은 계정을 가리키게)."""
    stripped = value.strip()
    if not stripped:
        raise ValueError("username은 비어 있을 수 없습니다")
    return stripped


LlmProvider = Literal["anthropic", "openai", "ollama"]
# 사용자 요청(2026-10-07, "HAIR 협업 결과물이 코드, 마크다운, PPT, HTML
# 등 다양할 수 있을텐데... Tier 2까지 진행해줘") — `deliverables.
# content_type`과 같은 값 집합. 실제 파일(PPT 등) 생성·저장은 범위
# 밖(Tier 3)이라 여기엔 없다 — "code"는 신택스 하이라이팅만 된 텍스트로
# 저장·표시되는 것이지 실행 가능한 파일이 아니다.
ContentType = Literal["text", "markdown", "html", "code"]
GeneratorFramework = Literal["stub", "simple_llm", "tools"]
CrewProcess = Literal["sequential", "hierarchical"]
McpTransport = Literal["sse", "streamable-http"]
ToolPoolKind = Literal["mcp_stdio", "mcp_remote", "native", "custom_python"]
AugmentationMode = Literal["tool", "always", "none"]
# 사용자 요청(2026-11-11, "스킬과 도구를 SW개발업무와 일반업무로 구분하고
# 필터링 되도록 개선") — `sw_dev`는 코드/아키텍처/테스트/Gate 채점 등
# 개발 산출물 전용, `general`은 도메인 무관 지식업무(조사·전략·보고서
# 등).
PoolCategory = Literal["sw_dev", "general"]


class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreate(BaseModel):
    """조직도 코드 재점검 후 신규 — `users.manager_id`를 Web UI로 채울 수 있는
    유일한 경로였던 부트스트랩 스크립트 의존을 없앤다(ADMIN 전용)."""

    username: str
    password: str
    role: Literal["admin", "manager", "member", "viewer"]
    manager_id: int | None = None
    # 사용자 요청(2026-10-27, "사용자 등록에 사번 입력 및 표시되도록
    # UI개선") — human_pool과 같은 선택 필드(아직 사번 체계가 없는
    # 사람도 많음).
    employee_id: str | None = None

    _check_username = field_validator("username")(_validate_nonblank_username)
    _check_employee_id = field_validator("employee_id")(_validate_employee_id)


class ManagerUpdate(BaseModel):
    """결재라인 자동라우팅이 참조하는 `users.manager_id`를 갱신한다(ADMIN 전용)."""

    manager_id: int | None = None


class MyPasswordChange(BaseModel):
    """내 비밀번호 바꾸기(2026-11-27, 사용성 평가 13번) — 지금 비밀번호를 확인한 뒤 바꾼다."""

    current_password: str
    new_password: str


class UserPasswordReset(BaseModel):
    """사용자 요청(2026-09-29, "비밀번호 조회/초기화 기능 추가 필요") —
    비밀번호는 bcrypt 해시라 "조회"는 원리상 불가능하다(평문을 저장하지
    않음). "초기화"만 제공한다 — 관리자가 새 비밀번호를 지정하면 그
    사용자에게 별도 채널로 전달하는 방식(ADMIN 전용)."""

    password: str


class UserEmployeeIdUpdate(BaseModel):
    """사용자 요청(2026-10-27, "사용자 등록에 사번 입력 및 표시되도록
    UI개선") — 등록 시점에 비워뒀거나 나중에 바로잡아야 할 때 쓰는
    전용 엔드포인트(`.../manager`, `.../password`, `.../status`와 같은
    "필드 하나당 PATCH 하나" 관례)."""

    employee_id: str

    _check_employee_id = field_validator("employee_id")(_validate_employee_id)


class UserStatusUpdate(BaseModel):
    """사용자 요청(2026-09-29, "사용자 삭제 기능 필요") — `users.id`는
    audit_log/assignments/approvals/human_pool.user_id에서 NOT NULL로
    참조돼 하드 삭제가 불가능하다(감사 이력 보존과 충돌). Human/
    Agent Pool의 오프보딩과 같은 "비활성화" 방식을 쓴다(ADMIN 전용)."""

    is_active: bool


class BriefSubmission(BaseModel):
    """규칙기반 스텁. 실제 LLM 기반 해석기 연동은 이후 버전에서 이뤄진다."""

    # 실측 버그(2027-01-02, 직접 테스트) — 길이 제한이 전혀 없어 15만 자도 그대로 201로 들어가,
    # 업무 요청 목록 화면이 그 전체를 그대로 돌려받았다. 다른 자유 입력 필드("request", 778·789행)와
    # 같은 2만 자로 맞춘다 — 일반적인 업무 요청 본문으로 충분히 넉넉한 길이다.
    raw_text: str = Field(max_length=20_000)
    # 대화에서 전환한 업무 요청(2026-11-23, P1-4) — 어느 대화에서 왔는지 남기고 대화에 전환 사실을 적는다.
    source_conversation_id: int | None = None


class ApiKeyCreate(BaseModel):
    """개인 API 키 발급(2026-11-23, P1-5) — 이름은 용도 표시용(예: "주간 실적 cron")."""

    name: str


class NotifyConfigUpdate(BaseModel):
    """외부 알림 웹훅(2026-11-23, P1-5) — 빈 URL이면 알림을 끈다."""

    webhook_url: str = ""
    events: list[str] = []
    # 메일 수신자(2026-11-24, P1-5) — None이면 기존 값 유지(예전 클라이언트 호환), []면 메일 끔.
    emails: list[str] | None = None


class AutomationTriggerCreate(BaseModel):
    """이벤트 트리거(2026-11-24, P1-5) — 이벤트가 생기면 action 파이프라인을 새 할 일로 시작."""

    name: str = Field(min_length=1, max_length=100)
    event: str
    source_template_id: int | None = None
    action_template_id: int
    role_name: str = Field(min_length=1, max_length=100)
    brief_text: str = Field(min_length=1, max_length=4000)


class PipelineScheduleCreate(BaseModel):
    """정기 실행(2026-11-23, P1-5). `interval`: daily/weekdays/weekly, `weekday`: 0=월~6=일(weekly만)."""

    name: str
    pipeline_template_id: int
    brief_text: str
    role_name: str
    interval: str
    time_hhmm: str
    weekday: int | None = None


class ConfigCheckApply(BaseModel):
    """기본 구성 점검 결과 중 반영할 항목 id 목록(2026-11-23, P2-10)."""

    item_ids: list[str]


class ActiveToggle(BaseModel):
    active: bool


class BriefDraftRequest(BaseModel):
    """대화 → 업무 요청 초안(2026-11-23, P1-4). `message_ids`를 비우면 대화 전체.
    `use_llm`이면 대화 기본 모델로 구조화한다(비용 발생)."""

    message_ids: list[int] | None = None
    use_llm: bool = False


class HumanPoolCreate(BaseModel):
    """Human Pool 온보딩 폼.

    `user_id`는 사용자 보고(2026-10-06, "사람 인력으로 등록되어 있지만
    사용자 관리에 등록되지 않은 경우 로그인도 안 돼 일을 할 수 없다")로
    확인한 구조적 갭을 메운다 — 이전엔 Human Pool 등록이 로그인 계정과
    완전히 무관해서, 계정 연결을 깜빡해도 매칭·배정·승인까지 전부
    경고 없이 통과됐다. 등록 시점에 바로 기존 계정을 골라 연결할 수
    있게 해 그 갭을 줄인다(여전히 optional — 계정 없는 순수 인력 계획
    레코드도 기존처럼 가능)."""

    name: str
    role: str
    skill_tags: list[str] = []
    availability: str = "available"
    cost_estimate: float = 0.0
    manager_id: int | None = None
    user_id: int | None = None
    employee_id: str | None = None
    department: str | None = None  # 부서(2026-11-29, AI Native 프로세스 혁신 Phase C — 회사 전체 AI 활용 현황)

    _check_employee_id = field_validator("employee_id")(_validate_employee_id)


class HumanPoolUpdate(BaseModel):
    """코드 재점검(R3)에서 발견 — Agent Pool엔 onboard/deprecate 라이프사이클이
    있는데 Human Pool엔 생성 후 수정할 방법이 전혀 없던 비대칭을 없앤다.
    전부 optional — 보낸 필드만 갱신한다.

    `user_id`는 협업 워크스페이스 구현(사용자 요청, 2026-09-28) 중 발견한
    진짜 갭을 메운다 — `human_pool.user_id`(`review_for_member()`가 이미
    참조하던 컬럼)를 실제로 채울 API가 지금까지 전혀 없었다(항상 NULL).
    이 필드가 없으면 어떤 Human Pool 레코드도 로그인 계정과 연결될 수 없어
    "내 성과점수 조회"도, 이번 협업 워크스페이스의 "내 업무"도 사람
    쪽 결과를 절대 낼 수 없었다.

    `manager_id`는 사용자 요청(2026-09-29, "admin, 사용자 계정을 정리해줘")
    으로 계정을 정리하려다 발견한 같은 종류의 갭을 메운다 — `GET
    /api/org-chart`(`app.py`)는 이미 `human_pool.manager_id`를 읽어 사람을
    관리자별로 묶는데, 그 값을 채울 API가 `users.manager_id`용
    `PATCH /api/users/{id}/manager`만 있었고 `human_pool` 쪽엔 전혀
    없었다(스키마엔 컬럼이 처음부터 있었지만 항상 NULL — 모든 사람이
    "관리자 없음" 버킷에 뭉뚱그려짐)."""

    role: str | None = None
    skill_tags: list[str] | None = None
    availability: str | None = None
    cost_estimate: float | None = None
    user_id: int | None = None
    manager_id: int | None = None
    employee_id: str | None = None

    _check_employee_id = field_validator("employee_id")(_validate_employee_id)
    department: str | None = None  # 부서(2026-11-29) — 빈 문자열이면 지움

class ApprovalDecision(BaseModel):
    """`reason`(2026-10-07, 실사용 리뷰로 발견한 갭) — 결재자가 그
    subject(assignment/deliverable)의 task 참가자가 아닌 경우가 흔한데
    (결재 체인은 조직도 기준이지 참가 여부와 무관), 참가자 전용인 댓글
    기능으로는 반려 사유를 전혀 남길 수 없었다. 비워도 되는 선택
    필드 — 주면 감사로그에 남고, `subject_type='deliverable'`이면
    그 산출물의 댓글 타임라인에도 결재자 자격으로(참가자 여부 무관)
    남는다(`deliverables.record_decision_comment()`)."""

    approve: bool
    reason: str | None = None
    # 수치 근거 확인(2026-12-02) — 근거로 재현되지 않은 숫자가 있는 결과를 승인할 때, 걸린 숫자마다(순서대로)
    # "correct"(확인해 보니 맞음) 또는 "corrected"(고쳐야 함/고침). 걸린 숫자가 없으면 비워 둔다.
    numeric_confirmations: list[str] | None = None
    # 결재 후 실행 동작(2026-11-27, 4단계 — `stage_actions`): 참일 때만 승인과 함께 메일·웹훅을 실제로 보낸다.
    run_action: bool = False
    # 앞 단계로 되돌리기(2026-12-06) — 파이프라인 단계를 반려할 때만. 그 단계(지금 단계나 앞 단계)부터 고쳐 다시 진행한다.
    return_to_stage_id: int | None = None
    # 되돌아간 단계를 사람이 직접 고쳐 쓰기(2026-12-26, 사용자 요청 "진행 중인 실행에서도 앞 단계를 당장 직접 수정") —
    # 주면 그 단계를 AI가 다시 쓰지 않고 이 글 그대로 확정한 뒤 그 다음 단계로 넘어간다. `return_to_stage_id`와 함께만 쓴다.
    return_to_stage_content: str | None = None


class TaskItem(BaseModel):
    """Resource Designer가 산출한 Task 분해 결과 한 건(후보 매칭 미포함).

    `depends_on_index`(사용자 요청, 2026-11-04, "업무 분해 단위 가이드" —
    로드러너 게임 데모에서 복잡한 업무를 통째로 Task 하나에 몰아넣었던
    문제 보완) — 같은 `TaskDecomposition.tasks` 배열 안의 다른 항목을
    가리키는 0-based 인덱스(선행 작업). `task_dependencies`는 이미
    존재하는 표시용 기능이고(강제 차단 없음 — `dashboard.bottlenecks()`
    경고용), 이 필드는 그걸 Task 생성 시점에 바로 연결할 수 있게 할
    뿐이다."""

    role_name: str
    required_skills: list[str] = []
    headcount: int = 1
    depends_on_index: int | None = None
    # 기한·예상 시간(2026-11-27, Resource Management Phase B) — 선택.
    due_date: str | None = None
    estimate_hours: float | None = None


class TaskDecomposition(BaseModel):
    """매니저가 검토·조정한 Task 분해 결과 전체."""

    tasks: list[TaskItem]

    @model_validator(mode="after")
    def _validate_depends_on_index(self) -> TaskDecomposition:
        n = len(self.tasks)
        for i, item in enumerate(self.tasks):
            if item.depends_on_index is None:
                continue
            if not (0 <= item.depends_on_index < n):
                raise ValueError(
                    f"depends_on_index가 범위를 벗어났습니다: {item.depends_on_index}"
                )
            if item.depends_on_index == i:
                raise ValueError("자기 자신을 선행 작업으로 지정할 수 없습니다")
        return self


class ResourceCandidate(BaseModel):
    """Human Pool·Agent Pool 공통 인터페이스.

    `user_id`는 사용자 보고(2026-10-06, "매칭/배정 화면에도 계정 미연결
    경고 추가해줘")로 추가했다 — `type="human"`인데 `user_id`가 `None`이면
    로그인 계정이 연결 안 된 사람 인력이라, 매칭·배정이 돼도 당사자가
    "내 업무"에서 그 일을 볼 방법이 없다. Agent는
    로그인 계정 개념이 없어 항상 `None`이다.

    `name`은 사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나
    에이전트명이 표시되지 않는 경우도 있어") — `role`은 직무 타이틀(예:
    "백엔드 개발자")이라 같은 역할의 사람이 여럿이면 매칭 결과 화면에서
    ID 숫자로만 구분해야 했다. `human_pool.name`(실제 사람 이름)을 채워
    그 갭을 메운다. Agent는 역할명(`role_name`)이 곧 식별자라 별도
    `name`이 없다(`None`으로 둔다 — 화면에서는 `role`을 그대로 쓴다)."""

    id: int
    type: Literal["human", "agent"]
    role: str
    is_available: bool
    cost: float
    skill_tags: list[str]
    performance_score: float | None = None
    user_id: int | None = None
    name: str | None = None
    # 사용자 요청(2026-10-27, "다룬 테이블도 ID 표기되는 것이 남아
    # 있는지 확인") — human은 human_pool.employee_id, agent는
    # agent_pool.code(화면에서 미입력이면 "#id"로 폴백).
    code: str | None = None
    # 용량·부하·부재(2026-11-27, Resource Management Phase A — `resource_capacity`). 없으면(None) 매칭은 예전과 같다.
    active_tasks: int | None = None          # 확정 배정 중 끝나지 않은 할 일 수
    capacity: int | None = None              # 사람: 동시에 맡을 수 있는 할 일 수
    absent_until: str | None = None          # 오늘 부재 중이면 종료일(YYYY-MM-DD)
    absent_from: str | None = None           # 2주 안에 시작하는 부재의 시작일
    queue_wait_seconds: float | None = None  # Agent: 로컬 모델 줄의 지금 예상 대기
    performance_source: str | None = None    # 적합도 출처(관리자 입력 / 자동 — 근거)
    skill_levels: dict[str, int] | None = None  # 스킬 숙련도(2026-11-28, `skill_levels` — 1 입문 ~ 4 전문)


class AssignmentRequest(BaseModel):
    """배분 화면에서 매니저가 후보를 배정 요청한다(상태는 항상 requested로 시작).

    사용자 요청(2026-10-06, 다자간 팀 협업 기획 Phase 1+2)으로
    `resource_type`에 `"team"`을 추가했다 — `resource_id`는 이때 `teams.id`다.
    `team_leader_id`는 팀 배정의 결재 주체(비워두면 요청자 본인이
    기본값). `replaces_assignment_id`는 "다중 confirmed 허용"으로 바뀐
    뒤에도 "이 배정이 저 배정을 명시적으로 교체한다"를 표현하는 선택적
    필드 — 비워두면 기존 confirmed 배정들과 그냥 공존한다(교체 아님).

    사용자 요청(2026-10-29, "파이프라인을 assignments.resource_type에
    추가")으로 `"pipeline"`을 추가했다 — `resource_id`는 이때
    `pipeline_templates.id`다. 사람/Agent/Team 배정과 동일하게 결재
    체인을 거치고, 체인의 마지막 단계가 승인되는 순간
    `pipeline_runtime.start_pipeline_run()`이 트리거된다(`app.py`의
    `decide_approval()` 참고). 소유자 개념이 없어 `team_leader_id`는
    쓰지 않는다(결재 주체는 항상 `requested_by`)."""

    resource_type: Literal["human", "agent", "team", "pipeline"]
    resource_id: int
    team_leader_id: int | None = None
    replaces_assignment_id: int | None = None
    start: bool = False  # 에이전트 배정이 확정되면 바로 일을 시작한다(2026-12-11)


class DelegateAgentRequest(BaseModel):
    """ "위임"(결재 없는 경량 연결, `AssignmentRequest`의 "배정"과
    대칭). Agent 전용이라 `resource_type` 선택지가 없다."""

    agent_id: int


class TeamLeaderUpdate(BaseModel):
    team_leader_id: int


class AssignmentCancelRequest(BaseModel):
    reason: str | None = None


class TeamCreate(BaseModel):
    """사용자 요청(2026-10-29, "TF팀을 teams의 확장으로") — `task_id`/
    `brief_id` 중 하나라도 주면 그 업무에 종속된 TF팀(생성 즉시
    `pending_onboarding`)으로, 둘 다 비우면 기존처럼 재사용 가능한
    범용 팀(생성 즉시 `active`)으로 만들어진다. `teams.create_team()`
    참고."""

    name: str
    description: str = ""
    task_id: int | None = None
    brief_id: int | None = None


class TeamActiveUpdate(BaseModel):
    is_active: bool


class TeamDefaultsUpdate(BaseModel):
    """사용자 요청(2026-10-20, "고급 에이전트 관리") — 지금까지 "팀 Agent
    실행"을 누를 때마다 process·매니저를 매번 새로 골라야 했다. 팀에
    기본값을 저장해두면 실행 화면이 이 값을 미리 채우고(여전히 그
    자리에서 바꿀 수 있다), `@팀멘션`도 이 매니저를 우선 쓴다
    (`teams.manager_agent_id_for_team()` 참고). 부분 갱신
    (`exclude_unset=True`로 읽는다) — `None`을 명시적으로 보내면 그
    기본값을 지운다(다시 매번 선택/기존 자동 추정으로 되돌림).

    `pipeline_template_id`(2026-10-29) — 이 팀을 파이프라인에 연결한다
    (`@팀멘션`이 단발 실행 대신 그 파이프라인을 타게 됨). 과거엔 팀
    이름이 "자율 개발 크루"일 때만 1회성 마이그레이션으로 세팅됐는데,
    이제 어느 팀이든 이 필드로 설정할 수 있다."""

    default_process: CrewProcess | None = None
    pipeline_template_id: int | None = None
    default_manager_agent_id: int | None = None


class TeamMemberAdd(BaseModel):
    member_type: Literal["human", "agent"]
    member_id: int
    role_label: str = ""


class TeamMemberReorder(BaseModel):
    """사용자 요청(2026-10-21, "팀 워크플로우 노드 캔버스") — 이 팀의
    현재 Agent 타입 멤버(team_members.id) 전체를 원하는 순서로 나열한
    리스트. `teams.reorder_team_members()` 참고."""

    member_row_ids: list[int]


class DeliverableCreate(BaseModel):
    """협업 워크스페이스(사용자 요청, 2026-09-28) — 사람이 작성한 결과물을
    올린다.

    `content_type`(2026-10-07, Tier 2)은 작성자가 직접 고른다 — 사람이
    쓰는 글이라 LLM 프롬프트 지시가 필요 없고, 본인이 뭘 썼는지 가장
    잘 안다."""

    content: str
    content_type: ContentType = "text"


class DeliverableCommentCreate(BaseModel):
    """협업 워크스페이스 — deliverable에 대한 댓글."""

    content: str


class TaskNotesUpdate(BaseModel):
    """2026-10-08 — Task 메모. 결과물이
    아직 없는 단계에서도 참가자들이 맥락/의사결정을 적어두는 자유 텍스트
    공간이다(마크다운으로 렌더링)."""

    notes: str



class TaskCriteriaUpdate(BaseModel):
    """2026-12-09 — 할 일의 받아들일 조건(한 줄에 하나, 평가 개선 H5)."""

    criteria: str = Field("", max_length=4000)

class TaskParticipantInvite(BaseModel):
    """2026-10-08, Phase 2 — 결재가
    필요 없는 가벼운 참가자 초대. `participant_id`는 `participant_type=
    'human'`이면 `users.id`(human_pool.id 아님 — db.py의 task_participants
    테이블 주석 참고), `'agent'`면 `agent_pool.id`."""

    participant_type: Literal["human", "agent"]
    participant_id: int


TaskStatus = Literal["backlog", "queued", "in_progress", "done"]
TaskPriority = Literal["low", "medium", "high", "urgent"]


class TaskStatusUpdate(BaseModel):
    """2026-10-08, Phase 4 — 할 일 보드 칸반 상태."""

    status: TaskStatus


class TaskPriorityUpdate(BaseModel):
    """2026-10-08, Phase 4."""

    priority: TaskPriority


class ConversationMessageContentUpdate(BaseModel):
    """사용자 요청(2026-11-16, "PIP로 배포 가능한 환경에서 생성된
    HTML을 수정할 수 있는 기능") 1단계 — Agent가 만든 메시지(특히
    HTML 프레젠테이션)에 색 대비 등의 버그가 있을 때 소스를 직접
    고쳐 저장한다."""

    content: str


class DeliverableContentUpdate(BaseModel):
    """위와 같은 목적, Task 산출물(deliverable)용.

    `base_content`(2027-01-02, 동시 편집 충돌 감지) — 편집창을 열 때의 내용. 생략하면 충돌 검사를
    하지 않는다(하위 호환)."""

    content: str
    base_content: str | None = None


class ContentFixSuggestRequest(BaseModel):
    """사용자 요청(2026-11-16, "PIP로 배포 가능한 환경에서 생성된
    HTML을 수정할 수 있는 기능" 3단계) — 사람이 직접 고치는 대신
    자연어 피드백("이 부분 색이 안 보여" 등)을 주면 LLM이 수정안을
    만든다. 결과는 저장하지 않는다 — 사람이 검토 후 기존 PATCH 경로로
    직접 커밋해야 한다(`AssistRequest`/`assist()`와 같은 설계)."""

    feedback: str
    provider: str | None = None
    model: str | None = None


class TaskRetryBudgetUpdate(BaseModel):
    """사용자 요청(2026-11-05, 로드맵 9번 "Task 레벨 비용/재시도 예산
    추적") — `None`이면 "예산 해제"(= 제한 없음, 기본값)로 취급한다."""

    max_retry_budget: int | None = None


class TaskHumanJudgmentUpdate(BaseModel):
    """사용자 요청(2026-11-17, "Human Agency Scale... 인간 고유 능력을
    보호하는 Task는 Gate 점수와 무관하게 항상 사람에게 올라가야 한다"
    → "구현 시작") — 켜면 이 Task가 타는 모든 파이프라인 단계가 그
    단계 템플릿의 `requires_human_approval` 설정과 무관하게 항상
    결재를 거친다(`pipeline_runtime._execute_stage_attempt()`)."""

    requires_human_judgment: bool


class TaskDependencyCreate(BaseModel):
    """2026-10-08, Phase 4 — "이 task는
    `depends_on_task_id`가 끝나야 시작할 수 있다". 순환 검사는
    `deliverables.add_task_dependency()`가 한다."""

    depends_on_task_id: int


class AssistRequest(BaseModel):
    """협업 워크스페이스 "LLM으로 도와줘" — `provider`/`model`은 매니저/관리자만
    채울 수 있다(팀원이 채우면 app.py가 400으로 거부, RBAC 결정)."""

    draft_context: str | None = None
    provider: LlmProvider | None = None
    model: str | None = None
    content_type: ContentType = "text"


class GenerateRequest(BaseModel):
    """생성 버튼. 부족한 역할(Task)들을 지정해 배치로 Agent 생성을 트리거한다.

    `framework`(첫 결과물을 만드는 방식): `tools`(기본 — 스킬의 도구를 쓰며 직접 호출 엔진으로 작성, 2026-12-02 #14 E3에서
    CrewAI 방식을 대신함) · `simple_llm`(도구 없이 한 번 답하기) · `stub`(등록만 — AI 호출 없음·무료). 지정하지 않으면
    `use_llm=True`는 simple_llm, 그 밖에는 tools."""

    task_ids: list[int]
    use_llm: bool = False
    framework: GeneratorFramework | None = None
    provider: LlmProvider | None = None
    model: str | None = None


class AgentExecuteRequest(BaseModel):
    """온보딩된 Agent에게 실제 업무를 맡긴다(사용자 요청, 2026-09-26) — 항상
    실제 LLM API를 호출하므로 비용이 발생한다(Ollama는 로컬 실행). provider/
    model을 안 넘기면 그 Agent에 저장된 모델 설정(`AgentModelConfig`로 지정한
    값)을 우선 쓰고, 그것도 없으면 전역 기본값으로 판별한다."""

    prompt: str
    provider: LlmProvider | None = None
    model: str | None = None


class MCPServerConfig(BaseModel):
    """단일 MCP 서버 접속 설정(사용자 요청 2026-09-27 — "crewai-tools의
    MCPServerAdapter... 참조해 mcp 기능을 구현해줘"). `crewai-tools`를 실제
    설치해 `MCPServerAdapter`/`mcpadapt.core.MCPAdapt` 소스를 확인해 결정한
    형태다 — stdio(로컬 프로세스로 접속)면 `command`/`args`/`env`를, SSE·
    streamable-http(원격 URL로 접속)면 `url`/`transport`를 채운다(서버
    하나당 둘 중 하나만 유효). `tool_names`를 비워두면 그 서버의 모든
    도구를 허용하고, 채우면 그 이름들만 필터링한다.

    **정정**: 계획 당시엔 `mcp_servers: list[str]`(서버 식별자
    문자열 목록)로 적어뒀으나, 실제로 `MCPServerAdapter`를 붙여보니 접속
    정보(command/url 등) 자체가 필요해 구조화된 설정으로 바꿨다."""

    command: str | None = None
    args: list[str] = []
    env: dict[str, str] | None = None
    url: str | None = None
    transport: McpTransport = "sse"
    tool_names: list[str] = []


class AgentModelConfig(BaseModel):
    """Agent별 기본 LLM provider/model(+ MCP 서버 설정)을 저장한다(사용자 요청,
    2026-09-26, 2차 — Ollama 추가와 함께 요청된 '모델 설정 기능'; MCP는
    2026-09-27 추가). 비용이 발생하지 않는 설정 전용 엔드포인트다 — 이걸로는
    LLM/MCP를 호출하지 않는다. `mcp_servers`를 아예 안 보내면(None) 기존
    설정을 그대로 둔다 — 빈 배열 `[]`을 보내야 실제로 전부 지운다."""

    provider: LlmProvider
    model: str | None = None
    mcp_servers: list[MCPServerConfig] | None = None


class AgentTuningConfig(BaseModel):
    """사용자 요청(2026-10-13, "생성된 CrewAI 에이전트를 선택해 Finetuning
    하는 기능을 구현해줘" → 명확화: 실제 LLM 가중치 재학습이 아니라 CrewAI
    `Agent`/`LLM`의 동작 파라미터 조정) — `crew_runtime.py`의 CrewAI 생성
    경로(`crewai_agent_generator()`/`run_crew()` 둘 다)에 그대로 전달된다.
    전부 선택 입력이고 `None`이면 CrewAI 기본값을 그대로 쓴다(지정 안 하면
    기존과 100% 동일하게 동작). `stub`/`simple_llm` 프레임워크로 만든
    Agent에는 적용되지 않는다(그 경로엔 애초에 CrewAI Agent 루프가 없다)."""

    max_iter: int | None = None
    max_execution_time: int | None = None
    reasoning: bool | None = None
    # `reasoning=True`의 짝 필드(2026-10-13, "CrewAI Agent가 최대 효과를
    # 발휘하도록 추가로 필요한 부분 분석·개선") — CrewAI 기본값(`None`)은
    # "준비됐다고 판단할 때까지 무제한 재시도"라, `reasoning`만 켜고 이걸
    # 지정하지 않으면 계획 수립 단계가 끝없이 반복될 수 있다.
    temperature: float | None = None
    # 품질 검토(자체 개선, 2026-11-21) — 직접 호출 경로(대화 @멘션·업무 실행)에서
    # 초안을 스킬 기준·결과 품질 기준으로 한 번 더 점검해 고친 최종본을 낸다.
    # LLM 호출이 한 번 더 들어가 시간·비용이 늘어난다(`agent_runtime._self_review`).
    self_review: bool | None = None


class AgentPersonaConfig(BaseModel):
    """사용자 요청(2026-10-20, "CrewAI 에이전트... role, goal, backstory,
    tool... 상세조정하고 수정하기 위한 고급 에이전트 관리 기능") — 지금까지
    `Agent.goal`/`backstory`는 role_name+skill_tags로 매번 자동 생성됐고
    (`crew_runtime._agent_goal()`/`_agent_backstory()`), `Task.
    expected_output`은 플랫폼 전역 하드코딩 문구 하나뿐이었다 — 전부
    관리자가 덮어쓸 방법이 없었다. 부분 갱신(`exclude_unset=True`로
    읽는다) — 필드를 아예 안 보내면 기존 값을 그대로 둔다. **빈
    문자열(`""`)을 명시적으로 보내면** 그 필드를 자동 생성/플랫폼 공통
    기본값으로 되돌린다(`AgentTuningConfig`처럼 `stub`/`simple_llm`
    프레임워크나 솔로 "실행(일 시키기)"에는 적용되지 않는다 — CrewAI
    `Crew` 실행 경로에만 반영된다)."""

    goal: str | None = None
    backstory: str | None = None
    expected_output: str | None = None


class AgentCreateDirect(BaseModel):
    """사용자 요청(2026-10-21, "Agent 직접 생성" — CrewAI Studio UI
    참조) — Brief/Task 분해 없이 role_name·goal·backstory·
    expected_output·skill_tags를 한 번에 입력해 즉시 Agent를
    등록한다. `agent_runtime.create_agent_directly()` 참고."""

    role_name: str
    skill_tags: list[str] = []
    goal: str = ""
    backstory: str = ""
    expected_output: str = ""


class CrewRunRequest(BaseModel):
    """여러 Agent를 CrewAI Crew로 묶어 실제로 협업 실행한다
    (사용자 요청, 2026-09-26, 3차). `agent_ids`와 `task_descriptions`는 순서가
    같아야 한다(N번째 Agent가 N번째 Task를 맡는다). `process="sequential"`이면
    Task.context로 앞 Agent의 산출물이 다음 Agent에게 자동 전달되고,
    `"hierarchical"`이면 매니저가 동적으로 작업을 조율한다(비용 예측이
    더 어려움 — 위 한계 참고). 항상 실제 LLM API를 호출한다(비용 발생)."""

    agent_ids: list[int]
    task_descriptions: list[str]
    process: CrewProcess = "sequential"
    provider: LlmProvider | None = None
    model: str | None = None
    manager_agent_id: int | None = None
    # 사용자 요청(2026-10-20, "crewai의 잠재력을 모두 끌어내고..." — Crew
    # 빌더 로드맵 4단계, "Crew 레벨 고급 옵션") — `memory`는 기본 True로
    # 기존 동작을 유지하되 provider가 openai가 아니어서 OPENAI_API_KEY
    # 없이 쓰려는 경우 꺼둘 수 있게 한다. `planning`은 추가 LLM 호출
    # 비용이 들어 기본 False. `manager_provider`/`manager_model`은
    # `manager_agent_id`가 없을 때(=CrewAI 자동 매니저)만 의미가 있다.
    memory: bool = True
    planning: bool = False
    manager_provider: LlmProvider | None = None
    manager_model: str | None = None
    # 사용자 요청(2026-10-20, "독립 작업 병렬 실행" — Crew 빌더 로드맵
    # 5단계) — `process="sequential"`에서만 의미 있다(검증은
    # `crew_runtime.run_crew()`가 한다). 여기 담긴 Agent id의 Task는
    # async_execution=True로 병렬 실행되고 context 체이닝에서 빠진다.
    parallel_agent_ids: list[int] = []


class AdhocCrewExecuteRequest(BaseModel):
    """사용자 요청(2026-10-20, "crewai의 잠재력을 모두 끌어내고...
    에이전트 그룹(crew 구성)을 직관적으로") — "Crew 빌더" 화면의
    "업무에 바로 실행" 모드가 쓴다. `CrewRunRequest`(즉석 테스트
    샌드박스, `/api/crew/run`)와 같은 입력 모양이지만 `task_id`가
    URL path에 있어 결과가 그 Task의 deliverable+결재 체인으로
    쌓인다는 점이 다르다(샌드박스는 결과가 저장되지 않는다).
    `agent_ids`/`task_descriptions`는 순서가 같아야 한다(N번째 Agent가
    N번째 Task를 맡는다 — `CrewRunRequest`와 동일 관례)."""

    agent_ids: list[int]
    task_descriptions: list[str]
    process: CrewProcess = "sequential"
    provider: LlmProvider | None = None
    model: str | None = None
    manager_agent_id: int | None = None
    content_type: ContentType = "text"
    memory: bool = True
    planning: bool = False
    manager_provider: LlmProvider | None = None
    manager_model: str | None = None
    parallel_agent_ids: list[int] = []
    # 사용자 요청(2026-11-04, "Agent 자가비평" 설계 — 로드러너 게임 데모에서
    # Crew 재시도 때마다 이전에 되던 기능이 조용히 퇴행하던 문제 보완) —
    # 켜면 각 worker의 초안 뒤에 같은 Agent의 검토 Task를 추가한다
    # (`crew_runtime.run_crew()`가 `process="sequential"` + `parallel_
    # agent_ids` 비어있을 때만 지원 — 그 외 조합은 400). 비용 선택권이
    # 없는 단순 토글이라(provider/model override와 다름) member도 설정
    # 가능하다(`app.py`의 supervisor 전용 필드 목록에 넣지 않음).
    self_review: bool = False


class TeamCrewExecuteRequest(BaseModel):
    """사용자 요청(2026-10-07, "crew 실행에서... 복수 그룹 가능하도록
    개선... 사람-에이전트 연동이 가능한 구조인지 확인") — Phase 3.
    이 할 일에
    confirmed로 배정된 팀 중 `team_id` 하나를 골라 그 팀의 Agent
    멤버들을 실제 CrewAI Crew로 실행한다(한 할 일에 팀이 여러 개
    배정돼 있어도 한 번에 하나씩 — 사용자 결정)."""

    team_id: int
    # 사용자 요청(2026-10-20, "고급 에이전트 관리") — `None`이면 "명시
    # 안 함"으로 구분해, 팀에 저장된 `default_process`(없으면
    # "sequential")로 폴백한다(이전엔 항상 "sequential" 고정값이라 팀
    # 기본값을 구분해 쓸 방법이 없었다).
    process: CrewProcess | None = None
    provider: LlmProvider | None = None
    model: str | None = None
    manager_agent_id: int | None = None
    content_type: ContentType = "text"
    memory: bool = True
    planning: bool = False
    manager_provider: LlmProvider | None = None
    manager_model: str | None = None


# 2026-11-26(P1-7 4단계): 병행 위임(parallel_delegated) 제거 — 계획 분담(plan_merge)으로 대체. 예전엔 plan_merge가
# 여기 빠져 있어 화면에 선택지가 있는데도 API가 422로 거부했다(단계를 새로 만들 수 없었음).
PipelineStageMode = Literal["single", "sequential_relay", "plan_merge", "human"]  # human — 사람 작업 단계(2026-11-29)
# A-G(agent-evaluator) + 플랫폼이 직접 재는 점수(2026-11-22 — 마이그레이션이 단계에 넣는 값인데
# API가 A-G만 받아, admin이 그 단계의 Gate 목록을 고쳐 저장하면 422가 났다).
GateId = Literal[
    "A", "B", "C", "D", "E", "F", "G",
    "requirements_traceability", "deliverable_runnable", "code_syntax",
    # 결과물 실제 실행(2026-11-27, 개선 계획 3-3) — 기본은 기록만, 단계 Gate에 넣으면 통과 판정에 참여한다.
    "test_execution", "browser_execution",
]


class PipelineTemplateCreate(BaseModel):
    """사용자 요청(2026-10-18, "BMAD-METHOD와 하네스 방법론을 참조해...
    개발 Agent 팀을 구성... 일반화") — "단계(stage) + 역할"만 아는 범용
    파이프라인 템플릿. `domain`은 UI 분류용 자유 텍스트일 뿐 엔진 동작에
    영향 없다(예: "software_dev"/"business_strategy")."""

    name: str
    description: str = ""
    domain: str = "general"


class PipelineTemplateActiveUpdate(BaseModel):
    is_active: bool
    exception_reason: str | None = Field(default=None, max_length=500)  # 시운전 없이 켜는 까닭(admin, 2026-12-10)


class PipelineExampleCreate(BaseModel):
    """예시 업무(2026-12-10, `pipeline_examples`)."""

    request: str = Field(max_length=20_000)
    must_include: list[str] = Field(default_factory=list, max_length=20)


class PipelineExamplesAuto(BaseModel):
    on: bool


class PipelineTrialRequest(BaseModel):
    """시운전할 예시 업무(2026-12-10, `pipeline_release`)."""

    request: str = Field(max_length=20_000)


class PipelineStageAgentSpec(BaseModel):
    role_name: str
    instructions: str = ""


class PipelineStageCreate(BaseModel):
    """`mode`가 "단독 또는 복수의 에이전트가 순차/병행 처리" 요구를 그대로
    반영한다 — `single`(역할 1개) / `sequential_relay`(역할 N개가 순서대로
    앞 사람 결과를 이어받음) / `parallel_delegated`(`lead_role_name` 1명이
    나머지 코워커들에게 실제로 역할별 하위 과업을 쪼개 위임,
    `crew_runtime.run_crew()`의 hierarchical 경로)."""

    name: str
    mode: PipelineStageMode
    agents: list[PipelineStageAgentSpec]
    lead_role_name: str | None = None
    instructions: str = ""
    gate_ids: list[GateId] | None = None
    min_gate_pass_ratio: float = 0.0
    max_retry: int = 2
    requires_human_approval: bool = False
    # 사용자 보고(2026-10-19, "최종 결과물에 코드가 아니라 품질 리포트만
    # 있다") — Task 협업 워크스페이스의 "최종 결과물"이 지금까지 "가장
    # 최근 approved된 deliverable"을 집어, 코드 검증/QA/품질 판정처럼
    # 항상 맨 마지막에 도는 검토 단계의 텍스트가 실제 산출물(예: 구현
    # 단계의 코드)을 밀어냈다. 어느 단계가 "진짜 최종 산출물"인지는
    # 템플릿 작성자만 판단할 수 있어 단계 생성 시 명시하게 한다.
    is_primary_deliverable: bool = False
    # 사용자 요청(2026-11-08, "게임이 아닌 일상 사무 업무도 일반화") —
    # 전엔 `pipeline_runtime.py`가 `stage["name"] == "코드 검증"`
    # 문자열 매칭으로 요구사항 추적성 LLM judge를 걸었다. 다른 도메인
    # 파이프라인(사업기획서 등)의 검증 단계가 다른 이름을 써도 똑같이
    # 받을 수 있도록, 단계명과 무관한 명시적 플래그로 뺐다.
    checks_requirements_traceability: bool = False
    # 요구사항 정의 단계(2026-11-22, 하드코딩·스텁 점검 4순위) — 요구사항 추적성의 기준 문서를 내는
    # 단계. 예전엔 항상 1단계 산출물을 요구사항으로 봤다. 아무 단계도 지정하지 않으면 1단계(기존 동작).
    is_requirements_source: bool = False
    # 검토 실패 시 되돌아갈 단계의 id(2026-11-22, 하드코딩·스텁 점검 4순위) — 지정하면 이 단계가
    # Gate 미달일 때 같은 검토를 다시 돌리지 않고 그 단계(보통 '작성', 이 단계보다 앞)로 돌아가 검토
    # 의견을 반영해 다시 쓰게 한다. 순서 번호가 아니라 id라 단계 순서를 바꿔도 가리키는 단계가 같다.
    # 비우면(None) 예전처럼 이 단계만 재시도.
    on_fail_return_stage_id: int | None = Field(default=None, ge=1)
    # 사용자 요청(2026-11-10, "결과물 출력 유형 다양화") — 파이프라인
    # 경로가 지금까지 `deliverables.content_type`을 항상 'text'로
    # 하드코딩했다(`db.py`의 `pipeline_stages` CREATE TABLE 설명 참고).
    output_content_type: ContentType = "text"
    # 사용자 요청(2026-10-20, "고급 에이전트 관리") — 이 단계의
    # `Task.expected_output` 기본값. 빈 문자열(기본값)이면
    # `crew_runtime.run_crew()`의 플랫폼 공통 기본 문구를 그대로 쓴다.
    expected_output: str = ""
    # 사람 작업 단계(2026-11-29, `human_steps`) — mode='human'일 때. agents는 비워 둔다.
    human_assignee_user_id: int | None = None
    human_assignee_role: str | None = None
    human_due_hours: int | None = None
    human_form: str | None = None  # 입력 칸(2026-11-30) — `라벨 | 종류 | 필수 | 선택지` 줄들

class PipelineStageUpdate(BaseModel):
    """부분 갱신 — 보낸 필드만 반영한다(`exclude_unset=True`로 읽는다).
    `mode`/`agents`는 구조가 바뀌므로 지원하지 않는다(단계를 지우고 새로
    만드는 쪽이 실행 이력과의 정합성을 지킨다)."""

    name: str | None = None
    instructions: str | None = None
    gate_ids: list[GateId] | None = None
    min_gate_pass_ratio: float | None = None
    max_retry: int | None = None
    requires_human_approval: bool | None = None
    is_primary_deliverable: bool | None = None
    checks_requirements_traceability: bool | None = None
    is_requirements_source: bool | None = None
    on_fail_return_stage_id: int | None = Field(default=None, ge=0)  # 0 = 해제
    output_content_type: ContentType | None = None
    expected_output: str | None = None
    strict_review: bool | None = None  # 조건부 승인도 보완 요청으로(2026-11-25, P0-4)
    required_tools: list[str] | None = None  # 이 단계에서 반드시 실제로 불러야 하는 도구(Pool 이름, 2026-11-26)
    # 이 단계만 다른 모델로(2026-11-26, 개선 계획 3-2) — 빈 문자열이면 해제(대표 Agent의 모델)
    llm_provider: str | None = None
    llm_model: str | None = None
    # 사람 작업 단계(2026-11-29, `human_steps`) — 맡을 계정·사람 인력 역할·기한(시간)
    human_assignee_user_id: int | None = None
    human_assignee_role: str | None = None
    human_due_hours: int | None = None
    human_form: str | None = None  # 입력 칸(2026-11-30) — `라벨 | 종류 | 필수 | 선택지` 줄들


class PipelineStageReorder(BaseModel):
    direction: Literal["up", "down"]


class PipelineExecuteRequest(BaseModel):
    pipeline_template_id: int


class KnowledgeSubmissionCreate(BaseModel):
    """지식베이스 등록 제출(2026-11-20, 경로 B "제출 → admin 결재 → 등록").
    `title`을 비우면 본문 첫 제목 줄로 자동 채운다. code 산출물은
    `allow_code=True`로 명시해야 제출된다(기본 제외)."""

    source_type: Literal["conversation_message", "deliverable"]
    source_id: int
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)
    allow_code: bool = False
    # 개인 특성(2026-12-17, 운영 표준 KNW-07) — 특정인의 성향·평가·건강·사생활이 들어 있으면 True. True면 제출을 막는다.
    # 화면은 늘 답하게 하고, 예전 클라이언트(값 없음)는 그대로 받는다.
    contains_personal_traits: bool | None = None


class ConsentRequest(BaseModel):
    """사람 성과데이터 수집 사전 동의(opt-in)."""

    consent: bool


class PerformanceScoreRequest(BaseModel):
    """성과 점수 입력(0~1). Gate 실측 배선 전까지는 수동 입력이다."""

    score: float


class CostUpdateRequest(BaseModel):
    """Agent 비용 수동 입력(1차 범위, HR/LLM 과금 연동은 오픈 이슈)."""

    cost_estimate: float


class AgentBudgetRequest(BaseModel):
    """에이전트별 한 달 AI 비용 한도(2026-12-29, 세분화된 한도) — `null`이면 한도 없음."""

    monthly_budget_usd: float | None = None


class AgentNameUpdate(BaseModel):
    """사용자 요청(2026-10-13, "AI Agent에도 이름을 지정하고...
    호출시(채팅 포함)에도 활용될 수 있도록 개선") — `role_name`(생성
    당시 역할, 식별자 역할까지 겸해 와서 같은 역할의 Agent가 여럿이면
    ID로만 구분해야 했던)과 별개로 부를 수 있는 이름. 빈 문자열/공백은
    "이름 지우기"(다시 role_name으로 표시)로 취급한다 — `app.py`에서
    `None`으로 정규화."""

    name: str | None = None


class ToolPoolCreate(BaseModel):
    """사용자 요청, 2026-09-27, "tool_pool·skill_pool 테이블도
    실제로 구현해줘" — 실제 도구(MCP 서버 또는 native `@tool`) 하나를
    이름으로 등록해 여러 Agent가 재사용한다. `kind="native"`면 `config`에
    `{"native_id": "vectordb_search"|"graphdb_query"|"tavily_search"}`를
    넣는다(지원하는 native 도구 전체 목록은 `pool_registry.
    NATIVE_TOOL_FACTORIES` 참고 — `tavily_search`는 사용자 요청
    (2026-10-26, "대화에서 외부 검색이 가능한 방법을 제안해줘") 추가,
    `websearch.py`의 Tavily 실시간 검색을 감싼다, API 키 필요). `kind="mcp_stdio"|"mcp_remote"`면 `config`에 `AgentModelConfig.
    mcp_servers`와 같은 형태(command/args/env 또는 url/transport)를
    넣는다. `kind="custom_python"`(2026-10-13, "@데코레이터 툴을 추가
    생성할 수 있는 기능" 추가)이면 `config`에
    `{"function_source": "def tool_fn(query: str) -> str:\\n    ...",
    "timeout_seconds": 10}`을 넣는다 — `tool_fn`이라는 이름의 함수 하나만
    정의하면 된다(admin 전용 — mcp_stdio/mcp_remote와 같은 신뢰 경계,
    `pool_registry.py` 참고)."""

    name: str
    description: str = ""
    kind: ToolPoolKind
    config: dict = {}
    tool_names: list[str] = []
    category: PoolCategory = "general"
    # 외부로 쓰거나 실행하는 도구인가(2026-11-26, 개선 계획 1-3). 생략하면 MCP는 예, 나머지는 아니오.
    side_effects: bool | None = None


class ToolPoolUpdate(BaseModel):
    """부분 갱신(`exclude_unset=True`로 읽는다) — 보낸 필드만 반영한다.
    `kind`는 바꿀 수 없다(`config`의 구조 자체가 종류마다 달라 — 바꾸려면
    삭제 후 새로 등록하는 쪽이 안전하다, `PipelineStageUpdate`가 `mode`를
    못 바꾸게 하는 것과 같은 원칙). `is_active`는 기존
    `PATCH /api/tool-pool/{id}/active`를 그대로 쓴다(여기서 중복
    제공하지 않는다). 사용자 요청(2026-10-20, "에이전트 연결 관련 영향을
    주는 도구명/스킬명은 수정 대상에서 제외") — `name`도 바꿀 수 없다:
    `skill_pool.default_tool_pool_ids`는 id로 연결되니 무관하지만, Skill
    `augmentation_mode="tool"` 매칭·Agent `required_skills`/`skill_tags`
    자동완성 등 여러 곳이 이 이름 **문자열**을 그대로 참조한다 — 바꾸면
    그 연결들이 조용히 끊어진다."""

    description: str | None = None
    config: dict | None = None
    tool_names: list[str] | None = None
    category: PoolCategory | None = None
    side_effects: bool | None = None  # 외부로 쓰거나 실행하는 도구(2026-11-26, 개선 계획 1-3)


class ToolActiveUpdate(BaseModel):
    """Tool Pool 항목을 비활성화하면(`is_active=False`) 그 도구를 참조하는
    모든 Agent에서 즉시 빠진다 — 삭제 대신 비활성화만 지원한다(참조
    무결성 보존, `agent_tool_links`는 그대로 둔다)."""

    is_active: bool


class SkillPoolCreate(BaseModel):
    """자유 문자열이던 `skill_tags`를 정식 엔티티로 승격한다.
    `augmentation_mode="tool"`이면 `default_tool_pool_ids`가 가리키는
    도구가 이 스킬을 가진 모든 Agent에 자동으로 붙는다(`run_crew()`/
    `crewai_agent_generator()`에서 매번 다시 계산 — 연결을 미리 저장해두지
    않는다). `"always"`/`"none"`은 현재 코드에서 참조하지 않는 예약값이다
    (오픈 이슈)."""

    name: str
    description: str = ""
    default_tool_pool_ids: list[int] = []
    augmentation_mode: AugmentationMode = "tool"
    # 사용자 요청(2026-10-22, "skill에 대화창 표시 속성 추가, 가능한
    # 것들만 표시되도록 개선") — 대화창 스킬 드롭다운(`/api/skill-pool/
    # names?conversation=true`)에 이 스킬을 보여줄지 여부. mcp_remote/
    # mcp_stdio/custom_python 도구가 붙은 스킬은 대화창 단발 호출
    # 경로에서 구조적으로 실행이 안 되므로(`pool_registry.
    # unsupported_realtime_skill_names()`) 기본값 True를 admin이 직접
    # False로 끌 수 있게 한다.
    show_in_conversation: bool = True
    category: PoolCategory = "general"
    # 사용자 요청(2026-11-17, "skill을 정해진 섹션 규격을 참조해
    # 구조화") — 외부 표준 Skill 포맷(frontmatter + 섹션)과 호환되는
    # 선택 필드. 전부 생략하면 기존 동작과 100% 동일.
    output_format: str | None = None
    examples: str | None = None
    constraints: str | None = None
    # 함께 적용할 스킬 이름(2026-11-20) — 예: 제안서작성 → ["프레젠테이션작성"].
    includes: list[str] = []


class SkillPoolUpdate(BaseModel):
    """부분 갱신(`exclude_unset=True`로 읽는다) — 보낸 필드만 반영한다.
    `name`은 바꿀 수 없다(`ToolPoolUpdate` 참고 — Agent의 `skill_tags`가
    이 이름 문자열과 정확히 일치해야 매칭되므로, 바꾸면 그 연결이
    조용히 끊어진다)."""

    description: str | None = None
    default_tool_pool_ids: list[int] | None = None
    augmentation_mode: AugmentationMode | None = None
    show_in_conversation: bool | None = None
    category: PoolCategory | None = None
    output_format: str | None = None
    examples: str | None = None
    constraints: str | None = None
    # 대화 컨텍스트 정책(2026-11-20) — 이 스킬로 대화할 때의 기본값.
    history_mode: Literal["full", "recent", "none"] | None = None
    use_attachments: bool | None = None
    includes: list[str] | None = None


class SkillMarkdownImport(BaseModel):
    """`skill_markdown.parse_skill_markdown()`가 기대하는 frontmatter +
    섹션 규격의 마크다운 원문을 그대로 받는다(2026-11-17, "외부에서
    마크다운 포멧의 Skill을 import")."""

    markdown: str


class ModelRegistryCreate(BaseModel):
    """사용자 요청(2026-10-06, "운영 관리에 사용 가능한 ollama 모델 및
    openai, anthropic 모델 등록하는 메뉴를 두고 등록된 모델을 불러오는
    방식으로 UI/UX를 개선") — "AI 에이전트 만들기"·"모델 설정"·"Crew 실행"의
    자유 텍스트 모델명 입력을 등록된 목록에서 고르는 방식으로 바꾸기
    위한 레지스트리 항목. `GET /api/model-registry/fetch`로 provider가
    실제로 제공하는 모델 후보를 먼저 조회한 뒤, 고른 것만 여기로 등록
    한다(조회와 등록을 분리 — 조회만으로는 아무것도 저장되지 않는다)."""

    provider: LlmProvider
    name: str


class ModelActiveUpdate(BaseModel):
    is_active: bool


class ModelOptimizationTiersUpdate(BaseModel):
    """사용자 요청(2026-10-26, "모델 목록에 llm 설정 최적화 각
    tier에 적용되는 모델을 매핑하는 기능을 제공... 일단 설정된 후
    변경할 수 있는 기능이 제공되지 않아. 모델 선택후 재설정도 가능
    하도록 개선") — 이 모델을 `agent_optimizer.py`의 어떤 tier
    (deep_reasoning/precision_fast/standard)에 직접 매핑할지 admin이
    지정한다(여러 tier에 동시 매핑 가능). `[]`로 보내면 매핑을 지워
    다시 이름 패턴 추정으로 되돌린다(초기화) — 몇 번이든 재설정 가능,
    한 번 정하면 못 바꾸는 제약 없음."""

    optimization_tiers: list[
        Literal["deep_reasoning", "precision_fast", "standard"]
    ] = []


class OrgPolicyUpdate(BaseModel):
    """조직 정책(2026-11-21) — 사번 형식. pattern을 비우면 기본값(숫자 8~12자리)."""

    employee_id_pattern: str | None = Field(default=None, max_length=200)
    employee_id_hint: str | None = Field(default=None, max_length=100)


class OutputLanguageUpdate(BaseModel):
    """조직 결과물 언어(2026-11-22) — ko·en·ja·zh·vi."""

    code: str = Field(min_length=2, max_length=8)


class TeamResetProtectionUpdate(BaseModel):
    """팀별 공장 초기화 보호(2026-11-21)."""

    protect_on_reset: bool


class ModelSamplingOptionsUpdate(BaseModel):
    """모델별 생성 옵션(2026-11-21) — 비우면(None) 그 항목을 보내지 않는다.
    OpenAI는 top_k를 지원하지 않아 저장돼도 호출에 포함하지 않는다."""

    top_k: int | None = Field(default=None, ge=1, le=1000)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    # 최대 출력 토큰 — 비우면 provider 기본값(Ollama 32768, 그 밖엔 provider 기본).
    max_output_tokens: int | None = Field(default=None, ge=256, le=1_000_000)


class ModelPricingUpdate(BaseModel):
    """모델별 단가(100만 토큰당, 입력/출력) — 비우면(None) 금액을 계산하지 않는다."""

    price_input_per_1m: float | None = Field(default=None, ge=0)
    price_output_per_1m: float | None = Field(default=None, ge=0)


class ModelVersionUpdate(BaseModel):
    """모델 버전 식별자(2026-12-17, LCY-06) — Ollama digest 앞부분이나 API 스냅샷 이름. 비우면 기록 없음."""

    version_id: str | None = None


class ModelMaxConcurrentUpdate(BaseModel):
    """모델별 동시 실행 상한(2026-11-27, 개선 계획 3-1). null이면 기본값(Ollama 1, 클라우드 상한 없음)."""

    max_concurrent: int | None = None


class ModelContextWindowUpdate(BaseModel):
    """사용자 요청(2026-11-18, "...엔터프라이즈 환경 적용이 가능한
    수준의 확실한 개선 방안을 도출해줘" 개선축 B) — 이 모델이 실제로
    받아들이는 토큰 한도. `token_budget.py`가 `_build_transcript()`
    에서 이 값을 읽어 프롬프트가 한도를 넘기기 전에 미리 잘라낸다.
    `None`(초기화)이면 provider별 보수적 기본값으로 폴백한다 — Ollama는
    로컬 서버 실행 플래그로 결정되는 값이라 admin이 직접 등록해야
    정확해진다(예: `-c 32768`로 띄웠으면 32768)."""

    context_window: int | None = None


class EmbeddingConfigUpdate(BaseModel):
    """사용자 요청(2026-10-26, "embedding 모델 설정 기능을 구현해줘
    (하드코딩 하지않도록)") — `vectorstore.py`의 임베딩 provider/모델명
    하드코딩을 admin이 바꿀 수 있는 설정값으로 뺀다. Anthropic은 공개
    임베딩 API가 없어 `LlmProvider`(3종)가 아니라 openai/ollama만
    받는다(`vectorstore.embed_text()`와 같은 제약)."""

    provider: Literal["openai", "ollama"]
    model: str


class RagSearchConfigUpdate(BaseModel):
    """사용자 요청(2026-11-03, "RAG 검색 품질 향상... 우선순위를 정해
    진행해줘") — `vectorstore.search()`가 관련성 임계값 없이 항상
    top_k개를 반환하던 문제를 admin이 조정 가능한 설정으로 뺀다.
    `EmbeddingConfigUpdate`와 같은 `id=1` 싱글턴 설정 패턴."""

    top_k: int
    min_score: float


class PlatformLlmConfigUpdate(BaseModel):
    """사용자 요청(2026-11-02, "LLM 설정에 HAIR-Platform 공통/기본
    동작을 위한 LLM을 지정할 수 있게") — `EmbeddingConfigUpdate`와 같은
    `id=1` 싱글턴 설정 패턴이지만, 임베딩과 달리 Anthropic도 지원
    대상이라 3종 `LlmProvider`를 그대로 쓴다."""

    provider: LlmProvider
    model: str


class CodeRepositoryCreate(BaseModel):
    """코드 저장소 등록(2026-11-24, P0-3 1단계) — 서버 PC 안의 Git 작업 트리 경로."""

    name: str = Field(min_length=1, max_length=60)
    path: str = Field(min_length=1, max_length=1000)
    description: str = Field(default="", max_length=500)


class CodeRepositoryActive(BaseModel):
    is_active: bool


class WizardRequest(BaseModel):
    """AI에게 일 맡기기 마법사(2026-11-24, P2-8)."""

    text: str = Field(min_length=1, max_length=4000)
    # 원하는 결과(2026-12-07, UX 개선 P0-2b) — quick(빠른 답·초안) · reviewed(검토받을 결과) · process(정해진 절차대로). 비우면 글로만 판단.
    intent: str | None = Field(default=None, pattern="^(quick|reviewed|process)$")


class EditProposalCreate(BaseModel):
    """부분 재작성 제안(2026-11-24, P1-6) — 섹션 번호 또는 붙여 넣은 원문 구간 중 하나 + 요청."""

    instruction: str = Field(min_length=1, max_length=2000)
    section_index: int | None = None
    selected_text: str | None = Field(default=None, max_length=12000)
    provider: LlmProvider | None = None
    model: str | None = None


class RepoCommitRequest(BaseModel):
    """결과물 → 저장소 커밋(2026-11-24, P0-3 2단계). message가 비면 결과물·업무 번호로 만든다."""

    repository: str = Field(min_length=1, max_length=60)
    message: str | None = Field(default=None, max_length=200)
    # "main"(main에 로컬 커밋) | "pr"(브랜치 커밋 → push → PR, 2026-11-25 P1-8)
    mode: Literal["main", "pr"] = "main"


class GithubIssueActionRequest(BaseModel):
    """결과물 → GitHub 이슈 쓰기(2027-01-01, 0.7.0). 동작은 결과물 안 `github-issue` 블록에서 읽는다."""

    repository: str = Field(min_length=1, max_length=60)
    force: bool = False


class AuxiliaryLlmConfigUpdate(BaseModel):
    """보조 작업 모델(2026-11-24, P0-2) — 언어·수치 교정용. 둘 다 비우면(None/빈 문자열) 해제."""

    provider: LlmProvider | None = None
    model: str | None = None


class ManualKnowledgeTextCreate(BaseModel):
    """사용자 요청(2026-10-26, "Admin에 VectorDB... 관리 기능을 추가해줘
    (데이터 입력...)") — 파일 없이 "지식 베이스" 탭에서 텍스트를 바로
    붙여넣어 색인할 때 쓴다(`documents.ingest_text()`)."""

    text: str
    label: str = "직접 입력"


class ConversationCreate(BaseModel):
    """2026-10-08 — 로그인 직후 바로
    쓸 수 있는 독립 대화, 또는 특정 Task에 종속된 대화. `linked_task_id`
    를 주면 후자(생성자가 그 Task 참가자여야 함 — `app.py`가 확인)."""

    title: str = ""
    linked_task_id: int | None = None


class ConversationParticipantInvite(BaseModel):
    """`participant_id`는 `participant_type='human'`이면 `users.id`,
    `'agent'`면 `agent_pool.id`, `'team'`이면 `teams.id`."""

    participant_type: Literal["human", "agent", "team"]
    participant_id: int


class ConversationMessageCreate(BaseModel):
    """`skill`(선택, 사용자 결정 "skill을 조회해 대화창에서 모델에 일을
    시킬 수 있음")을 주면 `skill_pool`의 그 스킬로 그라운딩된 응답을
    명시적으로 요청한다 — `ai_auto_reply` 설정과 무관하게 항상 응답."""

    content: str
    skill: str | None = None
    # 대화 컨텍스트 정책(2026-11-20, `context_policy.py`) — 이 메시지에
    # 대한 응답에서만 스킬 기본값 대신 쓸 "이전 대화" 범위. 생략하면 기본값.
    context_override: Literal["full", "recent", "none"] | None = None
    helper_id: int | None = None  # 내 도우미(2026-12-01) — 자기 도우미 번호만


class AgentContextPolicyUpdate(BaseModel):
    """Agent `@멘션` 시 이전 대화/첨부 사용 덮어쓰기(2026-11-20) —
    `null`이면 그 Agent 스킬들에서 계산한 값(가장 포괄적인 값)을 쓴다."""

    history_mode: Literal["full", "recent", "none"] | None = None
    use_attachments: bool | None = None


class ConversationModelUpdate(BaseModel):
    provider: LlmProvider | None = None
    model: str | None = None


class ConversationAutoReplyUpdate(BaseModel):
    enabled: bool


class StageAnswer(BaseModel):
    question: str = Field(max_length=1000)
    answer: str = Field(max_length=4000)


class StageAnswers(BaseModel):
    """1단계 승인 때 AI의 질문에 적은 답(2026-12-10, `stage_checks.with_answers`)."""

    answers: list[StageAnswer] = Field(max_length=20)


class StageOutputEdit(BaseModel):
    """결재 대기 중인 파이프라인 단계 결과물을 사람이 고친 전체 글(2026-12-03, `stage_edits`)."""

    content: str
