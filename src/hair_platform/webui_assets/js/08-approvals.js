/* global ME, ROLE_NAMES, api, confirmModal, decideApproval, esc, escAttr, fmtTime, helpBox, label, qs, refresh */
/* global renderContent, renderTextDiff, scrollMotion, showMsg, table, textInputModal, workTitleText */
/* exported answerCardHtml, approvalDecisionCardHtml, automatedDecisionHtml, bindDecisionCards, renderApprovals */
/* ---------- 결재 ---------- */

async function renderApprovals(content) {
  const isDecider = ["admin", "manager"].includes(ME.role);
  let html = "";
  let inbox = [];
  if (isDecider) {
    html += helpBox(
      '<ul class="muted help-list">' +
      '<li>결재는 <b>직속 상사 한 명</b>이 합니다(조직도 "상사" 지정). 사람·팀 배정은 맡을 사람·팀 리더의 상사가 결재합니다. <b>중요한 업무</b>로 정한 일은 파이프라인 최종본까지 상사 모두가 차례로 결재합니다.</li>' +
      '<li>상사가 지정 안 돼 있으면(예: 관리자 본인 요청) 특정 결재권자 없이 1단계만 만들어져 admin/manager 누구나 처리할 수 있습니다.</li>' +
      '<li>본인이 요청한 건은 본인이 승인할 수 없습니다(자기 승인 방지) — "내 결재 대기함"에는 애초에 안 뜹니다. 단, 그 결재를 결정할 수 있는 다른 admin·manager가 한 명도 없으면(예: admin 한 명뿐인 설치) 멈추지 않도록 본인 대기함에 "결정할 다른 결재권자가 없음"으로 뜨고 직접 결정합니다(활동 기록에 따로 남음).</li>' +
      '</ul>'
    );
    inbox = await api("GET", qs("/api/approvals", { scope: "inbox" }));
    // 결재 판단 카드(2026-12-07, UX P0-4) — 오래 기다린 것부터. 한 카드에서 보고 바로 결정한다.
    const ordered = [...inbox].sort((x, y) => String(x.pending_since || "9").localeCompare(String(y.pending_since || "9")) || x.id - y.id);
    html += '<section class="card"><h2>내 결재 대기함 <span class="muted">' + inbox.length + "건</span></h2>" +
      // 저위험 한꺼번에 승인(2026-12-07, UX 개선 P0-4b) — 결재 도우미가 위험 낮음으로 본 것만 센다
      (ordered.length > 1 ? '<div class="bulk-approve-bar" id="bulk-approve-bar" hidden><button type="button" class="small" id="bulk-approve-btn"></button> ' +
        '<span class="muted">결재 도우미가 위험 낮음으로 본 결과물·단계만(숫자 확인·승인 뒤 실행 동작이 있으면 빠짐)</span></div>' : "") +
      (ordered.length
        ? '<div class="decision-list" id="decision-list">' + ordered.map(a => approvalDecisionCardHtml(a)).join("") + "</div>"
        : '<p class="muted">결재할 건이 없습니다 — 누군가 나에게 결재를 요청하면 여기와 인박스(지금 내가 할 일)에 뜹니다.</p>') +
      "</section>";
  }
  // 도구 실행 요청(2026-11-29, 도구별 사람 확인) — 대화·Agent 실행에서 '사람 확인' 도구를 부르면 여기서 실행·거절한다.
  let toolReqs = [];
  try { toolReqs = await api("GET", "/api/tool-requests"); } catch (e) { toolReqs = []; }
  if (toolReqs.length) html += toolRequestsSectionHtml(toolReqs);
  const mine = await api("GET", qs("/api/approvals", { scope: "mine" }));
  html += '<section class="card"><h2>내가 요청한 건</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li><b>승인</b>하면 배정이 확정되어 업무 배정 현황·비용·성과 리뷰에 반영됩니다. "맡기고 바로 시작"으로 올라온 AI 에이전트·파이프라인은 승인하는 순간 시작합니다.</li>' +
      '<li>내 차례인 결재는 <b>결재 판단 카드</b>로 오래 기다린 순서대로 놓입니다 — 무엇·누가·얼마나 기다렸는지 → 결재 도우미 → "결과물 보기" → 사유(자주 쓰는 반려 사유는 눌러서) → 승인·반려. 인박스·홈의 "결정하기"에서도 같은 카드로 결정합니다.</li>' +
      '<li>결재 도우미가 <b>위험 낮음</b>으로 본 결과물·단계가 둘 이상이면 위에 "위험 낮음 N건 한꺼번에 승인"이 나옵니다(숫자 확인·승인 뒤 실행 동작이 있는 건은 빠짐).</li>' +
      '<li>결재를 기다리는 <b>파이프라인 단계</b>는 카드의 "결과물 보기" → <b>✏️ 직접 고치기</b>로 결과물 일부를 고친 뒤 승인할 수 있습니다 — 다음 단계가 고친 글을 받고, AI 원문은 비교용으로 보관됩니다.</li>' +
      '<li>결과물·파이프라인 단계 결재에 <b>근거로 계산되지 않은 숫자</b>가 있으면, 승인할 때 숫자마다 "맞음"·"틀림(고침)"을 표시하는 창이 뜹니다. 모두 표시해야 승인됩니다.</li>' +
      '<li><b>반려</b>하면 그 배정 요청은 거기서 끝나고(재사용 불가), 다시 맡기려면 업무 요청의 "담당 정하기"에서 새로 고릅니다.</li>' +
      '<li><b>파이프라인 단계를 반려</b>하면 <b>어느 단계부터 고칠지</b> 고릅니다 — 지금 단계만 다시, 또는 앞 단계(예: 코드 리뷰 → 구현)로 되돌려 고친 뒤 뒤 단계를 이어서 진행합니다.</li>' +
      '</ul>'
    ) +
    _mineApprovalsHtml(_groupApprovalChains(mine)) +
    '<div id="approval-content-detail" class="u-mt-075"></div>' +
    "</section>" +
    (isDecider ? '<div id="delegation-slot"></div>' : "");
  content.innerHTML = html;
  if (isDecider) _renderDelegations(content.querySelector("#delegation-slot"));
  const decisionList = content.querySelector("#decision-list");
  const bulkBar = content.querySelector("#bulk-approve-bar");
  const bulkBtn = content.querySelector("#bulk-approve-btn");
  const bulkIds = () => Array.from(content.querySelectorAll('.decision-card[data-bulk-ok="1"]')).map(c => c.dataset.decisionCard);
  const syncBulk = () => {
    if (!bulkBar) return;
    const n = bulkIds().length;
    bulkBar.hidden = n < 2;
    bulkBtn.textContent = "위험 낮음 " + n + "건 한꺼번에 승인";
  };
  if (decisionList) bindDecisionCards(decisionList, inbox, () => refresh(), { onBriefLoaded: syncBulk });
  if (bulkBtn) bulkBtn.onclick = async () => {
    const ids = bulkIds();
    if (!ids.length || !(await confirmModal("위험 낮음으로 본 " + ids.length + "건을 모두 승인합니다. 각 결과물을 열어 보지 않고 승인해도 될 때만 쓰세요. 계속할까요?",
      { okText: ids.length + "건 승인" }))) return;
    bulkBtn.disabled = true;
    let ok = 0, failed = 0;
    for (const id of ids) {
      try { if ((await decideApproval(id, { approve: true, reason: "위험 낮음 — 한꺼번에 승인" })) !== null) ok += 1; }
      catch (_) { failed += 1; }
    }
    showMsg("global-msg", ok + "건을 승인했습니다" + (failed ? " · " + failed + "건은 실패 — 카드에서 하나씩 처리하세요" : "") + ".", failed ? "error" : "ok");
    refresh();
  };
  // "내용 보기" — 결재 대기함과 "내가 요청한 건" 둘 다 같은 id
  // 네임스페이스(approvals.id)를 쓰므로 합친 조회맵 하나로 충분하다.
  const contentById = {};
  [...inbox, ...mine].forEach(a => { contentById[a.id] = a; });
  const detailPanel = content.querySelector("#approval-content-detail");
  content.querySelectorAll("[data-approval-content-toggle]").forEach(btn => {
    btn.onclick = async () => {
      const a = contentById[Number(btn.dataset.approvalContentToggle)];
      if (!a || !detailPanel) return;
      // 목록에 본문을 싣지 않으므로 그때 받는다(2026-11-28). 파이프라인 단계는 고치기 권한·AI 원문도 여기서 받는다(2026-12-03).
      if ((!a.content && a.has_content) || (a.subject_type === "pipeline_run_stage" && a.can_edit_output === undefined)) {
        try { Object.assign(a, await api("GET", "/api/approvals/" + a.id + "/content")); }
        catch (e) { showMsg("global-msg", e.message, "error"); return; }
      }
      detailPanel.innerHTML =
        '<div class="card" style="background:var(--bg-alt,#f7f7f7)">' +
        '<div class="u-between actions"><b>#' + a.id + " " +
        esc(a.resource_name || label(a.subject_type)) + '</b>' +
        '<button type="button" class="small" data-approval-content-close>닫기</button></div>' +
        '<div class="ab-slot"></div>' + _stageEditBarHtml(a) +
        '<div class="stage-edit-slot"></div>' +
        renderContent(a.content, a.content_type || "text") + "</div>";
      detailPanel.querySelector("[data-approval-content-close]").onclick = () => { detailPanel.innerHTML = ""; };
      _bindStageEdit(detailPanel, a, () => { a.content = null; a.can_edit_output = undefined; btn.click(); });
      detailPanel.scrollIntoView({ behavior: scrollMotion(), block: "nearest" });
      // 결재 도우미(2026-11-27, AI Native 분석 3단계) — 파이프라인 단계·결과물 결재만. 실패해도 본문은 그대로 보인다.
      if (a.subject_type === "pipeline_run_stage" || a.subject_type === "deliverable") {
        try {
          const b = await api("GET", "/api/approvals/" + a.id + "/brief");
          const slot = detailPanel.querySelector(".ab-slot");
          if (slot && b.supported) slot.innerHTML = approvalBriefHtml({ ...b, open_questions: [] });  // 답은 결재 카드에서만 적는다
        } catch (_) { /* 도우미 없이 본문만 */ }
      }
    };
  });
}

