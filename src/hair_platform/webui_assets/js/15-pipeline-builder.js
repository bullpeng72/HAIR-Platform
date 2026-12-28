/* global ME, agentDisplayLabel, api, confirmModal, esc, escAttr, fetchModelsByProvider, fmtTime, helpBox, refresh */
/* global scrollMotion, showMsg, textInputModal */
/* exported PL_DOMAIN_LABEL, renderPipelines */
/* ---------- 파이프라인 빌더(사용자 요청, 2026-10-18, "BMAD-METHOD와
   하네스 방법론을 참조해... 개발 Agent 팀을 구성(기존의 개발팀 갱신)...
   각 단계별 단독 또는 복수의 에이전트가 순차/병행 처리... 다른
   업무(시장조사-전략/기획 수립 등)에도 적용될 수 있도록 일반화") ----------
   엔진은 "단계 + 역할"만 안다(도메인 무관) — 그래서 이 화면 하나로
   SW개발 파이프라인도, 다른 업무 파이프라인도 똑같이 만들 수 있다. */

const PIPELINE_MODE_LABEL = {
  single: "단독(1명)",
  sequential_relay: "순차 릴레이(N명, 앞사람 결과를 이어받음)",
  // 계획 분담(2026-11-23, P2-9) — 첫 번째 역할이 리드: 계획 → 나머지가 분담 실행 → 리드가 병합
  plan_merge: "계획 분담(첫 역할=리드가 나눠 맡기고 결과를 합침)",
  // 사람 작업(2026-11-29, AI Native 프로세스 혁신 Phase B) — 사람이 하고 결과를 적으면 다음 단계로 이어진다
  human: "사람 작업(사람이 하고 결과를 적음 — 다음 단계가 이어받음)",
};
let _plUserNames = null;  // 사람 작업 단계의 맡을 사람 고르기(한 번만 불러옴)

function pipelineStageAgentRowHtml(activeAgents) {
  return '<div class="u-mb-03 inline pipeline-agent-row">' +
    '<select class="pipeline-agent-role" style="min-width:200px"><option value="">— 역할 선택 —</option>' +
    activeAgents.map(a => '<option value="' + esc(a.role_name) + '">' + agentDisplayLabel(a) + '</option>').join("") +
    '</select>' +
    '<input class="u-grow u-minw-200 pipeline-agent-instructions" placeholder="이 역할만의 구체 지시(선택)">' +
    '<button type="button" class="small danger pipeline-agent-row-remove">×</button>' +
    '</div>';
}

function wirePipelineAgentRowRemovers(scope) {
  scope.querySelectorAll(".pipeline-agent-row-remove").forEach(btn => {
    btn.onclick = () => {
      const rows = scope.querySelectorAll(".pipeline-agent-row");
      if (rows.length <= 1) { showMsg("global-msg", "최소 역할 1개는 있어야 합니다.", "error"); return; }
      btn.closest(".pipeline-agent-row").remove();
    };
  });
}

// 사용자 요청(2026-11-17, "Human Agency Scale 등 개념과 비교해 HAIR-
// Platform 개선이 필요한 Insight 정리" → "구현 시작") — 협업 수준
// (자동화↔증강)이 재시도 상한·Gate 임계값·승인 필요 여부에 흩어져
// 있어, 관리자가 이 단계가 실제로 어느 정도 사람 개입을 필요로
// 하는지 한눈에 보려면 세 숫자를 따로 읽고 조합해야 했다 — 이미
// 있는 세 값만 조합해 보여주는 순수 파생 라벨이다(새 저장값 없음).
// `requires_human_approval=false`여도 재시도를 다 소진하면 결국
// 사람에게 에스컬레이션된다는 사실(`pipeline_runtime.py`)까지
// 반영해, "완전 자동"이라 부를 수 있는 경우를 Gate 기준이 느슨할
// 때로 좁힌다 — 정확한 분류가 아니라 참고용 근사치임을 title로
// 명시한다.
function _pipelineStageCollaborationBadge(stage) {
  let label, cls, title;
  if (stage.requires_human_approval) {
    label = "사람 필수"; cls = "gate-warn";
    title = "Gate 통과 여부와 무관하게 항상 사람 결재를 거칩니다.";
  } else if (stage.min_gate_pass_ratio <= 0.3) {
    label = "자동화 중심"; cls = "gate-ok";
    title = "Gate 기준이 느슨해(" + Math.round(stage.min_gate_pass_ratio * 100) + "%) 대부분 사람 개입 없이 다음 단계로 넘어갑니다(단, 재시도를 다 소진하면 그때는 사람에게 올라갑니다).";
  } else {
    label = "증강 중심"; cls = "gate-na";
    title = "Gate 기준이 엄격해(" + Math.round(stage.min_gate_pass_ratio * 100) + "%) 실패가 잦으면 재시도 소진 후 사람에게 에스컬레이션됩니다.";
  }
  return '<span class="gate-badge ' + cls + '" title="' + escAttr(title) + ' (참고용 근사치 — HAS 척도 기반)">' + label + '</span>';
}

// 검토 실패 시 되돌아갈 단계(2026-11-22, 하드코딩·스텁 점검 4순위) — Gate 기준이 있는 단계에서만
// 의미가 있다. 이 단계보다 앞선 단계만 고를 수 있다.
// 필수 도구(2026-11-26, 개선 계획 1-2) — 이 단계에서 Agent가 실제로 불러야 하는 도구. 부르지 않으면 단계 미통과 →
// 다시 시도("필수 도구를 실제로 부르지 않았습니다"). 단계 Agent에 연결되지 않은 도구는 막지 않고 '측정 안 함'으로 알린다.
let _pipelineToolNames = [];
// 단계별 모델(2026-11-26, 개선 계획 3-2) — 비우면 대표 Agent의 모델. 요구사항 정리·형식 검토 같은 가벼운 단계를 작은
// 모델로 보내 큰 로컬 모델 대기를 줄인다. 목록은 모델 목록(provider → 모델명).
let _pipelineModels = { anthropic: [], openai: [], ollama: [] };
function _stageModelHtml(stage) {
  const cur = stage.llm_provider ? stage.llm_provider + "|" + (stage.llm_model || "") : "";
  const opts = ['<option value="">대표 에이전트의 모델</option>'];
  Object.entries(_pipelineModels).forEach(([prov, names]) => (names || []).forEach(n => {
    const v = prov + "|" + n;
    opts.push('<option value="' + escAttr(v) + '"' + (v === cur ? " selected" : "") + ">" + esc(prov + " · " + n) + "</option>");
  }));
  if (cur && !opts.some(o => o.includes('value="' + escAttr(cur) + '"'))) {
    opts.push('<option value="' + escAttr(cur) + '" selected>' + esc(cur.replace("|", " · ")) + "(모델 등록에 없음)</option>");
  }
  return '<p class="muted"><span title="이 단계만 다른 모델로 실행합니다. 여러 파이프라인이 같은 에이전트를 쓰므로 에이전트 설정을 바꾸지 않고 가벼운 단계(요구사항 정리·형식 검토)만 작은 모델로 보낼 때 씁니다.">이 단계 모델:</span> ' +
    '<select data-stage-model="' + stage.id + '">' + opts.join("") + "</select></p>";
}
function _stageRequiredToolsHtml(stage) {
  const req = stage.required_tools || [];
  const chips = req.map(t =>
    '<span class="chip">🔧 ' + esc(t) + ' <button class="small" type="button" data-remove-required-tool="' + stage.id + '" data-tool="' + escAttr(t) + '" title="필수 도구에서 빼기">×</button></span>'
  ).join(" ");
  const options = _pipelineToolNames.filter(n => !req.includes(n))
    .map(n => '<option value="' + escAttr(n) + '">' + esc(n) + "</option>").join("");
  return '<p class="muted" data-required-tools="' + escAttr(JSON.stringify(req)) + '" data-stage-id="' + stage.id + '">' +
    '<span title="이 단계에서 에이전트가 반드시 실제로 불러야 하는 도구 — 부르지 않고 결과만 적으면 미통과로 다시 시도합니다(호출 기록으로 확인).">필수 도구:</span> ' +
    (chips || "없음") +
    (options ? ' <select data-add-required-tool="' + stage.id + '"><option value="">+ 필수 도구 추가</option>' + options + "</select>" : "") +
    "</p>";
}

function _stageReturnSelectHtml(stage, stages) {
  const earlier = (stages || []).filter(s => s.seq_order < stage.seq_order);
  if (!earlier.length || !(stage.min_gate_pass_ratio > 0)) return "";
  return '<label class="u-gap-03 inline" title="이 단계가 Gate 기준에 못 미치면, 같은 검토를 다시 돌리는 대신 고른 단계로 돌아가 검토 의견을 반영해 다시 쓰게 합니다">' +
    '검토 실패 시 <select data-stage-return="' + stage.id + '">' +
    '<option value="0">이 단계만 재시도</option>' +
    earlier.map(s => '<option value="' + s.id + '"' + (s.id === stage.on_fail_return_stage_id ? " selected" : "") + ">" +
      s.seq_order + ". " + esc(s.name) + "로 되돌림</option>").join("") +
    "</select></label>";
}

