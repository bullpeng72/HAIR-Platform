/* global AUTONOMY_LABELS, ME, _pmDur, _pmPct, _pmTemplateId:writable, _postmortemFormHtml, agentChangeButtonsHtml */
/* global answerCardHtml, api, apiUpload, approvalDecisionCardHtml, bindAgentChangeButtons, bindDecisionCards */
/* global bindPersonnelButtons, briefConfirmButton, confirmModal, esc, escAttr, fmtTime, helpBox, label */
/* global newBriefCardHtml, openDeepLink, openTaskWorkspace, personnelConfirmButtonsHtml, probationErrorsHtml, qs */
/* global refresh, selectTab, showMsg, table, taskChangesButton, textInputModal, withBusy */
/* exported INBOX_LABELS, bindResumeRunButtons, inboxBundles, inboxItemDetail, openMyNotifyDialog, renderInbox */
/* exported runFeedbackHtml */
/* ---------- 통합 인박스(Phase 5, 사용자 요청 2026-09-28) ---------- */

// 항목 종류 이름(2026-12-07 — 홈의 "지금 내가 할 일"도 같은 이름을 쓴다)
const INBOX_LABELS = {
    approval_pending: "결재 대기",
    execution_failed: "AI 에이전트 실행 실패",
    pipeline_failed: "파이프라인 실행 실패",
    low_gate_score: "품질 점검 미달 경고",
    completed: "✅ 완료됨",
    assigned_to_me: "📌 새로 맡은 일",
    brief_new: "📥 새 업무 요청",
    answer_needed: "❓ AI의 질문에 답하기",
    returned: "↩ 돌아온 요청",
    pipeline_completed: "✅ 파이프라인 완료",
    pipeline_waiting: "⏸ 파이프라인 결재 대기",
    due_soon: "⏰ 기한",
    process_attention: "🧭 내가 맡은 프로세스",
    human_step: "👤 내가 할 단계",
    human_step_escalated: "⏰ 기한 지난 사람 작업",
    experiment_ready: "🧪 비교 실행 판정",
    process_weekly: "📊 이번 주 프로세스 요약",
    guide_changed: "📘 업무 안내서 바뀜",
    run_deadline_risk: "⏳ 기한 안에 못 끝날 수 있음",
    feedback_pending: "🗳 결과 평가를 기다리는 실행",
    agent_change_worse: "📉 바꾼 뒤 나빠진 에이전트",
    schedule_quality_drift: "📉 평소보다 확인할 점이 늘어난 정기 실행",
    helper_share_request: "🤝 함께 쓰자는 도우미",
    agent_change_request: "🔐 에이전트 변경 확인",
    personnel_confirm: "🪪 확인할 인사 발령",
    personnel_failed: "⚠️ 적용하지 못한 인사 발령",
    head_without_role: "🪪 결재 권한이 없는 부서장",
    retired_account: "🔒 퇴사했는데 켜져 있는 계정",
    agent_without_owner: "🤖 책임자가 없어진 에이전트",
    agent_owner_unassigned: "🤖 책임자를 정하지 않은 에이전트",
    agent_security_unchecked: "🛡 보안 점검을 하지 않은 에이전트",
    agent_halt_reason_needed: "⛔ 멈춘 이유를 적어 주세요",
    agent_level_lowered_by_other: "⬇ 다른 사람이 등급을 내렸습니다",
    result_confirm: "✅ 결과가 나왔습니다 — 확인해 주세요",
    change_requested: "↩ 고쳐 달라는 요청",
    knowledge_review_due: "📚 검토할 때가 된 지식 문서",
    knowledge_candidates: "💡 지식으로 남길 만한 결과",
    value_card_empty: "🧾 가치 가설 카드가 비었습니다",
    agent_requalification_failed: "📉 재인증 미달 — 자동 강등",
    agent_probation_error: "🧪 수습 중 반려 — 원인을 적어 주세요",
    agent_retirement_review: "🪦 퇴역 심사 대상",
    knowledge_tier_promotion_due: "📗 지식 티어 승급 검토",
    agent_level_pending_confirm: "🔐 고위험 에이전트 등급 상향 확인",
    agent_level_pending_second_sign: "✍️ 다른 관리자의 서명이 필요한 등급 상향",
    agent_security_downgraded: "🛑 보안 테스트 실패 — '초안만'으로 자동 강등",
    agent_halted_handover: "🔁 멈춘 에이전트의 일을 넘겨받으세요",
    incident_step_due: "🚨 사고 대응 — 다음 단계를 맡으세요",
    inbound_human_handoff: "☎️ 고객이 사람과 통화를 요청함",
    agent_cross_check_overdue: "🔁 24시간 내 재확인되지 않은 조치",
    incident_postmortem_missing: "📝 포스트모템이 없는 킬스위치",
    decision_objection: "🙋 자동화된 결정에 대한 거부·설명 요구",
    agents_sign: "✍️ 에이전트 — 서명할 것",
    agents_stopped: "⛔ 에이전트 — 멈추거나 내려간 것",
    agents_watch: "👀 에이전트 — 살펴볼 것",
};

// 에이전트 카드 14종을 세 묶음으로(2026-12-19, 부합도 개선 2-4) — 묶음은 그 안에서 가장 급한 카드 자리에 한 번 나온다.
function inboxBundles(items) {
  const at = {}, out = [];
  items.forEach(i => {
    if (!i.agent_group) { out.push(i); return; }
    const type = "agents_" + i.agent_group;
    if (!at[type]) { at[type] = { type, section: i.section, items: [] }; out.push(at[type]); }
    at[type].items.push(i);
  });
  // 묶음끼리는 늘 멈춘 것 → 서명할 것 → 살펴볼 것 순서(책임자 카드가 먼저 떠 멈춘 에이전트를 가렸다)
  const slots = out.map((x, n) => x.items ? n : -1).filter(n => n >= 0);
  ["agents_stopped", "agents_sign", "agents_watch"].filter(k => at[k]).forEach((k, n) => { out[slots[n]] = at[k]; });
  out.filter(b => b.items).forEach(b => {
    const names = b.items.map(i => i.agent_id ? (i.name || i.agent_name || i.role_name) : "책임자 정하기").filter((v, n, a) => v && a.indexOf(v) === n);
    b.title = names.slice(0, 2).join(", ") + (names.length > 2 ? " 외 " + (names.length - 2) : "");
  });
  return out;
}

// 항목 한 줄 설명(홈 "지금 내가 할 일"용) — 무엇에 관한 일인지 이름만.
function inboxItemDetail(item) {
  const parts = [item.brief_title, item.title, item.task_role_name || item.role_name, item.resource_name, item.template_name, item.stage_name,
    item.human_step && item.human_step.stage_name];
  return parts.filter(Boolean).filter((v, i, a) => a.indexOf(v) === i).slice(0, 2).join(" · ");
}

// 서명 요청이 얼마나 기다렸나(ACC-03, 2026-12-19) — 기한은 3영업일, 답이 없으면 지금 등급 그대로다.
function _signWaitHtml(item) {
  // 실측(2026-12-23) — `gate-warn`만으론(`.gate-badge`·`.msg` 없이) 색이 안 붙어 평문으로 묻혔다.
  return item.overdue ? '<div class="msg warn">' + item.waited_days + "영업일째 기다리는 중 — 기한(3영업일)이 지났습니다. 답하기 전까지 지금 등급을 유지합니다.</div>" : "";
}