// 파이프라인 단계 결과물을 사람이 직접 고치기(2026-12-03, 사용자 요청 "파이프라인 중 AI 생성 결과물에 대해 사람이 일부 내용을
// 수정하는 기능") — 결재를 기다리는 단계만. 제목(#)으로 나눈 부분 하나를 골라 고치거나 전체를 고친다. 저장하면 결재 화면의
// 내용이 바뀌고, 승인하면 다음 단계가 고친 글을 받는다(서버 `stage_edits`). AI 원문은 보관돼 비교·학습에 쓰인다.
function _stageSections(text) {
  const lines = (text || "").split("\n");
  const starts = [];
  lines.forEach((line, i) => { if (/^#{1,4}\s+\S/.test(line)) starts.push(i); });
  if (!starts.length) return [];
  if (starts[0] !== 0) starts.unshift(0);
  return starts.map((start, k) => {
    const end = k + 1 < starts.length ? starts[k + 1] : lines.length;
    const head = lines[start];
    return { title: /^#{1,4}\s+/.test(head) ? head.replace(/^#{1,4}\s+/, "") : "(맨 앞부분)", start, end };
  });
}

function _stageEditBarHtml(a) {
  if (a.subject_type !== "pipeline_run_stage") return "";
  const parts = [];
  if (a.can_edit_output) parts.push('<button type="button" class="small" data-stage-edit-open>✏️ 직접 고치기</button>');
  if (a.ai_original) parts.push('<button type="button" class="small" data-stage-diff>AI 원문과 비교</button>' +
    ' <span class="gate-badge gate-warn">사람이 고침</span>');
  return parts.length ? '<div class="actions stage-edit-bar">' + parts.join(" ") + "</div>" : "";
}

function _bindStageEdit(panel, a, reload) {
  const slot = panel.querySelector(".stage-edit-slot");
  const diffBtn = panel.querySelector("[data-stage-diff]");
  if (diffBtn && slot) diffBtn.onclick = () => {
    slot.innerHTML = slot.dataset.mode === "diff" ? "" :
      '<p class="muted">빨간 줄은 AI 원문에서 지운 것, 초록 줄은 사람이 고친 것입니다.</p>' + renderTextDiff(a.ai_original, a.content);
    slot.dataset.mode = slot.dataset.mode === "diff" ? "" : "diff";
  };
  const openBtn = panel.querySelector("[data-stage-edit-open]");
  if (!openBtn || !slot) return;
  openBtn.onclick = () => {
    const full = a.content || "";
    const lines = full.split("\n");
    const sections = _stageSections(full);
    slot.dataset.mode = "edit";
    slot.innerHTML =
      '<div class="card stage-edit-box">' +
      '<p class="muted">고칠 부분만 바꾸고 저장하세요. 저장한 글이 결재 화면에 보이고, <b>승인하면 다음 단계가 이 글을 받습니다.</b> ' +
      'AI 원문은 따로 보관돼 비교할 수 있고, 같은 단계에서 사람이 되풀이해 고치는 내용은 "배운 점" 제안이 됩니다.</p>' +
      (sections.length ? '<label>고칠 부분 <select data-stage-edit-section><option value="-1">전체</option>' +
        sections.map((sec, i) => '<option value="' + i + '">' + esc(sec.title.slice(0, 60)) + "</option>").join("") +
        "</select></label>" : "") +
      '<textarea data-stage-edit-text rows="14" style="width:100%;font-family:var(--font-mono,monospace)" aria-label="고칠 내용"></textarea>' +
      '<div class="actions"><button type="button" class="small primary" data-stage-edit-save>저장</button>' +
      '<button type="button" class="small" data-stage-edit-cancel>취소</button>' +
      ' <span class="muted" data-stage-edit-msg role="status"></span></div></div>';
    const ta = slot.querySelector("[data-stage-edit-text]");
    const sel = slot.querySelector("[data-stage-edit-section]");
    const current = () => {
      const i = sel ? Number(sel.value) : -1;
      return i < 0 ? { start: 0, end: lines.length } : sections[i];
    };
    const fill = () => { const r = current(); ta.value = lines.slice(r.start, r.end).join("\n"); };
    fill();
    if (sel) sel.onchange = fill;
    ta.focus();
    slot.querySelector("[data-stage-edit-cancel]").onclick = () => { slot.innerHTML = ""; slot.dataset.mode = ""; };
    slot.querySelector("[data-stage-edit-save]").onclick = async () => {
      const r = current();
      const next = lines.slice(0, r.start).concat(ta.value.split("\n"), lines.slice(r.end)).join("\n");
      const msg = slot.querySelector("[data-stage-edit-msg]");
      try {
        const res = await api("PATCH", "/api/approvals/" + a.id + "/stage-output", { content: next });
        showMsg("global-msg", res.changed ? "고쳐 저장했습니다(" + res.changed_lines + "줄 바뀜). 승인하면 다음 단계가 이 글을 받습니다."
          : "바뀐 내용이 없습니다.", "ok");
        reload();
      } catch (e) { if (msg) msg.textContent = e.message; }
    };
  };
}

// 결재 도우미(2026-11-27, AI Native 분석 3단계 — 9번) — 품질 점검·이전 판과의 차이·확인할 점·과거 반려 사유·위험도 추천을
// 결재 내용 위에 한 덩어리로. 숫자는 서버가 기록에서 계산한다(LLM 없음).
function approvalBriefHtml(b) {
  const lvl = { low: ["낮음", "gate-ok"], medium: ["보통", "gate-warn"], high: ["높음", "gate-warn sys-error"] }[b.risk.level];
  const st = { ok: "✓", warn: "⚠", fail: "✗", not_measured: "–" };
  const s = b.checks_summary;
  const checks = b.checks.filter(c => c.status !== "not_measured");
  let html = '<div class="ab-box" role="region" aria-label="결재 도우미"><div class="ab-head"><b>결재 도우미</b> ' +
    '<span class="gate-badge ' + lvl[1] + '">위험 ' + lvl[0] + "</span> " + esc(b.risk.advice) + "</div>";
  // 수치 근거 확인(2026-12-02) — 승인할 때 숫자마다 "맞음/고침"을 표시한다(미리 보여 준다).
  if ((b.numeric_review || []).length) {
    html += '<div class="ab-numeric" role="note"><b>⚠ 숫자 확인이 필요합니다(' + b.numeric_review.length + '개)</b> — 근거 자료로 계산이 재현되지 않았습니다. ' +
      '승인할 때 하나씩 "맞음/고침"을 표시합니다.<ul class="ab-list">' +
      b.numeric_review.map(c => "<li><b>" + esc(c.text || "") + "</b> — " + esc(c.sentence || "") + "</li>").join("") + "</ul></div>";
  }
  html += '<p class="muted ab-ctx">' + esc(b.title) +
    (b.context.attempt ? " · " + b.context.attempt + "차 시도" + (b.context.max_retry ? "(최대 " + b.context.max_retry + ")" : "") : "") +
    (b.context.waiting_since ? " · 대기 시작 " + esc(fmtTime(b.context.waiting_since)) : "") + "</p>";
  html += '<div class="ab-grid"><div><h4>위험 근거</h4><ul class="ab-list">' + b.risk.factors.map(f => "<li>" + esc(f) + "</li>").join("") + "</ul></div>";
  html += "<div><h4>품질 점검 " + (s.measured ? s.ok + "/" + s.measured + " 통과" + (s.fail ? " · 미달 " + s.fail : "") + (s.warn ? " · 확인 " + s.warn : "") : "기록 없음") + "</h4>" +
    (checks.length ? '<ul class="ab-checks">' + checks.map(c => '<li class="ab-' + c.status + '"><span aria-hidden="true">' + st[c.status] + "</span> " +
      esc(c.label) + (c.note ? ' <span class="muted">— ' + esc(c.note) + "</span>" : "") + "</li>").join("") + "</ul>" : "") + "</div></div>";
  if (b.attention.length) html += "<h4>먼저 확인할 점</h4><ul class=\"ab-list\">" + b.attention.map(x => "<li>" + esc(x) + "</li>").join("") + "</ul>";
  if (b.changes) {
    html += "<h4>" + esc(b.changes.against) + "과 비교</h4><p>추가 " + (b.changes.added || 0) + "줄 · 삭제 " + (b.changes.removed || 0) + "줄" +
      (b.changes.similarity !== undefined ? " · 비슷한 정도 " + Math.round(b.changes.similarity * 100) + "%" : "") + "</p>" +
      (b.changes.previous_rejection_reason ? '<p class="muted">지난번 반려 사유: ' + esc(b.changes.previous_rejection_reason) + "</p>" : "") +
      ((b.changes.sample || []).length ? '<pre class="ab-diff">' + b.changes.sample.map(l => '<span class="' + (l[0] === "+" ? "ab-add" : "ab-del") + '">' + esc(l) + "</span>").join("\n") + "</pre>" : "");
  }
  if (b.past_rejections.length) html += "<h4>이 단계의 최근 반려 사유</h4><ul class=\"ab-list\">" + b.past_rejections.map(x => "<li>" + esc(x) + "</li>").join("") + "</ul>";
  if (b.active_lessons.length) html += '<p class="muted">이 단계에 적용 중인 배운 점 ' + b.active_lessons.length + "개가 지시문에 들어가 있습니다.</p>";
  // AI가 확인을 요청한 것(2026-12-10) — 답 없이 승인하면 AI가 추정해 진행한다. 실측: "Hair-Platform이 무엇인지" 묻는 질문에 답
  // 없이 승인돼 탈모 사업 제안서가 나왔다.
  if ((b.open_questions || []).length) html += '<div class="ab-numeric" role="group" aria-label="AI의 질문"><b>❓ AI가 확인을 요청했습니다(' + b.open_questions.length + "개)</b> — " +
    "답을 적고 승인하면 다음 단계에 그대로 전달됩니다. 비워 두면 AI가 추정해서 진행합니다." +
    b.open_questions.map((q, i) => '<label class="u-block u-mt-05">' + (i + 1) + ". " + esc(q) +
      '<input class="u-full" data-open-answer="' + escAttr(q) + '" placeholder="답(모르면 비워 두세요)"></label>').join("") + ANSWER_FINDER_HTML + "</div>";
  // 평가 요약(2026-12-09, H12) — 판정·확인할 점·문제 구간을 표시한 미리보기를 새 탭 없이. 펼칠 때 불러온다.
  if (b.has_evaluation_summary) html += '<details class="ab-eval" data-ab-eval="' + b.deliverable_id + '"><summary>평가 요약 보기(문제 구간 표시)</summary>' +
    '<div class="ab-eval-body"><p class="muted">불러오는 중…</p></div></details>';
  // 결정 기록 단일 뷰(2026-12-15, 백서 Ch07 "6필드") — 위임된 목표·근거·책임자·에스컬레이션을 한 곳에서.
  if (b.deliverable_id) html += '<details class="ab-eval" data-ab-decision="' + b.deliverable_id + '"><summary>결정 기록 보기(위임된 목표·근거·책임자·에스컬레이션)</summary>' +
    '<div class="ab-eval-body"><p class="muted">불러오는 중…</p></div></details>';
  if (b.action) html += approvalActionHtml(b);
  if (b.tool_requests && b.tool_requests.length) html += approvalToolRequestsHtml(b);
  return html + "</div>";
}

// 평가 요약 펼치기 — 조각은 평가 도구가 글을 이스케이프해 만든 HTML(스크립트 없음, 스타일은 `.aer` 안에만)
document.addEventListener("toggle", async ev => {
  const box = ev.target;
  if (!(box instanceof HTMLDetailsElement) || !box.open || !box.dataset.abEval || box.dataset.loaded) return;
  box.dataset.loaded = "1";
  const body = box.querySelector(".ab-eval-body");
  try {
    const r = await api("GET", "/api/deliverables/" + box.dataset.abEval + "/evaluation-summary");
    body.innerHTML = r.fragment;
  } catch (e) {
    body.innerHTML = '<p class="muted">평가 요약을 불러오지 못했습니다: ' + esc(e.message || String(e)) + "</p>";
  }
}, true);

// 결정 기록 단일 뷰 펼치기(2026-12-15) — 위임된 목표·수행한 행동·근거·예외 플래그·책임 소유자·에스컬레이션 결과.
function decisionRecordHtml(r) {
  const g = r.delegated_goal, a = r.action_taken;
  const who = n => n ? esc(n) : "(알 수 없음)";
  let h = "<dl class=\"ab-list\">";
  h += "<dt>위임된 목표</dt><dd>" + esc(g.raw_text) + " — 역할 " + esc(g.role_name) + " · 요청자 " + who(g.requested_by_name) + "</dd>";
  h += "<dt>수행한 행동</dt><dd>" + (a.author_type === "agent" ? "AI 에이전트" : "사람") + " 작성 · 상태 " + esc(a.status) + " · " + esc(fmtTime(a.created_at)) + "</dd>";
  if (r.evidence) {
    const gs = r.evidence.gate_scores || {};
    const pass = Object.values(gs).filter(v => v === true).length, total = Object.keys(gs).length;
    h += "<dt>근거</dt><dd>Gate 점검 " + pass + "/" + total + " 통과" + (r.evidence.tcr != null ? " · TCR " + r.evidence.tcr : "") + "</dd>";
  } else {
    h += "<dt>근거</dt><dd class=\"muted\">사람이 작성해 Gate 평가가 없습니다</dd>";
  }
  h += "<dt>책임 소유자</dt><dd>" + who(r.accountable_owner_name) + "</dd>";
  h += "<dt>에스컬레이션 결과</dt><dd>" + (r.escalation_outcome.length ?
    r.escalation_outcome.map(s => s.step + "단계 — " + esc(s.status) + (s.escalation_count ? " · 넘어간 횟수 " + s.escalation_count : "") +
      (s.approved_by_name ? " · 결정 " + who(s.approved_by_name) : "")).join("<br>") : "결재 없음") + "</dd>";
  h += "<dt>예외 플래그</dt><dd>" + (r.exception_flag ?
    "⚠ 있음 — " + r.exception_detail.map(e => who(e.actor_name) + "(" + esc(fmtTime(e.created_at)) + ")").join(", ") : "없음") + "</dd>";
  // 검토한 다른 안(EVD-01)·호출 사슬(SEC-06) — 2026-12-17
  const alt = r.alternatives_considered || { items: [], note: "기록 없음" };
  h += "<dt>검토한 다른 안</dt><dd>" + (alt.items.length ? alt.items.map(x => esc(x.kind) + " — " + esc(x.text)).join("<br>") : '<span class="muted">' + esc(alt.note || "기록 없음") + "</span>") + "</dd>";
  if ((r.call_chain || []).length) {
    h += "<dt>호출 사슬</dt><dd>" + r.call_chain.map(c => c.order + ". " + esc(c.name || "#" + c.agent_id) +
      (c.delegated_by.length ? ' <span class="muted">← ' + c.delegated_by.length + "명에게서 넘겨받음</span>" : "")).join("<br>") + "</dd>";
  }
  // 자동화된 결정(PPL-05, 2026-12-17) — 표시된 파이프라인의 결과물이면 거부·설명 요구를 넣을 수 있다.
  const ad = r.automated_decision;
  if (ad && ad.automated) h += "<dt>자동화된 결정</dt><dd>" + automatedDecisionHtml(r.deliverable_id, ad) + "</dd>";
  return h + "</dl>";
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-objection-file]");
  if (!b) return;
  const reason = await textInputModal({ title: b.dataset.kind === "object" ? "자동화된 결정 거부" : "설명 요구", label: "이유 — 어떤 결정에 대해 무엇을 원하는지", okText: "접수" });
  if (!reason) return;
  try {
    const r = await api("POST", "/api/deliverables/" + b.dataset.objectionFile + "/objection", { kind: b.dataset.kind, reason });
    showMsg("global-msg", "접수했습니다 — 담당자가 기한 안에 답합니다.", "ok");
    // 접수한 자리(결정 기록·결과물 카드)에 바로 보이게
    const box = b.closest("[data-ad-box]");
    if (box && r && r.due_at) box.insertAdjacentHTML("beforeend", '<div class="muted">· 방금 접수한 ' + (b.dataset.kind === "object" ? "거부" : "설명 요구") +
      " — 처리 중(기한 " + esc(fmtTime(r.due_at)) + ")</div>");
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});
// 자동화된 결정 안내·접수 현황·거부/설명 요구 버튼(PPL-05, 2026-12-17) — 결재 화면의 결정 기록과 협업 워크스페이스의
// 결과물 카드가 같이 쓴다(구성원·대상자는 결재 화면에 오지 않으므로 결과물 카드에도 있어야 닿는다).
function automatedDecisionHtml(deliverableId, ad) {
  return '<div class="ad-box" data-ad-box="' + deliverableId + '">이 결과물은 개인에 관한 <b>자동화된 결정</b>입니다. 결정의 대상자는 ' +
    "<b>거부</b>(사람이 다시 판단)하거나 <b>설명</b>(주요 기준·과정과 그 결과가 나온 이유)을 요구할 수 있고, 담당자가 " +
    "기한 안에 답합니다." +
    (ad.objections || []).map(o => "<br>· " + (o.kind === "object" ? "거부" : "설명 요구") + " — " + esc(o.requested_by_name || "") + " · " +
      (o.status === "answered" ? "답변 " + esc(o.answered_by_name || "") + ": " + esc(o.response || "") : "처리 중(기한 " + esc(fmtTime(o.due_at)) + ")")).join("") +
    (ME.role === "viewer" ? "" : ' <br><button class="small" data-objection-file="' + deliverableId + '" data-kind="object">거부</button> ' +
      '<button class="small" data-objection-file="' + deliverableId + '" data-kind="explain">설명 요구</button>') + "</div>";
}
document.addEventListener("toggle", async ev => {
  const box = ev.target;
  if (!(box instanceof HTMLDetailsElement) || !box.open || !box.dataset.abDecision || box.dataset.loaded) return;
  box.dataset.loaded = "1";
  const body = box.querySelector(".ab-eval-body");
  try {
    body.innerHTML = decisionRecordHtml(await api("GET", "/api/deliverables/" + box.dataset.abDecision + "/decision-record"));
  } catch (e) {
    body.innerHTML = '<p class="muted">결정 기록을 불러오지 못했습니다: ' + esc(e.message || String(e)) + "</p>";
  }
}, true);

// 결재 후 실행 동작(2026-11-27, AI Native 분석 4단계 — 5번) — 무엇을 어디로 보낼지 미리 보고, "승인하고 실행"을 눌러야 보낸다.
function approvalActionHtml(b) {
  const a = b.action;
  let html = '<div class="ab-action"><h4>승인하면 실행할 동작 — ' + esc(a.kind_label) + "</h4>";
  if (a.executed) {
    const st = { sent: "보냄", failed: "실패", skipped: "승인만 함(보내지 않음)" }[a.executed.status] || a.executed.status;
    return html + "<p>이미 처리했습니다: <b>" + esc(st) + "</b>" + (a.executed.error ? " — " + esc(a.executed.error) : "") + "</p></div>";
  }
  html += "<p>어디로: <b>" + esc(a.target || "(없음)") + "</b>" + (a.subject ? " · 제목: " + esc(a.subject) : "") + " · 본문 " + a.body_chars + "자(이 결과물 그대로)</p>" +
    '<pre class="ab-diff">' + esc(a.body_excerpt) + (a.body_chars > a.body_excerpt.length ? "\n…" : "") + "</pre>" +
    (a.ai_note ? '<p class="muted">본문 끝에 AI 고지가 붙습니다: ' + esc(a.ai_note) + "</p>" : "") +
    // 사람이 적은 값(2026-11-30) — 웹훅의 inputs로 구조 그대로 함께 간다
    (a.inputs && Object.keys(a.inputs).length ? "<p>함께 보낼 입력 값(<code>inputs</code>):</p><ul>" + Object.entries(a.inputs).map(([stage, vals]) =>
      "<li><b>" + esc(stage) + "</b>: " + Object.entries(vals).map(([k, v]) => esc(k) + " = " + esc(v === true ? "예" : v === false ? "아니오" : String(v))).join(" · ") + "</li>").join("") + "</ul>" : "");
  if (!a.ready) return html + '<p class="msg warn">지금은 보낼 수 없습니다 — ' + esc(a.problem) + '. 승인만 할 수 있습니다.</p></div>';
  return html + '<p><input class="u-w-14" placeholder="사유(선택)" id="ab-run-reason"> <button class="small primary" data-approve-run="' + b.approval_id + '">승인하고 실행</button> ' +
    '<span class="muted">표의 "승인"은 승인만 하고 보내지 않습니다.</span></p></div>';
}

// 사람 확인 도구(2026-11-29) — 단계 결재에서 "승인하고 실행"을 누르면 실행되는 도구 호출.
function _toolArgsText(args) {
  const t = JSON.stringify(args || {});
  return t.length > 300 ? t.slice(0, 300) + "…" : t;
}
function approvalToolRequestsHtml(b) {
  const pending = b.tool_requests.filter(r => r.status === "pending");
  let html = '<div class="ab-action"><h4>승인하고 실행하면 실행할 도구 호출 ' + b.tool_requests.length + "건</h4><ul class=\"ab-list\">" +
    b.tool_requests.map(r => "<li><b>" + esc(r.tool) + "</b> — " + esc(r.status_label) + '<pre class="ab-diff">' + esc(_toolArgsText(r.arguments)) + "</pre>" +
      (r.result ? '<span class="muted">결과: ' + esc(r.result) + "</span>" : "") + "</li>").join("") + "</ul>";
  const actionButtonShown = b.action && b.action.ready && !b.action.executed;
  if (pending.length && !actionButtonShown) {
    html += '<p><input class="u-w-14" placeholder="사유(선택)" id="ab-run-reason"> <button class="small primary" data-approve-run="' + b.approval_id + '">승인하고 실행</button> ' +
      '<span class="muted">표의 "승인"은 승인만 하고 실행하지 않습니다.</span></p>';
  } else if (pending.length) {
    html += '<p class="muted">위 "승인하고 실행"을 누르면 이 도구 호출도 함께 실행됩니다.</p>';
  }
  return html + "</div>";
}
function toolRequestsSectionHtml(rows) {
  return '<section class="card"><h2>도구 실행 요청 <span class="muted">' + rows.length + "건</span></h2>" +
    '<p class="muted">\'사람 확인\'으로 정한 도구를 에이전트가 대화·업무 실행에서 부른 기록입니다. 내용을 보고 실행하거나 거절하세요(파이프라인 단계에서 나온 요청은 그 단계의 결재에서 처리합니다).</p>' +
    '<div class="table-wrap"><table><thead><tr><th>요청 시각</th><th>도구</th><th>입력</th><th></th></tr></thead><tbody>' +
    rows.map(r => "<tr><td>" + esc(fmtTime(r.created_at)) + "</td><td>" + esc(r.tool_label) + '</td><td><pre class="ab-diff">' + esc(_toolArgsText(r.arguments)) +
      '</pre></td><td><div class="actions"><button class="small primary" data-tool-request="' + r.id + '" data-tool-decision="execute">실행</button>' +
      '<button class="small" data-tool-request="' + r.id + '" data-tool-decision="reject">거절</button></div></td></tr>').join("") +
    "</tbody></table></div></section>";
}
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-tool-request]");
  if (!btn) return;
  const execute = btn.dataset.toolDecision === "execute";
  if (execute && !(await confirmModal("이 도구를 지금 실제로 실행합니다(되돌릴 수 없음). 계속할까요?", { danger: true }))) return;  // 같은 확인 창(2026-11-30)
  btn.disabled = true;
  try {
    const r = await api("POST", "/api/tool-requests/" + btn.dataset.toolRequest + "/" + btn.dataset.toolDecision);
    showMsg("global-msg", r.status === "executed" ? "실행했습니다." : r.status === "rejected" ? "거절했습니다(실행하지 않음)." : "실행했지만 실패했습니다: " + (r.result || ""),
      r.status === "failed" ? "error" : "ok");
    refresh();
  } catch (e) { btn.disabled = false; showMsg("global-msg", e.message, "error"); }
});

