/* global ME, api, confirmModal, esc, escAttr, helpBox, refresh, scrollMotion, showMsg, table */
/* exported renderPoolRegistry */
/* ---------- 도구·스킬 ---------- */

let _poolCategoryFilter = "all";
let _poolView = "tools";  // 도구/스킬 중 지금 보는 목록(2026-11-27, 사용성 평가 5번)

// 사용자 요청(2026-11-11, "스킬과 도구를 SW개발업무와 일반업무로 구분하고
// 필터링 되도록 개선") — 분류 값을 한글 배지로 통일해 표시한다(대화창
// 쪽 라벨과 같은 문구를 써서 두 화면의 용어가 어긋나지 않게 한다).
const POOL_CATEGORY_LABEL = { sw_dev: "개발업무", general: "일반업무" };
// 기술 이름 대신 사람 말(2026-11-30, 사용성 Phase E) — 기술 이름은 마우스를 올리면(title) 보인다.
const TOOL_KIND_LABEL = { native: "내장 도구", mcp_stdio: "MCP(이 서버의 프로그램)", mcp_remote: "MCP(원격 서버)", custom_python: "직접 만든 Python 함수" };
// 자주 쓰는 MCP 원격 서버 미리 채우기(2026-12-20, "2번 — 흔한 MCP 서버 프리셋") — url/transport는 각 서비스
// 공식 문서로 확인한 값(GitHub: api.githubcopilot.com/mcp, Slack: mcp.slack.com/mcp — SSE 미지원·Streamable
// HTTP만, Notion: mcp.notion.com/mcp). 인증 토큰은 서비스마다 본인이 직접 발급해 PLACEHOLDER 자리에 넣어야
// 한다 — 여기선 대신 발급해 줄 수 없다(OAuth 흐름 자체는 이 화면이 구현하지 않음, 토큰/API 키 입력까지만).
const MCP_PRESETS = [
  { id: "github", optionText: "GitHub(원격, 공식)", name: "GitHub",
    description: "GitHub 이슈·PR·코드 검색 등 — 공식 원격 MCP 서버. Authorization 값은 GitHub Personal Access Token으로 바꾸세요.",
    config: { url: "https://api.githubcopilot.com/mcp/", transport: "streamable-http", headers: { Authorization: "Bearer PASTE_YOUR_GITHUB_TOKEN" } } },
  { id: "slack", optionText: "Slack(원격, 공식)", name: "Slack",
    description: "Slack 메시지 검색·채널 조회 등 — 공식 원격 MCP 서버(워크스페이스 관리자 승인 필요). Authorization 값은 Slack 토큰으로 바꾸세요.",
    config: { url: "https://mcp.slack.com/mcp", transport: "streamable-http", headers: { Authorization: "Bearer PASTE_YOUR_SLACK_TOKEN" } } },
  { id: "notion", optionText: "Notion(원격, 공식)", name: "Notion",
    description: "Notion 페이지·DB 조회 등 — 공식 원격 MCP 서버. Authorization 값은 Notion 통합(Integration) 토큰으로 바꾸세요.",
    config: { url: "https://mcp.notion.com/mcp", transport: "streamable-http", headers: { Authorization: "Bearer PASTE_YOUR_NOTION_TOKEN" } } },
];
const SKILL_MODE_LABEL = { tool: "필요할 때 도구 사용", always: "항상 도구 결과 넣기", none: "도구 없이 지침만" };
function _poolLabel(map, v) { return '<span title="' + escAttr(v || "") + '">' + esc(map[v] || v || "-") + "</span>"; }