async function renderInbox(content) {
  const items = await api("GET", "/api/inbox");
  const labelOf = INBOX_LABELS;
  // 결재는 인박스에서 바로 결정한다(2026-12-07, UX P0-1·P0-4) — 결재 화면과 같은 판단 카드. 카드에 필요한 요청자·대기 시간·
  // 내용 유무는 결재 목록에만 있어 한 번 받아 맞춘다.
  let approvalRows = [];
  if (items.some(i => i.type === "approval_pending")) {
    try { approvalRows = await api("GET", qs("/api/approvals", { scope: "inbox" })); } catch (e) { approvalRows = []; }
  }
  const approvalById = {};
  approvalRows.forEach(a => { approvalById[a.id] = a; });
  const cardOf = item => {
    if (item.type === "approval_pending" && approvalById[item.approval_id]) {
      return approvalDecisionCardHtml(approvalById[item.approval_id], { lazyBrief: true });
    }
    if (item.type === "approval_pending") {
      // 사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나
      // 에이전트명이 표시되지 않는 경우도 있어") — "결재 대기 · 배정
      // #12"만 보여줘 뭘 승인하는지 결재 탭을 또 열어야 알 수 있었다.
      // `/api/inbox`가 이제 task_role_name/resource_name도 주므로
      // (`approvals.describe_subject()`) 그대로 보여준다.
      const detail = item.subject_type === "knowledge_submission" && item.resource_name
        ? esc(item.resource_name)
        : item.task_id != null
        ? "#" + item.task_id + " " + esc(item.task_role_name || "") +
          (item.resource_name ? " · " + esc(label(item.resource_type)) + " " + esc(item.resource_name) : "")
        : esc(label(item.subject_type)) + " #" + item.subject_id;
      return '<div class="deliverable-card"><div class="muted">' + labelOf[item.type] + " · " + detail + '</div>' +
        '<button class="small" data-goto-approvals>결재 화면으로 이동</button></div>';
    }
    if (item.type === "execution_failed") {
      return '<div class="deliverable-card"><div class="muted">' + labelOf[item.type] + " · " + esc(item.role_name) + '</div>' +
        '<div>' + esc(item.error || "") + '</div>' +
        '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div>';
    }
    if (item.type === "pipeline_failed") {
      // 파이프라인 실패·서버 재시작 중단(2026-11-25, P2-15·P1-6) — 중단된 실행은 업무에서 "이어서 실행"할 수 있다.
      // 왜 멈췄나 한 줄과 "이어서 실행"(2026-12-18, UX 개선 P1-5) — 예전엔 업무를 열어야 이유와 단추가 보였다.
      return '<div class="deliverable-card"><div class="muted">' + (item.interrupted ? "⏸ 서버 재시작으로 중단됨" : "⚠ " + labelOf[item.type]) +
        " · " + esc(item.template_name || "") + " · " + esc(String(item.stage_seq)) + "단계</div>" +
        (item.brief_title ? "<div><b>" + esc(item.brief_title) + "</b></div>" : "") +
        (item.reason ? "<div>" + esc(item.reason) + "</div>" : "") +
        '<div class="actions">' + (ME.role !== "viewer" ? '<button class="small" data-resume-run="' + item.run_id + '" data-resume-task="' + item.task_id + '">이어서 실행</button>' : "") +
        '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div></div>';
    }
    // 새로 맡은 일·기한(2026-11-28)
    // 파이프라인 완료·결재 대기(2026-11-28)
    if (item.type === "pipeline_waiting" && item.human_step) {  // 사람 작업 단계에서 기다림(2026-11-29)
      const h = item.human_step;
      return '<div class="deliverable-card"><div><span class="gate-badge gate-info">👤 사람 작업 대기</span> · ' + esc(item.template_name || "") + " · " + esc(item.role_name) + "</div>" +
        '<div class="muted">' + esc(h.stage_name || "") + " — " + esc(h.assignee || "맡은 사람") + "님이 결과를 적으면 이어집니다" + (h.due_at ? " · 기한 " + esc(fmtTime(h.due_at)) : "") + "</div>" +
        '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div>';
    }
    if (item.type === "pipeline_completed" || item.type === "pipeline_waiting") {
      const waitNote = item.type === "pipeline_waiting"
        ? '<div class="muted">' + esc(String(item.stage_seq)) + "단계에서 사람 결재를 기다립니다 — " + (item.approver ? esc(item.approver) + " 결재 차례" : "admin·manager 누구나") + "</div>"
        : '<div class="muted">' + esc(fmtTime(item.completed_at)) + "</div>";
      return '<div class="deliverable-card"><div><span class="gate-badge ' + (item.type === "pipeline_completed" ? "gate-ok" : "gate-info") + '">' +
        labelOf[item.type] + "</span> · " + esc(item.template_name || "") + " · " + esc(item.role_name) + "</div>" + waitNote +
        (item.type === "pipeline_completed" && item.run_id ? runFeedbackHtml(item.run_id, null) : "") +  // 쓸 만했나(2026-11-30)
        '<div class="actions"><button class="small" data-goto-task="' + item.task_id + '">업무 열기</button>' + briefConfirmButton(item.confirm_brief_id) + "</div></div>";
    }
    if (item.type === "human_step" || item.type === "human_step_escalated") {  // 사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 Phase B)
      const escalated = item.type === "human_step_escalated";  // 기한이 지나 내게 넘어온 작업(2026-11-29) — 대신 완료하거나 다른 사람에게
      return '<div class="deliverable-card human-step-card' + (escalated ? " human-step-escalated" : "") + '"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.template_name) + " · " + esc(item.stage_name) +
        (escalated ? ' <span class="muted">— ' + esc(item.assignee_name || "맡은 사람") + "님이 맡은 작업이 기한을 넘겨 멈춰 있습니다</span>" : "") +
        (item.due_at ? ' <span class="gate-badge ' + (item.overdue ? "gate-warn" : "gate-info") + '">' + (item.overdue ? "기한 지남 " : "기한 ") + esc(fmtTime(item.due_at)) + "</span>" : "") + "</div>" +
        (item.instructions ? '<p class="human-step-inst">' + esc(item.instructions) + "</p>" : "") +
        (item.input_preview ? '<details><summary class="muted">앞 단계 결과 보기</summary><div class="u-prewrap artifact-preview">' + esc(item.input_preview) + "</div></details>" : "") +
        // 첨부 파일(2026-11-29) — 서명한 문서·현장 사진·견적서. 문서의 글은 다음 AI 단계에 함께 넘어간다
        (item.form && item.form.length ? _hsFormHtml(item.human_step_id, item.form) : "") +  // 입력 칸(2026-11-30)
        '<div class="hs-files" data-hs-files="' + item.human_step_id + '">' + _hsFilesHtml(item.human_step_id, item.files || []) + "</div>" +
        '<textarea class="u-full human-step-output" data-human-step-output="' + item.human_step_id + '" rows="4" placeholder="' +
          (escalated ? "대신 처리했다면 결과를 적으세요 — 다음 단계가 이 글을 받아 이어 갑니다" : "한 일과 결과를 적으세요 — 다음 단계가 이 글을 받아 이어 갑니다") + '"></textarea>' +
        '<div class="actions"><button class="small primary" data-human-step-complete="' + item.human_step_id + '">' + (escalated ? "대신 완료하고 다음 단계로" : "완료하고 다음 단계로") + "</button>" +
        '<span class="pair" data-hs-reassign-box="' + item.human_step_id + '"><button class="small" data-hs-reassign="' + item.human_step_id + '">다른 사람에게 맡기기</button></span>' +
        '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button>' +
        (item.template_id ? '<button class="small" data-open-guide="' + item.template_id + '">업무 안내서</button>' : "") + "</div></div>";
    }
    // 프로세스 알림(2026-11-29 — `process_notices`)
    if (item.type === "experiment_ready") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.template_name) + " · " + esc(item.stage_name) + "의 " + esc(item.field_label) + "</div>" +
        '<p class="pm-exp-verdict pm-exp-' + esc(item.verdict_state) + '">' + esc(item.verdict) + "</p>" +
        '<div class="actions"><button class="small primary" data-open-process="' + item.template_id + '">비교 결과 보고 정하기</button></div></div>';
    }
    if (item.type === "process_weekly") {
      const delta = (cur, prev, fmt) => fmt(cur) + (prev !== null && prev !== undefined ? ' <span class="muted">(전 주 ' + fmt(prev) + ")</span>" : "");
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + '</b> <span class="muted">' + esc(item.week) + " · 지난 7일과 그 전 7일</span></div>" +
        '<div class="pm-wide-sm">' + table(["프로세스", "실행", "한 번에 완료", "완료까지", "쓸 만했나", "결재 대기", "개선 제안", "기한 지난 사람 작업", ""],
          item.processes.map(p => [esc(p.template_name), delta(p.runs, p.runs_prev, String),
            delta(p.first_pass_rate, p.first_pass_rate_prev, _pmPct), delta(p.lead_median_seconds, p.lead_median_seconds_prev, _pmDur),
            _pmPct(p.usable_rate),
            String(p.waiting), String(p.lesson_candidates), p.overdue_human_steps ? '<b>' + p.overdue_human_steps + "</b>" : "0",
            '<button class="small" data-open-process="' + p.template_id + '">열기</button>'])) + "</div>" +
        '<div class="actions"><button class="small" data-notice-ack="weekly" data-notice-key="' + escAttr(item.week) + '">확인(이번 주 숨기기)</button></div></div>';
    }
    if (item.type === "feedback_pending") {  // 아직 답하지 않은 끝난 실행(2026-11-30 — `run_outcomes`)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> " + item.runs.length + '건 <span class="muted">— 최근 7일에 끝난 내 실행. 쓸 만했는지 알려 주시면 프로세스 책임자가 개선에 씁니다.</span></div>' +
        item.runs.map(r => '<div class="fb-pending-row"><span>' + esc(r.template_name) + " · " + esc(r.role_name || "") + ' <span class="muted">' + esc(fmtTime(r.finished_at)) + "</span></span>" +
          runFeedbackHtml(r.run_id, null) + "</div>").join("") + "</div>";
    }
    if (item.type === "run_deadline_risk") {  // 기한 위험(2026-11-30 — `run_deadline`)
      return '<div class="deliverable-card"><div><b>' + (item.overdue ? "⏳ 기한 지남" : labelOf[item.type]) + "</b> · " + esc(item.template_name) + " · " + esc(item.role_name) + "</div>" +
        '<div class="muted">' + esc(item.deadline_kind || "기한") + " " + esc(fmtTime(item.deadline)) +
        (item.expected_finish ? " · 예상 완료 " + esc(fmtTime(item.expected_finish)) + "(이 프로세스 보통 " + _pmDur(item.typical_seconds) + ")" : "") +
        (item.slower_than_usual ? " · 보통보다 오래 걸리는 중" : "") + "</div>" +
        '<div class="actions"><button class="small" data-goto-task="' + item.task_id + '">업무 열기</button>' +
        '<button class="small" data-open-process="' + item.template_id + '">프로세스 보기</button></div></div>';
    }
    if (item.type === "guide_changed") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.template_name) +
        ' <span class="muted">' + esc(fmtTime(item.changed_at)) + (item.change_count > 1 ? " 외 " + (item.change_count - 1) + "건" : "") + "</span></div>" +
        "<ul>" + item.changes.map(c => "<li>" + esc(c) + "</li>").join("") + "</ul>" +
        '<div class="actions"><button class="small primary" data-open-guide="' + item.template_id + '">업무 안내서 보기</button>' +
        '<button class="small" data-notice-ack="guide" data-notice-key="' + item.template_id + '">확인</button></div></div>';
    }
    if (item.type === "value_card_empty") {  // 처음 쓴 파이프라인(VAL-01, 2026-12-19) — 실행은 막지 않고 한 번 알린다
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.template_name) + "</div>" +
        '<p class="muted">처음 쓴 파이프라인입니다. 무엇으로 성과를 보고 언제 그만둘지 적어 두세요. 빈칸: ' + esc(item.missing.join(", ")) + "</p>" +
        '<button class="small" data-go-tab="goals">카드 채우기</button></div>';
    }
    if (item.type === "knowledge_candidates") {  // 2026-12-01, AI Native Phase P — 끝난 좋은 결과를 다음 일에서 다시 쓰게
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + item.count + "건</div>" +
        '<p class="muted">끝난 실행의 마지막 결과입니다. 다른 일에서도 근거로 쓸 만하면 보내세요(admin이면 바로 등록, 아니면 admin 결재).</p>' +
        '<ul class="ab-list">' + item.candidates.map(c => "<li><b>" + esc(c.template_name) + "</b> 실행 #" + c.run_id +
          ' <span class="muted">' + esc((c.excerpt || "").replace(/\s+/g, " ").slice(0, 80)) + "</span> " +
          '<button class="small" data-kc-open-task="' + c.task_id + '">결과 보기</button> ' +
          '<button class="small primary" data-kc-send="' + c.id + '">지식으로 보내기</button> ' +
          '<button class="small" data-kc-dismiss="' + c.id + '">넘기기</button></li>').join("") + "</ul></div>";
    }
    if (item.type === "knowledge_review_due") {  // 2026-12-01, AI Native Phase O — 지난 내용이 AI 답의 근거로 쓰이지 않게
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + item.count + "건</div>" +
        '<ul class="ab-list">' + item.documents.map(d => "<li>" + esc(d.filename) + ' <span class="muted">마지막 검토 ' + esc(d.last_reviewed || "") +
          (d.retention_days ? " · 장기 보존기한 " + d.retention_days + "일 지남" : "") +
          '</span> <button class="small" data-kb-reviewed="' + d.document_id + '">검토함</button></li>').join("") + "</ul>" +
        '<button class="small" data-go-tab="knowledgebase">지식 베이스에서 보기</button></div>';
    }
    if (item.type === "knowledge_tier_promotion_due") {  // 지식 3단 티어 승급 검토(1.3, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + item.count + "건</div>" +
        '<ul class="ab-list">' + item.documents.map(d => "<li>" + esc(d.filename) + ' <span class="muted">' + esc(d.tier_label) + " → " +
          esc({ medium: "중기", long: "장기" }[d.next_tier] || d.next_tier) + "(" + esc(d.due_on || "") + " 기한)</span></li>").join("") + "</ul>" +
        '<button class="small" data-go-tab="knowledgebase">지식 베이스에서 보기</button></div>';
    }
    if (item.type === "agent_requalification_failed") {  // 분기 재인증 미달 — 자동 강등(2.4, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">' + (item.level === "shadow" ? "'관찰만'으로 내렸습니다 · " : "'검토 후 사용'으로 내렸습니다 · ") + esc((item.short || []).join(", ")) + " · " + esc(fmtTime(item.at)) + '</div>' +
        '<button class="small" data-go-tab="agentowners">에이전트 소속·책임자에서 보기</button></div>';
    }
    if (item.type === "agent_retirement_review") {  // 재작업률 기반 퇴역 심사(2.5, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">' + item.quarters.map(q => esc(q.quarter_start) + ": " + Math.round((q.rework_rate || 0) * 100) + "%").join(" → ") + (item.decide ? ' · <span class="gate-warn">세 분기 연속 — 퇴역 여부를 정하세요</span>' : "") + '</div>' +
        '<button class="small" data-go-tab="agentowners">에이전트 소속·책임자에서 보기</button></div>';
    }
    if (item.type === "agent_probation_error") {  // 수습 중 반려 판정(LCY-03, 2026-12-19)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        probationErrorsHtml(item.agent_id, { open_errors: item.errors, resets: item.resets, rethink: item.rethink }, item.can_format) + "</div>";
    }
    if (item.type === "agent_level_pending_confirm") {  // 리스크 등급별 게이트 — 책임자 확인 대기(5.2, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + " → " + esc(item.level) + '</div>' + _signWaitHtml(item) +
        '<button class="small" data-ao-confirm-level="' + item.agent_id + '">확인</button></div>';
    }
    if (item.type === "agent_level_pending_second_sign") {  // 두 번째 서명(ACC-03·EVD-02, 2026-12-17)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + " → " + esc(item.level) + '</div>' +
        '<div class="muted">' + (item.self_recheck
          ? "관리자가 한 명이라 하루를 둔 요청입니다. 어제 적은 근거를 다시 읽고 확인하세요 — " + esc(item.reason || "") + ((item.short || []).length ? " · 모자란 기준: " + esc(item.short.join(", ")) : "")
          : "책임자 본인이 올렸거나, 강한 증거가 모자란데 이유만으로 올린 요청입니다. 근거를 확인하고 서명하세요.") + "</div>" + _signWaitHtml(item) +
        '<button class="small" data-ao-confirm-level="' + item.agent_id + '">서명하고 적용</button></div>';
    }
    if (item.type === "decision_objection") {  // 자동화된 결정 거부·설명 요구(PPL-05, 2026-12-17)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.kind_label) + " · " + esc(item.template_name || "") + '</div>' +
        '<div class="muted">결과물 #' + item.deliverable_id + " · 접수 " + esc(fmtTime(item.created_at)) + " · 기한 " + esc(fmtTime(item.due_at)) +
        (item.overdue ? ' · <span class="gate-warn">기한 지남</span>' : "") + "</div>" +
        (item.reason ? '<div>' + esc(item.reason) + "</div>" : "") +
        '<div class="actions"><button class="small primary" data-objection-answer="' + item.objection_id + '" data-kind="' + esc(item.kind) + '">답변 기록</button></div></div>';
    }
    if (item.type === "incident_step_due") {  // 사고 대응 다섯 단계(LCY-10, 2026-12-17)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + " · " + esc(item.step_label) + '</div>' +
        '<div class="muted">정지 ' + esc(fmtTime(item.halted_at)) + " · 정지 전 30일 동안 승인돼 나간 결과물 " + item.impact + "건" +
        (item.scope_overdue ? ' · <span class="gate-warn">영향 범위 산정 24시간 초과</span>' : "") + "</div>" +
        '<div class="actions"><button class="small" data-incident-step="' + item.halt_audit_id + '" data-step="' + esc(item.step) + '" data-step-label="' + escAttr(item.step_label) + '">' +
        esc(item.step_label) + " 완료 기록</button></div></div>";
    }
    if (item.type === "agent_halted_handover") {  // 대체 담당자(LCY-09, 2026-12-17)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">남은 일 ' + item.open_work + "건 — 당신이 대체 담당자로 지정돼 있습니다. 업무를 열어 사람에게 다시 배정하세요.</div>" +
        '<div class="actions">' + (item.task_ids || []).map(id => '<button class="small" data-goto-task="' + id + '">업무 #' + id + "</button>").join(" ") + "</div></div>";
    }
    if (item.type === "agent_security_downgraded") {  // 보안 테스트 실패 자동 강등(SEC-05, 2026-12-17)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">새어나간 시나리오: ' + esc((item.leaked || []).join(", ")) + " · " + esc(fmtTime(item.created_at)) + '</div>' +
        '<button class="small" data-go-tab="agentowners">에이전트 소속·책임자에서 보기</button></div>';
    }
    if (item.type === "inbound_human_handoff") {  // 메일 고객 문의 — 사람 전환 요청 감지(2.6, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.trigger_name || "") + '</div>' +
        '<div class="muted">' + esc(fmtTime(item.at)) + '</div>' +
        '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div>';
    }
    if (item.type === "agent_cross_check_overdue") {  // 이중 확인 체계(3.2, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + " — " +
        esc(item.action === "agent_halted" ? "긴급정지" : "재인증 강등") + '</div>' +
        '<div class="muted">' + esc(fmtTime(item.at)) + '</div>' +
        '<button class="small" data-cross-check="' + item.agent_id + '" data-cross-check-action="' + item.action + '">재확인</button></div>';
    }
    if (item.type === "incident_postmortem_missing") {  // 사고 대응 프로세스(3.5, 2026-12-16)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">' + esc(fmtTime(item.created_at)) + '</div>' + _postmortemFormHtml(item.agent_id) + '</div>';
    }
    if (item.type === "personnel_confirm" || item.type === "personnel_failed") {  // 인사 발령(2026-12-11)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.kind_label) + " — " + esc(item.target) + ' <span class="muted">' + esc(item.effective_on) + " · " + esc(item.requester || "") + "님</span></div>" +
        '<div class="muted">' + esc([item.summary, item.reason, item.error].filter(Boolean).join(" · ")) + "</div>" +
        (item.type === "personnel_confirm" ? personnelConfirmButtonsHtml(item.order_id) : '<div class="actions"><button class="small" data-po-cancel="' + item.order_id + '">취소</button></div>') + "</div>";
    }
    if (item.type === "head_without_role") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.person) + ' <span class="muted">' + esc(item.unit) + "</span></div>" +
        '<div class="muted">부서장이지만 계정 유형이 매니저가 아니어서 결재가 윗사람에게 갑니다.</div><div class="actions"><button class="small" data-make-manager="' + item.target_user_id + '">매니저로 바꾸기</button></div></div>';
    }
    if (item.type === "result_confirm") {  // 결과 확인(2026-12-11)
      // 결과 미리보기와 두 가지 결정만(2026-12-18, UX 개선 P1-6) — 예전엔 카드 한 장에 단추가 일곱 개였다. "쓸 만했나요"는 확인한 뒤
      // 인박스 알림(feedback_pending)과 업무 화면에서 묻는다.
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.brief_title) + "</div>" +
        (item.preview ? '<p class="muted result-preview">' + esc(item.preview) + "</p>" : "") +
        '<div class="actions">' + briefConfirmButton(item.brief_id, item.run_id) + taskChangesButton(item.task_id) +
        '<button class="small" data-goto-task="' + item.task_id + '">결과 전체 보기</button></div></div>';
    }
    if (item.type === "change_requested") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.role_name) + '</div><p class="u-prewrap">' + esc(item.reason || "") + "</p>" +
        '<div class="actions"><button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div></div>';
    }
    if (item.type === "agent_without_owner") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.agents.slice(0, 5).join(", ")) + (item.agents.length > 5 ? " 외 " + (item.agents.length - 5) + "개" : "") + "</div>" +
        '<div class="actions"><button class="small" data-goto-owners="1">책임자 정하기</button></div></div>';
    }
    if (item.type === "agent_security_unchecked") {  // 배치 전 보안 점검이 없다(SEC-01, 2026-12-20) — 책임자가 있어도 본다
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + item.count + "개 — " + esc(item.agents.join(", ")) + (item.count > item.agents.length ? " 외 " + (item.count - item.agents.length) + "개" : "") + "</div>" +
        '<div class="muted">표준 보안 시나리오(프롬프트 인젝션 등)를 한 번도 돌리지 않았습니다 — 배치 전 점검은 생략하거나 미룰 수 없습니다.</div>' +
        '<div class="actions"><button class="small" data-run-security-bulk="1">' + item.count + '개 한 번에 돌리기(비용 발생)</button>' +
        '<button class="small" data-go-tab="agentowners">에이전트 소속·책임자에서 보기</button></div></div>';
    }
    if (item.type === "agent_owner_unassigned") {  // 처음부터 책임자를 정하지 않은 에이전트(ACC-01, 2026-12-19) — 한 번에 정한다
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + item.ids.length + "개 — " + esc(item.agents.slice(0, 5).join(", ")) + (item.agents.length > 5 ? " 외 " + (item.agents.length - 5) + "개" : "") + "</div>" +
        '<div class="muted">책임자가 없으면 메일 보내기처럼 바깥에 쓰는 일은 늘 사람이 확인합니다.' +
        (item.security_unchecked ? " 보안 점검을 한 번도 하지 않은 에이전트가 " + item.security_unchecked + "개입니다(⚙ 설정 → 테스트)." : "") + "</div>" +
        '<div class="actions"><select id="unowned-owner" aria-label="책임자"><option value="">책임자 고르기</option></select>' +
        '<button class="small" data-assign-unowned="1">모두에게 정하기</button><button class="small" data-goto-owners="1">하나씩 정하기</button></div></div>';
    }
    if (item.type === "agent_halt_reason_needed") {  // 사유 없이 멈춘 에이전트(ACC-04, 2026-12-19)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">' + esc(item.halted_by || "") + "님이 " + esc(fmtTime(item.at)) + "에 멈췄습니다. 무엇이 이상했는지 확인해 남기세요.</div>" +
        '<div class="actions"><button class="small" data-halt-reason="' + item.agent_id + '">이유 적기</button></div></div>';
    }
    if (item.type === "agent_level_lowered_by_other") {  // 책임자가 아닌 사람이 등급을 내렸다(ACC-04, 2026-12-20) — 사후 알림, 막지 않는다
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + '</div>' +
        '<div class="muted">' + esc(item.by || "") + "님이 " + esc(fmtTime(item.at)) + "에 '" + esc(AUTONOMY_LABELS[item.level] || item.level) + "'(으)로 내렸습니다.</div></div>";
    }
    if (item.type === "retired_account") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.person) + "</div>" +
        '<div class="actions"><button class="small" data-account-off="' + item.target_user_id + '">계정 끄기</button></div></div>';
    }
    if (item.type === "agent_change_request") {  // 2026-12-11 — 쓰는 중인 에이전트에 도구·MCP를 붙이는 요청
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.agent_name) + ' <span class="muted">— ' + esc(item.requester || "") + "님</span></div>" +
        '<div class="muted">' + esc(item.summary) + "</div>" + agentChangeButtonsHtml(item.request_id) + "</div>";
    }
    if (item.type === "helper_share_request") {  // 2026-12-01, AI Native Phase N — 구성원이 만든 내 도우미를 함께 쓰자는 요청
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + ' <span class="muted">— ' +
        esc(item.owner_name || "") + "님" + (item.skill ? " · 스킬 " + esc(item.skill) : "") + "</span></div>" +
        '<div class="muted">' + esc(item.summary || "") + "</div>" +
        '<div class="actions"><button class="small" data-promote-helper="' + item.helper_id + '">에이전트로 만들기</button></div></div>';
    }
    if (item.type === "schedule_quality_drift") {  // 2026-12-09, 평가 개선 H9 — 같은 정기 실행의 지난 결과와 견준다
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.name) + "</div>" +
        '<div class="muted">마지막 실행의 확인할 점 ' + item.issues + "개 — 지난 " + item.samples + "번은 보통 " + item.usual + "개. " +
        "모델·자료·외부 시스템이 바뀌지 않았는지 보세요.</div>" +
        (item.new_findings.length ? '<ul class="ab-list">' + item.new_findings.map(t => "<li>" + esc(t) + "</li>").join("") + "</ul>" : "") +
        '<div class="actions"><button class="small" data-open-process="' + item.template_id + '">프로세스 자세히</button></div></div>';
    }
    if (item.type === "agent_change_worse") {  // 2026-12-01, AI Native Phase M — 설정을 바꾼 뒤 결과가 나빠졌다
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.role_name) + " — " + esc(item.kind_label) +
        ' 변경 <span class="muted">' + esc(fmtTime(item.created_at)) + "</span></div>" +
        '<div class="muted">' + esc(item.note || "") + (item.summary ? " · " + esc(item.summary) : "") + "</div>" +
        '<div class="actions"><button class="small" data-revert-change="/api/agent-changes/' + item.change_id + '/revert">되돌리기</button>' +
        '<button class="small" data-open-agent-from-inbox="' + item.agent_id + '">설정·변경 기록 보기</button></div></div>';
    }
    if (item.type === "process_attention") {  // 프로세스 책임자(2026-11-29, AI Native 프로세스 혁신 Phase A)
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.template_name) +
        (item.review_due ? ' <span class="gate-badge gate-warn">검토할 때 — 마지막 검토 뒤 실행 ' + item.runs_since_review + "건</span>" : "") + "</div>" +
        (item.signals.length ? '<ul class="ab-list">' + item.signals.map(t => "<li>" + esc(t) + "</li>").join("") + "</ul>" : "") +
        (item.lesson_candidates ? '<div class="muted">적용을 기다리는 개선 제안 ' + item.lesson_candidates + "건</div>" : "") +
        '<button class="small" data-open-process="' + item.template_id + '">프로세스 자세히</button></div>';
    }
    if (item.type === "brief_new") return newBriefCardHtml(item);  // 구성원이 올린 새 요청(2026-12-10)
    if (item.type === "answer_needed") {
      return answerCardHtml({ approval_id: item.approval_id, questions: item.questions, title: (item.template_name || "") + " · " + (item.role_name || "") });
    }
    if (item.type === "returned") {
      const what = { brief: "업무 요청을 돌려받았습니다", approval: "결재가 반려됐습니다", assignment: "맡은 사람이 일을 돌려줬습니다" }[item.kind] || labelOf[item.type];
      return '<div class="deliverable-card"><div><span class="gate-badge gate-warn">↩ ' + what + "</span> · " + esc(item.title || "") + "</div>" +
        "<p>사유: " + esc(item.reason || "(적지 않음)") + '</p><div class="muted">' + esc(fmtTime(item.at)) + "</div>" +
        (item.task_id ? '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button>' : item.kind === "brief" ? '<button class="small" data-go-tab="briefs">내 요청 보기</button>' : "") + "</div>";
    }
    if (item.type === "due_soon") {
      return '<div class="deliverable-card"><div><span class="gate-badge ' + (item.overdue ? "gate-warn" : "gate-info") + '">' +
        (item.overdue ? "⏰ 기한 지남" : "⏰ 기한 임박") + "</span> · " + esc(item.role_name) + " · " + esc(item.due_date) + "</div>" +
        '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div>';
    }
    if (item.type === "assigned_to_me") {
      return '<div class="deliverable-card"><div><b>' + labelOf[item.type] + "</b> · " + esc(item.role_name) +
        (item.due_date ? ' <span class="muted">기한 ' + esc(item.due_date) + "</span>" : "") + "</div>" +
        '<div class="muted">' + esc(fmtTime(item.assigned_at)) + " 배정</div>" +
        '<div class="actions"><button class="small" data-goto-task="' + item.task_id + '">업무 열기</button>' +
        (item.assignment_id ? '<button class="small" data-assignment-decline="' + item.assignment_id + '">맡기 어렵습니다</button>' : "") + "</div></div>";
    }
    if (item.type === "completed") {
      // 사용자 요청(2026-11-12) — 결재가 필요 없는 성공 완료도 요청한
      // 사람이 알 수 있게 한다(지금까지 조용히 묻혔음, 위 inbox.py
      // docstring 참고). 다른 경고성 카드와 톤이 다르다는 걸 보여주려고
      // gate-ok 배지를 쓴다(나머지는 muted 텍스트뿐).
      return '<div class="deliverable-card"><div><span class="gate-badge gate-ok">' + labelOf[item.type] + '</span> · ' + esc(item.role_name) + '</div>' +
        '<div class="muted">' + esc(fmtTime(item.completed_at)) + '</div>' +
        '<div class="actions"><button class="small" data-goto-task="' + item.task_id + '">업무 열기</button>' + briefConfirmButton(item.confirm_brief_id) + "</div></div>";
    }
    return '<div class="deliverable-card"><div class="muted">' + labelOf[item.type] + " · " + esc(item.role_name) + '</div>' +
      '<button class="small" data-goto-task="' + item.task_id + '">업무 열기</button></div>';
  };
  // 구역·걸러 보기·확인(2026-11-30, 사용성 Phase B) — 서버가 붙인 구역(section)·순서(priority)대로. 할 일이 알림에 묻히지 않게.
  const SECTION_LABEL = { act: "지금 내가 할 일", wait: "기다리는 중", info: "알림·요약" };
  const counts = { act: 0, wait: 0, info: 0 };
  items.forEach(i => { counts[i.section || "info"] = (counts[i.section || "info"] || 0) + 1; });
  let filter = "all";
  try { filter = localStorage.getItem("hair.inbox.filter") || "all"; } catch (e) { /* 저장 못 하면 전체 */ }
  if (filter !== "all" && !counts[filter]) filter = "all";
  const wrap = item => '<div class="inbox-item" data-inbox-section="' + (item.section || "info") + '">' + cardOf(item) +
    (item.dismissable ? '<button type="button" class="small inbox-dismiss" data-inbox-dismiss="' + escAttr(item.key) + '" title="이 알림을 숨깁니다 — 상태가 바뀌면 다시 뜹니다">확인 · 숨기기</button>' : "") + "</div>";
  // 같은 에이전트의 알림은 카드 하나로(2026-12-19) — 안의 버튼은 그대로
  const bundleHtml = b => {
    const by = new Map();
    b.items.forEach((i, n) => { const k = i.agent_id ? "a" + i.agent_id : "x" + n; by.set(k, (by.get(k) || []).concat([i])); });
    return '<div class="inbox-agents" data-agent-group="' + b.type + '"><h4>' + labelOf[b.type] + ' <span class="muted">' + by.size + "</span></h4>" +
      Array.from(by.values()).map(list => list.length === 1 ? wrap(list[0])
        : '<div class="deliverable-card agent-bundle" data-agent-bundle="' + list[0].agent_id + '"><b>' + esc(list[0].name || list[0].agent_name || list[0].role_name) + '</b> <span class="muted">알림 ' + list.length + "건</span>" +
          list.map(wrap).join("") + "</div>").join("") + "</div>";
  };
  const cards = ["act", "wait", "info"].filter(sec => counts[sec]).map(sec =>
    '<div class="inbox-section" data-section="' + sec + '"' + (filter !== "all" && filter !== sec ? " hidden" : "") + '><h3 class="inbox-section-title">' +
    SECTION_LABEL[sec] + ' <span class="muted">' + counts[sec] + "</span></h3>" +
    (sec === "act" ? '<p class="muted">홈의 "지금 내가 할 일"과 같은 목록입니다 — 여기서는 카드에서 바로 처리합니다.</p>' : "") + inboxBundles(items.filter(i => (i.section || "info") === sec)).map(x => x.items ? bundleHtml(x) : wrap(x)).join("") + "</div>").join("");
  const chips = items.length ? '<div class="inbox-chips" role="group" aria-label="인박스 걸러 보기">' +
    [["all", "전체", items.length], ["act", "지금 내가 할 일", counts.act], ["wait", "기다리는 중", counts.wait], ["info", "알림·요약", counts.info]]
      .map(([k, l, n]) => '<button type="button" class="small' + (filter === k ? " active" : "") + '" data-inbox-filter="' + k + '" aria-pressed="' + (filter === k) + '"' +
        (n || k === "all" ? "" : " disabled") + ">" + l + " " + n + "</button>").join("") + "</div>" : "";

  content.innerHTML =
    '<section class="card"><div class="inline" style="justify-content:space-between;flex-wrap:wrap"><h2>내게 필요한 조치</h2>' +
    // 개인 알림(2026-11-30) — 앱을 열지 않아도 내 일이 메일로
    '<button class="small" id="my-notify-open">📧 메일로도 받기</button></div>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>내가 확인하거나 처리할 일을 세 구역으로 모읍니다: <b>지금 내가 할 일</b> · <b>기다리는 중</b> · <b>알림·요약</b>. 위의 걸러 보기로 한 구역만 볼 수 있습니다.</li>' +
      '<li>지금 내가 할 일: 결재 대기, 새 업무 요청, <b>내가 맡긴 일의 결과 확인</b>, <b>고쳐 달라는 요청</b>, 내가 할 사람 작업, 새로 맡은 일(최근 3일), 기한이 지났거나 다가온 내 일, 실패한 AI 실행·파이프라인, 품질 점검 미달 결과물.</li>' +
      '<li>운영자(admin·manager)에게는 검토할 때가 된 지식 문서, 지식으로 남길 만한 결과, 함께 쓰자는 도우미, 바꾼 뒤 나빠진 에이전트 설정도 뜹니다.</li>' +
      '<li>기다리는 중: 사람 결재·사람 작업에서 멈춘 내 실행(⏸, 누구 차례인지). 알림·요약: 끝난 실행(✅, 최근 24시간)·결과 평가 대기·주간 요약 등. 알림성 카드는 "확인 · 숨기기"로 숨깁니다.</li>' +
      '<li>브라우저 알림을 허용하면 다른 탭에 있어도 새 항목을 데스크톱 알림으로 받습니다(약 20초마다 확인).</li>' +
      '<li>버튼이 있는 카드는 여기서 바로 처리합니다 — 결재는 결재 판단 카드로 이 자리에서 승인·반려하고, 사람 작업 단계는 결과를 적어 완료합니다. 버튼이 없으면 카드의 링크로 원래 화면(맡은 일 등)을 엽니다.</li>' +
      '</ul>'
    ) +
    chips +
    (items.length ? cards : '<p class="muted">지금 조치가 필요한 항목이 없습니다 — 아직 업무를 만들어본 적이 없다면 헤더의 "❓ 도움말"에서 가장 빠른 시작 방법을 확인하세요.</p>') +
    '</section>';

  content.querySelectorAll("[data-goto-approvals]").forEach(btn => {
    btn.onclick = () => selectTab("approvals");
  });
  if (approvalRows.length) bindDecisionCards(content, approvalRows, () => refresh(), { autoBriefs: 0 });
  content.querySelectorAll("[data-human-step-complete]").forEach(btn => {  // 사람 작업 단계 완료(2026-11-29)
    btn.onclick = async () => {
      const id = btn.dataset.humanStepComplete;
      const text = content.querySelector('[data-human-step-output="' + id + '"]').value.trim();
      const hasFiles = !!content.querySelector('[data-hs-files="' + id + '"] [data-hs-file-del]');
      const formBox = content.querySelector('[data-hs-form="' + id + '"]');
      const values = formBox ? _hsFormValues(formBox) : {};
      if (!text && !hasFiles && !formBox) { showMsg("global-msg", "결과를 적거나 파일을 올려 주세요.", "error"); return; }
      if (formBox) formBox.querySelectorAll(".hs-field-err").forEach(e => { e.textContent = ""; });
      btn.disabled = true;
      try {
        await api("POST", "/api/human-steps/" + id + "/complete", { output: text, values });
        showMsg("global-msg", "완료했습니다 — 다음 단계가 이어서 진행됩니다.", "ok");
        refresh();
      } catch (e) {
        btn.disabled = false;
        if (formBox && e.detail && e.detail.fields) Object.entries(e.detail.fields).forEach(([k, why]) => {
          const slot = formBox.querySelector('[data-hs-err="' + k + '"]');
          if (slot) slot.textContent = why;
        });
        showMsg("global-msg", e.message, "error");
      }
    };
  });
  content.querySelectorAll("[data-hs-files]").forEach(box => _hsBindFiles(box, box.dataset.hsFiles));
  content.querySelectorAll("[data-inbox-filter]").forEach(b => b.onclick = () => {
    const f = b.dataset.inboxFilter;
    try { localStorage.setItem("hair.inbox.filter", f); } catch (e) { /* 이번에만 */ }
    content.querySelectorAll(".inbox-section").forEach(sec => { sec.hidden = f !== "all" && sec.dataset.section !== f; });
    content.querySelectorAll("[data-inbox-filter]").forEach(x => { x.classList.toggle("active", x === b); x.setAttribute("aria-pressed", String(x === b)); });
  });
  content.querySelectorAll("[data-inbox-dismiss]").forEach(b => b.onclick = async () => {
    try {
      await api("POST", "/api/inbox/dismiss", { key: b.dataset.inboxDismiss });
      const box = b.closest(".inbox-item");
      if (box) box.remove();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  const notifyBtn = content.querySelector("#my-notify-open");
  if (notifyBtn) notifyBtn.onclick = openMyNotifyDialog;
  content.querySelectorAll("[data-notice-ack]").forEach(btn => {  // 프로세스 알림 확인(2026-11-29)
    btn.onclick = async () => {
      try { await api("POST", "/api/process-notices/ack", { kind: btn.dataset.noticeAck, key: btn.dataset.noticeKey }); refresh(); }
      catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-hs-reassign]").forEach(btn => {  // 다른 사람에게 맡기기(2026-11-29, 기한 지남·넘김)
    btn.onclick = async () => {
      const id = btn.dataset.hsReassign;
      const box = content.querySelector('[data-hs-reassign-box="' + id + '"]');
      const users = await api("GET", "/api/users/names").catch(() => []);
      box.innerHTML = '<select data-hs-to="' + id + '" aria-label="맡길 사람"><option value="">맡길 사람</option>' +
        users.filter(u => u.role !== "viewer" && u.id !== ME.id).map(u => '<option value="' + u.id + '">' + esc(u.username) + "</option>").join("") +
        '</select><button class="small" data-hs-reassign-ok="' + id + '">맡기기</button>';
      box.querySelector("[data-hs-reassign-ok]").onclick = async () => {
        const to = box.querySelector("[data-hs-to]").value;
        if (!to) { showMsg("global-msg", "맡길 사람을 고르세요.", "error"); return; }
        try {
          await api("POST", "/api/human-steps/" + id + "/reassign", { user_id: Number(to) });
          showMsg("global-msg", "맡겼습니다 — 그 사람의 인박스에 뜨고 기한을 새로 잡았습니다.", "ok");
          refresh();
        } catch (e) { showMsg("global-msg", e.message, "error"); }
      };
    };
  });
  bindAgentChangeButtons(content);
  bindPersonnelButtons(content);
  content.querySelectorAll("[data-goto-owners]").forEach(b => { b.onclick = () => selectTab("agentowners"); });
  const ownerPick = content.querySelector("#unowned-owner");
  if (ownerPick) {
    api("GET", "/api/users/names").then(names => {
      ownerPick.innerHTML += names.filter(u => u.role !== "viewer").map(u => '<option value="' + u.id + '">' + esc(u.username) + (u.id === ME.id ? " (나)" : "") + "</option>").join("");
    }).catch(e => showMsg("global-msg", e.message, "error"));
  }
  content.querySelectorAll("[data-assign-unowned]").forEach(b => {
    b.onclick = async () => {
      if (!ownerPick.value) { showMsg("global-msg", "책임자를 먼저 고르세요.", "error"); return; }
      try {
        const r = await api("POST", "/api/agent-owners/assign-unowned", { owner_user_id: Number(ownerPick.value) });
        showMsg("global-msg", "에이전트 " + r.assigned + "개의 책임자를 정했습니다. 부서마다 나누려면 '에이전트 소속·책임자'에서 바꾸세요.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-run-security-bulk]").forEach(b => {
    b.onclick = async () => {
      if (!(await confirmModal("표준 보안 시나리오(프롬프트 인젝션 등 __SECURITY_CASE_COUNT__건)를 이 에이전트들에 추가하고 바로 돌립니다 — 에이전트마다 실제 모델을 " +
        "호출하므로 비용이 들고, 개수가 많으면 시간이 걸립니다. 계속할까요?", { okText: "돌리기" }))) return;
      try {
        const r = await api("POST", "/api/agent-pool/security-check/bulk", {});
        showMsg("global-msg", "에이전트 " + r.started.length + "개의 보안 점검을 시작했습니다" +
          (r.skipped.length ? " (" + r.skipped.length + "개는 건너뜀 — 이미 도는 테스트가 있거나 보관됨)" : "") +
          ". 결과는 잠시 뒤 각 에이전트의 ⚙ 설정 → 테스트에서 봅니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-halt-reason]").forEach(b => {
    b.onclick = async () => {
      const reason = await textInputModal({ title: "멈춘 이유", label: "무엇이 이상했는지 — 활동 기록에 남습니다", okText: "남기기", rows: 3 });
      if (!reason) return;
      try {
        await api("POST", "/api/agent-pool/" + b.dataset.haltReason + "/halt-reason", { reason });
        showMsg("global-msg", "이유를 남겼습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-promote-helper]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 도우미로 에이전트를 만듭니다(온보딩 승인 대기로 시작 — AI 에이전트 관리에서 승인하면 모두가 씁니다). 계속할까요?"))) return;
      try {
        await api("POST", "/api/helpers/" + btn.dataset.promoteHelper + "/promote");
        showMsg("global-msg", "에이전트를 만들었습니다 — AI 에이전트 관리에서 온보딩 승인하면 모두가 쓸 수 있습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-open-agent-from-inbox]").forEach(btn => {  // 2026-12-01 — 에이전트 관리에서 그 설정 창을 연다
    btn.onclick = async () => {
      if ((await selectTab("agentpool")) === false) return;
      const open = document.querySelector('#content [data-open-agent-settings="' + btn.dataset.openAgentFromInbox + '"]');
      if (open) open.click();
    };
  });
  content.querySelectorAll("[data-open-process]").forEach(btn => {  // 내가 맡은 프로세스(2026-11-29)
    btn.onclick = () => { _pmTemplateId = Number(btn.dataset.openProcess); selectTab("processmetrics"); };
  });
  content.querySelectorAll("[data-goto-task]").forEach(btn => {
    btn.onclick = () => openTaskWorkspace(Number(btn.dataset.gotoTask));
  });
  bindResumeRunButtons(content);
}

// 실패한 파이프라인 이어서 실행(2026-12-18, UX 개선 P1-5) — 인박스·홈 카드에서 바로. 끝나면 그 업무 화면으로 가 진행을 보여 준다.
function bindResumeRunButtons(root) {
  root.querySelectorAll("[data-resume-run]").forEach(btn => {
    btn.onclick = async () => {
      try {
        await withBusy(btn, "다시 시작하는 중…", () => api("POST", "/api/pipeline-runs/" + btn.dataset.resumeRun + "/resume"));
        showMsg("global-msg", "이어서 실행합니다 — 진행은 업무 화면에서 볼 수 있습니다.", "ok");
        openTaskWorkspace(Number(btn.dataset.resumeTask));
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}



// ── 사람 작업 첨부 파일(2026-11-29) — 올리고 지우면 이 목록만 다시 그린다(적던 결과 글이 지워지지 않게) ──
const _HS_ACCEPT = ".pdf,.docx,.xlsx,.pptx,.csv,.txt,.md,.html,.htm,.png,.jpg,.jpeg,.gif,.webp";
function _hsFilesHtml(id, files) {
  const kb = n => Math.max(1, Math.round(n / 1024)) + "KB";
  return (files.length ? '<ul class="hs-file-list">' + files.map(f => '<li><a href="/api/human-step-files/' + f.id + '">📎 ' + esc(f.filename) + "</a> " +
      '<span class="muted">' + kb(f.size) + (f.has_text ? " · 글을 다음 단계에 넘김" : " · 이름만 넘김") + "</span> " +
      '<button type="button" class="small" data-hs-file-del="' + f.id + '" aria-label="' + escAttr(f.filename) + ' 지우기">지우기</button></li>').join("") + "</ul>" : "") +
    (files.length < 5 ? '<label class="file-pick small hs-file-pick">파일 올리기 <input type="file" data-hs-file-input="' + id + '" accept="' + _HS_ACCEPT + '"></label>' +
      ' <span class="muted">문서·사진, 5개·각 10MB까지</span>' : '<span class="muted">파일은 5개까지입니다.</span>');
}
function _hsBindFiles(box, id) {
  const redraw = async () => {
    try { const t = await api("GET", "/api/human-steps/" + id); box.innerHTML = _hsFilesHtml(id, t.files || []); _hsBindFiles(box, id); }
    catch (e) { showMsg("global-msg", e.message, "error"); }
  };
  const input = box.querySelector("[data-hs-file-input]");
  if (input) input.onchange = async () => {
    if (!input.files.length) return;
    const fd = new FormData();
    fd.append("file", input.files[0]);
    try { await apiUpload("/api/human-steps/" + id + "/files", fd); redraw(); }
    catch (e) { input.value = ""; showMsg("global-msg", e.message, "error"); }
  };
  box.querySelectorAll("[data-hs-file-del]").forEach(b => b.onclick = async () => {
    try { await api("DELETE", "/api/human-step-files/" + b.dataset.hsFileDel); redraw(); }
    catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}


// ── 개인 알림 설정(2026-11-30 — `personal_notify`) ──
async function openMyNotifyDialog() {
  let p;
  try { p = await api("GET", "/api/me/notifications"); } catch (e) { showMsg("global-msg", e.message, "error"); return; }
  const modeLabel = { instant: "바로 — 새 일이 생기면(한 통에 모아)", daily: "하루 한 번 — 아침 8시 이후 남은 일 요약", off: "받지 않음" };
  const overlay = document.createElement("div");
  overlay.className = "confirm-modal-overlay";
  overlay.innerHTML =
    '<form class="confirm-modal-box" id="my-notify-form" style="max-width:520px" aria-label="메일로도 받기">' +
    '<h3 class="u-mt-0">메일로도 받기</h3>' +
    '<p class="u-mt-0 muted">HAIR를 열지 않아도 내 인박스에 생긴 일을 메일로 받습니다. 메일에는 제목(프로세스·단계·할 일 이름)만 들어가고 결과물 내용은 들어가지 않습니다.</p>' +
    (p.smtp_configured ? "" : '<p class="msg error">이 서버는 메일 발송(SMTP)이 설정되지 않아 지금은 보내지 않습니다 — 관리자에게 알려 주세요(저장은 됩니다).</p>') +
    '<label class="u-block">내 메일 주소<br><input class="u-full" type="email" id="mn-email" value="' + escAttr(p.email) + '" autocomplete="email"></label>' +
    '<fieldset class="u-mt-06"><legend>받는 방식</legend>' + p.modes.map(m =>
      '<label class="u-block"><input type="radio" name="mn-mode" value="' + m + '"' + (m === p.mode ? " checked" : "") + "> " + esc(modeLabel[m] || m) + "</label>").join("") + "</fieldset>" +
    '<fieldset class="u-mt-06"><legend>받을 일</legend>' + Object.entries(p.available).map(([k, label]) =>
      '<label class="u-block"><input type="checkbox" class="mn-cat" value="' + k + '"' + (p.categories.includes(k) ? " checked" : "") + "> " + esc(label) + "</label>").join("") + "</fieldset>" +
    (p.last_error ? '<p class="msg error">마지막 발송 실패: ' + esc(p.last_error) + "</p>" : p.last_sent_at ? '<p class="muted">마지막으로 보낸 때: ' + esc(fmtTime(p.last_sent_at)) + "</p>" : "") +
    '<p class="msg" id="mn-msg" hidden></p>' +
    '<div class="confirm-modal-actions"><button type="button" class="small" data-mn-test' + (p.email && p.smtp_configured ? "" : " disabled") + '>시험 메일</button>' +
    '<button type="button" class="small" data-mn-cancel>닫기</button><button type="submit" class="small primary">저장</button></div></form>';
  document.body.appendChild(overlay);
  const close = () => overlay.remove();
  const msg = (t, ok) => { const m = overlay.querySelector("#mn-msg"); m.hidden = false; m.className = "msg " + (ok ? "ok" : "error"); m.textContent = t; };
  overlay.querySelector("[data-mn-cancel]").onclick = close;
  overlay.onclick = ev => { if (ev.target === overlay) close(); };
  overlay.querySelector("[data-mn-test]").onclick = async () => {
    try { await api("POST", "/api/me/notifications/test"); msg("시험 메일을 보냈습니다 — 받은편지함을 확인하세요.", true); } catch (e) { msg(e.message, false); }
  };
  overlay.querySelector("#my-notify-form").onsubmit = async ev => {
    ev.preventDefault();
    const mode = (overlay.querySelector('input[name="mn-mode"]:checked') || {}).value || "off";
    try {
      await api("PUT", "/api/me/notifications", { email: overlay.querySelector("#mn-email").value.trim(), mode,
        categories: Array.from(overlay.querySelectorAll(".mn-cat:checked")).map(c => c.value) });
      close();
      showMsg("global-msg", mode === "off" ? "메일 알림을 껐습니다." : "저장했습니다 — 지금 있는 일은 빼고, 앞으로 생기는 일부터 메일로 보냅니다.", "ok");
    } catch (e) { msg(e.message, false); }
  };
  overlay.querySelector("#mn-email").focus();
}


// ── 결과가 쓸 만했나(2026-11-30 — `run_outcomes`) — 실행 카드·인박스 "실행 완료" 카드. 고쳐 씀·못 씀이면 이유를 적을 수 있다 ──
const RUN_FB_LABEL = { as_is: "👍 그대로 씀", edited: "✏️ 고쳐 씀", unused: "👎 못 씀" };
function runFeedbackHtml(runId, mine) {
  return '<div class="run-fb" data-run-fb-box="' + runId + '"><span class="muted">이 결과 쓸 만했나요?</span> ' +
    Object.entries(RUN_FB_LABEL).map(([v, l]) => '<button type="button" class="small" data-run-fb="' + runId +
      '" data-verdict="' + v + '" aria-pressed="' + (mine === v) + '">' + l + "</button>").join("") + "</div>" +
    // 아낀 시간 재배치(2.9, 2026-12-15, 백서 Ch13) — 선택 입력, 강제하지 않음.
    '<div class="run-realloc"><input class="run-fb-reason" data-run-realloc="' + runId +
    '" placeholder="이 아낀 시간에 무엇을 했나요?(선택)" maxlength="300">' +
    '<button type="button" class="small" data-run-realloc-send="' + runId + '">저장</button></div>';
}
document.addEventListener("click", async e => {
  const b = e.target.closest && e.target.closest("[data-run-fb]");
  const send = e.target.closest && e.target.closest("[data-run-fb-reason-send]");
  if (b) {
    const runId = b.dataset.runFb, verdict = b.dataset.verdict, box = b.closest("[data-run-fb-box]");
    try {
      await api("POST", "/api/pipeline-runs/" + runId + "/feedback", { verdict });
      box.outerHTML = runFeedbackHtml(runId, verdict).replace("</div>", (verdict === "as_is" ? ' <span class="muted">고맙습니다.</span>' :
        ' <input class="run-fb-reason" data-run-fb-reason="' + runId + '" placeholder="무엇이 아쉬웠나요?(선택 — 프로세스 개선에 씁니다)" maxlength="500">' +
        '<button type="button" class="small" data-run-fb-reason-send="' + runId + '" data-verdict="' + verdict + '">이유 보내기</button>') + "</div>");
    } catch (err) { showMsg("global-msg", err.message, "error"); }
  } else if (send) {
    const runId = send.dataset.runFbReasonSend, input = document.querySelector('[data-run-fb-reason="' + runId + '"]');
    try {
      await api("POST", "/api/pipeline-runs/" + runId + "/feedback", { verdict: send.dataset.verdict, reason: input ? input.value : "" });
      showMsg("global-msg", "보냈습니다 — 프로세스 책임자가 개선에 씁니다.", "ok");
      if (input) input.disabled = true;
      send.disabled = true;
    } catch (err) { showMsg("global-msg", err.message, "error"); }
  }
});
document.addEventListener("click", async e => {
  const send = e.target.closest && e.target.closest("[data-run-realloc-send]");
  if (!send) return;
  const runId = send.dataset.runReallocSend, input = document.querySelector('[data-run-realloc="' + runId + '"]');
  try {
    await api("POST", "/api/pipeline-runs/" + runId + "/time-reallocation", { note: input ? input.value : "" });
    showMsg("global-msg", "저장했습니다.", "ok");
  } catch (err) { showMsg("global-msg", err.message, "error"); }
});


// ── 사람 작업 입력 칸(2026-11-30 — `human_steps.parse_form_spec`) ──
function _hsFormHtml(id, fields) {
  const input = f => {
    const name = 'data-hs-key="' + f.key + '" aria-label="' + escAttr(f.label) + '"';
    if (f.type === "number") return '<input type="text" inputmode="decimal" ' + name + ">";
    if (f.type === "date") return '<input type="date" ' + name + ">";
    if (f.type === "yesno") return '<select ' + name + '><option value="">고르세요</option><option value="true">예</option><option value="false">아니오</option></select>';
    if (f.type === "choice") return '<select ' + name + '><option value="">고르세요</option>' + f.options.map(o => '<option>' + esc(o) + "</option>").join("") + "</select>";
    return '<input type="text" ' + name + ' maxlength="2000">';
  };
  return '<div class="hs-form" data-hs-form="' + id + '">' + fields.map(f => '<label class="hs-field"><span>' + esc(f.label) +
    (f.required ? ' <b class="hs-req" aria-label="필수">*</b>' : "") + "</span>" + input(f) + '<span class="hs-field-err" data-hs-err="' + f.key + '" role="alert"></span></label>').join("") + "</div>";
}
function _hsFormValues(box) {
  const out = {};
  box.querySelectorAll("[data-hs-key]").forEach(el => { if (el.value !== "") out[el.dataset.hsKey] = el.value; });
  return out;
}


// 지식 후보 보내기·넘기기(2026-12-01, AI Native Phase P)
document.addEventListener("click", async ev => {
  const send = ev.target.closest && ev.target.closest("[data-kc-send]");
  const skip = ev.target.closest && ev.target.closest("[data-kc-dismiss]");
  const open = ev.target.closest && ev.target.closest("[data-kc-open-task]");
  if (open) { openDeepLink("#task-" + open.dataset.kcOpenTask); return; }
  if (!send && !skip) return;
  try {
    if (send) {
      const r = await api("POST", "/api/knowledge-candidates/" + send.dataset.kcSend + "/send");
      showMsg("global-msg", r.status === "pending" ? "보냈습니다 — admin이 결재하면 지식 베이스에 등록됩니다." : "보냈습니다 — 지식 베이스에 등록하는 중입니다.", "ok");
    } else {
      await api("POST", "/api/knowledge-candidates/" + skip.dataset.kcDismiss + "/dismiss");
      showMsg("global-msg", "후보에서 뺐습니다.", "ok");
    }
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});

// 사고 대응 단계 완료(LCY-10, 2026-12-17) — 무엇을 확인·조치했는지 적어야 끝난다. 순서대로만 진행된다.
document.addEventListener("click", async ev => {
  const ob = ev.target.closest && ev.target.closest("[data-objection-answer]");
  if (ob) {
    const label = ob.dataset.kind === "object" ? "사람이 다시 판단한 결과와 그 이유" : "결정의 주요 기준·과정과 그 결과가 나온 이유";
    const text = await textInputModal({ title: "거부·설명 요구 답변", label, okText: "답변 기록" });
    if (!text) return;
    try {
      await api("POST", "/api/decision-objections/" + ob.dataset.objectionAnswer + "/answer", { response: text });
      showMsg("global-msg", "답변을 기록했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
    return;
  }
  const b = ev.target.closest && ev.target.closest("[data-incident-step]");
  if (!b) return;
  const hints = { scope: "영향 범위 — 승인돼 나간 결과물 가운데 실제로 고객에게 닿은 것과 그 범위", remedy: "고객 시정 — 누구에게 무엇을 알리고 바로잡았는지",
    report: "신고 의무 — 신고 대상인지(개인정보 유출 72시간 등), 신고했다면 언제 어디에. 대상이 아니면 그 판단 근거" };
  const note = await textInputModal({ title: b.dataset.stepLabel + " 완료", label: hints[b.dataset.step] || "무엇을 확인·조치했는지", okText: "완료 기록" });
  if (!note) return;
  try {
    await api("POST", "/api/incidents/" + b.dataset.incidentStep + "/steps/" + b.dataset.step, { note });
    showMsg("global-msg", "기록했습니다 — 다음 단계 담당자에게 넘어갑니다.", "ok");
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});