document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-approve-run]");
  if (!btn) return;
  if (!(await confirmModal("승인하고 실행 동작(메일·메시지·웹훅)을 실제로 보냅니다 — 보낸 뒤에는 되돌릴 수 없습니다. 계속할까요?", { danger: true }))) return;
  btn.disabled = true;
  const reasonEl = document.getElementById("ab-run-reason");
  try {
    const r = await decideApproval(btn.dataset.approveRun, {
      approve: true, reason: (reasonEl && reasonEl.value.trim()) || null, run_action: true });
    if (r === null) { btn.disabled = false; return; }  // 숫자 확인 창에서 취소
    const a = r.action;
    const tools = r.tool_requests || [];
    const toolFailed = tools.filter(t => t.status === "failed").length;
    const parts = [];
    if (a) parts.push(a.status === "sent" ? "보냈습니다(" + (a.target || "") + ")" : "보내지 못했습니다: " + (a.error || a.status));
    if (tools.length) parts.push("도구 호출 " + tools.length + "건 실행" + (toolFailed ? "(실패 " + toolFailed + "건)" : ""));
    const bad = (a && a.status !== "sent") || toolFailed;
    showMsg("global-msg", "승인했습니다 — " + (parts.join(" · ") || "실행할 것이 없었습니다"), bad ? "error" : "ok");
    refresh();
  } catch (e) { btn.disabled = false; showMsg("global-msg", e.message, "error"); }
});

