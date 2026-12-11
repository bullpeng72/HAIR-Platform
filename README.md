# HAIR-Platform

**사람과 AI 에이전트를 한 조직처럼 운영하는 업무 협업 플랫폼.**

HAIR(Human-AI Resource Management)는 사람과 AI 에이전트를 하나의 조직도에 두고, 일을 맡기고(배정)·확인하고(결재)·
실행하고·평가하는 절차를 둘 다 똑같이 적용합니다. 에이전트가 만든 결과는 사람이 승인해야 확정되고, 모든 결과는
7가지 품질 기준으로 자동 채점됩니다.

| 항목 | 내용 |
|---|---|
| **형태** | Python 패키지 하나(`hair-platform`) — 웹 화면·API·CLI(`hair`)가 함께 들어 있고, 데이터는 SQLite 파일 하나 |
| **AI 모델** | Anthropic·OpenAI(클라우드) 또는 Ollama(로컬, 무료) — 에이전트마다 다르게 고를 수 있음 |
| **규모(지금 기준)** | 화면 36개 · API 442개 · 기본 에이전트 39개 · 스킬 85개 · 도구 24개 · 파이프라인 템플릿 8개 · 테스트 2,550건 이상 |
| **버전** | 0.5.5(`pyproject.toml`) — 변경 이력은 맨 아래 |
| **라이선스** | MIT |

**문서 안내**