function pipelineStageCardHtml(templateId, stage, index, total, stages) {
  const agentsText = stage.agents.map(a =>
    esc(a.role_name) + (a.role_name === stage.lead_role_name ? " (리드)" : "")
  ).join(", ");
  // 끌어서 순서 바꾸기(2026-11-30, 사용성 Phase D) — ↑↓ 버튼도 그대로 둔다(키보드·작은 화면)
  return '<div class="card pl-stage-card" style="margin-bottom:0.5rem" draggable="true" data-pipeline-stage-card="' + stage.id + '" data-stage-index="' + index + '">' +
    '<span class="pl-drag" title="끌어서 순서 바꾸기" aria-hidden="true">⠿</span>' +
    '<div class="u-between inline">' +
    '<b>' + stage.seq_order + ". " + esc(stage.name) + "</b>" +
    '<span class="muted">' + (PIPELINE_MODE_LABEL[stage.mode] || stage.mode) +
    (stage.is_primary_deliverable ? ' <span class="gate-badge gate-ok">최종 결과물 단계</span>' : "") +
    (stage.is_requirements_source ? ' <span class="gate-badge">요구사항 정의</span>' : "") +
    (stage.checks_requirements_traceability ? ' <span class="gate-badge">추적성 검사</span>' : "") +
    "</span>" +
    "</div>" +
    (stage.instructions ? '<p class="muted">' + esc(stage.instructions) + "</p>" : "") +
    (stage.expected_output ? '<p class="muted"><b>기대 산출물:</b> ' + esc(stage.expected_output) + "</p>" : "") +
    (stage.mode === "human"
      ? "<p>👤 맡을 사람: " + (stage.human_assignee_name ? esc(stage.human_assignee_name)
          : stage.human_assignee_role ? "역할 \u201c" + esc(stage.human_assignee_role) + "\u201d(맡은 일이 적은 사람)" : "실행을 시작한 사람") +
        (stage.human_due_hours ? " · 기한 " + stage.human_due_hours + "시간" : "") +
        (stage.human_form && stage.human_form.length ? " · 입력 칸 " + stage.human_form.length + "개" : "") + "</p>" +
        // 맡을 사람·기한 바꾸기(2026-11-29) — 예전엔 단계를 지우고 다시 만들어야 했다. 바꾸면 다음에 열리는 작업부터
        '<details class="hs-edit" data-hs-edit="' + stage.id + '"><summary class="muted">맡을 사람·기한 바꾸기</summary>' +
        '<div class="inline" style="flex-wrap:wrap;gap:0.4rem;margin-top:0.3rem">' +
        '<label>맡을 사람 <select data-hs-user data-current="' + (stage.human_assignee_user_id || "") + '"><option value="">(지정 안 함)</option></select></label>' +
        '<label>또는 역할 <input data-hs-role value="' + escAttr(stage.human_assignee_role || "") + '" style="width:10rem"></label>' +
        '<label>기한 <input class="u-w-5" type="number" data-hs-due min="1" max="720" value="' + (stage.human_due_hours || "") + '"> 시간</label>' +
        '<button class="small" data-hs-save="' + stage.id + '">저장</button></div>' +
        // 입력 칸(2026-11-30) — 한 줄에 하나: 라벨 | 종류(글·숫자·날짜·예/아니오·선택) | 필수 | 선택지(쉼표)
        // 줄마다 칸을 고르는 편집기(2026-11-30, 사용성 Phase D) — 예전엔 `라벨 | 종류 | 필수 | 선택지`를 글로 적어야 했다.
        // 편집기가 같은 글을 아래 숨은 칸에 써 넣어 서버·저장 동작은 그대로다. "글로 편집"으로 예전 방식도 쓸 수 있다.
        '<fieldset class="u-mt-03 hs-form-editor"><legend>입력 칸(선택 — 사람이 끝낼 때 적을 값)</legend>' +
        '<div data-hs-form-rows>' + (stage.human_form || []).map(_hsFieldRowHtml).join("") + "</div>" +
        '<button type="button" class="small" data-hs-form-add>+ 칸 추가</button> ' +
        '<button type="button" class="small" data-hs-form-text-toggle>글로 편집</button> <span class="muted" data-hs-form-err role="alert"></span>' +
        '<textarea class="u-full" data-hs-form-spec rows="3" hidden aria-label="입력 칸 — 한 줄에 하나: 라벨 | 종류 | 필수 | 선택지" ' +
        'placeholder="계약 금액 | 숫자 | 필수&#10;서명일 | 날짜 | 필수&#10;결과 | 선택 | 필수 | 승인, 보류, 거절">' +
        esc(stage.human_form_text || "") + "</textarea></fieldset>" +
        '<p class="muted" style="margin:0.2rem 0 0">이미 열린 작업은 인박스의 \u201c다른 사람에게 맡기기\u201d로 바꿉니다.</p></details>'
      : "<p>참여 역할: " + agentsText + "</p>") +
    '<p class="muted">Gate 통과 기준 ' + Math.round(stage.min_gate_pass_ratio * 100) + "% · 최대 재시도 " +
    stage.max_retry + "회 · 사람 승인 " + (stage.requires_human_approval ? "필요" : "불필요") +
    " " + _pipelineStageCollaborationBadge(stage) + "</p>" +
    _stageReturnSelectHtml(stage, stages) +
    _stageRequiredToolsHtml(stage) +
    _stageModelHtml(stage) +
    '<div class="actions">' +
    (index > 0 ? '<button class="small" data-reorder-stage="' + stage.id + ':up">↑</button>' : "") +
    (index < total - 1 ? '<button class="small" data-reorder-stage="' + stage.id + ':down">↓</button>' : "") +
    '<button class="small" data-toggle-stage-flag="' + stage.id + ':is_requirements_source:' + (stage.is_requirements_source ? "0" : "1") + '">' +
      (stage.is_requirements_source ? "요구사항 정의 해제" : "요구사항 정의 단계로") + "</button>" +
    '<button class="small" data-toggle-stage-flag="' + stage.id + ':checks_requirements_traceability:' + (stage.checks_requirements_traceability ? "0" : "1") + '">' +
      (stage.checks_requirements_traceability ? "추적성 검사 끄기" : "추적성 검사 켜기") + "</button>" +
    // 엄격 검토(2026-11-25, P0-4) — 되돌아갈 단계가 정해진 검토 단계에서만 의미가 있다.
    (stage.on_fail_return_stage_id ? '<button class="small" data-toggle-stage-flag="' + stage.id + ':strict_review:' + (stage.strict_review ? "0" : "1") + '" title="켜면 검토자가 승인하면서 고칠 곳을 짚은 &quot;조건부 승인&quot;도 보완 요청처럼 작성 단계로 되돌려 고치게 합니다(재시도 상한 안에서, 시간이 더 듦). 끄면 노란 &quot;조건부 승인&quot; 배지로만 알립니다.">' +
      (stage.strict_review ? "엄격 검토 끄기" : "엄격 검토 켜기") + "</button>" : "") +
    '<button class="small danger" data-delete-stage="' + stage.id + '">단계 삭제</button>' +
    "</div></div>";
}

function pipelineAddStageFormHtml(templateId, activeAgents) {
  return '<form class="u-mt-05 card" data-add-stage-form="' + templateId + '">' +
    "<h4>+ 단계 추가</h4>" +
    '<div class="inline">' +
    '<input class="u-minw-140 stage-name" placeholder="단계 이름" required>' +
    '<select class="stage-mode">' +
    Object.keys(PIPELINE_MODE_LABEL).map(m => '<option value="' + m + '">' + PIPELINE_MODE_LABEL[m] + "</option>").join("") +
    "</select>" +
    "</div>" +
    // 사람 작업 단계(2026-11-29) — 맡을 사람(계정) 또는 사람 인력의 역할, 기한. 비우면 실행을 시작한 사람이 맡는다.
    '<div class="stage-human-fields inline" hidden style="margin-top:0.3rem;flex-wrap:wrap;gap:0.4rem">' +
    '<label>맡을 사람 <select class="stage-human-user"><option value="">(지정 안 함)</option></select></label>' +
    '<label>또는 역할 <input class="u-w-12 stage-human-role" placeholder="사람 인력의 역할 — 예: 영업 담당"></label>' +
    '<label>기한 <input type="number" class="u-w-5 stage-human-due" min="1" max="720" placeholder="시간"> 시간</label>' +
    // 입력 칸 — 만들 때부터(2026-11-30, 예전엔 만든 뒤 "맡을 사람·기한 바꾸기"에서만)
    '<fieldset class="hs-form-editor" style="flex-basis:100%"><legend>입력 칸(선택 — 사람이 끝낼 때 적을 값)</legend>' +
    '<div data-hs-form-rows></div><button type="button" class="small" data-hs-form-add>+ 칸 추가</button> ' +
    '<button type="button" class="small" data-hs-form-text-toggle>글로 편집</button> <span class="muted" data-hs-form-err role="alert"></span>' +
    '<textarea class="u-full" data-hs-form-spec rows="3" hidden aria-label="입력 칸 — 한 줄에 하나: 라벨 | 종류 | 필수 | 선택지"></textarea></fieldset>' +
    '<p class="muted" style="margin:0;flex-basis:100%">사람이 할 일은 아래 지시문에 적으세요. 실행이 이 단계에 오면 맡은 사람의 인박스에 앞 단계 결과와 함께 뜨고, ' +
    "결과를 적어 완료하면 다음 단계가 그 결과를 받아 이어 갑니다. 역할로 정하면 그 역할의 로그인 계정이 있는 사람 중 맡은 일이 적은 사람에게 갑니다.</p></div>" +
    '<textarea class="u-full u-mt-03 u-minh-22 stage-instructions" placeholder="이 단계 공통 지시문(선택 — 예: &quot;설계 산출물을 검증하세요&quot;)"></textarea>' +
    // 사용자 요청(2026-10-20, "고급 에이전트 관리") — 지금까지 모든
    // 단계가 똑같은 플랫폼 공통 Task.expected_output 문구를 썼다(예:
    // "QA 기능테스트" 단계도 "구현" 단계와 같은 기대 산출물 문구). 빈
    // 칸이면 그 공통 문구를 그대로 쓴다.
    '<textarea class="u-full u-mt-03 u-minh-22 stage-expected-output" placeholder="이 단계의 기대 산출물(선택 — 예: &quot;실제로 실행 가능한 테스트 코드와 통과/실패 리포트&quot;, 비우면 공통 기본 문구 사용)"></textarea>' +
    '<p class="u-m-t03 muted">역할을 추가한 순서가 "순차 릴레이"의 처리 순서입니다. "계획 분담"에서는 <b>첫 번째로 추가한 역할이 리드(나누고 합치는 쪽)</b>가 됩니다.</p>' +
    '<div class="stage-agent-rows">' + pipelineStageAgentRowHtml(activeAgents) + "</div>" +
    '<button type="button" class="small stage-add-agent-row">+ 역할 추가</button>' +
    '<div class="u-mt-04 inline">' +
    '<label class="u-gap-03 inline"><input type="checkbox" class="stage-requires-approval"> 사람 결재 필요(계획 확정 체크포인트)</label>' +
    // 사용자 보고(2026-10-19, "최종 결과물에 코드가 아니라 품질
    // 리포트만 있다") — Task 워크스페이스의 "최종 결과물"은 이 단계
    // 산출물을 우선 집는다(체크 안 하면 기존처럼 "가장 최근 승인된
    // deliverable"로 폴백). 보통 "구현/작성" 성격의 단계 하나에만
    // 체크한다 — 검증/보고 단계는 보통 아니다.
    '<label class="u-gap-03 inline"><input type="checkbox" class="stage-is-primary"> 이 단계 산출물이 최종 결과물</label>' +
    // 요구사항 추적성(2026-11-22, 하드코딩·스텁 점검 4순위) — 어느 단계가 요구사항을 정의하고, 어느
    // 단계가 그 요구사항 대비 검증되는지 화면에서 지정한다(예전엔 1단계 고정, 검사 여부는 화면에 없었다).
    '<label class="u-gap-03 inline" title="요구사항 추적성의 기준 문서를 내는 단계 — 지정이 없으면 1단계"><input type="checkbox" class="stage-is-req-source"> 요구사항 정의 단계</label>' +
    '<label class="u-gap-03 inline" title="이 단계 산출물이 요구사항을 빠짐없이 반영했는지 LLM이 판정"><input type="checkbox" class="stage-checks-trace"> 요구사항 추적성 검사</label>' +
    '</div>' +
    '<div class="u-mt-03 inline">' +
    '<label>최대 재시도 <input type="number" class="u-px-60 stage-max-retry" value="2" min="1" max="10"></label>' +
    '<label>Gate 통과 기준 <input type="number" class="u-px-60 stage-min-gate-ratio" value="0" min="0" max="100">%</label>' +
    "</div>" +
    '<button class="u-mt-04 primary small" type="submit">이 단계 추가</button>' +
    "</form>";
}