// 사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나 에이전트명이
// 표시되지 않는 경우도 있어") — 원래는 "대상 종류"/"대상 ID"가
// `assignments.id`/`deliverables.id`를 그대로 보여줘, 승인권자가 "무엇을
// 승인하는지" 다른 탭을 또 열어야 알 수 있었다. `GET /api/approvals`가
// 이제 `task_id`/`task_role_name`/`resource_type`/`resource_name`을
// 같이 내려주므로(`approvals.describe_subject()`) 그걸 보여준다 —
// 대상이 지워졌으면(task_id가 null) 원래 종류+ID로 안전하게 되돌아간다.
// 사용자 보고(2026-10-28, "결재에서 승인을 요청하고 있으나, 해당
// 컨텐츠를 검토할 수 있는 UI가 없어") — 지금까지 이 표는 "무엇을
// 승인하는지"(업무/대상/단계)만 보여주고, 실제로 검토해야 할 내용
// (deliverable/pipeline_run_stage의 산출물 텍스트)은 전혀 안
// 보여줬다 — 결재자가 다른 탭을 또 열어 역추적해야 했다(그마저도
// pipeline_run_stage는 볼 수 있는 다른 화면 자체가 없었다). "내용"
// 열을 추가해 `a.content`가 있으면 보기 버튼을, 없으면(assignment
// 등 애초에 리뷰할 본문이 없는 유형) "-"를 보여준다.
// 사용자 요청(2026-11-03, "결재 내 승인 대기의 경우 요청자가, 내가
// 요청한 건의 경우 결재권자가 표시되도록 개선") — 화면마다 궁금한
// "사람"이 다르다: "내 결재 대기함"은 누가 이걸 요청했는지(요청자),
// "내가 요청한 건"은 누가 처리하는지/했는지(결재권자). `personColumn`
// 으로 어느 쪽을 보여줄지 고른다.
function approvalTable(rows, withActions, personColumn) {
  const headers = ["ID", "업무", "대상"];
  if (personColumn === "requester") headers.push("요청자");
  else if (personColumn === "approver") headers.push("결재권자");
  headers.push("단계", "상태", "내용");
  if (withActions) headers.push("동작");
  return table(headers, rows.map(a => {
    // 지식 등록(2026-11-20) — 대화에서 온 제출은 업무가 없는 게 정상이고
    // (지워진 게 아님), 대상 이름(resource_name)에 이미 "지식 등록 — '제목'
    // (출처)"가 다 들어 있다.
    const isKnowledge = a.subject_type === "knowledge_submission";
    const taskCell = a.task_id != null
      ? "#" + a.task_id + " " + esc(workTitleText(a.brief_title, a.task_role_name))
      : isKnowledge && a.resource_name
        ? '<span class="muted">-</span>'
        : '<span class="muted">(지워진 ' + esc(label(a.subject_type)) + " #" + a.subject_id + ")</span>";
    // 파이프라인 단계는 "파이프라인 — 3단계 (최종 검토 판정)" 한 번만(2026-12-18, 화면 중복 점검 — 내부 이름 pipeline_run_stage가
    // 그대로 보였고 단계 이름이 두 번 나왔다)
    const resourceCell = (isKnowledge || a.subject_type === "pipeline_run_stage") && a.resource_name
      ? esc(a.resource_name)
      : a.resource_name
        ? esc(a.subject_label || label(a.subject_type)) + ": " + esc(label(a.resource_type)) + " " + esc(a.resource_name)
        : esc(label(a.subject_type));
    const contentCell = (a.content || a.has_content)  // "내가 요청한 건"은 본문 없이 표시만 온다(2026-11-28)
      ? '<button type="button" class="small" data-approval-content-toggle="' + a.id + '">내용 보기</button>'
      : '<span class="muted">-</span>';
    const row = [a.id, taskCell, resourceCell];
    if (personColumn === "requester") {
      row.push(esc(a.requested_by_username || ("#" + a.requested_by)));
    } else if (personColumn === "approver") {
      // 처리 완료됐으면 실제로 결정한 사람(approved_by)을, 아직
      // pending이면 배정된 결재권자(approver_id)를 보여준다 —
      // approver_id가 비어 있으면(상사 미지정) "Admin/매니저 누구나"가
      // 처리할 수 있다는 뜻이라 그대로 알려준다.
      if (a.chain_names && a.chain_names.length > 1) {
        // 여러 단계 결재(2026-11-28) — 결재 순서를 한 줄로, 지금 차례는 굵게
        row.push(a.chain_names.map((n, i) => i === a.chain_current ? "<b>" + esc(n) + "</b>" : esc(n)).join(" → "));
      } else if (a.status !== "pending" && a.status !== "waiting") {
        row.push(a.approved_by_username ? esc(a.approved_by_username) : '<span class="muted">-</span>');
      } else if (a.approver_id != null) {  // 대기·다음 차례는 배정된 결재권자(2026-11-28 수정 — 다음 차례가 "-"였다)
        row.push(esc(a.approver_username || ("#" + a.approver_id)));
      } else if (isKnowledge) {
        row.push('<span class="muted">Admin</span>');
      } else {
        row.push('<span class="muted">미지정(Admin/매니저 누구나)</span>');
      }
    }
    row.push(a.step, esc(label(a.status)) + (a.on_behalf_of ? '<div class="muted pm-note">' + esc(a.on_behalf_of) + " 님 대신(위임)</div>" : "") +
      // 결정할 다른 결재권자가 없는 내 요청(2026-12-03) — 본인이 결정한다(활동 기록에 따로 남음).
      (a.sole_approver ? '<div class="muted pm-note" title="이 결재를 결정할 수 있는 다른 admin·manager가 없어 요청자가 직접 결정합니다. 활동 기록에 따로 남습니다.">내 요청 — 결정할 다른 결재권자가 없음</div>' : ""), contentCell);
    if (withActions) {
      row.push(a.status === "pending"
        ? '<div class="actions">' +
          '<input placeholder="' + "사유(반려 시 필수)" + '" data-decide-reason-for="' + a.id + '" class="u-px-120">' +
          '<button class="small" data-decide="' + a.id + '" data-approve="1">승인</button>' +
          '<button class="small danger" data-decide="' + a.id + '" data-approve="0">반려</button></div>'
        : "");
    }
    return row;
  }), { empty: personColumn === "requester"  // 빈 상태에 다음 할 일(2026-11-30, Phase G)
    ? "결재할 건이 없습니다 — 누군가 나에게 결재를 요청하면 여기와 인박스(지금 내가 할 일)에 뜹니다."
    : "내가 요청한 결재가 없습니다 — 결과물을 결재 요청하면 누가 어디까지 봤는지 여기서 따라갈 수 있습니다." });
}