| 이런 분은 | 이 문서를 |
|---|---|
| 무엇을 하는 플랫폼인지 처음 알아보려면 | 이 README의 1~3절 |
| 개념·설계 이유·아키텍처를 깊이 보려면 | [`docs/OVERVIEW.md`](https://github.com/bullpeng72/HAIR-Platform/blob/main/docs/OVERVIEW.md) |
| 화면을 따라 하며 쓰려면 | 로그인 후 헤더의 **❓ 도움말**(이용 가이드 — 1부 이용자 편·2부 운영자 편) |
| 설치·운영하려면 | 이 README의 4~7절, `hair <명령> --help` |
| 코드를 고치려면 | 이 README의 8~9절, 각 모듈 맨 위 설명, `git log`(커밋 메시지에 배경이 남아 있음) |

---

## 1. 왜 HAIR인가

| 원칙 | 뜻 |
|---|---|
| **같은 절차** | 일단 조직에 들어온 뒤에는 사람과 에이전트가 같은 화면·같은 흐름으로 배정·결재·팀 구성을 거칩니다. 등록 화면만 다릅니다(사람 인력 관리 / AI 에이전트 관리). |
| **사람이 승인해야 확정(HITL)** | 에이전트 결과는 결재를 거쳐야 "확정된 결과"가 됩니다. 파이프라인의 자동 단계는 품질 기준 통과가 곧 승인이지만, 기준을 못 넘기면 사람에게 돌아옵니다. 완전 무인 운영은 없습니다. |
| **숫자로 확인** | 모든 에이전트 결과는 Gate A~G(목표 달성·행동 무결성·신뢰성·성능 계약·보안 경계·다중 에이전트 협업·관측성)로 자동 채점되고, 수치·인용·용어·코드 실행·화면 실행 검사가 더해집니다. |
| **한 번 승인하면 알아서** | 다단계 업무를 파이프라인으로 등록하면, 사람은 계획을 한 번 승인하고 나머지는 기준 통과까지 자동으로 재시도합니다. |
| **가볍게 시작해 정식으로** | 대화에서 `@에이전트`로 바로 묻다가, 필요하면 같은 대화를 업무 요청으로 옮겨 결재·이력을 남깁니다. 둘은 같은 에이전트·팀을 씁니다. |
| **무료로 시작해 그대로 확장** | 로컬 Ollama로 돌려 보다가 코드 수정 없이 클라우드 모델로 바꿉니다. 에이전트마다 "심층추론 / 정밀·신속 / 표준" 중 어디에 비용을 쓸지 고릅니다. |

## 2. 핵심 개념 5가지

| 개념 | 설명 |
|---|---|
| **업무 요청 → 할 일** | 정식으로 맡긴 일(업무 요청)을 작업 단위(할 일)로 나눕니다. 배정·실행·결과물은 모두 할 일 단위입니다. |
| **배정과 결재** | 할 일에 사람·에이전트·팀·파이프라인을 배정 요청하면 조직도의 상사 순서대로 결재를 거쳐 확정됩니다. 후보는 역할·스킬·가용성·적합도·비용으로 자동 추천합니다. 본인 배정은 바로 확정, 자기 요청 승인은 금지. |
| **에이전트·팀·임시 팀** | 에이전트 = 역할·스킬·모델을 가진 AI 담당자. 팀 = 사람·에이전트를 등록해 재사용하는 묶음. 임시 팀(예전 이름 Crew) = 등록 없이 즉석으로 묶어 한 번 실행(협업 워크스페이스의 "임시 팀" 탭에서도). |
| **파이프라인** | 단계를 차례로 밟는 업무 프로세스(예: 요구사항 → 작성 → 검토). 단계마다 AI(단독·순차 릴레이·계획 분담) 또는 사람 작업, 품질 기준·재시도·사람 승인 여부를 정합니다. |
| **결과물과 품질 점검** | 결과물은 사람이 쓰든 에이전트가 만들든 같은 곳에 쌓이고 같은 결재를 거칩니다. 에이전트 결과물은 저장 때 자동 채점되고 평가 리포트가 함께 남습니다. |

자세한 개념과 설계 이유는 [`docs/OVERVIEW.md`](https://github.com/bullpeng72/HAIR-Platform/blob/main/docs/OVERVIEW.md) 2절에 있습니다.

## 3. 무엇을 할 수 있나

### 3.1 AI에게 일 맡기기

- **홈 "AI에게 일 맡기기"** — 할 일을 한 문장으로 적으면 빠른 질문·특정 에이전트·파이프라인·정기 실행 중 맞는 방법을
  이유와 함께 추천하고 버튼 하나로 시작합니다(규칙 기반이라 비용 없음). 로그인하면 처음 열리는 화면입니다.
- **대화** — 멘션 없이 기본 AI에게, `@에이전트`·`@팀`으로 특정 담당에게 묻습니다. 스킬(실시간웹검색·내부지식검색 등)을
  고르거나, 문서·소스 코드·`.zip`·폴더를 붙여 한 번만 쓸 수 있습니다. 회사 규정을 물으면 지식 베이스에서 근거를 찾아 답하고,
  "내 결재 대기 뭐 있어?"처럼 내 업무 현황도 물을 수 있습니다.
- **내 도우미** — 구성원이 "회의록은 결정·할 일·담당자 표로"처럼 일하는 방식을 적어 자기만 쓰는 AI 도우미를 만들고,
  여럿이 쓰고 싶으면 admin이 에이전트로 승격합니다.
- **결과 바로 쓰기** — 답을 Word·Excel(표)·zip(경로가 적힌 코드)으로 받거나 서식째 복사합니다.

### 3.2 정식 업무와 결재

- 업무 요청 → 할 일로 나누기(AI 분해 제안 가능, 선행 관계 포함) → 배정 요청 → 다단계 결재 → 협업 워크스페이스에서 실행 →
  결과물 결재. 업무 요청의 **진행 보기**가 이 흐름과 할 일마다 "다음에 할 일"을 한 화면에 보여 줍니다.
- 한 할 일에 사람 여러 명·에이전트 여러 개·팀을 함께 확정할 수 있습니다.
- **협업 워크스페이스 "이 업무 처리하기"** — 직접 작성·AI 에이전트·임시 팀·등록된 팀·파이프라인을 탭 하나에(탭마다 "언제:" 한 줄).
- **발표자료(HTML) 생성 옵션** — 겉모양(테마 10종·강조색·글꼴·글자 크기·꼬리말·쪽 번호, PowerPoint로 받기도 테마를 따름)은 플랫폼이 적용해 만든 뒤에도 "테마 바꾸기"(AI 호출 없음, 버전 이력)로 바꾸고, 내용(청중·분량·문체·날짜·발표자)은 AI가 만들 때 따릅니다. 할 일마다 저장, 회사 기본값은 조직 정책에서.
  맨 위 **"지금" 한 줄**이 누구 차례·무엇을 기다리나·막혔다면 왜를 알려 주고, 상태는 어디서나 다섯 묶음(대기·진행 중·검토 대기·완료·막힘)으로 칠합니다. 확정된 배정에 맞는
  탭을 "추천"으로 먼저 열고, 실행 중이면 모든 실행 단추를 끕니다. 권한이 없는 방법은 탭 안에 이유가 나옵니다(대리 작성 금지 등).
  이 일을 맡은 사람도 AI 에이전트를 실행하고, **업무를 요청한 사람**은 진행·결과물을 읽기 전용으로 보고 대화에 참여합니다.
- **결재 도우미** — 결재마다 위험도·추천·점검 요약·이전 판과의 차이·확인할 점. 추천과 사람 결정이 충분히 맞으면(낮음 20건·95%
  승인) 파이프라인별로 낮은 위험 자동 승인을 켤 수 있습니다(5건마다 1건 표본 검토, 조건이 깨지면 자동 중단).
- **숫자 확인 후 승인** — 근거 자료로 계산이 재현되지 않은 숫자가 있으면 자동 승인하지 않고, 결재자가 숫자마다 "맞음"·"틀림(고침)"을
  표시해야 승인됩니다. 표시는 활동 기록에 남아 검사가 헛걸린 비율로 집계됩니다(검사 규칙을 다듬는 근거).
- **결재 위임·에스컬레이션** — 부재 기간의 대결자, 오래 머문 결재의 자동 넘김(기본 끔).
- **결과물** — 버전 이력·줄 단위 비교, 고른 부분만 AI가 다시 쓰는 부분 수정(수락해야 반영), Word·Excel·PowerPoint 내보내기,
  승인된 코드의 저장소 커밋 또는 PR.

### 3.3 파이프라인 — 다단계 업무 자동 진행

- 기본 제공 **8종**: 소프트웨어 개발 · 사업/기획 업무 처리 · 제안서 작성 · 실적 보고 · 재무 분석 보고 · 영업 제안 메일 ·
  계약서 1차 검토 · 채용 공고·면접 설계.
- 단계 방식: **단독**(1명) · **순차 릴레이**(앞 결과를 이어받음) · **계획 분담**(리드가 나누고 → 팀원이 수행 → 리드가 합침) ·
  **사람 작업**(전화 확인·서명·ERP 입력처럼 사람이 하는 단계, 입력 칸·첨부·기한·넘김).
- 단계마다 품질 기준(Gate)·통과 비율·재시도·사람 승인·필수 도구·단계 모델을 정합니다. 검토 단계가 "보완 요청"이면 작성
  단계로 되돌려 다시 쓰고, 재시도를 다 써도 안 되면 사람에게 올립니다.
- **앞 단계로 되돌려 다시 진행** — 결재에서 반려할 때 되돌아갈 단계를 고르면(예: 코드 리뷰 → 구현) 그 단계가 사유·검토 지적·자기
  직전 결과물로 고쳐 쓰고 뒤 단계가 다시 돕니다. 실패·중단·완료된 실행도 처음부터가 아니라 고른 단계부터 다시 진행합니다.
- **업무 설명으로 초안 만들기**(AI가 단계·담당·검토·사람 승인 위치 제안), **내보내기·가져오기**(JSON, 다른 설치로 옮기기).
- 실행 엔진은 LangGraph(단계마다 체크포인트 — 서버가 다시 시작돼도 그 지점부터). 실행은 시작할 때의 설정으로 끝까지 돕니다.
- 진행 표시(몇 번째 단계·누가 무엇을·경과 시간·작성 중인 글·예상 남은 시간), 실행 추적(모델·도구 호출·토큰·금액).

### 3.4 품질 검증 — 결과를 믿을 수 있게

| 검사 | 내용 |
|---|---|
| Gate A~G | 평가 도구(Agent-Evaluator)로 7가지 기준 채점, 결과물·대화마다 HTML 평가 리포트(한국어 — 판정·확인할 점·문제 구간 표시부터 Gate별 상세·다음 조치까지, 결재 화면 안에서도 펼쳐 봄). 기본 기준은 골든셋 실측값(A~F 0.7·G 0.3, LLM 채점 기본 켬 — 플랫폼 공통 기본 모델, 자기 답이면 대신 채점할 독립 채점 모델 선택)이고 admin이 "평가 기준" 화면에서 조정. 잴 신호가 없는 Gate(코드·표 위주 결과물의 G 등)는 0점 대신 "측정 안 됨" |
| 무엇에 견줘 | 실제 요청(대화는 물은 말, 파이프라인 단계는 업무 요청 원문과 단계 목표)과 **받아들일 조건**(할 일에 적은 조건, 1단계 요구사항 SPEC-001 등)으로 채점 — 요청을 모르면 추측하지 않고 "측정 안 함". 단계 응답 시간은 같은 단계의 이전 실행과 비교, 판정 근거(무엇에 견줬나·재지 않은 이유·채점 모델)를 함께 저장 |
| 검토 단계 | 검토 단계는 요구사항 추적성과 검토자의 판정(통과·조건부·반려)으로 통과를 정함 |
| 코드 결과 | 저장소에 올린 결과물의 PR 병합·CI 결과를 기록(GitHub 토큰이 있을 때) |
| 사람 판정과 비교 | 결재·"쓸 만했나"·결재 전 크게 고친 결과물·PR 결과로 Gate 판정이 사람과 맞는지 보고, 파이프라인별 기준 추천(자동 적용 안 함) |
| 수치근거 | 퍼센트·금액 변화 문장이 근거 자료의 숫자로 재현되는지 계산, 틀린 문장만 고쳐 씀. 남은 숫자는 결재 때 사람이 하나씩 확인 |
| 인용·용어 | 따옴표로 옮긴 문장이 근거에 있는지, 한 글자 빠지거나 바뀐 용어가 있는지 |
| 민감 정보·막힌 시도 | 요청·근거에 없던 API 키·비밀번호·주민등록번호·카드 번호가 결과물에 있는지, 실행 중 외부 데이터를 읽은 뒤 쓰기 도구를 부르려다 막혔는지(Gate E) |
| 코드·화면 실행 | Python·JavaScript·TypeScript 코드+테스트를 네트워크를 막은 Docker에서, HTML 결과물을 Chromium 샌드박스에서 실제 실행 |
| 필수 도구 | 단계에 지정한 도구(예: 계약 조항 점검기)를 실제로 불렀는지 호출 기록으로 확인 |
| 도구 결과 인용 | 실행하지 않은 도구의 결과("점검기 판정" 등)를 답에 인용하면 한 번 다시 쓰게 하고, 남으면 "실행 기록 없음"을 밝힘 |
| 언어 교정 | 한국어 결과물에 섞인 한자·외국 문자와 사전에 없는 낱말을 모든 응답 경로(대화·실행·결과물·파이프라인·Agent 테스트)에서 자동 교정(나머지는 참고 배지) |

**안전 장치**: 메일·DB·웹 검색 같은 외부 데이터는 "지시가 아닌 자료"로 감싸 전달하고, 그런 데이터를 읽은 실행에서는 외부로
쓰는 도구를 막아 사람 승인으로 넘깁니다. 도구마다 "사람 확인" 실행 방식을 정할 수 있습니다. 기밀 자료는 "로컬 모델 전용"으로
클라우드 모델에 넘기지 않고, 클라우드로 보내는 글의 주민번호·카드번호·전화번호·이메일은 가립니다.

**품질 추이**: LLM 채점은 규칙 점검이 문제를 찾았거나 사람 승인으로 가는 결과물부터 붙이고(나머지는 비율대로), 에이전트별 주간 추이에 대화 답의 품질도 보이며, 정기 실행의 확인할 점이 평소보다 늘면 만든 사람의 인박스에 알립니다.

### 3.5 지식 — 회사 자료를 근거로

- 지식 베이스에 문서(.md·.pdf·.html·.csv·.xlsx·.docx·.pptx)를 올리거나 대화·결과물을 결재를 거쳐 등록합니다. 검색은
  ChromaDB(또는 SQLite 전체 비교), 요청한 사람이 볼 수 있는 문서(공개 범위)만 씁니다.
- **검토 주기**(기본 180일) — 기한이 지나면 책임자에게 알리고, AI는 그 문서를 근거로 쓸 때 "검토 기한 지남"을 밝힙니다.
- **끝난 결과를 지식 후보로** — 파이프라인별로 켜면 끝난 실행의 결과가 책임자 인박스에 지식 후보로 모입니다(사람이 보내야 등록).
- 사내 DB(SQLite·PostgreSQL·MySQL)·메일 수신함(IMAP)·캘린더(iCal)·Git 저장소를 읽기 전용으로 연결해 에이전트가 직접 조회합니다.

### 3.6 프로세스 개선 — 일이 점점 나아지게

| 기능 | 내용 |
|---|---|
| 프로세스 성과 | 파이프라인별 완료까지 시간(AI 작업·사람 대기·그 밖), 한 번에 완료, 재작업, 자동 처리율, 건당 비용, 기준 시간 대비, 단계별 병목, "먼저 손볼 곳" |
| 배운 점 | 반려 사유·반복 품질 미달·사람이 되풀이해 고친 내용이 개선 제안이 되고, 적용하면 다음 실행의 단계 지시문에 들어감(자동 적용 없음) |
| 변경 기록·비교 실행 | 설정 변경을 전·후 30일로 비교·되돌리기, 변경안을 실행 일부에만 적용해 같은 기간에 견주기 |
| 결과 평가·기한 위험 | 맡긴 사람이 "그대로 씀·고쳐 씀·못 씀"으로 평가, 목표 시간·기한을 넘길 것 같은 실행을 미리 알림 |
| 자동화 후보 | 파이프라인 없이 비슷하게 반복되는 요청을 찾아 파이프라인 초안으로 |
| 프로세스 책임자 | 책임자 인박스에 주의 신호·주간 요약·검토 시기, 참여자에게 업무 안내서(바뀌면 알림) |
| 목표별 성과·AI 활용 현황 | 회사 목표에 이은 일의 아낀 시간·순가치·비용, 부서별 AI 채택·일하는 방식·비용. 구성원은 홈에서 자기 몫("내가 AI로 얻은 것") |

### 3.7 사람·자원 관리

- 사람마다 동시 용량·주당 시간·부재·스킬 숙련도(1~4) — 매칭이 지금 부하·부재·모델 대기를 반영합니다.
- **자원 운용**: 앞으로 4주 사람별 활용도, 기한 지남·임박, 인원 부족, 역할별 수요와 공급, 업무 요청별 인건비+AI 비용·예산, "만약에".
- **자원 분석**: 역할별 사람 vs AI(승인율·속도·비용 비교와 추천), 채워지지 않은 수요, 스킬 수요·공급, 팀 부하, 업무 분배.
- **인계 점검**(퇴사·부재 전), 인사 CSV·캘린더로 사람·부재 일괄 반영, 에이전트 테스트·변경 기록·품질 추이.

### 3.8 연동·자동화

- **정기 실행**(매일·평일·매주), **이벤트 트리거**(파이프라인 완료·결과물 승인 → 다음 파이프라인), **외부 입력 트리거**
  (메일 도착·웹훅·다가오는 일정 → 파이프라인), **결재 후 실행 동작**(승인하고 실행할 때만 메일·Slack/Teams·JSON 웹훅 발송).
- **알림**: 인박스(지금 할 일·기다리는 중·알림), 브라우저 알림, 팀 웹훅(Slack·Teams)·메일, 사람마다 개인 메일 알림 —
  `HAIR_PUBLIC_URL`을 정하면 알림마다 그 결재·할 일로 바로 가는 링크.
- **개인 API 키**: 외부 시스템이 내 권한 그대로 HAIR API를 부릅니다.

### 3.9 운영·보안

- 계정 유형 4가지(admin·manager·member·viewer) — 권한은 서버 코드의 검사 하나로 정하고 자동 테스트로 확인합니다.
- 로그인 시도 제한(아이디별 5회·주소별 20회 → 15분), 서버가 관리하는 로그인 세션(로그아웃하면 바로 끊김, 12시간 동안 쓰지 않으면
  만료, 비밀번호 변경·재설정·계정 비활성화 때 정리, **내 로그인 기기**에서 다른 기기 끊기), 다른 사이트에서 보낸 요청 차단(CSRF),
  고칠 수 없는 활동 기록(CSV 내보내기).
- 머리글 **⏳ 작업** — 진행 중·차례를 기다리는 작업과 AI 모델 호출(무엇이·누가·생성 중/대기 몇 번째)을 보고 중단, 같은 모델 요청을 겹쳐 보내면 막음.
- 시스템 상태 화면·`GET /health`, 하루 한 번 자동 백업·복원, AI 사용 한도(사용자별·조직 월 한도), 작업 프로세스(웹 서버를
  재시작해도 실행 유지), OpenTelemetry로 실행 추적 내보내기.
- 접근성: 키보드만으로 사용, 화면 읽기 프로그램 지원(이름 없는 입력 칸 0), 색만으로 알리지 않기, WCAG AA 대비.

## 4. 빠른 시작

```bash
# 1) 설치(개발 소스 기준 — PyPI는 pip install "hair-platform[all]")
python -m venv .venv && source .venv/bin/activate
pip install -e ".[all]" -c constraints.txt
# (최소 설치: pip install -e . — 모든 기능 동작. extra는 낱말 분석·ChromaDB·사내 PostgreSQL/MySQL 같은 선택 기능만 — 5절)

# 2) 환경변수 — 묻는 대로 답하거나 Enter(전부 선택 항목, 비워도 서버는 뜸)
hair init
hair check

# 3) 첫 관리자 계정(최초 1회)
hair bootstrap-admin -u admin -p 'change-me'

# 4) 서버 실행 — http://127.0.0.1:8000/ 이 브라우저로 열림(데이터는 hair.db)
hair serve
```

로그인하면 **홈**이 열립니다. 기본 에이전트 39개가 이미 활성 상태라, **"AI에게 일 맡기기"**에 할 일을 적고 **"추천 받기"**를
누르면 바로 시작할 수 있습니다. 비용 없이 시험하려면 [Ollama](https://ollama.com)를 설치해 모델을 받고(`ollama pull <모델>`)
`hair init`에서 provider를 `ollama`로 고르세요.

**처음 써 보는 네 가지 길**

| 하고 싶은 일 | 방법 |
|---|---|
| 질문 하나 | 대화에서 바로 입력(멘션 없으면 기본 AI). 결재 없이 가장 빠름 — 대신 보낼 때마다 모델 호출 비용 |
| 특정 전문가에게 | 대화에서 `@코드 검증가 이 함수 리뷰해줘`처럼 멘션 |
| 여러 역할이 협업하는 복잡한 업무 | 업무 요청 → 할 일로 나누기 → "소프트웨어 개발"·"사업/기획" 등 파이프라인 실행. 계획만 한 번 승인 |
| 사람+에이전트 팀을 조직처럼 | "팀 관리"에서 팀을 등록하고 업무마다 배정. 결재·성과·비용이 팀 단위로도 쌓임 |

## 5. 설치 옵션(extras)

PyPI에 `hair-platform`으로 배포됩니다(`pip install "hair-platform[...]"`). 소스에서는 `pip install -e ".[...]"`로 같은 extra를
씁니다. PyPI 최신 배포 버전이 이 저장소보다 늦을 수 있습니다(`pip index versions hair-platform`).

| extra | 필요할 때 | 추가 패키지 |
|-------|-----------|-------------|
| *(기본)* | 웹 화면·API 전체, **파이프라인 실행 엔진(LangGraph + direct)**, 대화·스킬·단일 에이전트와 도구(계산기·차트·지식 검색 등), 팀 멘션·팀 실행·임시 팀 실행(같은 직접 호출 엔진 — 순차 릴레이·계획 분담), Ollama(로컬)·Anthropic·OpenAI 모델 호출, **MCP 도구 서버 연결**(stdio·SSE·streamable HTTP — 기본 "일반웹검색" 스킬이 씀), **문서 업로드**(.pdf·.html·.xlsx·.docx·.pptx)와 **Word·Excel·PowerPoint 내보내기** | fastapi·uvicorn·pydantic·httpx·tiktoken·langgraph·anthropic·openai·mcp(`<2.0`)·pypdf·beautifulsoup4·openpyxl·python-docx·python-pptx 등 |
| `korean` | 사전에 없는 한국어 낱말 탐지("낱말확인" 배지). 메모리 약 360MB(`HAIR_LEXICON_CHECK=0`으로 끔) | kiwipiepy |
| `vectordb` | 지식 검색을 ChromaDB로(조각 1만 개에서 약 1.7초 → 약 40ms, 결과 동일). 없으면 SQLite 전체 비교 | chromadb |
| `dbconnect` | 사내 DB 조회에 PostgreSQL·MySQL 연결(SQLite는 기본) | psycopg[binary], pymysql |
| `e2e` | 화면 자동 테스트(개발용) + `python -m playwright install chromium`. 서버에 설치하면 HTML 결과물 "화면실행" 점검도 켜짐 | playwright |
| `dev` | 테스트·린트·커버리지 | pytest, pytest-cov, ruff, black(선택) |
| `all` | 무거운 선택 기능 `korean`+`vectordb`(`dbconnect`·`e2e`·`dev` 제외) — 모든 기능을 쓸 때·전체 테스트를 오프라인으로 통과시킬 때(`dev`와 함께) | 위 extras |

> 기본 의존성의 `mcp`는 `mcp>=1.10.1,<2.0`으로 고정합니다 — 2.x의 API 변경을 아직 확인하지 않았기 때문입니다. MCP 접속은 공식 SDK의 클라이언트를
> 직접 씁니다(`mcp_client.py`).

## 6. 설정 — 환경변수(`hair init` / `hair check`)

서버 PC에서 정하는 값은 서버를 띄우는 폴더의 `.env`에 둡니다. 전부 선택 항목이라 아무것도 없어도 서버는 뜨고, 필요한 기능을
쓸 때만 해당 값이 있어야 합니다. 정의는 `src/hair_platform/env_setup.py` 하나이고 `hair init`·`hair check`가 함께 씁니다.

```bash
hair init                        # 하나씩 물어 .env에 저장(Enter = 지금 값 유지, 모르는 줄은 보존)
hair init --yes                  # 묻지 않고 저장(세션 서명 키가 없으면 자동 생성)
hair init --path .env.prod       # 다른 경로에
hair check                       # .env + 셸 환경변수(셸이 우선)를 합쳐 보여 주고 흔한 실수를 찾음
hair check --db-path hair.db     # + 연동 비밀값이 채워졌는지, 작업 프로세스가 떠 있는지
```

값을 바꾼 뒤에는 `hair serve`(작업 프로세스를 쓰면 `hair worker`도)를 재시작합니다.

**`hair init`·`hair check`가 다루는 변수**

- **AI 모델 API 키**
  - `ANTHROPIC_API_KEY` — Anthropic(Claude)
  - `OPENAI_API_KEY` — OpenAI
- **로컬 모델(Ollama)**
  - `OLLAMA_BASE_URL` — 로컬 Ollama 서버 주소(비우면 `http://localhost:11434`)
- **웹 검색(Tavily)**
  - `TAVILY_API_KEY` — "실시간웹검색" 등 Tavily를 쓰는 스킬·도구
- **플랫폼 공통 기본 모델**(화면에서 정하지 않았을 때만 쓰는 대체값)
  - `HAIR_PLATFORM_LLM_PROVIDER` — anthropic / openai / ollama
  - `HAIR_PLATFORM_LLM_MODEL` — 위 provider의 모델 이름(provider 없이 정하면 무시)
  - 보통은 화면(설정 → 모델 관리 → 모델 추천·최적화 → 공통 모델 설정)에서 정합니다.
- **서버·보안**
  - `HAIR_PLATFORM_SECRET_KEY` — 세션 서명 키. 127.0.0.1/localhost 밖으로 띄우면 필수(7.4)
- **코드 저장소 PR(GitHub)**
  - `HAIR_GITHUB_TOKEN` — 결과물을 브랜치로 올린 뒤 PR을 자동으로 엶(Contents·Pull requests 쓰기 권한). 없으면 PR 만들기 링크만
- **메일 알림(SMTP)** — 팀 메일 알림과 개인 메일 알림
  - `HAIR_SMTP_HOST` — 있어야 나머지 값이 쓰입니다
  - `HAIR_SMTP_PORT`·`HAIR_SMTP_USER`·`HAIR_SMTP_PASSWORD`·`HAIR_SMTP_FROM`
  - `HAIR_SMTP_SSL` — 465 포트면 `1`
- **서버 운영**
  - `HAIR_WORKER_MODE` — `embedded`(기본) 또는 `external`(7.1)
  - `HAIR_PUBLIC_URL` — 사람들이 여는 HAIR 주소(예: `http://hair.company.local:8000`). 메일·Slack/Teams 알림에 바로 열기 링크를 붙임
  - `HAIR_TIMEZONE` — 캘린더 일정 시간대(IANA 이름, 예: `Asia/Seoul`). 비우면 서버 PC 시간대
  - `HAIR_TLS_CA_FILE` — 사내 인증서(사내 CA·자체 서명) 파일 경로. 메일 연결이 "인증서를 확인할 수 없습니다"로 실패할 때만
- **고급 옵션** — 아래 표의 19개(기본값 권장). `hair init`은 원할 때만 묻고, `hair check`는 범위 밖 값을 경고합니다.

**고급 옵션**(기본값을 그대로 둬도 됩니다)

| 변수 | 기본값 | 효과 |
|------|--------|------|
| `HAIR_SESSION_IDLE_HOURS` | `12` | 이 시간 동안 요청이 없으면 로그인을 끊음. `0`이면 끔(로그아웃하면 그 로그인은 서버에서 바로 끊김) |
| `HAIR_COOKIE_SECURE` | `0` | `1`이면 로그인 쿠키를 HTTPS에서만 보냄 — HTTPS로 운영할 때 |
| `HAIR_TRUSTED_ORIGINS` | (비움) | 쿠키 로그인으로 바꾸기 요청을 보내도 되는 다른 출처(쉼표 구분) — 리버스 프록시 뒤에서 주소가 다를 때만(CSRF 보호) |
| `HAIR_STAGE_STALL_SECONDS` | `2700`(45분) | 단계가 이 시간 동안 진척이 없으면 정리하고(모든 스레드 스택을 활동 기록에) "이어서 실행" 가능하게. `0`이면 끔 |
| `HAIR_VECTOR_BACKEND` | `chroma` | 지식 검색 엔진. `sqlite`면 SQLite 임베딩 전체 비교. chromadb가 없거나 메모리 DB면 자동으로 `sqlite` |
| `HAIR_VECTOR_DIR` | `<db 파일>-vectors` | 벡터 색인 폴더. 원본은 SQLite라 지워도 `hair reindex-vectors`가 비용 없이 다시 만듦 |
| `HAIR_EVAL_HTML_REPORT` | `1`(켬) | `0`이면 평가마다 만드는 Gate A-G HTML 리포트를 만들지 않음(채점·배지는 그대로) |
| `HAIR_LANGUAGE_QA` | `1`(켬) | `0`이면 한국어 결과물 자동 언어 교정을 끔 |
| `HAIR_LEXICON_CHECK` | `1`(켬) | `0`이면 사전에 없는 한국어 낱말 탐지("낱말확인" 배지)를 끔(`korean` extra 필요) |
| `HAIR_NUMERIC_CHECK` | `1`(켬) | `0`이면 수치근거 검사를 끔 |
| `HAIR_CLOUD_PII_MASKING` | `1`(켬) | 클라우드 모델로 보내는 글에서 주민등록번호·카드번호·전화번호·이메일을 가림(로컬 Ollama에는 그대로). `0`이면 끔. 기밀 자료 자체를 막으려면 "로컬 모델 전용" |
| `HAIR_OTEL_ENDPOINT` | (비움 — 끔) | 실행 추적을 보낼 OpenTelemetry OTLP/HTTP 주소(예: `http://collector:4318/v1/traces`). 끝난 파이프라인 실행마다 실행 → 단계·시도 → 모델·도구 호출 span. **요청·결과물 본문은 보내지 않음.** 상태는 `GET /api/admin/otel-status` |
| `HAIR_OTEL_HEADERS` | (비움) | 수집기 인증 헤더 — `이름=값`을 쉼표로(예: `x-api-key=...`) |
| `HAIR_OLLAMA_MAX_OUTPUT_TOKENS` | 모델 목록 설정값 | Ollama 모델의 최대 출력 토큰 재정의 |
| `HAIR_OLLAMA_MAX_CONCURRENT` | `1` | Ollama 모델에 한 번에 보내는 호출 수 기본값. 넘는 호출은 플랫폼에서 기다리며 대화 응답이 먼저 자리를 받음(실측: 대화 응답 107–121초 → 39–42초). `0`이면 상한 없음. 모델별 값은 모델 목록 "동시 실행 상한" |
| `HAIR_BACKUP_DIR` | (비움 = DB 옆 `backups/`) | 백업 저장 폴더 — 다른 디스크·NAS 권장 |
| `HAIR_BACKUP_KEEP` | `7` | 자동 백업 보관 개수. `0`이면 자동 백업 끔(수동 `hair backup`은 그대로) |
| `HAIR_TOOL_SANDBOX` | `auto` | admin이 등록한 Python 도구의 실행 격리. `auto`는 Docker가 있으면 Docker, 없으면 비밀 값·서버 작업 폴더를 넘기지 않고 CPU·메모리·출력 크기·새 프로세스·네트워크(Python 수준)를 제한한 로컬 실행. `docker`는 Docker가 없으면 실행하지 않음(운영 배포 권장) |
| `HAIR_ALLOW_LOCAL_CODE_RUN` | `0`(끔) | `1`이면 Docker 대신 로컬에서 코드 테스트를 실행하고, 브라우저 샌드박스 없이도 화면 실행 점검을 돌림(격리가 없어지므로 운영에는 권장하지 않음) |

**자동 설정·내부용**(직접 설정할 일이 거의 없음 — `hair init`·`hair check`가 다루지 않음)

| 변수 | 기본값 | 효과 |
|------|--------|------|
| `HAIR_PLATFORM_DB_PATH` | `:memory:` | SQLite DB 경로. 보통 `hair serve --db-path`가 자동으로 맞춤 |
| `HAIR_AUTOMATION` | `hair serve`가 `1`로 설정 | 정기 실행·트리거·알림 자동화 루프. `hair serve`로 띄운 서버에서만 돎(테스트·외부 uvicorn 실행에서는 꺼짐) |
| `HAIR_STAGE_WATCHDOG_POLL_SECONDS` | `30` | 단계 멈춤 감시가 확인하는 간격(초). 시험용 |

**연동 비밀값 — 이름은 연동 설정 화면에서 정합니다**

사내 DB·메일 수신함·캘린더 연결은 비밀번호·iCal 주소를 DB에 저장하지 않고 **환경변수 이름만** 저장합니다. 이름은 등록하는
admin이 정하고(대문자·숫자·`_`), 값은 `.env`에 넣습니다. `hair check --db-path`가 이름마다 값이 있는지 보여 줍니다(값은 표시 안 함).

| 연결 | 저장되는 것 | `.env` 예시 |
|------|------|------|
| 사내 DB(PostgreSQL·MySQL) | 비밀번호 환경변수 이름 | `HAIR_DB_SALES_PASSWORD=...` |
| 메일 수신함(IMAP) | 앱 비밀번호 환경변수 이름 | `HAIR_MAIL_SUPPORT_PASSWORD=...` |
| 캘린더(iCal 주소) | iCal 주소 환경변수 이름(https만) | `HAIR_CAL_SALES_URL=https://calendar.google.com/calendar/ical/.../basic.ics` |
| 코드 저장소 PR | 고정 이름 | `HAIR_GITHUB_TOKEN=...`(위 표) |

웹 서버와 작업 프로세스는 같은 `.env`를 읽어야 하므로 같은 폴더에서 실행합니다.

### 6.1 AI 모델 고르기와 API 키

| provider | 키 발급 | 비용 |
|----------|---------|------|
| Anthropic | https://console.anthropic.com/ (API Keys) | 사용량 과금 |
| OpenAI | https://platform.openai.com/api-keys | 사용량 과금 |
| Ollama | https://ollama.com 에서 설치 후 로컬 실행(키 없음) | 무료(PC 자원만) |
| Tavily(실시간 웹검색) | https://tavily.com | 무료 티어 있음 |

에이전트 모델은 역할 특성에 따라 세 등급(tier)으로 추천합니다(설정 → 모델 관리 → 모델 추천·최적화, admin).

| tier | 쓰임 | 클라우드 예 | 로컬(Ollama) 예 |
|------|------|-------------|-----------------|
| **표준** | 일반 응답 — 빠른 응답 | Haiku·GPT-4o-mini급 | 7B~8B급 |
| **정밀·신속** | 구현·리뷰·QA | Sonnet·GPT-4o급 | 20B 이상 코드 역량 모델 |
| **심층추론** | 기획·분석·설계 | Opus급 | 30B 이상 대형 모델(느림 — 비동기 작업에 권장) |

- 어느 모델이 실제로 맞는지는 **모델 목록의 성능 테스트**(빠른 측정·전체 점검 — 도구 호출·JSON·수치 보존·한국어·긴 문서)로
  확인하고, 모델마다 tier를 직접 매핑하면 이름 추정보다 먼저 추천됩니다. 도구를 쓰는 에이전트에는 도구 호출을 못 하는 모델을
  추천하지 않습니다.
- **로컬 모델 주의**: 미리 받아 둬야 합니다(`ollama pull`). 35B급은 호출 한 번에 수 분이 걸릴 수 있어, 대화에는 7B~14B급,
  큰 모델은 파이프라인처럼 비동기 작업에 쓰는 것을 권합니다. 로컬 모델 호출 한 번은 최대 30분까지 기다립니다(에이전트의
  "실행 시간 제한"으로 바꿈). 검토 역할은 기본으로 추론(생각)을 **켭니다**
  (실측 2026-12-11: 멀쩡한 글을 되돌린 일이 9번 중 6번 → 1번, 검토 한 번에 약 2분 더). 요구사항 정리 역할은 끕니다.
- **임베딩 모델**(지식 검색): 한국어 자료에는 로컬 모델 **`bge-m3`**를 권합니다(`ollama pull bge-m3`). 한국어 문서 검색 실험(15문항)에서
  정답을 찾은 수가 예전 기본 모델 `mxbai-embed-large` 6개, 지금 기본 모델 `bge-m3` 10개였습니다.
  임베딩 모델을 바꾸면 이전 자료는 다시 등록해야 검색됩니다.
- **권장 설정 전체**(실험으로 확인한 값과 근거, 검토 모델 비교표)는 이용 가이드 11절 "권장 설정"에 있고, 지금 설정이 다르면
  시스템 상태에 나옵니다.
- **보조 작업 모델**(짧은 교정 호출)·**백업 모델**(접속 실패·과부하 때 한 번 다시)을 따로 정할 수 있습니다.

## 7. 운영

### 7.1 작업 프로세스 — 웹 서버를 재시작해도 실행 유지

기본(`embedded`)은 웹 서버가 AI 실행을 직접 돌려, `hair serve`를 재시작하면 실행 중이던 것이 "중단됨"이 됩니다(화면에서
"이어서 실행"). `external`로 두면 웹 서버는 작업을 기록만 하고 별도 작업 프로세스가 실행합니다.

```bash
# .env에 HAIR_WORKER_MODE=external(또는 hair init의 "서버 운영")
hair serve --db-path hair.db
hair worker --db-path hair.db --concurrency 4    # 같은 폴더·같은 --db-path, 하나만
hair check --db-path hair.db                     # 작업 프로세스가 떠 있는지까지 점검
```

작업 프로세스를 재시작하면 그때 실행 중이던 것만 "중단됨"이 되고, 꺼져 있는 동안 들어온 작업은 다음 기동 때 실행합니다.
꺼져 있으면 홈 "관리 점검"(admin)과 `hair check --db-path`에 경고가 뜹니다. 지금 무엇이 돌고 무엇이 차례를 기다리는지(AI 모델 호출
포함)는 화면 머리글 **⏳ 작업**에서 보고 멈춥니다.

### 7.2 백업·복원

백업 하나는 `.tar.gz` 하나입니다 — DB(SQLite 온라인 백업, 서버가 켜져 있어도 일관된 사본, 업로드 문서·평가 리포트 포함)와
지식 벡터 폴더. `hair serve`가 켜져 있으면 하루 한 번 자동으로 뜨고 최근 `HAIR_BACKUP_KEEP`개만 남깁니다. DB 파일을 그냥
복사하면 WAL에만 있는 최근 변경이 빠질 수 있으니 이 명령을 쓰세요.

```bash
hair backup                                   # 지금 백업
hair backup --dest /mnt/nas/hair-backups      # 다른 디스크·NAS에
hair backup --list                            # 목록
hair restore backups/hair-backup-20261127-030000-auto.tar.gz   # hair serve·hair worker를 끄고 실행
```

복원은 지금 데이터를 지우지 않고 `hair.db.before-restore-<시각>`으로 옆에 남긴 뒤, 백업 파일 안의 경로와 DB 무결성을
확인하고 바꿉니다. 시스템 상태 화면(설정 → 운영 관리)에 마지막 백업 시각이 보이고, 이틀 넘게 새 백업이 없으면 경고합니다.

### 7.3 데이터 초기화 — `hair reset-data`

배포 전 깨끗한 상태로 만들 때 씁니다. **되돌릴 수 없으므로** 지우기 전에 백업을 먼저 뜹니다(`--no-backup`으로 생략).

```bash
hair reset-data                          # 확인 프롬프트(--yes로 생략)
hair bootstrap-admin -u admin -p '...'   # 계정도 지워지므로 바로 이어서 첫 관리자를 다시 만듦
```

**지우는 것** — 운영 중 쌓인 데이터

- **사람·계정**: 사용자 계정·로그인 세션·개인 API 키, 사람 인력, 부재·결재 위임·스킬 수준·작업 시간 기록
- **업무**: 업무 요청·할 일·배정 이력·결재, 목표, 내 도우미
- **결과물·평가**: 결과물(댓글·버전·부분 수정 제안·저장소 커밋 기록), Gate 평가 기록·평가 리포트
- **대화·지식**: 대화·업로드 문서, 지식 베이스(벡터 색인 포함)·지식 등록 요청·지식 후보
- **실행 기록**: 에이전트 만들기·팀·파이프라인 실행 이력, 사람 작업 단계, 도구 실행 요청·호출 기록, 에이전트 시험 실행 기록
- **학습·개선**: 배운 점·좋은 예시·변경 기록, 결재 도우미 추천, 자동화 후보 숨김
- **자동화·연동**: 정기 실행·이벤트·외부 입력 트리거, 결재 후 실행 동작, 코드 저장소·사내 DB·메일·캘린더 연결
- **모델**: 모델 목록(단가·생성 옵션)·성능 테스트 기록·임베딩 설정
- **알림·기록**: 인박스 숨김·개인 메일 알림 설정, 알림 기록, 활동 기록, AI 사용량·화면 사용 기록
- **팀**: "초기화 시 보호"를 켜지 않은 팀

**남기는 것** — 서버를 다시 켤 때 기준이 되는 설정

- **에이전트·도구·스킬·파이프라인 템플릿**(기본 에이전트 39종과 관리자가 만든 에이전트), 에이전트 시험 문항, 에이전트·스킬 변경 기록
- **조직 정책**(사번 형식·결과물 언어·알림 설정·AI 배정 결재·발표자료 기본값), 사람 1시간 비용, 결재 에스컬레이션 설정
- **평가 기준**(Gate별 통과 기준·SLA·평가 프로필·LLM 채점), AI 사용 한도
- **모델·검색 설정**(플랫폼 기본·보조·백업 모델), 세션 서명 키
- **"초기화 시 보호"를 켠 팀**

**정리하는 것** — 에이전트는 남기되

- 모델 지정·비용·성과점수·마지막 결과물을 비웁니다.
- 기본 에이전트는 '활성'으로 되돌리고, 관리자가 만든 에이전트는 상태를 그대로 둡니다.

정확한 목록은 `hair reset-data --help`에 있습니다.

### 7.4 사내망에서 여러 명이 쓰기

서버 PC 한 대에서 띄우고, 팀원은 브라우저로 접속합니다(팀원 PC에는 설치 불필요).

1. **세션 서명 키를 먼저 정합니다.** 루프백이 아닌 주소로 띄우면서 키가 없으면, 첫 기동 때 만든 무작위 키를 DB 파일에 저장해
   쓰므로 DB 파일 접근 권한이 곧 세션 위조 권한이 됩니다(`hair serve`가 경고).
   ```bash
   hair init                              # "세션 서명 키 — 지금 자동으로 생성할까요?"에 Enter
   hair serve --host 0.0.0.0 --no-browser # --reload는 쓰지 않음(파일이 바뀔 때마다 재시작돼 모두 끊김)
   ```
2. 방화벽에서 포트(기본 `8000`, `--port`로 변경)의 인바운드 연결을 허용합니다.
3. 서버 PC의 사내망 IP를 확인합니다(`ifconfig`·`ip addr`·`ipconfig`).
4. admin이 설정 → 운영 관리 → **사용자 관리**에서 팀원 계정을 만들고 유형을 정합니다. 결재가 상사 순서로 올라가게 하려면
   같은 화면에서 상사를 지정합니다(지정 전에는 승인자 미지정 1단계 결재).
5. 팀원은 `http://<서버 PC IP>:8000/`으로 접속해 로그인합니다.

**알아 둘 점**

- `hair serve`는 프로세스 하나입니다. 동시 접속은 문제없지만, 여러 명이 동시에 무거운 실행을 겹치면 응답이 차례로 밀립니다.
  모델별 동시 호출 상한이 대화 응답을 먼저 처리합니다.
- SQLite(WAL)라 읽기는 동시에, 쓰기(결재·배정 확정)는 짧게 직렬화됩니다 — 수 명~수십 명 규모에서는 체감되지 않습니다.
- 로그인은 평문 HTTP로 오갑니다. 민감한 조직이면 앞단 리버스 프록시로 HTTPS를 붙이고 `HAIR_COOKIE_SECURE=1`을 정하세요.
  프록시가 바깥 주소를 `Host`·`X-Forwarded-Host`로 넘기지 않으면 바꾸기 요청이 "다른 사이트에서 온 요청"으로 막히니,
  그때는 그 주소를 `HAIR_TRUSTED_ORIGINS`에 적습니다.
- 로그인은 12시간 쓰지 않으면 끊깁니다(`HAIR_SESSION_IDLE_HOURS`). 공용 PC를 쓴 사람은 헤더의 내 계정 → **내 로그인 기기**에서
  다른 기기의 로그인을 끊을 수 있습니다.
- 같은 아이디로 5번·한 주소에서 20번 틀리면 15분 잠깁니다(관리자가 비밀번호를 재설정하면 풀림).

### 7.5 그 밖의 명령

```bash
hair reindex-vectors             # 지식 벡터 색인을 SQLite 원본에 맞춤(비용 없음) — 색인 폴더를 지웠거나 옮겼을 때
hair reindex-vectors --rebuild   # 색인을 비우고 처음부터
hair eval                        # 평가 요약 — 팀 평균 점수·확인할 점 정확도(잘못된 경고·놓친 문제)·Gate별 사람 판정 일치(읽기만)
hair --help                      # 전체 명령, hair <명령> --help로 옵션·예시
```

명령 10개: `init`·`check`·`serve`·`worker`·`bootstrap-admin`·`reindex-vectors`·`reset-data`·`backup`·`restore`·`eval`
(`src/hair_platform/cli.py`).

## 8. 개발

```bash
pip install -e ".[dev,all]" -c constraints.txt
pytest tests/unit -q            # 단위·통합 테스트(오프라인 — 실제 모델·외부 네트워크 호출 없음)
pip install -e ".[e2e]" && python -m playwright install chromium
pytest tests/e2e -q -m e2e      # 화면 테스트(실제 서버 + Chromium — 모든 화면 JS 오류 0건·폰 폭·역할별 메뉴·접근성)
ruff check src tests            # CI와 같은 정적 검사
npm ci && python scripts/lint_js.py   # 웹 화면 JS 검사(ESLint — 이어 붙인 덩어리 + 파일마다 의존 머리 기준)
python scripts/js_deps.py --check     # 화면 JS 파일 머리의 쓰는·내주는 이름이 실제와 같은지(바꿨으면 --write)
```

- **테스트 격리**(`tests/conftest.py`): `.env`를 읽지 않고, 셸의 API 키·provider·SMTP 설정을 지우고 가짜 키를 넣으며, 외부
  네트워크와 로컬 Ollama(11434) 접속을 막습니다. 외부 호출이 필요한 새 테스트는 mock을 씁니다.
- **의존성 고정**: `constraints.txt`는 전체 테스트를 통과한 버전 조합입니다(CI도 같은 조합). 올릴 때는 새 버전 설치 → 전체
  테스트 통과 → `python scripts/update_constraints.py`로 `constraints.txt`와 `verified_versions.py`를 다시 만들어 함께 커밋합니다.
  `hair check`가 핵심 패키지 버전 차이를 경고합니다.
- **CI**(`.github/workflows/ci.yml`): 단위 테스트를 파일별 실행 시간으로 나눠 병렬로(`scripts/ci_shard.py` — Python 3.11은 8묶음, 3.12·3.13은 4묶음씩),
  설치는 uv(+캐시), 커버리지 합계(실행 요약에 표), 의존성 충돌 검사(`pip check` — 충돌이 있으면 실패), 기본 설치 점검(extra 없이
  설치해 `tests/smoke` — 기본 설치만으로 대화 스킬 도구가 동작하는지), 화면 테스트, ruff, ESLint(화면 JS)·파일 사이 의존 머리 확인.
- **화면 코드**: 빌드 없는 바닐라 JS. `webui_assets/js/NN-화면.js` 31개를 `js/ORDER` 순서로 이어 붙여 `index.html`에 넣습니다 —
  JS 안에 `<!--`·`</script`를 쓰지 마세요. 파일마다 맨 위 `/* global … */`(다른 파일에서 쓰는 이름)·`/* exported … */`(내주는
  이름)가 파일 사이 의존입니다 — 이름을 더하거나 옮기면 `python scripts/js_deps.py --write`(CI가 `--check`와 파일별 ESLint로 확인). 이용 가이드는 `webui_assets/manual/`에 절마다 한 파일(`00-toc.md`~`14-trouble-ops.md`, 이름 순서로 이어 붙임 — 화면의 ❓ 도움말이 절 제목으로 찾음).
- **권한 확인**: 새 API를 만들면 허용·불허 역할을 테스트로 확인합니다(`.claude/skills/rbac-permission-audit`).

**평가 요약**(Gate A–G는 서비스 경로에 상시 연결돼 있음 — `agent_evaluation.py`, Agent-Evaluator SDK)

```bash
hair eval                          # 운영 DB(hair.db)의 실제 평가로 — 팀 평균·확인할 점 정확도·사람 판정 일치
hair eval --db-path /srv/hair/hair.db --days 90 --json
```

## 9. 구조

```
src/hair_platform/          # 모듈 202개 — 각 파일 맨 위에 하는 일과 배경 설명
  app.py, routes_*.py       # FastAPI 앱 조립(create_app) + 영역별 API 17개 모듈(엔드포인트 442개 — 업무·리소스는 도메인별로 나눔)
  webui.py, webui_assets/   # 단일 페이지 화면(36개) — index.html·app.css·js/31개·manual/(이용 가이드, 절마다 한 파일)
  cli.py, env_setup.py      # hair 명령 10개, .env 정의·점검
  db.py, db_migrations.py, db_seed.py, reference_pipeline_seeds.py, domain_packs.py   # 스키마·마이그레이션·기본 데이터
  schema_versions.py        # 스키마 버전(PRAGMA user_version) — 새 스키마 변경은 여기 번호를 붙여 더한다
docs/OVERVIEW.md            # 개념·설계 이유·아키텍처
tests/unit/, tests/e2e/     # 단위·통합 테스트, 화면 테스트
scripts/                    # constraints 갱신·CI 묶음 나누기·화면 JS 검사(lint_js·js_deps)
constraints.txt             # 테스트를 통과한 의존성 조합
```

**영역별 주요 모듈**

- **인증·권한·사용자** — `auth`, `user_sessions`(로그인 세션), `csrf`(같은 출처 검사), `login_guard`, `bootstrap`, `org_policy`,
  `audit`, `audit_labels`, `retention`
- **조직·배정·결재** — `pool`, `assignment`(매칭), `match_llm_judge`, `assignments`, `approvals`, `teams`, `performance`, `fairness`, `cost`
- **대화** — `conversations`, `conversation_jobs`, `conversation_memory`, `context_policy`, `wizard`(AI에게 일 맡기기),
  `work_status`(업무 현황 묻기), `helpers`(내 도우미)
- **업무·결과물** — `deliverables`, `deliverable_execution`, `delete_cleanup`(지우기 전 실행 중단·배정 취소), `edit_proposals`, `exports`, `brief_decompose_llm`, `goals`, `time_entries`
- **에이전트 실행**
  - 실행: `agent_runtime`, `team_runtime`(팀·임시 팀·파이프라인 단계), `stage_runner`, `plan_merge`, `agent_profile`, `change_revert`, `crew_history`
  - 도구: `tool_calling`, `tool_shim`(도구 호출 틀), `mcp_client`
  - 모델 호출: `llm`, `llm_gate`(모델별 동시 호출), `llm_usage`, `token_budget`, `model_output`
  - 작업·진행: `jobs`, `job_queue`, `work`, `work_requests`(작업 목록·중단·같은 요청 겹침 막기), `progress`
- **에이전트 관리** — `agent_optimizer`, `agent_changes`(변경 기록), `agent_tests`, `id_scheme`, `data_policy`(로컬 전용·개인정보 가리기)
- **파이프라인** — `pipeline_runtime`, `execution_graph`(LangGraph), `stage_runner`, `plan_merge`, `human_steps`,
  `stage_edits`(단계 결과물 사람이 고치기), `run_versions`, `pipeline_drafting`, `pipeline_transfer`
- **품질 검증**
  - 평가: `agent_evaluation`(Agent-Evaluator SDK 연결), `evaluation_config`, `evaluation_reports`, `evaluation_calibration`,
    `quality_texts`(확인할 점 문구)
  - 근거·언어: `numeric_check`, `text_checks`, `language_qa`, `korean_lexicon`
  - 실행 점검: `code_tests`, `browser_check`, `content_validators`, `sandbox`
  - 그 밖: `requirements_traceability_llm`, `checker_crosscheck`, `tool_audit`, `tool_requests`
- **프로세스 개선** — `process_metrics`, `process_learning`, `process_experiments`, `process_owners`, `process_notices`,
  `process_guide`, `approval_assist`, `automation_candidates`, `run_outcomes`, `run_deadline`, `capacity`, `ai_adoption`, `my_ai_value`
- **자원 관리** — `resource_capacity`, `resource_planning`, `resource_lifecycle`, `resource_insights`, `resource_scenarios`, `skill_levels`
- **지식** — `vectorstore`, `vector_backends`, `documents`, `knowledge_submissions`, `knowledge_access`, `knowledge_freshness`,
  `knowledge_candidates`, `graphquery`
- **스킬·도구·모델** — `pool_registry`, `skill_catalog`, `skill_markdown`, `skill_prompting`, `pool_catalog`, `presentation_deck`,
  `websearch`, `model_registry`, `model_benchmark`, `model_recommend`, `model_options`
- **연동·자동화** — `integrations`, `automation`, `automation_owner`, `schedule_quality`(정기 실행 품질 흔들림), `triggers`, `inbound`, `stage_actions`, `personal_notify`,
  `links`, `data_connectors`, `mail_inbox`, `calendar_feeds`, `code_repos`, `repo_commit`, `tls`
- **화면 지원·운영** — `inbox`, `dashboard`, `content_find`, `system_status`, `connection_health`, `config_check`, `backup`,
  `data_admin`, `ai_budget`, `otel_export`, `diagnostics`(넘어간 오류 기록·로깅)
- **기반**(다른 플랫폼 모듈을 부르지 않음) — `db`(스레드별 연결·트랜잭션), `schema_util`, `diagnostics`, `browser_check`,
  `schedule_calc`(자동 실행 일정), `tool_meta`(도구 보안 속성 표), `run_context`(사용량·도구 감사·데이터 정책이 함께 쓰는 실행 문맥)

의존 방향은 `test_phase235_layering`이 지킵니다 — API 계층은 아래 계층이 부르지 않고, 기동 시 순환 0, 서로 부르는 모듈 짝 0.

## 10. 알려진 한계

메신저 안에서 바로 승인하는 양방향 연동, 외부 시스템 쓰기(읽기만 지원), JSX·TS 전용 문법·그 밖의 언어 실행 검증, 여러 서버·
PostgreSQL 구성은 아직 없습니다. 자세한 내용은 [`docs/OVERVIEW.md`](https://github.com/bullpeng72/HAIR-Platform/blob/main/docs/OVERVIEW.md) 5절에 있습니다.

## 11. 변경 이력

버전별 핵심 변경만 한 줄로 적습니다. 자세한 배경은 `git log`(커밋 메시지에 날짜·요청 원문)에 있습니다.

| 버전 | 날짜 | 핵심 변경 |
|------|------|-----------|
| v0.5.5 | 2026-12-09 | 평가를 실제 요청·받아들일 조건 기준으로(Agent-Evaluator 1.5.0) · 사람 판정으로 기준 추천 · 결재 화면 안 평가 요약 · 정기 실행 품질 알림 · 삭제 전 정리·일시 오류 재시도 |
| v0.5.4 | 2026-12-09 | 발표자료 테마 10종 · 평가 규칙을 평가 도구로 일원화(Agent-Evaluator 1.4.0 — 민감 정보·한국어 리포트) · 에이전트 성적표·실행 품질 판정 |
| v0.5.3 | 2026-12-07 | 결재 판단 카드(그 자리에서 결정·위험 낮음 한꺼번에 승인) · 홈 "지금 내가 할 일" · 결과 품질을 판정 하나와 확인할 점으로 · 사용 경험 지표·역할별 첫날 점검표 · 평가 기준 기본값 실측(Agent-Evaluator 1.2.1) |
| v0.5.2 | 2026-12-06 | 머리글 ⏳ 작업(진행 중 작업·AI 호출 보기·중단) · 파이프라인을 앞 단계로 되돌려 다시 진행 · 워크스페이스 "이 업무 처리하기" 탭 · 평가로 찾은 문제 수정(도구 결과 인용 차단, 한국어 근거 표지 등) |
| v0.5.1 | 2026-12-03 | 파이프라인 단계 결과물을 사람이 직접 고치기 · 결재권자가 없으면 요청자가 직접 결재 · 권한 없는 실행 버튼 미리 끔 · 결과물 새 탭 슬라이드 재생 |
| v0.5.0 | 2026-12-03 | 실행엔진 단일화(CrewAI 제거, 파이프라인은 LangGraph) · 숫자 확인 후 승인 · 서버 쪽 로그인 세션·CSRF 검사 · 모듈 순환 0·스키마 버전 · 이전 버전과 호환 안 됨(다시 로그인) |
| v0.4.0 | 2026-12-01 | 프로세스 성과·결재 도우미·위험 기반 결재 · 사람 작업 단계·자동화 후보 · 자원 관리(용량·부재·인계·숙련도) · 외부 입력 트리거 · 로컬 모델 전용·개인정보 가리기 · 문서 전면 개편 |
| v0.3.2 | 2026-11-27 | 사용성 개선(홈·업무 흐름 메뉴·쉬운 말) · 시스템 상태·백업·복원 · 로그인 시도 제한 · 사내 DB·메일·캘린더 읽기 · AI 사용 한도 · 메뉴 찾기(Ctrl+K) · CI 27분 → 8분 |
| v0.3.1 | 2026-11-25 | 평가 리포트·평가 기준 화면 · 인용·용어 검사 · 코드 저장소 읽기·커밋 · 부분 수정·Excel/PowerPoint 내보내기 · 메일 알림 |
| v0.3.0 | 2026-11-24 | 결과물 자동 검증(수치·테스트 실행·언어) · 대화 → 업무 전환 · 정기 실행·API 키 · 결과물 버전 비교 · 재무·영업·법무 템플릿 |
| v0.2.0 | 2026-11-23 | LangGraph 실행엔진(선택) · 지식 등록 결재·발표자료 덱 · 실제 토큰 사용량·모델별 단가 · 결과물 언어 정책 |
| v0.1.6 | 2026-11-12 | 모델 성능 테스트(실측 속도로 등급 추천) · LLM 타임아웃 통일 · 대화 HTML 첨부 미리보기 |
| v0.1.5 | 2026-11-12 | `hair serve` 로그 정리 · 업무 진행 상황 표시·완료 알림 |
| v0.1.4 | 2026-11-12 | PyPI 첫 배포 · 온보딩 우회 버그 수정 |
| v0.1.3 | 2026-11-11 | 스킬·도구 개발/일반 분류 · 기본 스킬 이름 한글화 · 제안서·실적 보고 파이프라인 |
| v0.1.2 | 2026-11-09 | 파이프라인 Ollama 적용 · 사업/기획 파이프라인 · 자동 에스컬레이션·재시도 예산 |
| v0.1.1 | 2026-11-03 | 매칭·지식 검색 품질 · 즉석 팀 실행 · 사내망 다중 사용자 준비(`hair reset-data`) |
| v0.1.0 | 2026-10-26 | 외부 자료 업로드(지식 검색)·지식 베이스 화면 |
| v0.0.4 | 2026-10-20 | 멀티 에이전트 즉석 실행 · 배정 취소 · 에이전트 역할 조정 |

## 라이선스

MIT