async function renderPoolRegistry(content) {
  const [allTools, allSkills] = await Promise.all([
    api("GET", "/api/tool-pool"),
    api("GET", "/api/skill-pool"),
  ]);
  const tools = _poolCategoryFilter === "all"
    ? allTools
    : allTools.filter(t => t.category === _poolCategoryFilter);
  const skills = _poolCategoryFilter === "all"
    ? allSkills
    : allSkills.filter(s => s.category === _poolCategoryFilter);
  const isAdmin = ME.role === "admin";
  // 사용자 요청(2026-10-27, "기본 도구 ID의 경우도 코드로 선택 가능하도록
  // 수정 필요(ID 노출 안됨)") — 테이블 표시·폼 선택 모두 정수 id 대신
  // tool_pool.code를 쓴다. id는 체크박스 value(실제 API 페이로드)로만
  // 남고 화면에는 안 보인다.
  const toolCodeById = {};
  // 분류 필터가 걸려 있어도 코드 조회·도구 선택 체크박스는 전체
  // 목록(allTools) 기준이어야 한다 — 필터는 "목록에 보일 행"만 좁히는
  // 용도이고, 다른 분류의 도구를 스킬에 연결하는 것 자체는 막지 않는다.
  allTools.forEach(t => { toolCodeById[t.id] = t.code || ("#" + t.id); });
  // 사용자 보고(2026-12-28, "도구 코드로만 리스트업되어 어떤 도구인지 알 수 없다") — 위 코드 전용 표시(2026-10-27
  // 결정)는 "숫자 ID 노출 안 함"엔 성공했지만, TUL-NATIVE-001 같은 코드만으로는 사람이 어떤 도구인지 알 길이
  // 없었다. 이름을 앞에 내고 코드는 뒤에 괄호로 같이 보여준다 — 코드로 선택하는 동작 자체는 그대로 유지.
  const toolNameById = {};
  allTools.forEach(t => { toolNameById[t.id] = t.name || t.code || ("#" + t.id); });
  const toolCheckboxLabel = (t) => esc(t.name || t.code || ("#" + t.id)) + ' <span class="muted">(' + esc(t.code || ("#" + t.id)) + ")</span>";
  // 사용자 요청(2026-10-27, "신규 도구, 스킬 생성의 경우 AI 에이전트
  // 생성 화면처럼 박스를 분리해줘") — 지금까지는 목록 카드 맨 아래에
  // 생성 폼을 그대로 이어붙였다. "AI 에이전트 만들기" 화면(renderJobs)이
  // "AI 에이전트 만들기"/"Agent 직접 생성"을 각각 독립된 카드로 분리한
  // 것과 같은 원칙으로, 목록 카드와 생성 카드를 분리하고(Tool Pool
  // 목록 / 신규 도구 생성 / Skill Pool 목록 / 신규 스킬 생성 — 총 4개
  // 카드) 생성 폼도 그 화면의 "Agent 직접 생성"과 같은 "세로로 쌓인
  // 넓은 입력칸" 구조로 맞춘다(기존 한 줄 inline 입력은 필드 수가
  // 늘면서 이미 비좁았다).
  content.innerHTML =
    // 사용자 요청(2026-11-11, "스킬과 도구를 SW개발업무와 일반업무로
    // 구분하고 필터링 되도록 개선") — Tool/Skill 두 표 공용 필터
    // 하나(목록만 좁힌다 — 아래 도구 선택 체크박스들은 분류와 무관하게
    // 항상 전체를 보여준다).
    // 도구·스킬 중 하나씩 보기(2026-11-27, 사용성 평가 5번 — 두 목록과 등록 폼 셋이 한 페이지에 다 있어 높이 11,010px·
    // 버튼 306개였다). 행에는 [수정]만 두고 내보내기·삭제는 "⋯"에 접는다.
    '<section class="card" style="padding-bottom:0.6rem"><div class="pool-switch">' +
    '<div class="seg" role="tablist">' +
    '<button type="button" role="tab" data-pool-view="tools" class="small' + (_poolView === "tools" ? " active" : "") + '">도구 ' + tools.length + "</button>" +
    '<button type="button" role="tab" data-pool-view="skills" class="small' + (_poolView === "skills" ? " active" : "") + '">스킬 ' + skills.length + "</button></div>" +
    '<label>분류 필터 <select id="pool-category-filter" style="margin-left:0.4rem">' +
    '<option value="all"' + (_poolCategoryFilter === "all" ? " selected" : "") + '>전체</option>' +
    '<option value="general"' + (_poolCategoryFilter === "general" ? " selected" : "") + '>일반업무</option>' +
    '<option value="sw_dev"' + (_poolCategoryFilter === "sw_dev" ? " selected" : "") + '>개발업무</option>' +
    '</select></label>' +
    '</div></section>' +
    '<div data-pool-sec="tools"' + (_poolView === "tools" ? "" : " hidden") + '>' +
    '<section class="card"><h2>도구 — 여러 에이전트가 함께 쓰는 도구</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>에이전트가 일할 때 쓰는 <b>도구</b>(내부 문서 검색·조직 관계 조회·실시간 웹 검색·최근 뉴스 검색·외부 MCP 서버 등)를 한 번 등록해 여러 에이전트가 함께 씁니다. 아래 줄부터는 관리자용 설정 형식입니다.</li>' +
    '<li>native는 config에 {"native_id": "vectordb_search"} 또는 {"native_id": "graphdb_query"} 또는 {"native_id": "tavily_search"}(Tavily 실시간 웹 검색, API 키 필요(TAVILY_API_KEY) — skill_tags에 "실시간웹검색"을 넣으면 매칭됩니다), {"native_id": "tavily_news_search"}(최근 7일 뉴스 검색, 같은 API 키), {"native_id": "skill_catalog_lookup"}(등록된 스킬·도구 목록 조회)를 지원합니다.</li>' +
    '<li>mcp_stdio/mcp_remote는 {"command":...,"args":[...]} 또는 {"url":...,"transport":...} 형태입니다 — 이 두 종류는 에이전트가 실행될 때마다 실제로 서버(로컬 프로세스 또는 원격)에 접속을 시도하므로, 잘못된 command/url을 등록해두면 그 스킬을 가진 에이전트 실행이 접속 단계에서 실패합니다.</li>' +
    // 사용자 요청(2026-10-13, "@데코레이터 툴을 추가 생성할 수 있는 기능을
    // 제공해줘") — mcp_stdio와 같은 신뢰 등급(admin 전용)이라는 걸 화면에도
    // 명시한다. 실행 중 Docker가 있으면 격리 실행, 없으면 일반
    // subprocess로 폴백한다는 한계도 숨기지 않는다.
    '<li><b>custom_python</b>(admin 전용)은 Python 함수를 직접 등록해 새 도구로 쓴다 — <code>def tool_fn(query: str) -> str:</code> 하나만 정의하면 됩니다. 등록된 코드는 그 도구가 호출될 때마다 서버에서 실제로 실행됩니다 — Docker가 있으면 네트워크를 막은 컨테이너에서, 없으면 비밀 값·서버 작업 폴더를 넘기지 않고 CPU·메모리·출력·새 프로세스·네트워크를 제한한 로컬 실행으로 돌립니다(서버를 <code>HAIR_TOOL_SANDBOX=docker</code>로 두면 Docker가 없을 때 실행하지 않음). mcp_stdio와 같은 신뢰 수준이 필요해 admin 전용입니다.</li>' +
    '<li>"활성" 표시를 꺼두면(비활성) 스킬이 매칭돼도 더 이상 자동으로 붙지 않습니다(등록은 유지).</li>' +
    '<li><b>삭제</b>(관리자 전용)는 이 도구를 참조하던 에이전트 개별 연결도 함께 지웁니다.</li>' +
    '</ul>'
    ) +
    table(["코드", "이름", "종류", "분류", "설명", "활성", "동작"], tools.map(t => [
      esc(t.code || "-"), esc(t.name) + (t.side_effects ? ' <span class="gate-badge gate-warn" title="외부로 쓰거나 실행하는 도구 — 외부 데이터를 읽은 실행에서는 막고 사람 승인(2026-11-26)">쓰기</span>' : "") +
        (t.approval === "ask" ? ' <span class="gate-badge gate-warn" title="에이전트가 불러도 바로 실행하지 않고 실행 요청으로 보관 — 사람이 실행(2026-11-29)">사람 확인</span>' : ""), _poolLabel(TOOL_KIND_LABEL, t.kind), esc(POOL_CATEGORY_LABEL[t.category] || t.category), '<div class="clamp-2" title="' + escAttr(t.description || "") + '">' + esc(t.description) + "</div>", t.is_active ? "활성" : "비활성",
      (isAdmin || !["mcp_stdio", "mcp_remote", "custom_python"].includes(t.kind))
        ? '<div class="actions"><button class="small" data-edit-tool="' + t.id + '">수정</button>' +
          (isAdmin ? '<details class="row-more"><summary title="더 보기">⋯</summary><button class="small danger" data-delete-tool="' + t.id + '">삭제</button></details>' : "") +
          "</div>"
        : "",
    ])) +
    "</section>" +
    '<section class="card"><details class="pool-create"><summary><h2>＋ 신규 도구 생성</h2></summary>' +
    // 사용자 보고(2026-10-27, 스크린샷 — 입력창·선택 옵션이 한쪽에
    // 치우치고 박스 전체 폭을 못 씀) — 원인은 `display:flex;flex-
    // direction:column`에 `max-width:560px`를 준 것: 플렉스 column의
    // 기본 align-items:stretch는 <input>/<select>처럼 교체 요소(고유
    // 크기가 있는 폼 컨트롤)에는 안 먹혀 좁은 기본 폭 그대로 남는다.
    // "Agent 직접 생성" 카드(`direct-agent-form`)가 쓰는 pattern —
    // 그냥 block 폼 + 각 필드에 `width:100%`를 직접 주는 방식 — 으로
    // 맞춘다.
    '<form id="tool-form">' +
    '<label class="u-block">이름<br><input class="u-full u-mt-02" id="tp-name" required></label>' +
    '<label class="u-block u-mt-05">종류<br><select class="u-full u-mt-02" id="tp-kind">' +
    '<option value="native">native</option><option value="mcp_remote">mcp_remote</option>' +
    '<option value="mcp_stdio">mcp_stdio</option><option value="custom_python">custom_python</option>' +
    '</select></label>' +
    '<label class="u-block u-mt-05">설명<br><textarea class="u-full u-resize-v u-mt-02" id="tp-description" rows="2"></textarea></label>' +
    '<label class="u-block u-mt-05">분류<br>' +
    '<select class="u-full u-mt-02" id="tp-category"><option value="general">일반업무</option><option value="sw_dev">개발업무</option></select>' +
    '</label>' +
    // 외부로 쓰거나 실행하는 도구(2026-11-26, 개선 계획 1-3)
    '<label class="u-block u-mt-05" title="외부로 메시지를 보내거나, 파일·데이터를 바꾸거나, 명령을 실행하는 도구입니다. 메일·캘린더·사내 DB·웹 검색 같은 외부 데이터를 이미 읽은 실행에서는 이 도구를 자동으로 쓰지 못하게 막고 사람 승인으로 넘깁니다(외부 내용 속 지시로 AI가 조종되는 것을 막기 위해). MCP는 기본으로 켜져 있습니다."><input type="checkbox" id="tp-side-effects"> 외부로 쓰거나 실행하는 도구(메일 발송·파일/데이터 변경·명령 실행 등) <span class="muted">— 외부 데이터를 읽은 실행에서는 막고 사람 승인</span></label>' +
    '<label class="u-block u-mt-05" id="tp-mcp-preset-wrap">자주 쓰는 MCP 서버(선택하면 아래 config를 채웁니다)<br>' +
    '<select class="u-full u-mt-02" id="tp-mcp-preset"><option value="">— 직접 입력 —</option>' +
    MCP_PRESETS.map(p => '<option value="' + escAttr(p.id) + '">' + esc(p.optionText) + "</option>").join("") +
    '</select></label>' +
    '<label class="u-block u-mt-05" id="tp-config-wrap">config JSON<br><input class="u-full u-mt-02" id="tp-config" placeholder="예: {&#39;native_id&#39;:&#39;vectordb_search&#39;}"></label>' +
    '<div id="tp-custom-python-fields" style="display:none">' +
    '<label class="u-block u-mt-05">Python 함수<br><textarea id="tp-custom-source" placeholder="def tool_fn(query: str) -> str:&#10;    return &#34;...&#34;" rows="18" style="width:100%;box-sizing:border-box;font-family:monospace;resize:vertical;min-height:320px;margin-top:0.2rem"></textarea></label>' +
    '<label class="u-block u-mt-05">타임아웃(초) <input class="u-w-4" type="number" id="tp-custom-timeout" value="10" min="1" max="60"></label>' +
    '</div>' +
    '<button class="u-mt-06 primary" type="submit">도구 등록</button></form>' +
    "</details></section>" +
    '</div><div data-pool-sec="skills"' + (_poolView === "skills" ? "" : " hidden") + '>' +
    '<section class="card"><h2>스킬 — 에이전트·사람이 가진 스킬 이름과 지침</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>모드 "tool"인 스킬은 기본 도구 ID가 가리키는 도구를 이 스킬(이름이 정확히 일치)을 가진 모든 에이전트에게 실행할 때마다 자동으로 붙입니다(실행할 때마다 다시 계산 — 나중에 스킬 설정을 바꾸면 이미 만들어진 에이전트에도 다음 실행부터 바로 반영됩니다).</li>' +
    '<li>모드 "none"은 도구 연결 없이 이름표만 붙이는 용도입니다 — 하니스 방법론/agent-evaluator 절차 스킬 17개가 여기 해당합니다(사람 판단이 필요한 절차라 자동 도구화가 안 됨).</li>' +
    '<li>하니스 절차 스킬 중에서는 "recommend-fix-workflow" 하나만 예외로 실제 MCP 도구(정적 Gate 조치 지식 조회)가 붙어 있습니다.</li>' +
    '<li><b>대화창 표시</b>를 꺼두면 대화창의 스킬 선택 드롭다운에는 안 보이지만(선택해서 고를 수 없음), 에이전트의 스킬로는 그대로 쓸 수 있습니다 — mcp_remote/mcp_stdio 도구가 붙은 스킬은 대화·업무 실행·팀·파이프라인 어디서나 실제로 호출됩니다(작업하는 동안 MCP 서버에 접속 — 서버가 꺼져 있으면 경고하고 그 도구 없이 진행). custom_python 도구(수치 데이터 분석기·차트 생성기 등)는 대화창에서도 함수 호출로 실제 실행되므로 이런 스킬은 기본으로 켜져 있습니다.</li>' +
    '<li><b>분류</b>: "개발업무"로 분류한 스킬·도구는 대화창 목록에 기본으로 보이지 않습니다. 대화창에서 <b>개발업무 스킬도 보기</b>를 켜면 보입니다. "대화창 표시"를 끈 스킬은 이 체크와 상관없이 보이지 않습니다. 에이전트·할 일의 스킬 입력 칸에는 분류와 상관없이 모두 뜹니다. 위의 <b>분류 필터</b>로 이 목록을 좁혀 볼 수 있습니다.</li>' +
    '<li><b>삭제</b>(관리자 전용)는 이 스킬 레코드만 지웁니다 — 같은 이름의 스킬을 가진 에이전트/사람은 그대로 남고, 다음 실행부터 자동 도구 연결만 안 됩니다.</li>' +
    // 사용자 요청(2026-11-17, "외부에서 마크다운 포멧의 Skill을
    // import하거나, 마크다운 규격으로 export") — frontmatter(name/
    // category/augmentation_mode/tool) + ## 지침/## 출력 형식/## 예시/
    // ## 제약사항 섹션 규격. "내보내기"는 표의 각 행에서, "가져오기"는
    // 아래 전용 폼에서 한다.
    '<li><b>내보내기/가져오기</b> — 각 행의 "내보내기"는 이 스킬을 frontmatter(name/category/augmentation_mode/tool) + 섹션(## 지침/## 출력 형식/## 예시/## 제약사항) 규격 마크다운 파일로 내려받습니다. 아래 "마크다운으로 스킬 가져오기" 폼에 그 규격의 텍스트를 붙여넣으면 새 스킬로 등록됩니다.</li>' +
    '</ul>'
    ) +
    table(["코드", "이름", "설명", "기본 도구", "모드", "분류", "대화창 표시", "동작"], skills.map(s => [
      esc(s.code || "-"), esc(s.name), '<div class="clamp-2" title="' + escAttr(s.description || "") + '">' + esc(s.description) + "</div>",
      esc(s.default_tool_pool_ids.map(id => toolNameById[id] || toolCodeById[id] || ("#" + id)).join(", ") || "-"),
      _poolLabel(SKILL_MODE_LABEL, s.augmentation_mode),
      esc(POOL_CATEGORY_LABEL[s.category] || s.category),
      // 사용자 보고(2026-11-11, 스크린샷 — "대화창 표시"가 "표시"인데도
      // 실제 대화창에는 안 보임) — `show_in_conversation`과 `category`는
      // 독립된 두 조건이고, 대화창 API는 show_in_conversation=1이 아니면
      // 무조건 빠지고, category='sw_dev'면 "개발업무 스킬도 보기"
      // 체크박스를 켠 사용자에게만 보인다(완전히 숨기는 게 아니라
      // default-off). 이 칸은 지금까지 show_in_conversation 하나만
      // 보여줘 "표시"인데 실제로는 (기본값으로는) 안 뜨는 모순된
      // 화면이었다 — 두 조건을 합친 실제 결과를 보여주도록 고친다.
      !s.show_in_conversation
        ? "숨김"
        : (s.category === "sw_dev" ? "기본 숨김(개발업무)" : "표시"),
      '<div class="actions"><button class="small" data-edit-skill="' + s.id + '">수정</button>' +
        '<details class="row-more"><summary title="더 보기">⋯</summary>' +
        '<button class="small" data-export-skill="' + s.id + '">내보내기</button>' +
        (isAdmin ? '<button class="small danger" data-delete-skill="' + s.id + '">삭제</button>' : "") + "</details>" +
        "</div>",
    ])) +
    "</section>" +
    '<section class="card"><details class="pool-create"><summary><h2>＋ 신규 스킬 생성</h2></summary>' +
    '<form id="skill-form">' +
    '<label class="u-block">스킬명(skill_tags와 일치)<br><input class="u-full u-mt-02" id="sp-name" required></label>' +
    '<label class="u-block u-mt-05">지침(설명)<br><textarea class="u-full u-resize-v u-mt-02" id="sp-description" rows="3"></textarea></label>' +
    // 사용자 요청(2026-11-17, "skill을 정해진 섹션 규격을 참조해
    // 구조화") — description("지침")과 별개로 출력 형식/예시/제약사항을
    // 선택 필드로 받는다. 전부 비워도 기존과 동일(백엔드가 None으로
    // 저장).
    '<label class="u-block u-mt-05">출력 형식(선택)<br><textarea class="u-full u-resize-v u-mt-02" id="sp-output-format" rows="2"></textarea></label>' +
    '<label class="u-block u-mt-05">예시(선택)<br><textarea class="u-full u-resize-v u-mt-02" id="sp-examples" rows="2"></textarea></label>' +
    '<label class="u-block u-mt-05">제약사항(선택)<br><textarea class="u-full u-resize-v u-mt-02" id="sp-constraints" rows="2"></textarea></label>' +
    '<label class="u-block u-mt-05">모드<br>' +
    '<select class="u-mt-02" id="sp-mode"><option value="tool">필요할 때 도구 사용 — 에이전트가 판단해 부름(tool)</option><option value="always">항상 도구 결과 넣기 — 일 시작 전에 미리 찾아 붙임(always)</option><option value="none">도구 없이 지침만(none)</option></select>' +
    '</label>' +
    '<label class="u-block u-mt-05">분류<br>' +
    '<select class="u-mt-02" id="sp-category"><option value="general">일반업무(대화창에 기본 표시)</option><option value="sw_dev">개발업무(대화창에 기본 숨김)</option></select>' +
    '</label>' +
    '<div class="u-mt-05" id="sp-tool-picker">' +
    '<div class="muted" style="margin-bottom:0.2rem">기본 도구(이름으로 선택, 복수 가능 — 모드가 tool/always일 때만)</div>' +
    allTools.map(t =>
      '<label class="u-mr-08 u-iblock"><input type="checkbox" class="sp-tool-chk" value="' + t.id + '"> ' + toolCheckboxLabel(t) + '</label>'
    ).join("") +
    '</div>' +
    '<label class="u-block u-mt-05"><input type="checkbox" id="sp-show-in-conv" checked> 대화창에 표시</label>' +
    '<button class="u-mt-06 primary" type="submit">스킬 등록</button></form>' +
    "</details></section>" +
    '<section class="card"><details class="pool-create"><summary><h2>＋ 마크다운으로 스킬 가져오기</h2></summary>' +
    helpBox(
      '<p class="muted">스킬 파일(.md)을 올리거나 붙여넣어 새 스킬로 등록합니다. 각 스킬 행의 "내보내기"가 내려주는 것과 같은 규격(frontmatter + ## 지침/## 출력 형식/## 예시/## 제약사항 섹션)의 .md 파일을 올리거나 아래에 직접 붙여넣으면 새 스킬로 등록됩니다. 이름이 이미 있으면 거부됩니다.</p>'
    ) +
    '<form id="skill-import-form">' +
    // 사용자 요청(2026-11-17, "Skill 마크다운 파일을 읽어오고(규격
    // 검사) 등록하는 방식으로 개선") — 기존엔 붙여넣기만 가능했다.
    // 파일을 고르면 브라우저에서 바로 읽어(FileReader, 서버 업로드
    // 아님) textarea를 채우고, frontmatter(name 필수)와 섹션 헤더가
    // 있는지 최소한의 규격을 클라이언트에서 먼저 점검해 즉시 피드백을
    // 준다 — 실제 등록 가능 여부의 최종 판정은 여전히 서버
    // (`skill_markdown.parse_skill_markdown()`)가 한다(여기선 "이상해
    // 보이면 미리 알려주는" 보조 검사일 뿐, 통과했다고 서버 등록이
    // 보장되진 않는다 — 예: tool: 참조가 실제 존재하는지는 서버만 안다).
    '<label class="u-block">마크다운 파일<br>' +
    '<input class="u-mt-03" type="file" id="sp-import-file" accept=".md,.markdown,text/markdown"></label>' +
    '<p id="sp-import-file-check" class="u-m-t03 muted"></p>' +
    '<textarea id="sp-import-markdown" rows="10" placeholder="---&#10;name: 예시스킬&#10;category: general&#10;augmentation_mode: none&#10;---&#10;&#10;## 지침&#10;&#10;..." style="width:100%;box-sizing:border-box;font-family:monospace;resize:vertical;margin-top:0.6rem"></textarea>' +
    '<button class="u-mt-06 primary" type="submit">등록하기</button></form>' +
    "</details></section></div>";

  document.getElementById("pool-category-filter").addEventListener("change", (ev) => {
    _poolCategoryFilter = ev.target.value;
    renderPoolRegistry(content);
  });
  const tpKindSelect = document.getElementById("tp-kind");
  const tpConfigInput = document.getElementById("tp-config");
  const tpConfigWrap = document.getElementById("tp-config-wrap");
  const tpCustomFields = document.getElementById("tp-custom-python-fields");
  const tpPresetWrap = document.getElementById("tp-mcp-preset-wrap");
  const tpPresetSelect = document.getElementById("tp-mcp-preset");
  const syncToolKindFields = () => {
    const isCustom = tpKindSelect.value === "custom_python";
    tpCustomFields.style.display = isCustom ? "block" : "none";
    tpConfigWrap.style.display = isCustom ? "none" : "";
    tpPresetWrap.style.display = tpKindSelect.value === "mcp_remote" ? "" : "none";
  };
  tpKindSelect.addEventListener("change", syncToolKindFields);
  syncToolKindFields();

  // 프리셋 선택 시 이름·설명·config를 채운다 — 인증 토큰(PASTE_YOUR_..._TOKEN)만 본인이 직접 바꿔야 한다.
  tpPresetSelect.addEventListener("change", () => {
    const preset = MCP_PRESETS.find(p => p.id === tpPresetSelect.value);
    if (!preset) return;
    document.getElementById("tp-name").value = preset.name;
    document.getElementById("tp-description").value = preset.description;
    tpConfigInput.value = JSON.stringify(preset.config);
    document.getElementById("tp-side-effects").checked = true;
    showMsg("global-msg", "config의 PASTE_YOUR_..._TOKEN 자리를 직접 발급받은 토큰으로 바꾼 뒤 등록하세요.", "ok");
  });

  document.getElementById("tool-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const kind = tpKindSelect.value;
    let config = {};
    if (kind === "custom_python") {
      // 사용자 요청(2026-10-13, "@데코레이터 툴을 추가 생성할 수 있는
      // 기능") — 여긴 JSON이 아니라 Python 소스를 그대로 담는다.
      config = {
        function_source: document.getElementById("tp-custom-source").value,
        timeout_seconds: Number(document.getElementById("tp-custom-timeout").value) || 10,
      };
    } else {
      const raw = tpConfigInput.value.trim();
      if (raw) {
        try { config = JSON.parse(raw); } catch (e) {
          showMsg("global-msg", "config가 올바른 JSON이 아닙니다: " + e.message, "error"); return;
        }
      }
    }
    try {
      await api("POST", "/api/tool-pool", {
        name: document.getElementById("tp-name").value,
        kind,
        description: document.getElementById("tp-description").value,
        config,
        category: document.getElementById("tp-category").value,
        side_effects: document.getElementById("tp-side-effects").checked,
      });
      showMsg("global-msg", "도구를 등록했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  const spModeSelect = document.getElementById("sp-mode");
  const spToolPicker = document.getElementById("sp-tool-picker");
  const syncSkillToolPicker = () => {
    const enabled = spModeSelect.value === "tool" || spModeSelect.value === "always";
    spToolPicker.style.opacity = enabled ? "1" : "0.45";
    spToolPicker.querySelectorAll(".sp-tool-chk").forEach(chk => {
      chk.disabled = !enabled;
      if (!enabled) chk.checked = false;
    });
  };
  spModeSelect.addEventListener("change", syncSkillToolPicker);
  syncSkillToolPicker();

  document.getElementById("skill-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const default_tool_pool_ids = Array.from(spToolPicker.querySelectorAll(".sp-tool-chk:checked"))
      .map(chk => Number(chk.value));
    try {
      await api("POST", "/api/skill-pool", {
        name: document.getElementById("sp-name").value,
        description: document.getElementById("sp-description").value,
        default_tool_pool_ids,
        augmentation_mode: spModeSelect.value,
        show_in_conversation: document.getElementById("sp-show-in-conv").checked,
        category: document.getElementById("sp-category").value,
        output_format: document.getElementById("sp-output-format").value || null,
        examples: document.getElementById("sp-examples").value || null,
        constraints: document.getElementById("sp-constraints").value || null,
      });
      showMsg("global-msg", "스킬을 등록했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  // 사용자 요청(2026-10-20, "도구·스킬에 수정 기능을 추가해줘",
  // 이어서 "(1) 수정 버튼 클릭시 수정 대상의 하단이 아니라 목록의
  // 하단에 편집 창이 생성되어 확인하기 어려움 (2) 코드 입력창의 높이가
  // 너무 낮음 (3) 스킬도 도구 수정 UI처럼... 너무 협소 (4) 에이전트
  // 연결에 영향을 주는 이름은 수정 대상에서 제외") — 네 가지 다 반영:
  // ① 패널을 테이블 하단 고정 자리가 아니라 그 행(<tr data-edit-tool="
  // 클릭한 버튼의 closest tr>") 바로 아래에 전체 폭(colspan)으로 끼워
  // 넣는다. ② Python 소스 textarea를 세로로 훨씬 키우고 resize도 허용.
  // ③ 스킬 수정 폼도 도구 수정과 같은 "세로로 쌓인 넓은 입력칸" 구조로
  // 바꾼다(기존엔 등록 폼과 똑같이 한 줄에 욱여넣은 inline 입력이었다).
  // ④ name은 두 쪽 다 입력칸이 아니라 읽기전용 텍스트로만 보여준다
  // (서버도 PATCH에서 `name`을 거부한다 — `pool_registry.update_tool()`/
  // `update_skill()` 참고, Skill 매칭·Agent 연결이 이름 문자열을 그대로
  // 참조해 바꾸면 그 연결이 조용히 끊어지기 때문).
  let openToolEditRow = null;
  content.querySelectorAll("[data-edit-tool]").forEach(btn => {
    btn.onclick = () => {
      const t = tools.find(x => x.id === Number(btn.dataset.editTool));
      if (openToolEditRow) { openToolEditRow.remove(); openToolEditRow = null; }
      const isCustom = t.kind === "custom_python";
      const formHtml =
        '<h4 class="u-mt-0">도구 #' + t.id + ' 수정</h4>' +
        '<p><b>' + esc(t.name) + '</b> <span class="muted">(종류: ' + esc(TOOL_KIND_LABEL[t.kind] || t.kind) + ')</span> ' +
        '<span class="muted">— 이름·종류는 변경 불가(이름은 Skill 매칭·에이전트 연결이 참조해 바꾸면 그 연결이 끊어집니다. 종류를 바꾸려면 삭제 후 새로 등록하세요).</span></p>' +
        '<label class="u-block u-mt-04">설명<br>' +
        '<input class="u-full u-mt-02" id="tpe-description" value="' + escAttr(t.description) + '"></label>' +
        '<label class="u-block u-mt-04">분류<br>' +
        '<select class="u-mt-02" id="tpe-category">' +
        '<option value="general"' + (t.category === "general" ? " selected" : "") + '>일반업무</option>' +
        '<option value="sw_dev"' + (t.category === "sw_dev" ? " selected" : "") + '>개발업무</option>' +
        '</select></label>' +
        '<label class="u-block u-mt-04" title="외부로 메시지를 보내거나, 파일·데이터를 바꾸거나, 명령을 실행하는 도구입니다. 메일·캘린더·사내 DB·웹 검색 같은 외부 데이터를 이미 읽은 실행에서는 이 도구를 자동으로 쓰지 못하게 막고 사람 승인으로 넘깁니다(외부 내용 속 지시로 AI가 조종되는 것을 막기 위해). MCP는 기본으로 켜져 있습니다."><input type="checkbox" id="tpe-side-effects"' + (t.side_effects ? " checked" : "") + '> 외부로 쓰거나 실행하는 도구 <span class="muted">— 외부 데이터를 읽은 실행에서는 막고 사람 승인</span></label>' +
        // 사람 확인(2026-11-29) — admin만 바꿀 수 있다(위험한 설정).
        (isAdmin
          ? '<label class="u-block u-mt-04">실행 방식<br><select class="u-mt-02" id="tpe-approval">' +
            '<option value="auto"' + (t.approval !== "ask" ? " selected" : "") + '>바로 실행(기본)</option>' +
            '<option value="ask"' + (t.approval === "ask" ? " selected" : "") + '>사람 확인 — 실행 요청으로 보관하고 사람이 실행</option></select> ' +
            '<span class="muted">파이프라인 단계에서는 그 단계를 결재로 넘겨 "승인하고 실행"에서 실행하고, 대화·업무 실행에서는 "결재" 화면의 "도구 실행 요청"에서 실행합니다.</span></label>'
          : "") +
        (isCustom
          ? '<label class="u-block u-mt-06">Python 함수<br>' +
            '<textarea id="tpe-custom-source" rows="24" style="width:100%;box-sizing:border-box;font-family:monospace;resize:vertical;min-height:420px;margin-top:0.2rem">' + esc(t.config.function_source || "") + '</textarea></label>' +
            '<label>타임아웃(초) <input class="u-w-4" type="number" id="tpe-custom-timeout" value="' + (t.config.timeout_seconds || 10) + '" min="1" max="60"></label>'
          : '<label class="u-block u-mt-06">config JSON<br>' +
            '<input class="u-full u-mt-02" id="tpe-config" value="' + escAttr(JSON.stringify(t.config)) + '"></label>') +
        '<div class="u-mt-06 actions"><button class="primary" type="submit">저장</button>' +
        '<button class="small" type="button" id="tool-edit-cancel">취소</button></div>';
      btn.closest("tr").insertAdjacentHTML(
        "afterend",
        '<tr><td colspan="7"><form id="tool-edit-form" class="u-py-06">' + formHtml + "</form></td></tr>"
      );
      const tr = btn.closest("tr").nextElementSibling;
      openToolEditRow = tr;
      tr.scrollIntoView({ behavior: scrollMotion(), block: "nearest" });
      tr.querySelector("#tool-edit-cancel").onclick = () => { tr.remove(); openToolEditRow = null; };
      tr.querySelector("#tool-edit-form").addEventListener("submit", async (ev) => {
        ev.preventDefault();
        let config;
        if (isCustom) {
          config = {
            function_source: tr.querySelector("#tpe-custom-source").value,
            timeout_seconds: Number(tr.querySelector("#tpe-custom-timeout").value) || 10,
          };
        } else {
          const raw = tr.querySelector("#tpe-config").value.trim();
          try { config = raw ? JSON.parse(raw) : {}; } catch (e) {
            showMsg("global-msg", "config가 올바른 JSON이 아닙니다: " + e.message, "error"); return;
          }
        }
        try {
          await api("PATCH", "/api/tool-pool/" + t.id, {
            description: tr.querySelector("#tpe-description").value,
            config,
            category: tr.querySelector("#tpe-category").value,
            side_effects: tr.querySelector("#tpe-side-effects").checked,
          });
          const approvalSel = tr.querySelector("#tpe-approval");
          if (approvalSel && approvalSel.value !== (t.approval || "auto")) {
            await api("PUT", "/api/tool-pool/" + t.id + "/approval", { approval: approvalSel.value });
          }
          showMsg("global-msg", "도구를 수정했습니다.", "ok");
          refresh();
        } catch (e) { showMsg("global-msg", e.message, "error"); }
      });
    };
  });
  let openSkillEditRow = null;
  content.querySelectorAll("[data-edit-skill]").forEach(btn => {
    btn.onclick = () => {
      const s = skills.find(x => x.id === Number(btn.dataset.editSkill));
      if (openSkillEditRow) { openSkillEditRow.remove(); openSkillEditRow = null; }
      // 사용자 요청(2026-10-27, "skill 생성시 ID에 tool/always/none이
      // 포함됨, 수정에서 모드 변경이 ID가 바뀌는 게 아니라면 막아야 함
      // + 기본 도구 ID도 코드로 선택(ID 노출 안됨), 기존 모드가 tool/
      // always인 경우에만 활성화") — 모드는 name/kind와 같이 읽기전용
      // 텍스트로만 보여주고(서버도 더는 받지 않는다, pool_registry.
      // update_skill() 참고) 아예 PATCH에 안 보낸다. 도구는 체크박스로
      // 코드만 보여주고(값은 id), 기존 모드가 tool/always일 때만 활성화.
      const modeAllowsTools = s.augmentation_mode === "tool" || s.augmentation_mode === "always";
      const checkedToolIds = new Set(s.default_tool_pool_ids);
      const formHtml =
        '<h4 class="u-mt-0">스킬 #' + s.id + ' 수정</h4>' +
        '<p><b>' + esc(s.name) + '</b> <span class="muted">— 이름은 변경 불가(에이전트의 skill_tags와 정확히 일치해야 매칭되므로, 바꾸면 그 연결이 끊어집니다).</span></p>' +
        '<p class="muted">모드: <b>' + esc(SKILL_MODE_LABEL[s.augmentation_mode] || s.augmentation_mode) + '</b>(수정 불가 — 코드(' + esc(s.code || "-") + ')에 모드가 세그먼트로 박혀 있어, 모드를 바꾸려면 삭제 후 새로 등록해야 합니다).</p>' +
        '<label class="u-block u-mt-04">지침(설명)<br>' +
        '<textarea class="u-full u-resize-v u-mt-02" id="spe-description" rows="3">' + esc(s.description) + '</textarea></label>' +
        '<label class="u-block u-mt-04">출력 형식(선택)<br>' +
        '<textarea class="u-full u-resize-v u-mt-02" id="spe-output-format" rows="2">' + esc(s.output_format || "") + '</textarea></label>' +
        '<label class="u-block u-mt-04">예시(선택)<br>' +
        '<textarea class="u-full u-resize-v u-mt-02" id="spe-examples" rows="2">' + esc(s.examples || "") + '</textarea></label>' +
        '<label class="u-block u-mt-04">제약사항(선택)<br>' +
        '<textarea class="u-full u-resize-v u-mt-02" id="spe-constraints" rows="2">' + esc(s.constraints || "") + '</textarea></label>' +
        '<label class="u-block u-mt-04">분류<br>' +
        '<select class="u-mt-02" id="spe-category">' +
        '<option value="general"' + (s.category === "general" ? " selected" : "") + '>일반업무(대화창에 기본 표시)</option>' +
        '<option value="sw_dev"' + (s.category === "sw_dev" ? " selected" : "") + '>개발업무(대화창에 기본 숨김)</option>' +
        '</select></label>' +
        '<div style="margin-top:0.6rem' + (modeAllowsTools ? "" : ";opacity:0.45") + '">기본 도구(이름으로 선택, 복수 가능' + (modeAllowsTools ? "" : " — 이 스킬은 모드가 none이라 비활성") + ')<br>' +
        allTools.map(t =>
          '<label class="u-mr-08 u-iblock"><input type="checkbox" class="spe-tool-chk" value="' + t.id + '"' +
          (checkedToolIds.has(t.id) ? " checked" : "") + (modeAllowsTools ? "" : " disabled") + '> ' + toolCheckboxLabel(t) + '</label>'
        ).join("") +
        '</div>' +
        '<label class="u-block u-mt-06"><input type="checkbox" id="spe-show-in-conv"' + (s.show_in_conversation ? " checked" : "") + '> 대화창에 표시</label>' +
        (s.category === "sw_dev"
          ? '<p class="u-mt-02 muted">⚠ 분류가 "개발업무"라 이 체크박스를 켜도 대화창 드롭다운에는 default로 안 뜹니다 — 대화창의 "개발업무 스킬도 보기" 체크박스를 켠 사용자에게만 보입니다.</p>'
          : "") +
        // 대화 컨텍스트 정책(2026-11-20) — 이 스킬로 대화할 때의 기본값.
        '<div class="u-mt-06"><b>대화 컨텍스트 기본값</b> ' +
        '<span class="muted">(대화에서 이 스킬로 물을 때 — 사용자가 메시지마다 "이전 대화" 칩으로 바꿀 수 있음)</span><br>' +
        '<label class="muted">이전 대화 <select id="spe-history-mode">' +
        [["full", "전체(최근 10건+요약)"], ["recent", "최근 1~2턴"], ["none", "사용 안 함(현재 질문만)"]]
          .map(([v, t]) => '<option value="' + v + '"' + (s.history_mode === v ? " selected" : "") + '>' + t + '</option>').join("") +
        '</select></label> ' +
        '<label class="muted"><input type="checkbox" id="spe-use-attachments"' + (s.use_attachments ? " checked" : "") + '> 대화 첨부 자료 사용</label></div>' +
        // 스킬 포함 관계(2026-11-20) — 이 스킬을 쓸 때 함께 적용할 스킬.
        // 예: 제안서작성 → 프레젠테이션작성(슬라이드 형식·디자인 규칙을 가져온다).
        '<label class="u-block u-mt-06"><b>함께 적용할 스킬</b> ' +
        '<span class="muted">(쉼표로 구분 — 이 스킬을 고르면 그 스킬의 지침·출력 형식·제약사항도 함께 프롬프트에 들어갑니다)</span>' +
        '<input class="u-full" id="spe-includes" value="' + escAttr((s.includes || []).join(", ")) + '" placeholder="예: 프레젠테이션작성"></label>' +
        '<div class="u-mt-06 actions"><button class="primary" type="submit">저장</button>' +
        '<button class="small" type="button" id="skill-edit-cancel">취소</button></div>';
      btn.closest("tr").insertAdjacentHTML(
        "afterend",
        '<tr><td colspan="8"><form id="skill-edit-form" class="u-py-06">' + formHtml + "</form>" +
        // 스킬 변경 기록(2026-11-29, AI Agent 2차 Phase B) — 이 스킬을 가진 Agent들의 결과 전후·되돌리기·테스트 다시 실행.
        '<details class="agent-changes" data-skill-changes="' + s.id + '"><summary>변경 기록 — 이 스킬을 가진 에이전트들의 결과 전후·되돌리기</summary>' +
        '<div class="agent-changes-body muted">펼치면 불러옵니다.</div></details></td></tr>'
      );
      const tr = btn.closest("tr").nextElementSibling;
      openSkillEditRow = tr;
      tr.scrollIntoView({ behavior: scrollMotion(), block: "nearest" });
      tr.querySelector("#skill-edit-cancel").onclick = () => { tr.remove(); openSkillEditRow = null; };
      tr.querySelector("#skill-edit-form").addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const default_tool_pool_ids = Array.from(tr.querySelectorAll(".spe-tool-chk:checked"))
          .map(chk => Number(chk.value));
        try {
          const res = await api("PATCH", "/api/skill-pool/" + s.id, {
            description: tr.querySelector("#spe-description").value,
            default_tool_pool_ids,
            show_in_conversation: tr.querySelector("#spe-show-in-conv").checked,
            category: tr.querySelector("#spe-category").value,
            output_format: tr.querySelector("#spe-output-format").value || null,
            examples: tr.querySelector("#spe-examples").value || null,
            constraints: tr.querySelector("#spe-constraints").value || null,
            history_mode: tr.querySelector("#spe-history-mode").value,
            use_attachments: tr.querySelector("#spe-use-attachments").checked,
            includes: tr.querySelector("#spe-includes").value.split(",").map(x => x.trim()).filter(Boolean),
          });
          showMsg("global-msg", "스킬을 수정했습니다." + (res.pending_request_id ? " 더한 도구·스킬은 관리자가 승인하면 붙습니다." : ""), "ok");
          refresh();
        } catch (e) { showMsg("global-msg", e.message, "error"); }
      });
    };
  });
  content.querySelectorAll("[data-pool-view]").forEach(btn => {
    btn.onclick = () => {
      _poolView = btn.dataset.poolView;
      content.querySelectorAll("[data-pool-view]").forEach(b => b.classList.toggle("active", b === btn));
      content.querySelectorAll("[data-pool-sec]").forEach(sec => { sec.hidden = sec.dataset.poolSec !== _poolView; });
    };
  });
  content.querySelectorAll("[data-delete-tool]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 도구를 완전히 지웁니다(연결된 에이전트 연결도 함께 지워집니다, 되돌릴 수 없음). 계속할까요?"))) return;
      try {
        await api("DELETE", "/api/tool-pool/" + btn.dataset.deleteTool);
        showMsg("global-msg", "삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-delete-skill]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 스킬을 완전히 지웁니다(되돌릴 수 없음). 계속할까요?"))) return;
      try {
        await api("DELETE", "/api/skill-pool/" + btn.dataset.deleteSkill);
        showMsg("global-msg", "삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  // 사용자 요청(2026-11-17, "마크다운 규격으로 export") — export
  // 엔드포인트는 JSON이 아니라 평문 마크다운을 내려주므로 `api()`를
  // 그대로 못 쓴다(`api()`는 항상 `resp.json()`을 시도한다) — 인증
  // 헤더만 똑같이 넣어 직접 fetch한 뒤 Blob으로 다운로드한다
  // (`downloadDeliverable()`과 같은 패턴).
  content.querySelectorAll("[data-export-skill]").forEach(btn => {
    btn.onclick = async () => {
      const s = skills.find(x => x.id === Number(btn.dataset.exportSkill));
      try {
        const token = sessionStorage.getItem("hair_token");
        const headers = token ? { Authorization: "Bearer " + token } : {};
        const resp = await fetch("/api/skill-pool/" + s.id + "/export", { headers, credentials: "same-origin" });
        if (!resp.ok) throw new Error(resp.status + " " + resp.statusText);
        const text = await resp.text();
        const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = (s.code || s.name) + ".md";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      } catch (e) { showMsg("global-msg", "내보내기 실패: " + e.message, "error"); }
    };
  });
  // 사용자 요청(2026-11-17, "Skill 마크다운 파일을 읽어오고(규격 검사)
  // 등록하는 방식으로 개선") — 최소 규격(frontmatter의 name, 섹션
  // 헤더 1개 이상)만 훑어보는 가벼운 사전 점검. export_skill_markdown()
  // /parse_skill_markdown()과 똑같은 정규식을 쓰지 않는 이유는 이건
  // "파일이 완전히 엉뚱한 걸 올렸을 때" 수준의 조기 피드백이 목적이고,
  // 실제 정확한 판정(예: tool: 참조가 진짜 존재하는지)은 서버만 할 수
  // 있기 때문이다 — 여기서 통과해도 제출 시 서버가 거부할 수 있다.
  function _checkSkillMarkdownShape(text) {
    const fmMatch = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(text);
    if (!fmMatch) return "frontmatter(---로 둘러싼 부분)를 찾을 수 없습니다.";
    if (!/^\s*name\s*:/m.test(fmMatch[1])) return "frontmatter에 name 항목이 없습니다.";
    if (!/^##\s+\S/m.test(text.slice(fmMatch[0].length))) {
      return "본문에 '## 지침' 같은 섹션 헤더가 하나도 없습니다.";
    }
    return null;
  }
  const spImportFileCheck = document.getElementById("sp-import-file-check");
  document.getElementById("sp-import-file").addEventListener("change", async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (!file) return;
    try {
      const text = await file.text();
      document.getElementById("sp-import-markdown").value = text;
      const problem = _checkSkillMarkdownShape(text);
      spImportFileCheck.textContent = problem ? "⚠ " + problem : "✓ 형식 확인됨(frontmatter + 섹션 발견) — 실제 등록 가능 여부는 \"등록하기\" 클릭 시 서버가 최종 판정합니다.";
      spImportFileCheck.style.color = problem ? "var(--danger, #b91c1c)" : "var(--muted, #6b7280)";
    } catch (e) {
      spImportFileCheck.textContent = "⚠ 파일을 읽지 못했습니다: " + e.message;
    }
  });
  document.getElementById("skill-import-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("POST", "/api/skill-pool/import", {
        markdown: document.getElementById("sp-import-markdown").value,
      });
      showMsg("global-msg", "마크다운에서 스킬을 가져왔습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