/* ---------- 결재 위임·에스컬레이션(2026-11-27, Resource Management Phase C) ---------- */
async function _renderDelegations(slot) {
  if (!slot) return;
  let d;
  try { d = await api("GET", "/api/approval-delegations"); } catch (_) { return; }
  const isAdmin = ME.role === "admin";
  const today = new Date().toISOString().slice(0, 10);
  const opts = d.candidates.filter(u => u.id !== ME.id).map(u => '<option value="' + u.id + '">' + esc(u.username) + " (" + esc(ROLE_NAMES[u.role] || u.role) + ")</option>").join("");
  const ownerOpts = isAdmin ? '<label>누구의 결재 <select id="dg-owner"><option value="">나</option>' +
    d.candidates.map(u => '<option value="' + u.id + '">' + esc(u.username) + "</option>").join("") + "</select></label> " : "";
  slot.innerHTML = '<section class="card"><h2>결재 위임·에스컬레이션</h2>' +
    '<p class="muted">휴가·출장 동안 내 결재를 다른 admin·manager에게 맡깁니다 — 기간 안에는 그 사람 결재함에 "○○ 님 대신"으로 보이고 대신 결정할 수 있으며, 활동 기록에 위임으로 남습니다.' +
    (isAdmin ? " admin은 다른 사람의 위임도 설정합니다." : "") + "</p>" +
    table(["결재 주인", "대결자", "기간", "사유", ""], d.delegations.map(x => [esc(x.user_name), esc(x.delegate_name),
      esc(x.starts_on) + " ~ " + esc(x.ends_on), esc(x.reason || ""), '<button class="small danger" data-dg-del="' + x.id + '">지우기</button>']),
      { empty: "설정된 위임이 없습니다." }) +
    '<div class="u-wrap u-mt-04 inline">' + ownerOpts +
    '<label>대결자 <select id="dg-delegate">' + opts + '</select></label> <input type="date" id="dg-from" value="' + today + '" aria-label="시작">' +
    '<input type="date" id="dg-to" value="' + today + '" aria-label="끝"> <input id="dg-why" placeholder="사유(선택)" maxlength="200">' +
    '<button class="small" id="dg-add">위임 추가</button> <span class="muted" id="dg-msg"></span></div>' +
    (isAdmin ? '<h3>오래 머문 결재 넘기기</h3><p class="muted">지정 결재권자에게 정한 날수보다 오래 머문 결재를 그 결재권자의 상사(없으면 admin·manager 누구나)에게 자동으로 넘깁니다(활동 기록 <code>approval_escalated</code>). 비우면 끔.</p>' +
      '<div class="inline"><input class="u-w-5" type="number" id="dg-esc" min="1" max="60" value="' + (d.escalation_days || "") + '" placeholder="끔"> 일 ' +
      '<button class="small" id="dg-esc-save">저장</button> <span class="muted">지금: ' + (d.escalation_days ? d.escalation_days + "일" : "끔") + "</span></div>" +
      // 사람 작업 넘김(2026-11-29) — 기본 24시간(결재 넘기기와 달리 맡은 사람을 바꾸지 않고 넘겨받은 사람에게도 보인다)
      '<h3>기한 지난 사람 작업 넘기기</h3><p class="muted">사람 작업 단계의 기한이 지나고 정한 시간이 더 지나면 맡은 사람의 상사(결재할 수 있는 사람), 없으면 그 프로세스 책임자, 없으면 admin·manager 누구나의 인박스에 띄웁니다 — 대신 완료하거나 다른 사람에게 맡길 수 있습니다. 비우면 끔(기본 24시간).</p>' +
      '<div class="inline"><input class="u-w-5" type="number" id="dg-hs" min="1" max="336" value="' + (d.human_step_escalation_hours || "") + '" placeholder="끔"> 시간 ' +
      '<button class="small" id="dg-hs-save">저장</button> <span class="muted">지금: ' + (d.human_step_escalation_hours ? d.human_step_escalation_hours + "시간" : "끔") + "</span></div>" : "") +
    "</section>";
  const msg = t => { slot.querySelector("#dg-msg").textContent = t; };
  slot.querySelector("#dg-add").onclick = async () => {
    const owner = slot.querySelector("#dg-owner");
    try {
      await api("POST", "/api/approval-delegations", { delegate_id: Number(slot.querySelector("#dg-delegate").value),
        starts_on: slot.querySelector("#dg-from").value, ends_on: slot.querySelector("#dg-to").value,
        reason: slot.querySelector("#dg-why").value, user_id: owner && owner.value ? Number(owner.value) : undefined });
      _renderDelegations(slot);
    } catch (e) { msg(e.message || String(e)); }
  };
  slot.querySelectorAll("[data-dg-del]").forEach(b => b.onclick = async () => {
    try { await api("DELETE", "/api/approval-delegations/" + b.dataset.dgDel); _renderDelegations(slot); }
    catch (e) { msg(e.message || String(e)); }
  });
  const hs_ = slot.querySelector("#dg-hs-save");
  if (hs_) hs_.onclick = async () => {
    const raw = slot.querySelector("#dg-hs").value.trim();
    try { await api("PUT", "/api/human-step-escalation", { hours: raw === "" ? null : Number(raw) }); _renderDelegations(slot); }
    catch (e) { msg(e.message || String(e)); }
  };
  const esc_ = slot.querySelector("#dg-esc-save");
  if (esc_) esc_.onclick = async () => {
    const raw = slot.querySelector("#dg-esc").value.trim();
    try { await api("PUT", "/api/approval-escalation", { days: raw === "" ? null : Number(raw) }); _renderDelegations(slot); }
    catch (e) { msg(e.message || String(e)); }
  };
}