// 요약 한 줄 + 하나씩 펼침(2026-11-27, 사용성 평가 5번) — 예전엔 템플릿 8개의 모든 단계·설정이 한 페이지에 다 펼쳐져
// 높이 14,895px·버튼 226개·입력칸 190개였다. 템플릿마다 요약(단계 수·사람 승인 단계·단계 흐름)만 보이고, [편집]을 누른
// 하나만 펼친다. 펼친 템플릿은 저장 뒤 새로 그려도 그대로 열려 있다.
let _plOpenTemplateId = null;

// 새 파이프라인의 관문(2026-12-10, `pipeline_release`) — 설계 점검과 시운전. 준비 중이면 펼쳐 보이고, 쓰는 중이면 문제가 있을 때만.
function _plReleaseHtml(t, detail) {
  const r = detail && detail.release;
  if (!r || (!r.draft && !r.design.length)) return "";
  const list = r.design.length
    ? "<ul>" + r.design.map(p => "<li>" + (p.level === "block" ? "⛔ " : "⚠️ ") + (p.stage_name ? "<b>" + esc(p.stage_name) + "</b> — " : "") + esc(p.text) + "</li>").join("") + "</ul>"
    : '<p class="muted">✅ 설계에 문제가 없습니다.</p>';
  const fixBtn = r.design.some(p => p.auto) ? '<button type="button" class="small" data-pl-fix="' + t.id + '">고칠 수 있는 것 고치기</button> ' : "";
  if (!r.draft) return '<details class="u-mt-05"><summary>설계 점검 — 살펴볼 점 ' + r.design.length + "건</summary>" + list + fixBtn + "</details>";
  const blocked = r.design.some(p => p.level === "block"), tr = r.trial, busy = tr.state === "running" || tr.state === "waiting";
  return '<div class="ab-box u-mt-05" data-pl-release="' + t.id + '"><b>🧪 준비 중인 파이프라인</b> <span class="muted">설계 점검과 시운전을 마치면 켤 수 있습니다.</span>' +
    "<h4>1. 설계 점검</h4>" + list + fixBtn +
    "<h4>2. 시운전</h4><p>" + esc(tr.label) + (tr.problems.length ? " — " + esc(tr.problems.join(" / ")) : "") + "</p>" +
    (tr.task_id ? '<button type="button" class="small" data-goto-task="' + tr.task_id + '">시운전 보기</button> ' : "") +
    '<button type="button" class="small" data-pl-trial="' + t.id + '"' + (blocked || busy ? " disabled" : "") + ">" + (tr.run_id ? "다시 시운전" : "시운전 시작") + "</button>" +
    "<h4>3. 켜기</h4>" + '<button type="button" class="small" data-toggle-pipeline-active="' + t.id + '" data-next-active="1"' + (blocked || tr.state !== "passed" ? " disabled" : "") + ">켜기</button>" +
    (ME.role === "admin" && stagesOf(detail) ? ' <button type="button" class="small" data-pl-exception="' + t.id + '">시운전 없이 켜기(admin)</button>' : "") + "</div>";
}
// 예시 업무로 품질 비교(2026-12-10, `pipeline_examples`) — 같은 업무를 다시 돌려 설정을 바꾼 뒤 나아졌는지 본다.
const _plExOpen = new Set();  // 펼쳐 둔 예시 업무 칸 — 추가·삭제 뒤 새로 그려도 그대로
function _plExamplesHtml(t, detail) {
  const x = detail && detail.examples;
  if (!x) return "";
  const running = x.batch && x.batch.status === "running";
  const verdict = { better: '<span class="gate-badge gate-ok">좋아짐</span>', worse: '<span class="gate-badge gate-warn">나빠짐</span>', same: '<span class="muted">비슷함</span>', varies: '<span class="gate-badge gate-info">들쭉날쭉</span>' };
  const rows = x.examples.map(e => {
    const l = e.last, p = e.previous;
    const why = !l ? "" : [l.finished ? "" : "끝까지 가지 못함" + (l.stopped_at ? "(" + l.stopped_at + ")" : ""), l.reworks ? "다시 쓴 횟수 " + l.reworks : "",
      l.missing.length ? "빠진 말: " + l.missing.join(", ") : "", l.problems.length ? "문서 점검: " + l.problems[0] : "", l.why ? "까닭: " + l.why : ""].filter(Boolean).join(" · ");
    return "<tr><td>" + esc(e.title) + (e.must_include.length ? '<div class="muted">꼭 들어갈 말: ' + esc(e.must_include.join(", ")) + "</div>" : "") + "</td><td>" +
      (l ? "<b>" + l.score + "점</b>" + (l.minutes ? ' <span class="muted">' + l.minutes + "분</span>" : "") + (why ? '<div class="muted">' + esc(why) + "</div>" : "") : '<span class="muted">아직 안 돌림</span>') + "</td><td>" +
      (p ? p.score + "점 → " + verdict[p.verdict] + (p.changed.length ? '<div class="muted">바뀐 것: ' + esc(p.changed.join(", ")) + "</div>" : '<div class="muted">같은 설정</div>') : "") + "</td><td>" +
      '<button type="button" class="small" data-pl-ex-del="' + e.id + '" aria-label="예시 업무 삭제: ' + escAttr(e.title) + '">삭제</button></td></tr>';
  }).join("");
  const state = running ? "돌리는 중… " + x.batch.done + "/" + x.examples.length : x.batch && x.batch.status === "failed" ? "지난번 실패: " + (x.batch.error || "") :
    x.batch && x.batch.status === "interrupted" ? "지난번 비교가 중단됐습니다" : "";
  return '<details class="u-mt-05" data-pl-examples="' + t.id + '"' + (running || _plExOpen.has(String(t.id)) ? " open" : "") + "><summary>예시 업무로 품질 비교" +
    (x.changed_since.length ? ' <span class="gate-badge gate-info">바뀐 뒤 안 돌림</span>' : "") + "</summary>" +
    '<p class="muted">같은 예시 업무를 다시 돌려 점수를 견줍니다(끝까지 감 40 · 꼭 들어갈 말 30 · 문서 점검 15 · 다시 쓰지 않음 15). 실제 업무 목록과 성과에는 섞이지 않습니다. 하나에 10~60분 걸리고 AI 비용이 듭니다.</p>' +
    (x.changed_since.length ? "<p>마지막 비교 뒤에 바뀐 것: <b>" + esc(x.changed_since.join(", ")) + "</b></p>" : "") +
    (rows ? '<div class="table-scroll"><table><thead><tr><th>예시 업무</th><th>최근 점수</th><th>지난번</th><th></th></tr></thead><tbody>' + rows + "</tbody></table></div>" : '<p class="muted">예시 업무가 없습니다.</p>') +
    (state ? '<p role="status">' + esc(state) + "</p>" : "") +
    '<div class="actions"><button type="button" class="small" data-pl-ex-add="' + t.id + '">예시 추가</button> ' +
    (running ? '<button type="button" class="small" data-pl-ex-stop="' + t.id + '">중단</button>' : '<button type="button" class="small" data-pl-ex-run="' + t.id + '"' + (x.examples.length ? "" : " disabled") + ">모두 돌려 보기</button>") +
    ' <label><input type="checkbox" data-pl-ex-auto="' + t.id + '"' + (x.auto ? " checked" : "") + "> 설정이 바뀌면 밤(1~5시)에 자동으로</label></div></details>";
}
function _plBindExamples(content) {
  content.querySelectorAll("[data-pl-examples]").forEach(d => d.addEventListener("toggle", () => {
    if (d.open) _plExOpen.add(d.dataset.plExamples); else if (d.isConnected) _plExOpen.delete(d.dataset.plExamples);
  }));
  const call = (sel, fn) => content.querySelectorAll(sel).forEach(el => {
    el[el.type === "checkbox" ? "onchange" : "onclick"] = async () => {
      try { if (await fn(el) !== false) refresh(); } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  call("[data-pl-ex-add]", async el => {
    const request = await textInputModal({ title: "예시 업무 추가", label: "이 파이프라인에 실제로 맡길 만한 업무를 적어 주세요. 수치와 조건을 분명히 적을수록 잘 비교됩니다.", okText: "다음", rows: 6 });
    if (!request) return false;
    const words = await textInputModal({ title: "꼭 들어갈 말(선택)", label: "결과에 반드시 있어야 할 말을 쉼표로 나눠 적어 주세요. 없으면 취소를 누르세요.", placeholder: "예: 120억, 92.3%, 세종물류", okText: "추가", rows: 2 });
    await api("POST", "/api/pipeline-templates/" + el.dataset.plExAdd + "/examples", { request, must_include: (words || "").split(",").map(w => w.trim()).filter(Boolean) });
    showMsg("global-msg", "예시 업무를 추가했습니다.", "ok");
  });
  call("[data-pl-ex-del]", async el => {
    if (!(await confirmModal("이 예시 업무와 지난 점수를 지웁니다. 계속할까요?"))) return false;
    await api("DELETE", "/api/pipeline-examples/" + el.dataset.plExDel);
  });
  call("[data-pl-ex-run]", async el => {
    if (!(await confirmModal("예시 업무를 모두 돌립니다. 하나에 10~60분 걸리고 AI 비용이 듭니다. 그동안 실제 업무가 느려질 수 있습니다. 시작할까요?"))) return false;
    await api("POST", "/api/pipeline-templates/" + el.dataset.plExRun + "/examples/run");
    showMsg("global-msg", "예시 업무를 돌리기 시작했습니다.", "ok");
  });
  call("[data-pl-ex-stop]", async el => { await api("POST", "/api/pipeline-templates/" + el.dataset.plExStop + "/examples/stop"); });
  call("[data-pl-ex-auto]", async el => {
    await api("PUT", "/api/pipeline-templates/" + el.dataset.plExAuto + "/examples/auto", { on: el.checked });
    showMsg("global-msg", el.checked ? "설정이 바뀌면 밤에 자동으로 비교합니다." : "자동 비교를 껐습니다.", "ok");
    return false;
  });
}
function stagesOf(detail) { return ((detail && detail.stages) || []).length; }

function pipelineTemplateCardHtml(t, detail, activeAgents) {
  const stages = detail ? detail.stages : [];
  const open = String(_plOpenTemplateId) === String(t.id);
  const approvals = stages.filter(s => s.requires_human_approval).length;
  const flow = stages.map(s => s.name).join(" → ");
  return '<section class="card pl-card' + (open ? " pl-open" : "") + '" data-pipeline-template-card="' + t.id + '">' +
    '<div class="pl-summary">' +
    '<div class="pl-title"><h3>' + esc(t.name) +
    (t.is_draft ? ' <span class="gate-badge gate-info">준비 중</span>' : t.is_active ? "" : ' <span class="gate-badge gate-warn">비활성</span>') + "</h3>" +
    '<span class="muted">' + stages.length + "단계 · 사람 승인 " + approvals + "곳" + (t.domain && t.domain !== "general" ? " · " + esc(PL_DOMAIN_LABEL[t.domain] || t.domain) : "") + "</span></div>" +
    '<button class="small" data-open-guide="' + t.id + '" title="이 프로세스에서 누가 무엇을 하는지">업무 안내서</button> ' +
    '<button class="small" aria-expanded="' + open + '" data-pl-toggle="' + t.id + '">' + (open ? "닫기" : "편집") + "</button>" +
    '<button class="small" data-pl-export="' + t.id + '" title="다른 팀·다른 HAIR 설치에서 가져올 수 있는 파일로 내려받기">내보내기</button></div>' +
    (flow ? '<p class="pl-flow muted" title="' + escAttr(flow) + '">' + esc(flow) + "</p>" : "") +
    '<div class="pl-body"' + (open ? "" : " hidden") + ">" +
    (t.description ? '<p class="muted">' + esc(t.description) + "</p>" : "") + _plReleaseHtml(t, detail) + _plExamplesHtml(t, detail) +
    // 실행마다 시작할 때 설정 고정(2026-11-30) — 진행 중인 실행이 있으면 미리 알린다
    (detail && detail.active_runs ? '<p class="ab-box pl-running-note">진행 중인 실행 <b>' + detail.active_runs + "건</b> — 이 실행들은 시작할 때의 설정으로 끝까지 돕니다. " +
      "지시문·모델 같은 설정을 지금 바꾸면 <b>다음 실행부터</b> 쓰이고, 단계 추가·순서 바꾸기는 진행 중인 실행이 끝나거나 중단된 뒤에 할 수 있습니다.</p>" : "") +
    (stages.length
      ? stages.map((s, i) => pipelineStageCardHtml(t.id, s, i, stages.length, stages)).join("")
      : '<p class="muted">아직 단계가 없습니다 — 아래에서 추가하세요.</p>') +
    pipelineAddStageFormHtml(t.id, activeAgents) +
    '<div class="u-mt-05 actions">' +
    (t.is_draft ? "" : '<button class="small" data-toggle-pipeline-active="' + t.id + '" data-next-active="' + (t.is_active ? "0" : "1") + '">' +
    (t.is_active ? "비활성화" : "활성화") + "</button>") +
    (ME.role === "admin" ? '<button class="small danger" data-delete-pipeline-template="' + t.id + '">템플릿 삭제</button>' : "") +
    "</div></div></section>";
}

async function renderPipelines(content) {
  const [templates, agents, toolPool] = await Promise.all([
    api("GET", "/api/pipeline-templates"),
    api("GET", "/api/agent-pool"),
    api("GET", "/api/tool-pool").catch(() => []),  // 필수 도구 고르기(2026-11-26)
  ]);
  _pipelineToolNames = (toolPool || []).filter(t => t.is_active !== false && t.is_active !== 0).map(t => t.name);
  _pipelineModels = await fetchModelsByProvider();  // 단계별 모델(2026-11-26)
  _plFrames = await api("GET", "/api/pipeline-templates/frames").catch(() => []);
  const activeAgents = agents.filter(a => a.status === "active");
  const details = await Promise.all(
    templates.map(t => api("GET", "/api/pipeline-templates/" + t.id))
  );
  const detailById = {};
  templates.forEach((t, i) => { detailById[t.id] = details[i]; });

  content.innerHTML =
    '<section class="card"><h2>파이프라인 관리 — 단계형 개발/업무 에이전트 팀</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>"단계(stage)"를 순서대로 쌓아 파이프라인을 만듭니다 — 각 단계는 <b>단독(1명)</b>, <b>순차 릴레이(N명이 순서대로 이어받음)</b>, <b>계획 분담(리드가 팀원별 하위 작업을 나누고, 팀원이 각자 맡은 뒤, 리드가 하나로 합침)</b> 중 하나로 동작합니다.</li>' +
      '<li>단계별로 통과 판정에 쓸 Gate 목록·통과 비율·최대 재시도·"사람 결재 필요" 여부를 정할 수 있습니다 — 승인이 필요 없는 단계는 기준만 통과하면 자동으로 다음 단계로 넘어갑니다(최소 HITL). 반복해도 기준을 못 넘기면 그때만 결재함으로 올라갑니다(최소 HOTL). 기본 템플릿의 검증 단계는 Gate A와 요구사항 추적성(둘 다 필수), 구현 단계는 실행 가능성 Gate로 판정합니다 — C·D·F·G는 내용과 무관하게 비슷한 값이 나와 기록만 합니다.</li>' +
      '<li>단계 카드에서 <b>요구사항 정의 단계</b>(요구사항 추적성의 기준 — 지정이 없으면 1단계)와 <b>요구사항 추적성 검사</b>를 켜고 끌 수 있고, Gate 기준이 있는 단계는 <b>검토 실패 시</b> 같은 검토를 다시 돌리는 대신 앞 단계(작성·구현)로 되돌려 검토 의견을 반영해 다시 쓰게 할 수 있습니다.</li>' +
      '<li>예전의 <b>병행 위임</b>(리드가 도구로 그때그때 위임)은 리드가 실제로 위임하지 않고 혼자 처리하는 문제가 반복돼 없앴습니다 — 남아 있던 단계는 같은 리드·팀원의 계획 분담으로 자동 전환됩니다.</li>' +
      '<li>실행은 할 일(Task)의 협업 워크스페이스에서 "파이프라인 실행"으로 시작합니다 — 이 화면은 템플릿(설계도)만 관리합니다. 실행 엔진은 LangGraph입니다(서버가 다시 시작돼도 중단 지점부터 이어 감).</li>' +
      '<li>SW 개발뿐 아니라 시장조사-분석(3C/SWOT)-전략/기획 같은 다른 업무도 같은 방식으로 만들 수 있습니다(역할만 다를 뿐 엔진은 동일).</li>' +
      "</ul>"
    ) +
    '<form class="inline" id="pipeline-template-create-form">' +
    '<input id="pipeline-template-name" placeholder="파이프라인 이름" required>' +
    '<input id="pipeline-template-description" placeholder="설명(선택)" class="u-grow u-minw-160">' +
    '<label>업무 영역 <select id="pipeline-template-domain">' + _plDomainOptions("general") + "</select></label>" +
    '<button class="primary" type="submit">파이프라인 만들기</button>' +
    // 가져오기(2026-12-01, AI Native Phase M) — 다른 팀·설치에서 내보낸 파일로 새 파이프라인(덮어쓰지 않음). 같은 줄에 둔다.
    '<label class="file-pick pl-import">또는 내보낸 파일에서 가져오기 <input type="file" id="pl-import-file" accept=".json,application/json"></label>' +
    ' <span class="muted" id="pl-import-msg" role="status"></span></form>' +
    "</section>" +
    _plDraftCardHtml() +
    (templates.length
      ? templates.map(t => pipelineTemplateCardHtml(t, detailById[t.id], activeAgents)).join("")
      : '<p class="muted">등록된 파이프라인이 없습니다.</p>');

  _plBindDraft(content);
  content.querySelectorAll("[data-pl-toggle]").forEach(btn => {
    btn.onclick = () => {
      const id = btn.dataset.plToggle;
      _plOpenTemplateId = String(_plOpenTemplateId) === id ? null : id;
      content.querySelectorAll("[data-pipeline-template-card]").forEach(card => {
        const open = card.dataset.pipelineTemplateCard === String(_plOpenTemplateId);
        card.classList.toggle("pl-open", open);
        card.querySelector(".pl-body").hidden = !open;
        const tb = card.querySelector("[data-pl-toggle]");
        tb.textContent = open ? "닫기" : "편집";
        tb.setAttribute("aria-expanded", String(open));  // 줄마다 파란 "편집" 대신 보통 버튼(2026-11-30, Phase E)
      });
      if (_plOpenTemplateId) btn.closest(".pl-card").scrollIntoView({ block: "start", behavior: scrollMotion() });
    };
  });

  content.querySelectorAll("[data-pl-export]").forEach(btn => {
    btn.onclick = async () => {
      try {
        const token = sessionStorage.getItem("hair_token");
        const resp = await fetch("/api/pipeline-templates/" + btn.dataset.plExport + "/export",
          { headers: token ? { Authorization: "Bearer " + token } : {}, credentials: "same-origin" });
        if (!resp.ok) throw new Error(resp.status + " " + resp.statusText);
        const text = await resp.text();
        const name = (JSON.parse(text).template || {}).name || "pipeline";
        const url = URL.createObjectURL(new Blob([text], { type: "application/json;charset=utf-8" }));
        const a = document.createElement("a");
        a.href = url;
        a.download = "hair-pipeline-" + name + ".json";
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        showMsg("global-msg", "「" + name + "」를 파일로 내보냈습니다 — 다른 HAIR의 파이프라인 관리에서 가져올 수 있습니다.", "ok");
      } catch (e) { showMsg("global-msg", "내보내지 못했습니다: " + e.message, "error"); }
    };
  });
  const importInput = document.getElementById("pl-import-file");
  if (importInput) importInput.addEventListener("change", async () => {
    const file = importInput.files && importInput.files[0];
    const msg = document.getElementById("pl-import-msg");
    if (!file) return;
    let data;
    try { data = JSON.parse(await file.text()); } catch (e) { msg.textContent = "JSON 파일이 아닙니다."; return; }
    try {
      const r = await api("POST", "/api/pipeline-templates/import", data);
      const notes = [];
      if (r.missing_roles.length) notes.push("이 HAIR에 없는 에이전트 역할 " + r.missing_roles.length + "개(" + r.missing_roles.join(", ") + ") — 새 AI 에이전트 만들기에서 만들면 그 단계가 바로 씁니다");
      if (r.dropped_tools.length) notes.push("없는 도구 " + r.dropped_tools.length + "개는 뺐습니다(" + r.dropped_tools.join(", ") + ")");
      _plOpenTemplateId = r.template_id;
      showMsg("global-msg", "「" + r.name + "」 " + r.stages + "단계를 가져왔습니다." + (notes.length ? " " + notes.join(" · ") : ""), notes.length ? "warn" : "ok");
      refresh();
    } catch (e) { msg.textContent = e.message; }
    importInput.value = "";
  });

  document.getElementById("pipeline-template-create-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("POST", "/api/pipeline-templates", {
        name: document.getElementById("pipeline-template-name").value,
        description: document.getElementById("pipeline-template-description").value,
        domain: document.getElementById("pipeline-template-domain").value || "general",
      });
      showMsg("global-msg", "파이프라인을 등록했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  content.querySelectorAll("[data-add-stage-form]").forEach(form => {
    wirePipelineAgentRowRemovers(form);
    // 사람 작업 단계 — 고르면 역할 줄 대신 맡을 사람·기한 칸(2026-11-29)
    const modeSel = form.querySelector(".stage-mode");
    const toggleHuman = async () => {
      const human = modeSel.value === "human";
      form.querySelector(".stage-human-fields").hidden = !human;
      form.querySelector(".stage-agent-rows").hidden = human;
      form.querySelector(".stage-add-agent-row").hidden = human;
      if (human && _plUserNames === null) {
        _plUserNames = await api("GET", "/api/users/names").catch(() => []);
        const sel = form.querySelector(".stage-human-user");
        _plUserNames.filter(u => u.role !== "viewer").forEach(u => sel.insertAdjacentHTML("beforeend",
          '<option value="' + u.id + '">' + esc(u.username) + "</option>"));
      } else if (human) {
        const sel = form.querySelector(".stage-human-user");
        if (sel.options.length === 1) _plUserNames.filter(u => u.role !== "viewer").forEach(u => sel.insertAdjacentHTML("beforeend",
          '<option value="' + u.id + '">' + esc(u.username) + "</option>"));
      }
    };
    modeSel.addEventListener("change", toggleHuman);
    _hsBindFormEditor(form);  // 입력 칸 편집기(2026-11-30)
    form.querySelector(".stage-add-agent-row").onclick = () => {
      form.querySelector(".stage-agent-rows").insertAdjacentHTML("beforeend", pipelineStageAgentRowHtml(activeAgents));
      wirePipelineAgentRowRemovers(form);
    };
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const templateId = form.dataset.addStageForm;
      const mode = form.querySelector(".stage-mode").value;
      const rows = mode === "human" ? [] : Array.from(form.querySelectorAll(".pipeline-agent-row"));
      const roleAgents = rows.map(r => ({
        role_name: r.querySelector(".pipeline-agent-role").value,
        instructions: r.querySelector(".pipeline-agent-instructions").value,
      }));
      if (roleAgents.some(a => !a.role_name)) {
        showMsg("global-msg", "모든 역할 줄에서 역할을 선택하세요.", "error"); return;
      }
      if (mode === "single" && roleAgents.length !== 1) {
        showMsg("global-msg", "단독 모드는 역할이 정확히 1개여야 합니다.", "error"); return;
      }
      if (mode === "plan_merge" && roleAgents.length < 2) {
        showMsg("global-msg", "계획 분담 모드는 리드(첫 번째 역할) 포함 최소 2개 역할이 필요합니다.", "error"); return;
      }
      const payload = {
        name: form.querySelector(".stage-name").value,
        mode,
        agents: roleAgents,
        instructions: form.querySelector(".stage-instructions").value,
        max_retry: Number(form.querySelector(".stage-max-retry").value) || 2,
        min_gate_pass_ratio: (Number(form.querySelector(".stage-min-gate-ratio").value) || 0) / 100,
        requires_human_approval: form.querySelector(".stage-requires-approval").checked,
        is_primary_deliverable: form.querySelector(".stage-is-primary").checked,
        is_requirements_source: form.querySelector(".stage-is-req-source").checked,
        checks_requirements_traceability: form.querySelector(".stage-checks-trace").checked,
        expected_output: form.querySelector(".stage-expected-output").value,
      };
      if (mode === "plan_merge") payload.lead_role_name = roleAgents[0].role_name;
      if (mode === "human") {
        const u = form.querySelector(".stage-human-user").value;
        const due = form.querySelector(".stage-human-due").value;
        payload.human_assignee_user_id = u ? Number(u) : null;
        payload.human_assignee_role = form.querySelector(".stage-human-role").value.trim() || null;
        payload.human_due_hours = due ? Number(due) : null;
        const formProblem = _hsFormProblem(form);
        if (formProblem) { form.querySelector("[data-hs-form-err]").textContent = formProblem; return; }
        payload.human_form = form.querySelector("[data-hs-form-spec]").value || null;
        if (!payload.instructions.trim()) { showMsg("global-msg", "사람 작업 단계에는 할 일을 지시문에 적어 주세요.", "error"); return; }
      }
      try {
        await api("POST", "/api/pipeline-templates/" + templateId + "/stages", payload);
        showMsg("global-msg", "단계를 추가했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  });

  // 끌어서 놓기 — 옮길 칸 수만큼 위·아래 한 칸씩(기존 순서 바꾸기 API). 진행 중인 실행이 있으면 서버가 이유와 함께 막는다.
  let dragFrom = null;
  content.querySelectorAll(".pl-stage-card").forEach(card => {
    card.addEventListener("dragstart", ev => {
      if (ev.target.closest("input, textarea, select")) { ev.preventDefault(); return; }
      dragFrom = card;
      card.classList.add("pl-dragging");
      ev.dataTransfer.effectAllowed = "move";
      ev.dataTransfer.setData("text/plain", card.dataset.pipelineStageCard);
    });
    card.addEventListener("dragend", () => { card.classList.remove("pl-dragging"); content.querySelectorAll(".pl-drop-target").forEach(c => c.classList.remove("pl-drop-target")); });
    card.addEventListener("dragover", ev => {
      if (!dragFrom || dragFrom === card || dragFrom.closest("[data-pipeline-template-card]") !== card.closest("[data-pipeline-template-card]")) return;
      ev.preventDefault();
      card.classList.add("pl-drop-target");
    });
    card.addEventListener("dragleave", () => card.classList.remove("pl-drop-target"));
    card.addEventListener("drop", async ev => {
      ev.preventDefault();
      card.classList.remove("pl-drop-target");
      const from = dragFrom;
      dragFrom = null;
      if (!from || from === card) return;
      const templateId = card.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      const steps = Number(card.dataset.stageIndex) - Number(from.dataset.stageIndex);
      const direction = steps > 0 ? "down" : "up";
      try {
        for (let i = 0; i < Math.abs(steps); i++)
          await api("POST", "/api/pipeline-templates/" + templateId + "/stages/" + from.dataset.pipelineStageCard + "/reorder", { direction });
        showMsg("global-msg", "단계 순서를 바꿨습니다.", "ok");
      } catch (e) { showMsg("global-msg", e.message, "error"); }
      refresh();
    });
  });
  content.querySelectorAll("[data-reorder-stage]").forEach(btn => {
    btn.onclick = async () => {
      const [stageId, direction] = btn.dataset.reorderStage.split(":");
      const templateId = btn.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      try {
        await api("POST", "/api/pipeline-templates/" + templateId + "/stages/" + stageId + "/reorder", { direction });
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });

  content.querySelectorAll("[data-stage-return]").forEach(sel => {
    sel.onchange = async () => {
      const templateId = sel.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      try {
        await api("PATCH", "/api/pipeline-templates/" + templateId + "/stages/" + sel.dataset.stageReturn,
          { on_fail_return_stage_id: Number(sel.value) });
        showMsg("global-msg", "검토 실패 시 동작을 바꿨습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-toggle-stage-flag]").forEach(btn => {
    btn.onclick = async () => {
      const [stageId, field, value] = btn.dataset.toggleStageFlag.split(":");
      const templateId = btn.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      try {
        await api("PATCH", "/api/pipeline-templates/" + templateId + "/stages/" + stageId, { [field]: value === "1" });
        showMsg("global-msg", "단계 설정을 바꿨습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  const _saveRequiredTools = async (el, next) => {
    const templateId = el.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
    const stageId = el.closest("[data-required-tools]").dataset.stageId;
    try {
      await api("PATCH", "/api/pipeline-templates/" + templateId + "/stages/" + stageId, { required_tools: next });
      showMsg("global-msg", "필수 도구를 바꿨습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  };
  // 사람 작업 단계 설정 바꾸기(2026-11-29)
  content.querySelectorAll("[data-hs-edit]").forEach(box => {
    box.addEventListener("toggle", async () => {
      const sel = box.querySelector("[data-hs-user]");
      if (!box.open || sel.options.length > 1) return;
      if (_plUserNames === null) _plUserNames = await api("GET", "/api/users/names").catch(() => []);
      _plUserNames.filter(u => u.role !== "viewer").forEach(u => sel.insertAdjacentHTML("beforeend",
        '<option value="' + u.id + '"' + (String(u.id) === sel.dataset.current ? " selected" : "") + ">" + esc(u.username) + "</option>"));
    });
    _hsBindFormEditor(box);
    box.querySelector("[data-hs-save]").onclick = async () => {
      const formProblem = _hsFormProblem(box);
      if (formProblem) { box.querySelector("[data-hs-form-err]").textContent = formProblem; return; }
      const templateId = box.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      const u = box.querySelector("[data-hs-user]").value, due = box.querySelector("[data-hs-due]").value;
      const errs = { invalid_human_assignee: "맡길 수 없는 계정입니다(쓰는 중인 계정, 열람 전용 제외).", invalid_human_due_hours: "기한은 1~720시간입니다." };
      const formErr = m => m.startsWith("invalid_human_form:") ? "입력 칸: " + m.slice("invalid_human_form:".length) : null;
      try {
        await api("PATCH", "/api/pipeline-templates/" + templateId + "/stages/" + box.dataset.hsEdit, {
          human_assignee_user_id: u ? Number(u) : null, human_assignee_role: box.querySelector("[data-hs-role]").value.trim() || null,
          human_due_hours: due ? Number(due) : null, human_form: box.querySelector("[data-hs-form-spec]").value });
        showMsg("global-msg", "맡을 사람·기한을 바꿨습니다 — 다음에 열리는 작업부터 적용됩니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", errs[e.code] || formErr(e.code || "") || e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-stage-model]").forEach(sel => {
    sel.onchange = async () => {
      const templateId = sel.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      const [prov, model] = sel.value ? sel.value.split("|") : ["", ""];
      try {
        await api("PATCH", "/api/pipeline-templates/" + templateId + "/stages/" + sel.dataset.stageModel, { llm_provider: prov, llm_model: model });
        showMsg("global-msg", sel.value ? "이 단계 모델을 " + prov + " · " + model + "(으)로 바꿨습니다." : "이 단계는 대표 에이전트의 모델을 씁니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-add-required-tool]").forEach(sel => {
    sel.onchange = () => {
      if (!sel.value) return;
      const cur = JSON.parse(sel.closest("[data-required-tools]").dataset.requiredTools || "[]");
      _saveRequiredTools(sel, cur.concat([sel.value]));
    };
  });
  content.querySelectorAll("[data-remove-required-tool]").forEach(btn => {
    btn.onclick = () => {
      const cur = JSON.parse(btn.closest("[data-required-tools]").dataset.requiredTools || "[]");
      _saveRequiredTools(btn, cur.filter(t => t !== btn.dataset.tool));
    };
  });
  content.querySelectorAll("[data-delete-stage]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 단계를 지웁니다. 계속할까요?"))) return;
      const stageId = btn.dataset.deleteStage;
      const templateId = btn.closest("[data-pipeline-template-card]").dataset.pipelineTemplateCard;
      try {
        await api("DELETE", "/api/pipeline-templates/" + templateId + "/stages/" + stageId);
        showMsg("global-msg", "단계를 삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });

  content.querySelectorAll("[data-toggle-pipeline-active]").forEach(btn => {
    btn.onclick = async () => {
      try {
        await api("PATCH", "/api/pipeline-templates/" + btn.dataset.togglePipelineActive + "/active", {
          is_active: btn.dataset.nextActive === "1",
        });
        showMsg("global-msg", "변경했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });

  _plBindExamples(content);
  content.querySelectorAll("[data-pl-fix]").forEach(btn => {
    btn.onclick = async () => {
      try {
        const r = await api("POST", "/api/pipeline-templates/" + btn.dataset.plFix + "/design-fix");
        showMsg("global-msg", r.fixed.length ? r.fixed.join(" · ") : "고칠 것이 없습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-pl-trial]").forEach(btn => {
    btn.onclick = async () => {
      const text = await textInputModal({ title: "시운전", label: "실제로 맡길 만한 예시 업무를 적어 주세요. 실제 실행과 똑같이 돌고(AI 비용 발생), 승인 단계에서는 사람이 확인합니다.",
        placeholder: "예: 3분기 매출 120억 원(2분기 100억 원)을 바탕으로 실적 보고서를 작성해줘", okText: "시운전 시작", rows: 5 });
      if (!text) return;
      try {
        await api("POST", "/api/pipeline-templates/" + btn.dataset.plTrial + "/trial", { request: text });
        showMsg("global-msg", "시운전을 시작했습니다 — 끝나면 이 화면에서 켤 수 있습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-pl-exception]").forEach(btn => {
    btn.onclick = async () => {
      const reason = await textInputModal({ title: "시운전 없이 켜기", label: "시운전을 거치지 않는 까닭(활동 기록에 남습니다)", okText: "켜기", rows: 3 });
      if (!reason) return;
      try {
        await api("PATCH", "/api/pipeline-templates/" + btn.dataset.plException + "/active", { is_active: true, exception_reason: reason });
        showMsg("global-msg", "파이프라인을 켰습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });

  content.querySelectorAll("[data-delete-pipeline-template]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 파이프라인 템플릿을 완전히 지웁니다(실행 이력이 있으면 지울 수 없습니다). 계속할까요?"))) return;
      try {
        await api("DELETE", "/api/pipeline-templates/" + btn.dataset.deletePipelineTemplate);
        showMsg("global-msg", "삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}

/* ---------- 업무 설명으로 초안 만들기(2026-11-27, AI Native 분석 3단계 — 3번 자연어 프로세스 설계) ---------- */
// 업무를 글로 설명하면 플랫폼 기본 AI가 단계 초안을 제안하고(등록된 Agent 역할·도구만), 사람이 고친 뒤 만든다.
// AI를 못 쓰면 기본 초안(작성 → 검토 → 최종 확인). 초안 단계에서는 아무것도 저장되지 않는다.
let _plDraft = null;
let _plFrames = [];  // 틀(문서형·코드형·분석형, 2026-12-10) — 고르면 AI를 부르지 않고 바로 초안이 나온다

function _plDraftCardHtml() {
  return '<section class="card" id="pl-draft-card"><h2>업무 설명으로 초안 만들기</h2>' +
    '<p class="muted">하는 일을 글로 적으면 AI가 단계·담당 에이전트·검토 단계·사람 승인 위치를 제안합니다. 고친 뒤 <b>이대로 만들기</b>를 눌러야 저장됩니다(마지막 단계는 기본으로 사람 승인).</p>' +
    '<label for="pl-draft-desc">업무 설명</label>' +
    '<textarea id="pl-draft-desc" rows="4" placeholder="예: 거래처에서 계약서 초안을 받으면 위험 조항(위약금·해지·책임 제한)을 찾아 표로 정리하고, 수정 제안 문구와 함께 법무 담당자에게 검토 의견서를 보낸다."></textarea>' +
    '<details><summary class="muted">예시 결과물 붙이기(선택)</summary><textarea id="pl-draft-example" rows="4" placeholder="이런 형태의 결과가 나와야 한다는 예시"></textarea></details>' +
    '<label>틀 <select id="pl-draft-frame"><option value="">AI가 단계를 제안</option>' + _plFrames.map(f =>
      '<option value="' + escAttr(f.id) + '">' + esc(f.label + " — " + f.hint) + "</option>").join("") + "</select></label> " +
    '<p><button class="primary" id="pl-draft-btn">초안 만들기</button> <span class="muted" id="pl-draft-msg"></span></p>' +
    '<div id="pl-draft-result"></div></section>';
}

// 업무 영역 이름(2026-11-30, 사용성 Phase I — 목록·초안에 software_dev 같은 코드가 그대로 보였다). 값은 코드 그대로 보낸다.
const PL_DOMAIN_LABEL = { general: "일반", software_dev: "소프트웨어 개발", business_planning: "사업·기획", proposal_writing: "제안서 작성",
  performance_reporting: "실적 보고", finance: "재무", sales: "영업", legal: "법무", hr: "인사" };
function _plDomainOptions(sel) {
  return Object.entries(PL_DOMAIN_LABEL).map(([v, l]) => '<option value="' + v + '"' + (v === sel ? " selected" : "") + ">" + esc(l) + "</option>").join("");
}

function _plDraftResultHtml(res) {
  const d = res.draft;
  const roleOpts = (sel) => '<option value="">— 역할 고르기 —</option>' + res.available_roles.map(r =>
    '<option' + (r === sel ? " selected" : "") + ">" + esc(r) + "</option>").join("");
  let html = "";
  if (res.note) html += '<p class="msg warn">' + esc(res.note) + "</p>";
  if (res.similar.length) {
    html += '<p class="muted">비슷한 기존 파이프라인: ' + res.similar.map(s => "<b>" + esc(s.name) + "</b>").join(", ") +
      " — 새로 만들기 전에 이걸 써도 되는지 확인하세요.</p>";
  }
  html += '<div class="pl-draft-meta"><label>이름 <input id="pl-dr-name" value="' + escAttr(d.name) + '"></label> ' +
    '<label>업무 영역 <select id="pl-dr-domain">' + _plDomainOptions(d.domain) + "</select></label></div>";
  html += '<ol class="pl-draft-stages">' + d.stages.map((s, i) =>
    '<li class="pl-draft-stage" data-i="' + i + '"><div class="pl-draft-row"><input class="pl-dr-sname" value="' + escAttr(s.name) + '" aria-label="단계 이름"> ' +
    s.roles.map((r, j) => '<select class="pl-dr-role" data-j="' + j + '" aria-label="담당 역할">' + roleOpts(r) + "</select>").join(" ") +
    (s.mode === "sequential_relay" ? ' <span class="muted">(순서대로 이어받기)</span>' : "") +
    (s.missing_roles && s.missing_roles.length ? ' <span class="gate-badge gate-warn">등록 안 된 역할 "' + esc(s.missing_roles.join(", ")) + '" — 골라 주세요</span>' : "") +
    "</div>" +
    '<textarea class="pl-dr-inst" rows="2" aria-label="지시문">' + esc(s.instructions) + "</textarea>" +
    '<div class="pl-draft-row muted"><label><input type="checkbox" class="pl-dr-human"' + (s.requires_human_approval ? " checked" : "") + "> 사람 승인</label>" +
    (s.why_human ? " — " + esc(s.why_human) : "") +
    (s.return_to !== null && s.return_to !== undefined ? " · 검토 미달이면 " + (s.return_to + 1) + "단계로 되돌림" : "") +
    (s.required_tools.length ? " · 필수 도구: " + esc(s.required_tools.join(", ")) : "") +
    " · 결과 형식 " + esc(s.output_content_type) + "</div></li>").join("") + "</ol>";
  html += '<p><button class="primary" id="pl-draft-create">이대로 만들기</button> <span class="muted" id="pl-draft-create-msg"></span></p>';
  return html;
}

function _plBindDraft(content) {
  const btn = content.querySelector("#pl-draft-btn");
  if (!btn) return;
  // 자동화 후보에서 왔으면(2026-11-29) — 설명을 채우고 초안 칸으로 옮겨 간다(초안 만들기는 사람이 누른다).
  if (window._plDraftPrefill) {
    content.querySelector("#pl-draft-desc").value = window._plDraftPrefill;
    window._plDraftPrefill = null;
    const card = content.querySelector("#pl-draft-card");
    if (card) card.scrollIntoView({ behavior: scrollMotion(), block: "start" });
    const msg0 = content.querySelector("#pl-draft-msg");
    if (msg0) msg0.textContent = "자동화 후보의 요청 예시를 채웠습니다 — 고친 뒤 '초안 만들기'를 누르세요.";
  }
  btn.onclick = async () => {
    const desc = content.querySelector("#pl-draft-desc").value.trim();
    const msg = content.querySelector("#pl-draft-msg");
    if (desc.length < 10) { msg.textContent = "업무를 열 글자 이상으로 설명해 주세요."; return; }
    btn.disabled = true;
    const frame = content.querySelector("#pl-draft-frame").value;
    msg.textContent = frame ? "틀로 초안을 만드는 중입니다…" : "AI가 초안을 만드는 중입니다(모델에 따라 1~2분)…";
    try {
      _plDraft = await api("POST", "/api/pipeline-templates/draft", { description: desc, frame, example_output: content.querySelector("#pl-draft-example").value });
      msg.textContent = _plDraft.source !== "rule" ? "초안이 나왔습니다. 고친 뒤 만드세요." : "";
      content.querySelector("#pl-draft-result").innerHTML = _plDraftResultHtml(_plDraft);
      _plBindDraftCreate(content);
    } catch (e) {
      msg.textContent = "초안을 만들지 못했습니다: " + (e.message || e);
    } finally { btn.disabled = false; }
  };
}

function _plBindDraftCreate(content) {
  const create = content.querySelector("#pl-draft-create");
  if (!create) return;
  create.onclick = async () => {
    const d = JSON.parse(JSON.stringify(_plDraft.draft));
    d.name = content.querySelector("#pl-dr-name").value.trim();
    d.domain = content.querySelector("#pl-dr-domain").value;
    content.querySelectorAll(".pl-draft-stage").forEach(li => {
      const s = d.stages[Number(li.dataset.i)];
      s.name = li.querySelector(".pl-dr-sname").value.trim();
      s.roles = Array.from(li.querySelectorAll(".pl-dr-role")).map(x => x.value);
      s.instructions = li.querySelector(".pl-dr-inst").value;
      s.requires_human_approval = li.querySelector(".pl-dr-human").checked;
    });
    const msg = content.querySelector("#pl-draft-create-msg");
    if (!d.name) { msg.textContent = "이름을 적어 주세요."; return; }
    if (d.stages.some(s => !s.name || s.roles.some(r => !r))) { msg.textContent = "모든 단계에 이름과 담당 역할을 정해 주세요."; return; }
    try {
      const r = await api("POST", "/api/pipeline-templates/from-draft", d);
      _plDraft = null;
      _plOpenTemplateId = String(r.id);
      showMsg("global-msg", "파이프라인을 만들었습니다 — 아래에서 설계 점검과 시운전을 마치면 켤 수 있습니다.", "ok");
      refresh();
    } catch (e) { msg.textContent = "만들지 못했습니다: " + (e.message || e); }
  };
}


// ── 업무 안내서(2026-11-29, AI Native 프로세스 혁신 Phase D — `process_guide`) ──
// 파이프라인 설정에서 바로 만든 "누가 무엇을 하나" — 어느 화면이든 data-open-guide="<파이프라인 id>" 버튼이면 연다.
function _guideStepHtml(st) {
  const rows = [];
  rows.push("<b>" + (st.mode === "human" ? "👤 맡는 사람" : "🤖 맡는 AI") + "</b>: " + esc(st.who) + ' <span class="muted">— ' + esc(st.how) + "</span>" +
    (st.due_hours ? " · 기한 " + st.due_hours + "시간" : ""));
  if (st.instructions) rows.push("<b>할 일</b>: " + esc(st.instructions));
  if (st.expected_output) rows.push("<b>나와야 할 것</b>: " + esc(st.expected_output));
  if (st.checks && st.checks.length) rows.push("<b>AI가 스스로 확인하는 것</b>: " + st.checks.map(esc).join(", ") +
    (st.pass_ratio !== null && st.pass_ratio !== undefined ? " (통과 비율 " + Math.round(st.pass_ratio * 100) + "%)" : ""));
  if (st.on_fail) rows.push("<b>미달이면</b>: " + esc(st.on_fail));
  if (st.requires_approval) rows.push("<b>✋ 사람 결재</b>: 이 단계가 끝나면 결재자가 결과를 보고 승인·반려합니다. 반려 사유는 다음 시도에 반영됩니다.");
  if (st.actions && st.actions.length) rows.push("<b>승인되면 자동으로</b>: " + st.actions.map(esc).join(", "));
  if (st.lessons && st.lessons.length) rows.push("<b>지난 실행에서 배운 점(지시문에 들어감)</b><ul>" + st.lessons.map(l => "<li>" + esc(l) + "</li>").join("") + "</ul>");
  if (st.experiment) rows.push('<span class="gate-badge gate-info">비교 실행</span> ' + esc(st.experiment));
  return '<li class="guide-step"><div class="guide-step-head"><b>' + st.seq + ". " + esc(st.name) + "</b>" +
    (st.is_primary ? ' <span class="gate-badge gate-ok">최종 결과물</span>' : "") + "</div>" +
    rows.map(r => '<div class="guide-row">' + r + "</div>").join("") + "</li>";
}
async function openProcessGuide(templateId) {
  let g;
  try { g = await api("GET", "/api/pipeline-templates/" + templateId + "/guide"); }
  catch (e) { showMsg("global-msg", e.message, "error"); return; }
  const me = g.my_part;
  const mine = [];
  if (me.human_steps.length) mine.push("내가 맡는 사람 작업: " + me.human_steps.map(h => h.seq + "단계 “" + esc(h.name) + "”(" + esc(h.why) + ")").join(", ") +
    " — 차례가 오면 인박스에 “👤 내가 할 단계”로 뜹니다.");
  if (me.approval_steps.length) mine.push("내가 요청하면 결재(" + me.approval_steps.map(n => n + "단계").join("·") + ")는 " +
    (me.approver_fallback ? "admin·manager 누구나" : me.approvers.map(esc).join(" → ")) + "에게 갑니다." +
    (g.auto_approve_low_risk ? " 위험이 낮다고 판단되면 자동 승인될 수 있습니다." : ""));
  if (!mine.length) mine.push("이 프로세스에서 내가 따로 맡은 단계는 없습니다 — 요청하면 AI가 처리하고, 결과는 업무 화면과 인박스로 옵니다.");
  const overlay = document.createElement("div");
  overlay.className = "confirm-modal-overlay";
  overlay.innerHTML =
    '<div class="confirm-modal-box guide-box" role="dialog" aria-modal="true" aria-label="업무 안내서">' +
    '<div class="guide-head"><h3 class="u-m-0">업무 안내서 — ' + esc(g.name) + "</h3>" +
    '<button type="button" class="small" data-guide-close aria-label="닫기">닫기</button></div>' +
    (g.description ? '<p class="muted">' + esc(g.description) + "</p>" : "") +
    '<p class="muted guide-meta">책임자 ' + esc(g.owner || "없음") + (g.last_changed_at ? " · 마지막 변경 " + esc(fmtTime(g.last_changed_at)) : "") +
      (g.reviewed_at ? " · 검토 " + esc(fmtTime(g.reviewed_at)) : "") + (g.is_active ? "" : " · 비활성") +
      " · 지금 설정 그대로 만든 안내입니다(설정이 바뀌면 바로 바뀜).</p>" +
    '<div class="guide-mine"><b>내 역할</b><ul>' + mine.map(m => "<li>" + m + "</li>").join("") + "</ul></div>" +
    "<p><b>시작하는 법</b>: “AI에게 일 맡기기”에 할 일을 적거나 업무 화면에서 이 파이프라인으로 실행합니다" +
      (g.auto_starts.length ? " · 자동으로도 시작됩니다: " + g.auto_starts.map(esc).join(", ") : "") +
      (g.baseline_minutes ? " · 예전 방식으로는 한 건에 약 " + g.baseline_minutes + "분 걸리던 일입니다" : "") + ".</p>" +
    '<ol class="guide-steps">' + g.steps.map(_guideStepHtml).join("") + "</ol>" +
    '<p class="muted">중간에 방향이 틀렸으면 업무 화면의 “실행 중단 요청”으로 멈출 수 있습니다.</p></div>';
  document.body.appendChild(overlay);
  const close = () => { overlay.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = e => { if (e.key === "Escape") close(); };
  document.addEventListener("keydown", onKey);
  overlay.querySelector("[data-guide-close]").onclick = close;
  overlay.onclick = ev => { if (ev.target === overlay) close(); };
  overlay.querySelector("[data-guide-close]").focus();
}
document.addEventListener("click", e => {
  const b = e.target.closest && e.target.closest("[data-open-guide]");
  if (!b) return;
  e.preventDefault();
  openProcessGuide(b.dataset.openGuide);
});


// ── 사람 작업 입력 칸 편집기(2026-11-30, 사용성 Phase D) ──
const _HS_TYPES = [["text", "글"], ["number", "숫자"], ["date", "날짜"], ["yesno", "예/아니오"], ["choice", "선택"]];
const _HS_TYPE_KO = Object.fromEntries(_HS_TYPES);
function _hsFieldRowHtml(f) {
  f = f || { label: "", type: "text", required: false, options: [] };
  return '<div class="hs-field-row">' +
    '<input data-hs-f-label value="' + escAttr(f.label || "") + '" placeholder="칸 이름(예: 계약 금액)" aria-label="칸 이름">' +
    '<select data-hs-f-type aria-label="종류">' + _HS_TYPES.map(([v, l]) => '<option value="' + v + '"' + (v === f.type ? " selected" : "") + ">" + l + "</option>").join("") + "</select>" +
    '<label class="inline" style="gap:0.2rem"><input type="checkbox" data-hs-f-req' + (f.required ? " checked" : "") + "> 필수</label>" +
    '<input data-hs-f-opts value="' + escAttr((f.options || []).join(", ")) + '" placeholder="선택지(쉼표로 — 예: 승인, 보류)" aria-label="선택지"' + (f.type === "choice" ? "" : " hidden") + ">" +
    '<button type="button" class="small" data-hs-f-del aria-label="이 칸 지우기" title="이 칸 지우기">✕</button></div>';
}
function _hsRowsToSpec(box) {
  return Array.from(box.querySelectorAll(".hs-field-row")).map(r => {
    const label = r.querySelector("[data-hs-f-label]").value.trim();
    if (!label) return null;
    const type = r.querySelector("[data-hs-f-type]").value;
    const req = r.querySelector("[data-hs-f-req]").checked;
    const opts = r.querySelector("[data-hs-f-opts]").value.split(",").map(x => x.trim()).filter(Boolean);
    return [label, _HS_TYPE_KO[type]].concat(req ? ["필수"] : (type === "choice" ? [""] : [])).concat(type === "choice" ? [opts.join(", ")] : []).join(" | ");
  }).filter(Boolean).join("\n");
}
function _hsFormProblem(box) {  // 저장 전에 화면에서 바로 알린다(서버도 다시 검사한다)
  const ta = box.querySelector("[data-hs-form-spec]");
  if (!ta || !ta.hidden) return "";  // 글로 편집 중이면 서버가 검사
  const seen = new Set();
  for (const r of box.querySelectorAll(".hs-field-row")) {
    const label = r.querySelector("[data-hs-f-label]").value.trim();
    if (!label) continue;
    if (seen.has(label)) return "입력 칸: 같은 이름 “" + label + "”이 두 번 있습니다";
    seen.add(label);
    if (r.querySelector("[data-hs-f-type]").value === "choice" &&
        r.querySelector("[data-hs-f-opts]").value.split(",").map(x => x.trim()).filter(Boolean).length < 2)
      return "입력 칸: “" + label + "”은 선택지를 2개 이상 적으세요";
  }
  if (seen.size > 10) return "입력 칸은 10개까지입니다";
  return "";
}
function _hsBindFormEditor(box) {
  const rows = box.querySelector("[data-hs-form-rows]"), ta = box.querySelector("[data-hs-form-spec]");
  if (!rows || !ta) return;
  const sync = () => { if (ta.hidden) ta.value = _hsRowsToSpec(box); box.querySelector("[data-hs-form-err]").textContent = ""; };
  rows.addEventListener("input", sync);
  rows.addEventListener("change", ev => {
    const sel = ev.target.closest("[data-hs-f-type]");
    if (sel) sel.closest(".hs-field-row").querySelector("[data-hs-f-opts]").hidden = sel.value !== "choice";
    sync();
  });
  rows.addEventListener("click", ev => {
    const del = ev.target.closest("[data-hs-f-del]");
    if (del) { del.closest(".hs-field-row").remove(); sync(); }
  });
  box.querySelector("[data-hs-form-add]").onclick = () => {
    rows.insertAdjacentHTML("beforeend", _hsFieldRowHtml(null));
    rows.lastElementChild.querySelector("input").focus();
  };
  box.querySelector("[data-hs-form-text-toggle]").onclick = ev => {
    const toText = ta.hidden;
    if (toText) { ta.value = _hsRowsToSpec(box); ta.hidden = false; rows.hidden = true; box.querySelector("[data-hs-form-add]").hidden = true; ev.target.textContent = "칸으로 편집"; }
    else {
      // 글 → 칸: 한 줄씩 나눠 칸으로(종류를 모르면 글)
      const ko = Object.fromEntries(_HS_TYPES.map(([v, l]) => [l, v]));
      rows.innerHTML = ta.value.split("\n").map(l => l.trim()).filter(Boolean).map(l => {
        const [label, type, req, opts] = l.split("|").map(x => (x || "").trim());
        return _hsFieldRowHtml({ label, type: ko[type] || "text", required: req === "필수", options: (opts || "").split(",").map(x => x.trim()).filter(Boolean) });
      }).join("");
      ta.hidden = true; rows.hidden = false; box.querySelector("[data-hs-form-add]").hidden = false; ev.target.textContent = "글로 편집";
    }
  };
}