/* 끝난 파이프라인 단계 결재는 접어 둔다(2026-12-18, UX 개선 — 화면 중복 점검). 구성원이 맡긴 파이프라인은 단계마다 결재가 저절로
   올라가 "내가 요청한 건"이 직접 올린 적 없는 줄로 가득했다. 그 기록은 업무 한 건 화면의 진행 이력에도 있다. 대기·반려는 그대로 보인다. */
function _mineApprovalsHtml(rows) {
  const doneStage = r => r.subject_type === "pipeline_run_stage" && !["pending", "waiting", "rejected"].includes(r.status);
  const main = rows.filter(r => !doneStage(r)), folded = rows.filter(doneStage);
  return (main.length || !folded.length ? approvalTable(main, false, "approver") : '<p class="muted">기다리거나 반려된 결재가 없습니다.</p>') +
    (folded.length ? '<details class="u-mt-06"><summary>끝난 파이프라인 단계 결재 ' + folded.length + "건(업무 화면의 진행 이력에도 있습니다)</summary>" +
      approvalTable(folded, false, "approver") + "</details>" : "");
}

/* 내가 요청한 건 — 한 건의 여러 단계를 한 줄로(2026-11-28, 신입·일반 사용자 관점). 예전엔 2단계 결재가 "대기중"과
   "대기(이전 단계)" 두 줄로 따로 보여 같은 요청인지 알기 어려웠다. 지금 차례(대기 중인 단계, 없으면 반려된 단계, 그것도
   없으면 마지막 단계)를 대표로, 단계는 "1/2", 결재권자는 순서대로 이어서 보여 준다. */
function _groupApprovalChains(rows) {
  const groups = new Map();
  for (const r of rows) {
    const k = r.subject_type + ":" + r.subject_id;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(r);
  }
  const who = (r) => r.status !== "pending" && r.status !== "waiting"
    ? (r.approved_by_username || "-")
    : (r.approver_id != null ? (r.approver_username || "#" + r.approver_id) : "누구나");
  const out = [];
  for (const steps of groups.values()) {
    steps.sort((a, b) => a.step - b.step);
    if (steps.length === 1) { out.push(steps[0]); continue; }
    let idx = steps.findIndex(r => r.status === "pending");
    if (idx < 0) idx = steps.findIndex(r => r.status === "rejected");
    if (idx < 0) idx = steps.length - 1;
    const cur = steps[idx];
    out.push({ ...cur, step: cur.step + "/" + steps.length, chain_names: steps.map(who), chain_current: idx });
  }
  return out.sort((a, b) => b.id - a.id);
}

/* ---------- 결재 판단 카드(2026-12-07, UX 개선 P0-4) ----------
   예전엔 표의 "내용 보기" → 아래쪽 패널에서 결과물과 결재 도우미를 보고, 다시 표의 행으로 돌아가 승인·반려를 눌렀다.
   이제 한 장의 카드에 "무엇을·누가·얼마나 기다렸나 → 결재 도우미(위험·품질 점검·먼저 확인할 점) → 결과물 → 결정"이
   위에서 아래로 놓인다. 결재 화면·인박스·홈이 같은 카드를 쓴다. 반려할 때 자주 쓰는 사유는 눌러서 채운다. */
const REJECT_REASON_CHIPS = ["근거·출처가 부족합니다", "요청한 내용이 빠졌습니다", "숫자·사실 확인이 필요합니다", "형식·분량을 고쳐 주세요"];
const _DECISION_BRIEF_KINDS = ["deliverable", "pipeline_run_stage"];

function _waitedText(since) {
  if (!since) return "";
  const t = Date.parse(String(since).replace(" ", "T") + (String(since).endsWith("Z") ? "" : "Z"));
  if (Number.isNaN(t)) return "";
  const hours = Math.max(0, (Date.now() - t) / 3600000);
  return hours < 1 ? "방금 요청" : hours < 24 ? Math.floor(hours) + "시간째 대기" : Math.floor(hours / 24) + "일째 대기";
}

function approvalDecisionCardHtml(a, opts) {
  const o = opts || {};
  const isKnowledge = a.subject_type === "knowledge_submission";
  const who = a.resource_name ? esc(label(a.resource_type || a.subject_type)) + " " + esc(a.resource_name) : "";
  // 제목은 "무엇에 대한 결재인가" — 결과물·단계는 그 일, 배정은 누구를 붙이는지(만든 이·대상은 아래 줄에)
  let what, task;
  if (isKnowledge) {
    what = esc(a.resource_name || label(a.subject_type) + " #" + a.subject_id);
    task = "";
  } else if (a.subject_type === "assignment") {
    what = who ? "배정: " + who : esc(label(a.subject_type)) + " #" + a.subject_id;
    task = a.task_id != null ? '<span class="muted">→ 할 일 #' + a.task_id + " " + esc(workTitleText(a.brief_title, a.task_role_name)) + "</span>" : "";
  } else {
    what = a.brief_title || a.task_role_name ? esc(workTitleText(a.brief_title, a.task_role_name)) : esc(label(a.subject_type)) + " #" + a.subject_id;
    task = (a.task_id != null ? '<span class="muted">할 일 #' + a.task_id + "</span>" : "") + (who ? ' <span class="muted">· 작성 ' + who + "</span>" : "");
  }
  const waited = _waitedText(a.pending_since);
  const late = a.pending_since && (Date.now() - Date.parse(String(a.pending_since).replace(" ", "T") + "Z")) > 2 * 86400000;
  const meta = [
    a.requested_by_username ? "요청 " + esc(a.requested_by_username) : "",
    a.step > 1 ? a.step + "단계 결재" : "",
    waited ? (late ? '<span class="gate-badge gate-warn">' + esc(waited) + "</span>" : esc(waited)) : "",
    a.on_behalf_of ? esc(a.on_behalf_of) + " 님 대신(위임)" : "",
    a.sole_approver ? "내 요청 — 결정할 다른 결재권자가 없음" : "",
  ].filter(Boolean).join(" · ");
  const hasBrief = _DECISION_BRIEF_KINDS.includes(a.subject_type);
  const hasContent = !!(a.content || a.has_content);
  // 카드마다 한 구역(section) — 주 단추는 카드의 "승인" 하나(2026-12-07, 한 구역에 주 단추 하나 규칙)
  return '<section class="decision-card" data-decision-card="' + a.id + '" aria-label="결재 ' + a.id + '">' +
    '<div class="dc-head"><span class="gate-badge gate-info">' + esc(a.subject_label || label(a.subject_type)) + "</span> <b>" + what + "</b> " + task +
    (meta ? '<div class="muted dc-meta">' + meta + "</div>" : "") + "</div>" +
    (hasBrief ? '<div class="dc-brief" data-dc-brief="' + a.id + '">' + (o.lazyBrief ? '<button type="button" class="small" data-dc-load-brief="' + a.id + '">결재 도우미 보기</button>' : '<p class="muted">결재 도우미 불러오는 중…</p>') + "</div>" : "") +
    (hasContent ? '<details class="dc-content" data-dc-content="' + a.id + '"' + (o.openContent ? " open" : "") + "><summary>" +
      (a.subject_type === "assignment" ? "요청 내용 보기" : "결과물 보기") + '</summary><div class="dc-body"><p class="muted">불러오는 중…</p></div></details>' : "") +
    '<div class="dc-decide">' +
    '<div class="dc-chips" role="group" aria-label="반려 사유 고르기">' + REJECT_REASON_CHIPS.map(r =>
      '<button type="button" class="small dc-chip" data-dc-chip="' + a.id + '">' + esc(r) + "</button>").join("") + "</div>" +
    '<div class="actions"><input class="dc-reason" aria-label="결재 사유" placeholder="' + (isKnowledge ? "사유(반려 시 필수)" : "사유(반려 시 필수 — 작성자에게 전달)") +
    '" data-decide-reason-for="' + a.id + '">' +
    '<button class="small primary" data-decide="' + a.id + '" data-approve="1">승인</button>' +
    '<button class="small danger" data-decide="' + a.id + '" data-approve="0">반려</button></div></div></section>';
}

// 카드 묶음에 동작을 붙인다 — 도우미 자동 불러오기(앞의 몇 장만), 결과물 펼치면 그때 불러오기, 사유 칩, 승인·반려.
// 승인 전에 AI의 질문에 적은 답을 보낸다 — 하나도 안 적었으면 그래도 승인할지 묻는다. 그만두면 false.
async function _sendOpenAnswers(card, approvalId) {
  const inputs = card ? [...card.querySelectorAll("[data-open-answer]")] : [];
  if (!inputs.length) return true;
  const answers = inputs.map(i => ({ question: i.dataset.openAnswer, answer: i.value.trim() })).filter(x => x.answer);
  if (!answers.length) return confirmModal("AI가 확인을 요청한 " + inputs.length + "개에 답하지 않았습니다. 이대로 승인하면 AI가 추정해서 진행해 결과가 빗나갈 수 있습니다. 승인할까요?");
  await api("POST", "/api/approvals/" + approvalId + "/answers", { answers });
  return true;
}

// 지식 베이스에서 답 찾기(2026-12-10) — 찾은 답과 출처를 보여 주고, "이 답 쓰기"를 눌러야 칸에 들어간다. 저장은 사람이 한다.
const ANSWER_FINDER_HTML = '<div class="u-mt-05"><button type="button" class="small" data-answer-find>💡 지식 베이스에서 답 찾기</button> ' +
  '<span class="muted" data-answer-find-msg aria-live="polite"></span></div>';
document.addEventListener("click", async (ev) => {
  const use = ev.target.closest && ev.target.closest("[data-answer-use]");
  if (use) {
    const box = use.closest("[data-answer-hint]");
    const field = box.previousElementSibling && box.previousElementSibling.querySelector("[data-open-answer]");
    if (field) { field.value = use.dataset.answerUse; box.remove(); field.focus(); }
    return;
  }
  const btn = ev.target.closest && ev.target.closest("[data-answer-find]");
  if (!btn) return;
  const card = btn.closest("[data-answer-card], [data-decision-card]");
  if (!card) return;
  const id = card.dataset.answerCard || card.dataset.decisionCard;
  const msg = btn.parentElement.querySelector("[data-answer-find-msg]");
  btn.disabled = true;
  msg.textContent = "지식 베이스에서 찾는 중… (1분쯤 걸릴 수 있습니다)";
  try {
    const r = await api("POST", "/api/approvals/" + id + "/answer-suggestions");
    card.querySelectorAll("[data-answer-hint]").forEach(x => x.remove());
    const fields = [...card.querySelectorAll("[data-open-answer]")];
    r.items.forEach(s => {
      const field = fields.find(f => f.dataset.openAnswer === s.question);
      if (field) field.closest("label").insertAdjacentHTML("afterend", '<div class="muted u-mt-02" data-answer-hint>💡 ' + esc(s.answer) +
        (s.quote ? '<br>근거: “' + esc(s.quote) + "”" : "") + " — 출처: " + esc(s.source) + ' <button type="button" class="small" data-answer-use="' + escAttr(s.answer) + '">이 답 쓰기</button></div>');
    });
    msg.textContent = r.message || (r.items.length + "개를 찾았습니다 — 맞는지 확인하고 쓰세요.");
  } catch (e) { msg.textContent = e.message; }
  btn.disabled = false;
});

// AI가 물은 것에 요청한 사람이 답하는 카드(2026-12-10) — 결재자가 아니어도 답한다. 인박스와 협업 워크스페이스가 같이 쓴다.
function answerCardHtml(q) {
  return '<section class="decision-card" data-answer-card="' + q.approval_id + '" aria-label="AI의 질문"><div class="dc-head"><span class="gate-badge gate-warn">❓ AI의 질문</span> <b>' +
    esc(q.title || "답이 필요합니다") + '</b><div class="muted dc-meta">답하면 다음 단계에 그대로 전달됩니다. 결재자가 승인하기 전까지 적을 수 있고, 비우면 AI가 추정합니다.</div></div>' +
    q.questions.map((t, i) => '<label class="u-block u-mt-05">' + (i + 1) + ". " + esc(t) +
      '<input class="u-full" data-open-answer="' + escAttr(t) + '" placeholder="답(모르면 비워 두세요)"></label>').join("") + ANSWER_FINDER_HTML +
    '<div class="actions u-mt-05"><button type="button" class="small primary" data-answer-save="' + q.approval_id + '">답 보내기</button></div></section>';
}
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-answer-save]");
  if (!btn) return;
  const card = btn.closest("[data-answer-card]");
  const answers = [...card.querySelectorAll("[data-open-answer]")].map(i => ({ question: i.dataset.openAnswer, answer: i.value.trim() })).filter(x => x.answer);
  if (!answers.length) { showMsg("global-msg", "답을 하나 이상 적어 주세요.", "error"); return; }
  btn.disabled = true;
  try {
    await api("POST", "/api/approvals/" + btn.dataset.answerSave + "/answers", { answers });
    showMsg("global-msg", "답을 보냈습니다 — 승인되면 다음 단계가 이 답을 따릅니다.", "ok");
    card.remove();
  } catch (e) { btn.disabled = false; showMsg("global-msg", e.message, "error"); }
});

function bindDecisionCards(root, rows, onDone, opts) {
  const o = opts || {};
  const byId = {};
  (rows || []).forEach(a => { byId[a.id] = a; });
  const loadBrief = async (id) => {
    const slot = root.querySelector('[data-dc-brief="' + id + '"]');
    if (!slot) return;
    slot.innerHTML = '<p class="muted">결재 도우미 불러오는 중…</p>';
    try {
      const b = await api("GET", "/api/approvals/" + id + "/brief");
      slot.innerHTML = b.supported ? approvalBriefHtml(b) : "";
      // 한꺼번에 승인할 수 있는가(2026-12-07, UX 개선 P0-4b) — 위험 낮음 + 숫자 확인 없음 + 승인 뒤 실행 동작 없음
      const card = root.querySelector('[data-decision-card="' + id + '"]');
      if (card && b.supported) {
        card.dataset.bulkOk = (b.risk && b.risk.level === "low" && !(b.numeric_review || []).length && !(b.open_questions || []).length && !b.action &&
          !(b.tool_requests || []).length) ? "1" : "0";
        if (o.onBriefLoaded) o.onBriefLoaded();
      }
      // 카드의 주 단추는 "승인" — "승인하고 실행"은 그 옆의 두 번째 선택
      slot.querySelectorAll("[data-approve-run]").forEach(x => x.classList.remove("primary"));
    } catch (_) { slot.innerHTML = ""; }  // 도우미 없이도 결정할 수 있다
  };
  let auto = 0;
  root.querySelectorAll("[data-dc-brief]").forEach(slot => {
    if (slot.querySelector("[data-dc-load-brief]")) return;
    if (auto < (o.autoBriefs === undefined ? 6 : o.autoBriefs)) { auto += 1; loadBrief(Number(slot.dataset.dcBrief)); }
    else slot.innerHTML = '<button type="button" class="small" data-dc-load-brief="' + slot.dataset.dcBrief + '">결재 도우미 보기</button>';
  });
  root.addEventListener("click", (ev) => {
    const lb = ev.target.closest && ev.target.closest("[data-dc-load-brief]");
    if (lb && root.contains(lb)) loadBrief(Number(lb.dataset.dcLoadBrief));
    const chip = ev.target.closest && ev.target.closest("[data-dc-chip]");
    if (chip && root.contains(chip)) {
      const input = root.querySelector('[data-decide-reason-for="' + chip.dataset.dcChip + '"]');
      if (input) { input.value = input.value ? input.value + " / " + chip.textContent : chip.textContent; input.focus(); }
    }
  });
  root.querySelectorAll("[data-dc-content]").forEach(det => {
    const fill = async () => {
      const a = byId[Number(det.dataset.dcContent)];
      const body = det.querySelector(".dc-body");
      if (!a || !body || body.dataset.loaded) return;
      try {
        if ((!a.content && a.has_content) || (a.subject_type === "pipeline_run_stage" && a.can_edit_output === undefined)) {
          Object.assign(a, await api("GET", "/api/approvals/" + a.id + "/content"));
        }
        body.dataset.loaded = "1";
        body.innerHTML = _stageEditBarHtml(a) + '<div class="stage-edit-slot"></div>' + renderContent(a.content, a.content_type || "text");
        _bindStageEdit(body, a, () => { a.content = null; a.can_edit_output = undefined; delete body.dataset.loaded; fill(); });
      } catch (e) { body.innerHTML = '<p class="msg error">' + esc(e.message || "") + "</p>"; }
    };
    det.addEventListener("toggle", () => { if (det.open) fill(); });
    if (det.open) fill();
  });
  root.querySelectorAll("[data-decide]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.decide;
      const reasonInput = root.querySelector('[data-decide-reason-for="' + id + '"]');
      const reason = reasonInput ? reasonInput.value.trim() : "";
      btn.disabled = true;
      try {
        const card = root.querySelector('[data-decision-card="' + id + '"]');
        if (btn.dataset.approve === "1" && !(await _sendOpenAnswers(card, id))) { btn.disabled = false; return; }
        const done = await decideApproval(id, { approve: btn.dataset.approve === "1", reason: reason || null });
        if (done === null) { btn.disabled = false; return; }  // 숫자 확인·되돌릴 단계 고르기에서 취소
        if (done.start_error) showMsg("global-msg", "승인했습니다. ⚠ " + done.start_error + " — 작업 화면에서 실행하세요.", "error");
        else showMsg("global-msg", btn.dataset.approve === "1" ? "승인했습니다." : "반려했습니다 — 사유가 작성자에게 전달됩니다.", "ok");
        if (card) card.remove();
        if (onDone) onDone(id);
      } catch (e) { btn.disabled = false; showMsg("global-msg", e.message, "error"); }
    };
  });
}
