/* global AUTONOMY_LABELS, GATE_SHORT_NAMES, ME, ORG_POLICY:writable, QUALITY_FINDING_TEXT, ROLE_NAMES, TABS */
/* global _costCategoriesLine, agentOverviewLink, api, confirmModal, currentTab, empIdInputAttrs, esc, escAttr */
/* global fmtTime, helpBox, refresh, renderDeckDefaultsForm, selectTab, showMsg, table, textInputModal */
/* exported _postmortemFormHtml, renderAdmin, renderEvaluationConfig, renderOpsReview, renderSystemStatus */
/* ---------- 관리자 ---------- */

// 조직 정책 — 사번 형식(2026-11-21). 정규식은 서버(Python re)가 전체 일치로 검사한다.
function orgPolicyFormHtml() {
  const p = ORG_POLICY.employee_id || {};
  return '<section class="card"><h2>조직 정책 — 사번 형식</h2>' +
    '<p class="muted">사번 입력 검사에 쓰는 형식(정규식, 전체 일치)과 입력란에 보여 줄 설명입니다. ' +
    '비우고 저장하면 기본값(숫자 8~12자리)으로 돌아갑니다. 이미 등록된 사번은 바뀌지 않으며, 새 형식에 맞지 않는 건수를 알려 드립니다.</p>' +
    '<form class="inline" id="org-policy-form">' +
    '<input id="op-pattern" placeholder="정규식(예: ^EMP-\\d{6}$)" value="' + escAttr(p.is_default ? "" : (p.pattern || "")) + '" class="u-px-260">' +
    '<input id="op-hint" placeholder="설명(예: EMP- 뒤 숫자 6자리)" value="' + escAttr(p.is_default ? "" : (p.hint || "")) + '" class="u-px-240">' +
    '<button class="primary" type="submit">저장</button>' +
    '<span class="muted">현재: ' + esc(p.hint || "숫자 8~12자리") + (p.is_default ? " (기본값)" : " · " + esc(p.pattern || "")) + '</span>' +
    '</form>' +
    // 결과물 언어(2026-11-22, 하드코딩·스텁 점검 4순위)
    (() => {
      const lang = ORG_POLICY.output_language || { code: "ko", options: [{ code: "ko", name: "한국어" }] };
      return '<h3>결과물 언어</h3>' +
        '<p class="muted">에이전트가 결과물을 쓰는 언어입니다. 한국어가 아니면 모든 에이전트에 그 언어로 쓰라고 지시하고, ' +
        '한국어 전용 자동 교정(한자·가나 등을 한국어로 바꾸는 기능)은 꺼집니다.</p>' +
        '<form class="inline" id="output-language-form"><select id="op-language" aria-label="출력 언어">' +
        lang.options.map(o => '<option value="' + escAttr(o.code) + '"' + (o.code === lang.code ? " selected" : "") + ">" + esc(o.name) + "</option>").join("") +
        '</select><button class="primary" type="submit">저장</button></form>';
    })() +
    // AI 배정 결재(2026-12-07, UX 개선 P0-3)
    (() => {
      const ai = ORG_POLICY.ai_assignment || { mode: "required", options: [] };
      const lim = ORG_POLICY.run_limits || {};
      return '<h3>구성원의 파이프라인 실행 한도</h3>' +
        '<p class="muted">구성원은 매니저를 거치지 않고 파이프라인을 바로 실행할 수 있습니다. 한 사람이 AI를 독차지하지 않게 한도를 둡니다(0이면 한도 없음, admin·manager는 한도 없음).</p>' +
        '<form class="inline" id="run-limits-form"><label>동시에 <input type="number" min="0" max="1000" class="u-px-70" id="rl-concurrent" value="' + escAttr(String(lim.member_concurrent_runs ?? "")) + '">개</label> ' +
        '<label>하루 <input type="number" min="0" max="1000" class="u-px-70" id="rl-daily" value="' + escAttr(String(lim.member_daily_runs ?? "")) + '">번</label> <button class="primary" type="submit">저장</button></form>' +
        '<h3>AI에게 맡길 때 결재</h3>' +
        '<p class="muted">기본은 AI 에이전트·파이프라인에 결재 없이 바로 맡기고, 사람의 판단은 결과물 결재에서 합니다. "결재를 거친다"로 바꾸면 배정·파이프라인 실행 모두 상사의 결재를 받아야 시작합니다. 사람·팀 배정은 늘 결재를 거칩니다. 바꾸면 활동 기록에 남습니다.</p>' +
        '<form class="inline" id="ai-assignment-form"><select id="op-ai-assignment" aria-label="AI 배정 결재">' +
        (ai.options || []).map(o => '<option value="' + escAttr(o.mode) + '"' + (o.mode === ai.mode ? " selected" : "") + ">" +
          (o.mode === "skip" ? "결재 없이 바로 시작(결과물만 결재)" : "AI에게 맡길 때도 결재를 거친다") + "</option>").join("") +
        '</select><button class="primary" type="submit">저장</button></form>';
    })() +
    // 발표자료 기본값(2026-12-08) — 할 일에 옵션이 없을 때·대화에서 만든 발표자료에 쓴다
    '<h3>발표자료 기본값</h3>' +
    '<p class="muted">HTML 발표자료의 회사 기본 테마·강조색·꼬리말·쪽 번호와 내용 조건입니다. 사용자는 업무마다 바꿀 수 있고, 이미 만든 발표자료는 "테마 바꾸기"로 바꿉니다. 바꾸면 활동 기록에 남습니다.</p>' +
    '<div id="deck-defaults-slot"><p class="muted">불러오는 중…</p></div>' +
    '</section>';
}

// 기본 구성 점검(2026-11-23, P2-10 — `config_check.py`). 운영 DB를 지금 코드의 기본 구성과 비교해
// 빠진 것(단계 참여 역할·Agent 기본 스킬·기본 스킬/도구)은 골라 반영하고, 값이 다른 것은 보여만 준다.
async function renderConfigCheckSection() {
  const box = document.getElementById("config-check-section");
  if (!box) return;
  let items;
  try { items = await api("GET", "/api/admin/config-check"); }
  catch (e) { box.innerHTML = '<h2>기본 구성 점검</h2><p class="muted">' + esc(e.message) + "</p>"; return; }
  const fixable = items.filter(i => i.fixable);
  const rows = items.map(i =>
    "<tr><td>" + (i.fixable ? '<input type="checkbox" class="cfg-item" value="' + escAttr(i.id) + '" checked>' : "") + "</td>" +
    "<td>" + esc(i.target) + "</td><td>" + esc(i.detail) + "</td><td>" + (i.fixable ? "반영 가능" : "직접 확인") + "</td></tr>"
  ).join("");
  box.innerHTML = "<h2>기본 구성 점검</h2>" +
    '<p class="muted">운영 중인 파이프라인·에이전트·스킬·도구를 지금 버전의 기본 구성과 비교합니다. 업그레이드 뒤 기본 구성에 추가된 것은 기존 데이터에 자동으로 들어가지 않으므로, 여기서 빠진 것을 골라 반영하세요. 값이 다른 항목은 관리자가 일부러 바꿨을 수 있어 표시만 합니다(고치려면 해당 관리 화면에서 직접).</p>' +
    (items.length
      ? '<div class="table-wrap"><table><thead><tr><th></th><th>대상</th><th>차이</th><th>처리</th></tr></thead><tbody>' + rows + "</tbody></table></div>" +
        (fixable.length ? '<button class="primary" id="cfg-apply">선택한 항목 반영</button>' : "")
      : '<p class="muted">기본 구성과 다른 곳이 없습니다.</p>');
  const btn = document.getElementById("cfg-apply");
  if (btn) btn.addEventListener("click", async () => {
    const ids = [...box.querySelectorAll(".cfg-item:checked")].map(c => c.value);
    if (!ids.length) { showMsg("global-msg", "반영할 항목을 고르세요.", "error"); return; }
    try {
      const r = await api("POST", "/api/admin/config-check/apply", { item_ids: ids });
      showMsg("global-msg", r.applied.length + "건을 반영했습니다.", "ok");
      renderConfigCheckSection();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

// 분기 운영 리뷰(3.4, 2026-12-16) — 재인증(2.4)·퇴역 심사(2.5)·지식 티어 승급(1.3)·비용 7범주(1.4)를 한 화면에.
// 새 알림·새 상태가 아니라 각 기능이 이미 계산해 둔 것을 모아 보여주기만 한다.
async function renderQuarterlyReviewSection() {
  const box = document.getElementById("quarterly-review-section");
  if (!box) return;
  let r;
  try { r = await api("GET", "/api/quarterly-review"); }
  catch (e) { box.innerHTML = '<h2>분기 운영 리뷰</h2><p class="muted">' + esc(e.message) + "</p>"; return; }
  const list = (items, text) => items.length
    ? "<ul class=\"muted help-list\">" + items.map(text).join("") + "</ul>"
    : '<p class="muted">없습니다.</p>';
  box.innerHTML = "<h2>분기 운영 리뷰</h2>" +
    helpBox('<ul class="muted help-list"><li>분기마다 한 번 훑어보는 체크리스트입니다 — 새 회의체가 아니라, 이미 인박스·각 화면에 흩어진 신호를 한곳에 모았을 뿐입니다.</li></ul>') +
    "<h3>재인증 미달(최근 90일)</h3>" +
    list(r.requalification_failures, f => "<li>" + esc(f.name) + " — " + esc((f.short || []).join(", ")) + "</li>") +
    "<h3>퇴역 심사 대상(재작업률 20% 초과가 2분기 연속)</h3>" +
    list(r.retirement_candidates, c => "<li>" + esc(c.name) + " — " +
      c.quarters.map(q => q.quarter_start + ": " + Math.round((q.rework_rate || 0) * 100) + "%").join(" → ") + (c.decide ? ' <span class="gate-warn">세 분기 연속 — 퇴역 여부를 정하세요</span>' : "") + "</li>") +
    "<h3>지식 티어 승급 검토</h3>" +
    list(r.tier_promotions_due, d => "<li>" + esc(d.filename) + " — " + esc(d.tier_label) + " → " +
      esc({ medium: "중기", long: "장기" }[d.next_tier] || d.next_tier) + "(" + d.due_on + " 기한)</li>") +
    // 운영 표준 Stage D(2026-12-17) — 자동 채점 보정(EVD-04)·표본률(EVD-06)·검토 안 된 외부 도구(SEC-04)·벤더 위험(GOV-05)
    "<h3>자동 채점 보정(사람 판정과 일치도)</h3>" + (r.calibration && r.calibration.gates ? table(["기준", "표본", "카파", "판단"],
      Object.entries(r.calibration.gates).map(([g, v]) => [esc(g), String(v.n), v.kappa === null ? "—" : v.kappa.toFixed(2),
        v.ok === null ? '<span class="muted">표본 ' + r.calibration.min_samples + "건 미만</span>" : v.ok ? '<span class="gate-ok">기준 충족</span>' : '<span class="gate-warn">미달 — 증거에서 뺌</span>']),
      { empty: "사람이 결재한 평가 결과가 없습니다." }) : '<p class="muted">계산할 수 없습니다.</p>') +
    '<p class="muted">같은 계산(최근 90일)의 Gate별 일치율·놓친 반려·권장 기준은 <button class="small" data-go="evalconfig">평가 기준 › 사람 판정과 비교</button>에 있습니다.</p>' +
    "<h3>표본 사후 검토 간격</h3>" + list(r.sample_rates || [], s => "<li>파이프라인 #" + s.template_id + " — " + s.every + "건마다 1건 · " + esc(s.why) + "</li>") +
    "<h3>출처·검토가 없는 외부 도구</h3>" + list(r.unreviewed_tools || [], t => "<li>" + esc(t.name) + " (" + esc(t.kind) + ")</li>") +
    "<h3>벤더 계약 위험</h3>" + list(r.vendor_risks || [], v => "<li>" + esc(v.provider) + " — " + esc(v.item) + " · " + esc(v.why) + "</li>") +
    "<h3>조직이 아직 확인하지 않은 항목</h3>" + list(r.org_checks_open || [], c => "<li>" + esc(c.clause) + " — " + esc(c.title) + "</li>") +
    "<h3>비용 7범주</h3>" + _costCategoriesLine(r.cost_categories);
    const box2 = document.getElementById("sole-approver-section");
    if (box2) box2.innerHTML = "<h2>자기요청승인금지 예외(5.3)</h2>" +
      helpBox('<ul class="muted help-list"><li>결정할 다른 결재권자가 없어 요청자 본인이 결정한 건입니다 — 이해상충 방지 장치의 예외라 분기마다 반드시 훑어봅니다.</li></ul>') +
      list(r.sole_approver_exceptions, e => "<li>" + esc(e.actor_name || "#" + e.actor_id) + " · " + esc(e.subject_type) + " #" + esc(e.subject_id) + " · " + esc(e.at) + "</li>");
    const boxSelf = document.getElementById("self-signed-section");  // ACC-03(2026-12-17)
    if (boxSelf) boxSelf.innerHTML = "<h2>에이전트 자기 서명 예외</h2>" +
      helpBox('<ul class="muted help-list"><li>등급 상향·정지 해제·퇴역은 그 에이전트의 책임자가 아닌 관리자가 서명합니다. 관리자가 한 명뿐이라 책임자 본인이 서명했거나, 강한 증거가 모자란데 혼자 올린 건입니다 — 분기마다 근거를 다시 봅니다.</li></ul>') +
      list(r.self_signed_exceptions || [], e => "<li>" + esc(e.name || "#" + e.agent_id) + " · " + esc(e.action || "") + " · " + esc(e.username || "#" + e.actor_id) +
        " · " + esc(e.reason || "") + " · " + esc(fmtTime(e.created_at)) + "</li>");
    const boxDrill = document.getElementById("halt-drill-section");  // LCY-09(2026-12-17)
    const hd = r.halt_drills || { drills: [], undrilled: [], no_fallback: [] };
    if (boxDrill) boxDrill.innerHTML = "<h2>정지 훈련·대체 담당자</h2>" +
      helpBox('<ul class="muted help-list"><li>자동 실행 에이전트는 분기마다 한 번 정지 훈련을 합니다(멈추면 실제로 막히는지, 걸린 시간). 멈췄을 때 일을 넘겨받을 대체 담당자도 정해 둡니다.</li></ul>') +
      "<h3>최근 훈련</h3>" + list(hd.drills, d => "<li>" + esc(d.name || "#" + d.agent_id) + " · " + (d.blocked ? '<span class="gate-ok">차단 확인</span>' : '<span class="gate-warn">막히지 않음</span>') +
        " · " + esc(String(d.elapsed_ms)) + "ms · " + esc(fmtTime(d.at)) + "</li>") +
      "<h3>훈련 기록이 없는 자동 실행 에이전트</h3>" + list(hd.undrilled, a => "<li>" + esc(a.name) + "</li>") +
      "<h3>대체 담당자가 없는 자동 실행 에이전트</h3>" + list(hd.no_fallback, a => "<li>" + esc(a.name) + "</li>") +
      "<h3>사람이 알아채고 멈추기까지</h3>" + list(hd.stop_times || [], a => "<li>" + esc(a.name) + " · " + a.stop_minutes + "분 · " + esc(fmtTime(a.stop_measured_at)) + "</li>") +
      ((hd.no_stop_time || []).length ? '<p class="muted">재지 않은 자동 실행 에이전트: ' + esc(hd.no_stop_time.map(a => a.name).join(", ")) + " — \"AI 에이전트 관리\"의 ⚙ 설정 › 운영 탭에서 적습니다.</p>" : "");
    const boxInc = document.getElementById("incident-section");  // LCY-10(2026-12-17)
    if (boxInc) {
      const STEP_LABELS = { contain: "정지·보존", scope: "영향 범위 산정", remedy: "고객 시정", report: "신고 의무 확인", cause: "원인 분류·재인증" };
      const roles = r.incident_roles || {};
      boxInc.innerHTML = "<h2>사고 대응 — 다섯 단계와 역할표</h2>" +
        helpBox('<ul class="muted help-list"><li>킬스위치 한 번이 사고 한 건입니다. 정지·보존 → 영향 범위 산정(24시간 안) → 고객 시정 → 신고 의무 확인 → 원인 분류·재인증 순서로 처리합니다. 단계마다 담당자를 미리 정해 두면 그 사람의 인박스로 갑니다(정하지 않으면 관리자).</li></ul>') +
        "<h3>진행 중인 사고</h3>" + list(r.open_incidents || [], p => "<li>" + esc(p.name) + " · " + esc(fmtTime(p.halted_at)) + " · 다음: " + esc(STEP_LABELS[p.next] || p.next) +
          (p.scope_overdue ? ' <span class="gate-warn">영향 범위 24시간 초과</span>' : "") + "</li>") +
        "<h3>역할표</h3>" + Object.keys(STEP_LABELS).filter(k => k !== "contain").map(k =>
          '<label>' + STEP_LABELS[k] + ' <select data-incident-role="' + k + '"><option value="">관리자</option>' +
          (r.role_candidates || []).map(u => '<option value="' + u.id + '"' + (u.id === roles[k] ? " selected" : "") + ">" + esc(u.username) + "</option>").join("") +
          "</select></label>").join(" ") + ' <button class="small" data-incident-roles-save>역할표 저장</button>';
      const save = boxInc.querySelector("[data-incident-roles-save]");
      if (save) save.onclick = async () => {
        const body = {};
        boxInc.querySelectorAll("[data-incident-role]").forEach(s => { body[s.dataset.incidentRole] = s.value ? Number(s.value) : null; });
        try { await api("PUT", "/api/incident-roles", body); showMsg("global-msg", "사고 대응 역할표를 저장했습니다.", "ok"); }
        catch (e) { showMsg("global-msg", e.message, "error"); }
      };
    }
    const box3 = document.getElementById("cross-check-section");
    if (box3) box3.innerHTML = "<h2>이중 확인 체계(3.2)</h2>" +
      helpBox('<ul class="muted help-list"><li>킬스위치 발동·재인증 강등은 발동 24시간 안에 다른 사람이 재확인해야 합니다 — 한쪽이 발동하면 다른 쪽이 재확인하는 교차검증입니다.</li></ul>') +
      list(r.overdue_cross_checks, c => "<li>" + esc(c.name) + " — " + esc(c.action === "agent_halted" ? "긴급정지" : "재인증 강등") +
        " <button class=\"small\" data-cross-check=\"" + c.agent_id + "\" data-cross-check-action=\"" + esc(c.action) + "\">재확인</button></li>");
    const box4 = document.getElementById("postmortem-section");
    if (box4) box4.innerHTML = "<h2>사고 포스트모템(3.5)</h2>" +
      helpBox('<ul class="muted help-list"><li>킬스위치를 누른 사고는 백서의 다섯 함정(법적·보안·시장·사람·기술한계) 중 어디에 해당하는지 분류하고 재발 방지 항목을 적어야 끝납니다.</li></ul>') +
      (r.missing_postmortems.length === 0 ? '<p class="muted">누락 없음</p>' :
      list(r.missing_postmortems, m => "<li>" + esc(m.name) + " · " + esc(fmtTime(m.created_at)) + _postmortemFormHtml(m.agent_id) + "</li>"));
}

// 사고 포스트모템 작성 폼(3.5, 2026-12-16) — 인박스 카드·분기 리뷰 양쪽에서 똑같이 쓴다.
const _PITFALL_LABELS = { "법적": "법적 함정", "보안": "보안 함정", "시장": "시장 함정", "사람": "사람 함정", "기술": "기술한계 함정" };
function _postmortemFormHtml(agentId) {
  return '<div class="pm-form"><select data-pm-category="' + agentId + '">' +
    Object.entries(_PITFALL_LABELS).map(([k, v]) => '<option value="' + k + '">' + esc(v) + "</option>").join("") + "</select>" +
    '<textarea class="u-full u-resize-v" rows="2" data-pm-summary="' + agentId + '" placeholder="무슨 일이 있었나"></textarea>' +
    '<textarea class="u-full u-resize-v" rows="2" data-pm-prevention="' + agentId + '" placeholder="재발 방지 항목"></textarea>' +
    '<button class="small" data-pm-submit="' + agentId + '">작성</button></div>';
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-pm-submit]");
  if (!b) return;
  const agentId = b.dataset.pmSubmit;
  const form = b.closest(".pm-form");
  const category = form.querySelector("[data-pm-category]").value;
  const summary = form.querySelector("[data-pm-summary]").value.trim();
  const prevention = form.querySelector("[data-pm-prevention]").value.trim();
  try {
    await api("POST", "/api/agent-pool/" + agentId + "/postmortems", { category, summary, prevention });
    showMsg("global-msg", "포스트모템을 작성했습니다.", "ok");
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});

// AI 자산 중앙 인벤토리(1.1, 2026-12-16) — 에이전트·도구·모델 세 표를 리스크 등급과 함께 교차 조회.
const _RISK_TIER_LABEL = { high: "고위험", low: "저위험" };
function _riskTierToggleHtml(kind, id, tier) {
  return '<span class="gate-badge ' + (tier === "high" ? "gate-warn" : "gate-ok") + '">' + _RISK_TIER_LABEL[tier] + "</span> " +
    '<button class="small" data-set-risk-tier="' + kind + ":" + id + '" data-risk-tier="' + (tier === "high" ? "low" : "high") + '">' +
    (tier === "high" ? "저위험으로" : "고위험으로") + "</button>";
}
async function renderAssetInventorySection() {
  const box = document.getElementById("asset-inventory-section");
  if (!box) return;
  let r;
  try { r = await api("GET", "/api/asset-inventory"); }
  catch (e) { box.innerHTML = '<h2>AI 자산 인벤토리</h2><p class="muted">' + esc(e.message) + "</p>"; return; }
  box.innerHTML = "<h2>AI 자산 인벤토리</h2>" +
    helpBox('<ul class="muted help-list"><li>에이전트·도구·모델 세 표를 공통 리스크 등급과 함께 한 화면에서 교차 조회합니다 — ' +
      '고위험 에이전트는 자율 등급을 올릴 때 admin 혼자가 아니라 책임자 확인도 필요합니다(5.2).</li></ul>') +
    "<p class=\"muted\">전체 " + (r.agents.length + r.tools.length + r.models.length) + "건 중 고위험 " + r.high_risk_count + "건</p>" +
    "<h3>에이전트</h3>" +
    table(["이름", "자율 등급", "책임자", "리스크"], r.agents.map(a =>
      [agentOverviewLink(a.id, a.name), esc(AUTONOMY_LABELS[a.autonomy] || a.autonomy), esc(a.owner || "-"), _riskTierToggleHtml("agent", a.id, a.risk_tier)])) +
    "<h3>도구</h3>" +
    table(["이름", "종류", "사람 확인", "리스크"], r.tools.map(t =>
      [esc(t.name), esc(t.kind), esc(t.approval), _riskTierToggleHtml("tool", t.id, t.risk_tier)])) +
    "<h3>모델</h3>" +
    table(["제공자", "이름", "리스크"], r.models.map(m =>
      [esc(m.provider), esc(m.name), _riskTierToggleHtml("model", m.id, m.risk_tier)]));
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-set-risk-tier]");
  if (!b) return;
  const [kind, id] = b.dataset.setRiskTier.split(":");
  const path = { agent: "/api/agent-pool/", tool: "/api/tool-pool/", model: "/api/model-registry/" }[kind] + id + "/risk-tier";
  try {
    await api("PUT", path, { risk_tier: b.dataset.riskTier });
    showMsg("global-msg", "리스크 등급을 바꿨습니다.", "ok");
    renderAssetInventorySection();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});

// 평가 기준 설정(2026-11-25 — `evaluation_config.py`, admin). Agent-Evaluator로 결과물을 채점할 때 쓰는 기준을 바꾼다.
// 바꾸면 다음 평가부터 적용된다(이미 기록된 평가는 다시 채점하지 않음).
const _GATE_NAMES = { A: "목표 달성", B: "행동 무결성", C: "신뢰성", D: "성능 계약", E: "보안 경계", F: "다중 에이전트 협업", G: "관측성" };
// 모델·파이프라인별 덮어쓰기 행(2026-11-25, P1-10)
function _ecOverrideRowHtml(ov, gateIds, templates, profiles) {
  const target = ov.provider ? "provider:" + ov.provider : (ov.pipeline_template_id ? "pipeline:" + ov.pipeline_template_id : "");
  const opts = [["", "대상 선택"], ["provider:ollama", "모델: 로컬(Ollama)"], ["provider:openai", "모델: OpenAI"], ["provider:anthropic", "모델: Anthropic"]]
    .concat((templates || []).map(t => ["pipeline:" + t.id, "파이프라인: " + t.name]));
  return '<tr class="ec-ov-row"><td><select class="ec-ov-target">' +
    opts.map(o => '<option value="' + escAttr(o[0]) + '"' + (o[0] === target ? " selected" : "") + ">" + esc(o[1]) + "</option>").join("") +
    "</select></td>" +
    '<td><input type="number" step="0.05" min="0" max="1" class="u-w-5 ec-ov-default" value="' + (ov.gate_default !== undefined ? ov.gate_default : "") + '" placeholder="그대로"></td>' +
    gateIds.map(g => '<td><input type="number" step="0.05" min="0" max="1" class="ec-ov-gate" data-gate="' + g + '" value="' +
      ((ov.gates || {})[g] !== undefined ? ov.gates[g] : "") + '" placeholder="-" class="u-w-42"></td>').join("") +
    // 평가 프로필 덮어쓰기(2026-12-07) — 파이프라인 대상에만 쓴다.
    '<td><select class="ec-ov-profile" aria-label="평가 프로필"><option value="">그대로</option>' +
    (profiles || []).filter(p => p[0] !== "auto").map(p => '<option value="' + escAttr(p[0]) + '"' + (ov.profile === p[0] ? " selected" : "") + ">" + esc(p[1]) + "</option>").join("") +
    "</select></td>" +
    '<td><button type="button" class="small danger ec-ov-del">삭제</button></td></tr>';
}

async function renderEvaluationConfig(content) {
  const [data, ecTemplates] = await Promise.all([
    api("GET", "/api/admin/evaluation-config"),
    api("GET", "/api/pipeline-templates").catch(() => []),
  ]);
  const cfg = data.config, def = data.defaults;
  const profiles = data.profiles || [];
  const ovRows = (cfg.overrides || []).map(ov => _ecOverrideRowHtml(ov, data.gate_ids, ecTemplates, profiles)).join("");
  const judge = cfg.judge || {};
  const gateRows = data.gate_ids.map(g =>
    "<tr><td><b>" + g + "</b> " + esc(_GATE_NAMES[g] || "") + "</td>" +
    '<td><input type="number" step="0.05" min="0" max="1" class="u-w-7 ec-gate" data-gate="' + g + '" value="' +
    (cfg.gates[g] !== undefined ? cfg.gates[g] : "") + '" placeholder="기본(' + cfg.gate_default + ')"></td></tr>'
  ).join("");
  content.innerHTML =
    '<section class="card"><h2>평가 기준</h2>' +
    '<p class="muted">에이전트 결과물을 채점할 때(Gate A-G, 평가 도구 Agent-Evaluator) 쓰는 기준입니다. 저장하면 <b>다음 평가부터</b> 적용되고, 이미 기록된 평가는 다시 채점하지 않습니다. ' +
    'Gate 기준을 바꾸면 결과물의 Gate 배지(통과/미통과), 인박스의 "품질 점검 미달 경고", 그 Gate를 판정에 쓰는 파이프라인 단계의 통과 여부가 함께 바뀝니다(기본 템플릿은 검토 단계가 Gate A를 씀).</p>' +
    '<form id="ec-form">' +
    '<h3>Gate별 통과 기준(0~1)</h3>' +
    '<p class="muted">비운 Gate는 기본 기준을 씁니다. 점수가 기준 이상이면 통과입니다.</p>' +
    '<label>기본 기준 <input class="u-w-7" type="number" step="0.05" min="0" max="1" id="ec-default" value="' + cfg.gate_default + '"></label>' +
    '<div class="table-wrap"><table><thead><tr><th>Gate</th><th>통과 기준</th></tr></thead><tbody>' + gateRows + "</tbody></table></div>" +
    '<h3>LLM 채점</h3>' +
    '<p class="muted">결과물 일부를 AI 모델이 직접 읽고 근거 설명을 채점해 규칙 기반 점수와 함께 Gate G(근거 설명)에 반영합니다(A·C는 규칙 점수만으로 사람 판정과 이미 맞아 그대로 둡니다 — 채점 이유는 평가 리포트에 남습니다). 이 플랫폼의 모델 큐·백업 모델·개인정보 규칙을 그대로 거치고, 작업 목록에 "평가 채점"으로 보입니다. 기본은 켬·비율 0.2(결과물 다섯 건에 한 번 모델 호출 하나)이고, 대화 답은 채점하지 않습니다. 다만 규칙 점검이 문제를 찾은 결과물(근거 없는 숫자·출처와 다른 인용·다루지 않은 조건 등)과 사람 승인을 받는 파이프라인 단계는 비율과 상관없이 늘 채점합니다. 모델을 비우면 <b>플랫폼 공통 기본 모델</b>로 채점합니다(없으면 채점 안 함). 결과물을 쓴 모델이 자기 답을 채점하면 후하게 보는 경향이 있어(평가 리포트가 알립니다), 독립적인 채점이 중요하면 다른 계열의 모델을 지정하세요. <b>G 반영 비중</b>은 근거 설명(Gate G)에서 LLM 채점이 차지하는 몫이고 나머지는 추론 표지 규칙 점수입니다.</p>' +
    '<label><input type="checkbox" id="ec-judge-enabled"' + (judge.enabled ? " checked" : "") + "> LLM 채점 사용</label> " +
    '<label>채점 비율 <input class="u-w-5" type="number" step="0.05" min="0" max="1" id="ec-judge-rate" value="' + (judge.sample_rate !== undefined ? judge.sample_rate : 0.2) + '"></label> ' +
    '<label>모델 종류 <select id="ec-judge-provider"><option value="">플랫폼 기본</option>' + ["ollama", "openai", "anthropic"].map(p => '<option value="' + p + '"' + (judge.provider === p ? " selected" : "") + ">" + p + "</option>").join("") + "</select></label> " +
    '<label>모델 이름 <input class="u-w-14" type="text" id="ec-judge-model" value="' + escAttr(judge.model || "") + '" placeholder="플랫폼 기본 모델"></label> ' +
    '<label>G 반영 비중 <input class="u-w-5" type="number" step="0.05" min="0" max="1" id="ec-judge-blend" value="' + (judge.blend_weight !== undefined ? judge.blend_weight : 0.7) + '"></label>' +
    // 독립 채점 모델(2026-12-09) — 결과물을 쓴 모델이 채점 모델과 같을 때만 대신 채점
    '<p class="muted"><b>독립 채점 모델</b>(선택) — 결과물을 쓴 모델이 위 채점 모델과 같을 때만 이 모델이 대신 채점합니다. 다른 모델이 쓴 결과물은 위 모델이 그대로 채점합니다. 비우면 늘 위 모델로 채점합니다. 다른 계열의 작은 모델이면 충분합니다(골든셋 실측: 7.8B 모델이 판정은 같고 3.4배 빨랐습니다).</p>' +
    '<label>독립 채점 모델 종류 <select id="ec-judge-ind-provider"><option value="">쓰지 않음</option>' + ["ollama", "openai", "anthropic"].map(p => '<option value="' + p + '"' + (judge.independent_provider === p ? " selected" : "") + ">" + p + "</option>").join("") + "</select></label> " +
    '<label>모델 이름 <input class="u-w-14" type="text" id="ec-judge-ind-model" value="' + escAttr(judge.independent_model || "") + '" placeholder="예: exaone3.5:7.8b"></label>' +
    // 단계적 공개(2026-12-09, UX P1-7) — 자주 바꾸는 Gate 기준·LLM 채점은 펼쳐 두고, 나머지는 접는다.
    '<details class="ec-advanced"><summary>고급 설정 — 모델·파이프라인별 덮어쓰기 · 응답 시간 · 추론 표지 · 감점 · 평가 프로필</summary>' +
    '<h3>모델·파이프라인별 덮어쓰기</h3>' +
    '<p class="muted">특정 모델 종류나 파이프라인에서만 다른 통과 기준을 씁니다. 비운 칸은 위 기준 그대로입니다. 우선순위: 위 기준 &lt; 모델 &lt; 파이프라인. ' +
    '모델 덮어쓰기는 그 실행의 AI 호출이 <b>모두</b> 그 종류였을 때만 적용됩니다. 예: 로컬 모델 실행은 응답 시간을 로컬 모델 기준(60초)으로 따로 재는데, 직접 정한 C·D 기준을 쓰려면 "모델: 로컬(Ollama)" 행에 C·D를 넣습니다.</p>' +
    '<div class="table-wrap"><table id="ec-ov-table"><thead><tr><th>대상</th><th>기본 기준</th>' +
    data.gate_ids.map(g => "<th>" + g + "</th>").join("") + "<th>평가 프로필(파이프라인)</th><th></th></tr></thead><tbody>" +
    (ovRows || '<tr class="table-empty"><td colspan="' + (data.gate_ids.length + 4) + '" class="muted">덮어쓰기가 없습니다 — 모든 실행에 위 기준을 씁니다.</td></tr>') +
    "</tbody></table></div>" +
    '<p><button type="button" class="small" id="ec-ov-add">덮어쓰기 추가</button></p>' +
    '<h3>응답 시간 SLA(Gate C·D)</h3>' +
    '<p class="muted">한 번의 AI 호출 기준입니다. 여러 호출로 이루어진 실행(파이프라인 단계·팀 실행)은 10분·30분, 호출이 모두 로컬 모델(Ollama)인 실행은 60초·120초 기준으로 잽니다(위 "모델: 로컬(Ollama)" 덮어쓰기로 C·D 기준을 정해 두면 여기 값을 그대로 씁니다).</p>' +
    '<label>p95 <input class="u-w-7" type="number" min="1" step="1" id="ec-p95" value="' + (cfg.sla_p95_ms / 1000) + '"> 초</label> ' +
    '<label>p99 <input class="u-w-7" type="number" min="1" step="1" id="ec-p99" value="' + (cfg.sla_p99_ms / 1000) + '"> 초</label>' +
    '<h3>추론 표지(Gate G)</h3>' +
    '<p class="muted">결과물에 이런 낱말이 있으면 근거를 밝히며 썼다고 봅니다. 평가 도구의 기본 표지(영어 중심, "따라서"·"왜냐하면")에 더해집니다. 한 줄에 하나(최대 30개).</p>' +
    '<textarea id="ec-markers" aria-label="근거 표지 낱말(한 줄에 하나)" rows="4" class="ec-markers">' + esc(cfg.reasoning_markers.join(String.fromCharCode(10))) + "</textarea>" +
    '<h3>도구 범위 위반 감점</h3>' +
    '<p class="muted">허용 범위 밖 도구를 쓰면 해당 점수에서 이만큼 뺍니다(0~1).</p>' +
    '<input class="u-w-7" type="number" step="0.05" min="0" max="1" id="ec-penalty" aria-label="감점 비율" value="' + cfg.scope_violation_penalty + '">' +
    '<h3>평가 프로필</h3>' +
    '<p class="muted">결과물 종류에 따라 해당하지 않는 Gate를 "측정 안 됨"으로 둡니다(예: 코드·표 결과물은 문장 속 근거로 재는 Gate G를 빼고, 여러 에이전트 협업에만 Gate F를 잽니다). "자동"이면 결과물을 보고 고릅니다. 파이프라인마다 다르게 쓰려면 위 덮어쓰기에서 고르세요.</p>' +
    '<select id="ec-profile" aria-label="평가 프로필">' + profiles.map(p => '<option value="' + escAttr(p[0]) + '"' + ((cfg.profile || "auto") === p[0] ? " selected" : "") + ">" + esc(p[1]) + "</option>").join("") + "</select>" +
    '</details>' +
    '<p><button class="primary" type="submit">저장</button> <button type="button" class="small" id="ec-reset">기본값으로 되돌리기</button></p>' +
    "</form>" +
    '<h3>평가 도구 CLI와 맞추기(.aoo/targets.json)</h3>' +
    '<p class="muted">평가 도구의 <code>agent-eval gate</code>가 읽는 목표 파일 형식으로 Gate 기준을 내보내거나 가져옵니다(SLA·추론 표지·모델·파이프라인별 덮어쓰기는 포함되지 않음).</p>' +
    '<p><a class="small" href="/api/admin/evaluation-config/targets.json">targets.json 내려받기</a></p>' +
    '<textarea id="ec-targets" rows="4" style="width:100%;max-width:28rem" placeholder="targets.json 내용을 붙여 넣기"></textarea>' +
    '<p><button type="button" class="small" id="ec-import">Gate 기준 가져오기</button></p>' +
    '<p class="muted">기본값: Gate ' + def.gate_default + Object.entries(def.gates || {}).map(([g, v]) => "(" + g + "는 " + v + ")").join("") + ", SLA p95 " + (def.sla_p95_ms / 1000) + "초·p99 " + (def.sla_p99_ms / 1000) + "초, 감점 " + def.scope_violation_penalty + ".</p>" +
    '<h3>사람 판정과 비교</h3>' +
    '<p class="muted">자동 평가의 통과·미달이 사람의 판정과 얼마나 맞는지입니다. 사람 판정은 결재(승인·반려)에 더해 맡긴 사람의 "쓸 만했나"(그대로 씀·못 씀), 결재 전 AI 원문의 30% 이상을 고친 결과물, 저장소 PR의 병합·CI 결과에서 모읍니다 — 한 결과물에 여럿이면 PR 결과 &gt; 쓸 만했나 &gt; 크게 고침 &gt; 결재 순으로 하나만 셉니다(최근 90일 — 분기 운영 리뷰의 자동 채점 보정과 같은 기간, 가장 최신 채점 규칙). 아래 "기준 추천"은 판정이 10건 이상이고 일치가 5%p 넘게 오를 때만 보이며 자동으로 바꾸지 않습니다. "놓친 반려"는 Gate는 통과했는데 사람이 반려한 비율, "지나친 미달"은 Gate는 미달인데 사람이 승인한 비율입니다. 권장 기준은 사람 판정과 가장 잘 맞았을 점수 기준입니다. 아래 "확인할 점 정확도"는 사람이 본 확인할 점이 결재와 맞았는지입니다(서버 PC의 <code>hair eval</code>도 같은 요약).</p>' +
    '<div id="ec-calibration" class="muted">불러오는 중…</div>' +
    "</section>";
  _ecLoadCalibration();
  const form = document.getElementById("ec-form");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const gates = {};
    form.querySelectorAll(".ec-gate").forEach(inp => { if (inp.value !== "") gates[inp.dataset.gate] = Number(inp.value); });
    try {
      await api("PUT", "/api/admin/evaluation-config", {
        gate_default: Number(document.getElementById("ec-default").value),
        gates,
        sla_p95_ms: Number(document.getElementById("ec-p95").value) * 1000,
        sla_p99_ms: Number(document.getElementById("ec-p99").value) * 1000,
        reasoning_markers: document.getElementById("ec-markers").value,
        scope_violation_penalty: Number(document.getElementById("ec-penalty").value),
        overrides: _ecCollectOverrides(form),
        profile: document.getElementById("ec-profile").value,
        judge: {
          enabled: document.getElementById("ec-judge-enabled").checked,
          sample_rate: Number(document.getElementById("ec-judge-rate").value),
          provider: document.getElementById("ec-judge-provider").value || null,
          model: document.getElementById("ec-judge-model").value.trim() || null,
          blend_weight: Number(document.getElementById("ec-judge-blend").value),
          independent_provider: document.getElementById("ec-judge-ind-provider").value || null,
          independent_model: document.getElementById("ec-judge-ind-model").value.trim() || null,
        },
      });
      showMsg("global-msg", "평가 기준을 저장했습니다 — 다음 평가부터 적용됩니다.", "ok");
      renderEvaluationConfig(content);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  const ovBody = document.querySelector("#ec-ov-table tbody");
  const bindOvDelete = () => ovBody.querySelectorAll(".ec-ov-del").forEach(btn => { btn.onclick = () => btn.closest("tr").remove(); });
  bindOvDelete();
  document.getElementById("ec-ov-add").addEventListener("click", () => {
    ovBody.querySelectorAll("tr.table-empty").forEach(r => r.remove());
    ovBody.insertAdjacentHTML("beforeend", _ecOverrideRowHtml({}, data.gate_ids, ecTemplates, profiles));
    bindOvDelete();
  });
  document.getElementById("ec-reset").addEventListener("click", async () => {
    try {
      await api("POST", "/api/admin/evaluation-config/reset");
      showMsg("global-msg", "평가 기준을 기본값으로 되돌렸습니다.", "ok");
      renderEvaluationConfig(content);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  document.getElementById("ec-import").addEventListener("click", async () => {
    let parsed;
    try { parsed = JSON.parse(document.getElementById("ec-targets").value || "{}"); }
    catch (e) { showMsg("global-msg", "targets.json 형식(JSON)이 올바르지 않습니다.", "error"); return; }
    try {
      await api("POST", "/api/admin/evaluation-config/targets", parsed);
      showMsg("global-msg", "Gate 기준을 가져왔습니다.", "ok");
      renderEvaluationConfig(content);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

async function _ecLoadCalibration() {
  const box = document.getElementById("ec-calibration");
  if (!box) return;
  let c;
  try { c = await api("GET", "/api/admin/evaluation-calibration"); }
  catch (e) { box.textContent = "불러오지 못했습니다: " + e.message; return; }
  if (!c.samples) { box.textContent = "아직 사람 판정(결재·쓸 만했나·사람이 크게 고침·PR 병합/CI)이 있는 에이전트 결과물이 없습니다 — 쌓이면 여기에 비교가 나옵니다."; return; }
  const pct = v => (v === null || v === undefined) ? "-" : Math.round(v * 100) + "%";
  const rows = [...(c.gate_ids || ["A", "B", "C", "D", "E", "F", "G"]), "overall"].filter(g => c.gates[g]).map(g => {
    const r = c.gates[g];
    const name = g === "overall" ? "종합 판정" : g + " " + (_GATE_NAMES[g] || "");
    return "<tr><td>" + esc(name) + "</td><td>" + r.n + (r.unmeasured ? ' <span class="muted">(측정 안 됨 ' + r.unmeasured + ")</span>" : "") + "</td><td>" + pct(r.agreement) +
      "</td><td>" + pct(r.false_pass_rate) + "</td><td>" + pct(r.false_fail_rate) + "</td><td>" +
      (r.suggested_threshold === null || r.suggested_threshold === undefined ? "-" : r.suggested_threshold + " (일치 " + pct(r.agreement_at_threshold) + ")") + "</td></tr>";
  }).join("");
  box.classList.remove("muted");
  const sources = Object.entries(c.sources || {}).map(([k, v]) => esc(k) + " " + v).join(" · ");
  box.innerHTML = '<p class="muted">비교한 결과물 ' + c.samples + "건(통과 " + c.approved + "·미달 " + c.rejected + ")" +
    (sources ? " · 판정 출처: " + sources : "") +
    (c.scoring_version ? " · 채점 규칙 " + esc(c.scoring_version) : "") +
    (c.enough ? "" : " — <b>표본이 " + c.min_samples + "건보다 적어</b> 수치가 우연에 크게 흔들립니다") + "</p>" +
    '<div class="table-wrap"><table><thead><tr><th>Gate</th><th>비교 수</th><th>일치</th><th>놓친 반려</th><th>지나친 미달</th><th>권장 기준</th></tr></thead><tbody>' +
    rows + "</tbody></table></div>" + _ecRecommendationsHtml(c) + _ecFindingAccuracyHtml(c.findings, pct);
}

// 기준 추천(2026-12-09, 평가 개선 S9·H8 — 평가 도구 1.5 `recommend_thresholds`) — 표본이 충분하고 사람 판정과의 일치가 오를 때만
// "바꿀 만함". 자동으로 바꾸지 않는다 — 위 Gate별 기준이나 "모델·파이프라인별 덮어쓰기"에서 admin이 정한다.
function _ecRecommendationsHtml(c) {
  const pct = v => (v === null || v === undefined) ? "-" : Math.round(v * 100) + "%";
  const line = r => "<li><b>" + esc(r.group ? r.group + " · " : "") + r.gate + "</b> " + r.current + " → " + r.suggested +
    " — 사람 판정과 일치 " + pct(r.agreement_now) + " → " + pct(r.agreement_at_suggested) + " (" + r.n + "건)</li>";
  const all = [...(c.recommendations || []), ...Object.values(c.groups || {}).flatMap(g => g.recommendations || [])]
    .filter(r => r.action === "change");
  const few = Object.entries(c.groups || {}).filter(([, g]) => g.samples < (c.min_samples || 10)).map(([k, g]) => esc(k) + " " + g.samples + "건");
  return "<h4>기준 추천</h4>" +
    (all.length ? '<ul>' + all.map(line).join("") + '</ul><p class="muted">바꾸려면 위 Gate별 기준(전체) 또는 고급 설정의 "모델·파이프라인별 덮어쓰기"(파이프라인)에 넣으세요. 자동으로 바꾸지 않습니다.</p>'
      : '<p class="muted">지금 기준을 바꿀 만한 근거가 아직 없습니다(표본이 충분하고 사람 판정과의 일치가 5%p 넘게 오를 때만 추천).</p>') +
    (few.length ? '<p class="muted">표본이 적은 파이프라인: ' + few.join(" · ") + "</p>" : "");
}

// "확인할 점"이 결재와 맞는가(2026-12-08, 평가 도구 1.3.1) — 사용자가 직접 겪는 두 수치와 항목별 적중률
function _ecFindingAccuracyHtml(f, pct) {
  if (!f || !f.samples) return "";
  const label = code => QUALITY_FINDING_TEXT[code] || (GATE_SHORT_NAMES[code] || code);
  const codes = Object.entries(f.by_code || {}).slice(0, 6).map(([code, c]) =>
    "<li>" + esc(label(code)) + " — " + c.shown + "번 표시, 그중 반려 " + pct(c.precision) + "</li>").join("");
  return '<h4>확인할 점 정확도</h4><p>승인했는데 확인할 점이 있던 비율(<b>잘못된 경고</b>) ' + pct(f.false_warning_rate) +
    " · 반려했는데 확인할 점이 없던 비율(<b>놓친 문제</b>) " + pct(f.missed_problem_rate) + "</p>" +
    (codes ? '<ul class="muted">' + codes + "</ul>" : "") +
    '<p class="muted">잘못된 경고가 많은 항목은 평가 기준을 낮추거나 끄는 것을, 놓친 문제가 많으면 반려 사유를 보고 점검 항목을 늘리는 것을 검토하세요.</p>';
}

function _ecCollectOverrides(form) {
  const rows = [];
  form.querySelectorAll(".ec-ov-row").forEach(tr => {
    const target = tr.querySelector(".ec-ov-target").value;
    const gates = {};
    tr.querySelectorAll(".ec-ov-gate").forEach(inp => { if (inp.value !== "") gates[inp.dataset.gate] = Number(inp.value); });
    const dv = tr.querySelector(".ec-ov-default").value;
    const prof = (tr.querySelector(".ec-ov-profile") || {}).value || "";
    if (!target && !Object.keys(gates).length && dv === "" && !prof) return;  // 빈 행은 무시
    const item = { gates };
    if (prof) item.profile = prof;
    if (target.startsWith("provider:")) item.provider = target.slice(9);
    else if (target.startsWith("pipeline:")) item.pipeline_template_id = Number(target.slice(9));
    if (dv !== "") item.gate_default = Number(dv);
    rows.push(item);
  });
  return rows;
}

async function renderAdmin(content) {
  const users = await api("GET", "/api/users");
  content.innerHTML =
    // 통째로 내보내기(2026-12-17, 운영 표준 VAL-06) — 다른 도구로 옮기거나 감사를 받을 때.
    '<section class="card"><h2>데이터 통째로 내보내기</h2><p class="muted">결정 기록·지식(문서·검토 이력)·스킬(마크다운)·평가 이력·에이전트 목록·감사 기록을 ' +
    '열린 형식(JSON Lines zip, 파일 설명 README 포함)으로 내려받습니다. 비밀번호·키·토큰은 빠집니다. 내려받은 사실은 활동 기록에 남습니다. ' +
    '같은 일을 명령줄에서는 <code>hair export-all</code>로 합니다.</p><a class="button small" href="/api/admin/export-all" download>내보내기(zip)</a></section>' +
    '<section class="card"><h2>사용자 생성</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>4가지 계정 유형이 보이는 메뉴와 누를 수 있는 단추를 정합니다.</li>' +
      '<li><b>관리자</b>: 전 기능.</li>' +
      '<li><b>매니저</b>: 설정의 "리소스 관리"·"지식·데이터"와 현황 메뉴 전체(대시보드·프로세스 성과·AI 활용 현황·목표별 성과·자원 분석·비용 등)를 씁니다. 사용자 만들기·인사 관리자 지정·각종 삭제·에이전트 온보딩 승인과 오프보딩, "모델 관리"·"운영 관리"(시스템 상태·평가 기준·사용자 관리)는 관리자 전용입니다.</li>' +
      '<li><b>구성원</b>: 업무를 요청하고, 맡은 일을 하고, 결과를 확인합니다(홈·대화·업무·결과물).</li>' +
      '<li><b>열람자</b>: 보기만 합니다(대화에서 AI에게 묻는 것은 됩니다).</li>' +
      '<li>만든 다음 할 일: <b>사람 인력 관리</b>에서 이 계정으로 사람을 등록하고 부서에 배치합니다(부서와 부서장은 <b>조직 관리</b>). 그러면 결재와 새 업무 요청이 부서장에게 갑니다. 배치 전에는 이 사람의 결재를 다른 관리자·매니저 누구나 처리합니다.</li>' +
      '</ul>'
    ) +
    '<form class="inline" id="user-form">' +
    // 새 계정 칸은 브라우저가 내 로그인(아이디·비밀번호)을 채우지 않게(2026-12-01, 사용자 보고 — 아무것도 적지 않았는데
    // "저장하지 않은 내용 2칸" 경고가 떴다: Chrome이 관리자 자신의 로그인을 자동으로 채운 것)
    '<input id="u-username" name="new-account-id" placeholder="아이디" autocomplete="off" required>' +
    '<input id="u-password" type="password" placeholder="비밀번호" autocomplete="new-password" required>' +
    '<select id="u-role" aria-label="역할"><option value="admin">관리자</option><option value="manager">매니저</option>' +
    '<option value="member" selected>구성원</option><option value="viewer">열람자</option></select>' +
    // 사용자 요청(2026-10-27, "사용자 등록에 사번 입력 및 표시되도록
    // UI개선") — human_pool과 같은 선택 입력(숫자 8~12자리).
    '<input id="u-employee-id"' + empIdInputAttrs(true) + ' class="u-px-160">' +
    '<button class="primary" type="submit">계정 만들기</button></form>' +
    "</section>" +
    orgPolicyFormHtml() +
    // 기본 구성 점검(2026-11-23, P2-10) — 아래 함수가 이 자리를 채운다.
    '<section class="card" id="config-check-section"><h2>기본 구성 점검</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="governance-section"><h2>거버넌스</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="asset-inventory-section"><h2>AI 자산 인벤토리</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card"><h2>사용자 목록</h2>' +
    // 사용자 요청(2026-09-29, "생성과 상사 지정만 가능... (1) 비밀번호
    // 조회/초기화 (2) 사용자 삭제 (3) '동작'의 의미 불명") — 비밀번호는
    // bcrypt 해시라 "조회"는 원리상 불가능하고(평문을 저장하지 않음)
    // "초기화"만 제공한다. "삭제"는 users.id가 audit_log/assignments/
    // approvals/human_pool.user_id에서 NOT NULL로 참조돼 하드 삭제가
    // FK 위반으로 불가능하다(append-only 감사 이력 보존 원칙과 충돌) — Human/Agent
    // Pool과 같은 "비활성화"(계정은 남기고 로그인만 막음) 방식을 쓴다.
    // "동작" 열은 실제로 상사 지정 하나뿐이었으므로 그대로 이름을 바꿨다.
    helpBox(
      '<ul class="muted help-list">' +
      '<li>비밀번호는 암호화해 저장하므로 "조회"는 할 수 없습니다 — <b>초기화</b>로 새 비밀번호를 지정한 뒤 별도 채널로 전달하세요.</li>' +
      '<li><b>계정 상태</b>는 하드 삭제 대신 비활성화 방식입니다(감사 이력·배정 이력이 이 계정을 참조하고 있어 완전히 지우면 그 이력이 깨집니다) — 비활성화된 계정은 즉시 로그인이 막히고 기존 세션도 끊깁니다.</li>' +
      '<li>상사는 <b>사람 인력 관리</b>에서 정합니다 — 부서에 배치하면 부서장이 상사가 되고, 사람마다 따로 정할 수도 있습니다.</li>' +
      '<li><b>인사 관리자</b>는 자기 유형의 일에 더해 조직·직급·배치를 다룹니다. 본인과 관리자의 배치는 바꿀 수 없습니다.</li>' +
      '</ul>'
    ) +
    // 사용자 요청(2026-10-27, "사용자 등록에 사번 입력 및 표시되도록
    // UI개선") — "ID" 열을 사번으로 바꾸고(미입력이면 "#id" 폴백,
    // human_pool과 같은 패턴), 기존 계정에도 "사번 저장" 인라인 입력을
    // 둔다(col-actions-compact라 폭 고정 문제 없음).
    table(["사번", "아이디", "권한", "계정 상태", "상사", "유형 변경", "비밀번호 재설정", "사번 변경", "계정 상태 변경"], users.map(u => {
      const isSelf = u.id === ME.id;
      // 사용자 보고(2026-10-27, 스크린샷 — "상사" 열이 username이 아니라
      // 정수 manager_id를 그대로 보여줌) — 같은 화면에 이미 전체
      // users 배열이 있으니 그 자리에서 이름을 찾는다.
      const managerUser = u.manager_id === null ? null : users.find(m => m.id === u.manager_id);
      return [
        esc(u.employee_id || ("#" + u.id)), esc(u.username), esc(ROLE_NAMES[u.role] || u.role) + (u.is_hr ? '<div class="muted">인사 관리자</div>' : ""),
        u.is_active ? '<span class="gate-badge gate-ok">활성</span>' : '<span class="gate-badge gate-warn">비활성</span>',
        u.manager_id === null ? "-" : esc(managerUser ? managerUser.username : "#" + u.manager_id),
        isSelf ? '<span class="muted">본인 계정</span>' : '<div class="actions"><span class="pair"><select id="role-' + u.id + '" class="u-px-110" aria-label="계정 유형">' +
          ["admin", "manager", "member", "viewer"].map(r => '<option value="' + r + '"' + (r === u.role ? " selected" : "") + ">" + esc(ROLE_NAMES[r]) + "</option>").join("") +
          '</select><button class="small" data-set-role="' + u.id + '">저장</button></span>' +
          (u.role === "admin" || u.role === "viewer" ? "" : '<button class="small" data-set-hr="' + u.id + '" data-on="' + (u.is_hr ? "0" : "1") + '">' + (u.is_hr ? "인사 관리자 해제" : "인사 관리자로") + "</button>") + "</div>",
        '<div class="actions"><span class="pair"><input type="password" id="pw-' + u.id + '" placeholder="새 비밀번호" autocomplete="new-password" class="u-px-120">' +
          '<button class="small" data-reset-password="' + u.id + '">초기화</button></span></div>',
        '<div class="actions"><span class="pair"><input id="uempid-' + u.id + '"' + empIdInputAttrs(false) + ' value="' + escAttr(u.employee_id || "") + '" class="u-px-120">' +
          '<button class="small" data-set-user-employee-id="' + u.id + '">저장</button></span></div>',
        isSelf
          ? '<span class="muted">본인 계정</span>'
          : (u.is_active
            ? '<button class="small danger" data-set-status="' + u.id + '" data-active="0">비활성화</button>'
            : '<button class="small" data-set-status="' + u.id + '" data-active="1">재활성화</button>'),
      ];
    })) + "</section>";

  // 2026-11-25 수정 — 예전엔 renderAdmin 맨 앞에서 setTimeout(…, 0)으로 불러, /api/users 응답보다 먼저 실행돼
  // 이 칸(config-check-section)이 아직 없어서 그냥 끝나고 "불러오는 중…"으로 멈췄다. 화면을 그린 뒤에 채운다.
  renderConfigCheckSection();
  renderGovernanceSection();
  renderAssetInventorySection();
  renderDeckDefaultsForm(document.getElementById("deck-defaults-slot")).catch(e => showMsg("global-msg", e.message, "error"));
  const limitsForm = document.getElementById("run-limits-form");
  if (limitsForm) limitsForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      ORG_POLICY.run_limits = await api("PUT", "/api/org-policy/run-limits", {
        member_concurrent_runs: document.getElementById("rl-concurrent").value, member_daily_runs: document.getElementById("rl-daily").value });
      showMsg("global-msg", "구성원의 실행 한도를 저장했습니다.", "ok");
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  const aiForm = document.getElementById("ai-assignment-form");
  if (aiForm) aiForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const res = await api("PUT", "/api/org-policy/ai-assignment", { mode: document.getElementById("op-ai-assignment").value });
      ORG_POLICY.ai_assignment = res;
      showMsg("global-msg", res.mode === "skip" ? "이제 AI 에이전트·파이프라인 배정은 결재 없이 확정됩니다." : "AI 배정도 결재를 거칩니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  document.getElementById("output-language-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const res = await api("PUT", "/api/org-policy/output-language", { code: document.getElementById("op-language").value });
      ORG_POLICY.output_language = res;
      showMsg("global-msg", "결과물 언어를 " + res.name + "(으)로 저장했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  document.getElementById("org-policy-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const res = await api("PUT", "/api/org-policy", {
        employee_id_pattern: document.getElementById("op-pattern").value,
        employee_id_hint: document.getElementById("op-hint").value,
      });
      ORG_POLICY = Object.assign({}, ORG_POLICY, { employee_id: res.employee_id });
      const n = res.employee_id.existing_mismatched || 0;
      showMsg("global-msg", "사번 형식을 저장했습니다." + (n ? " 이미 등록된 사번 중 " + n + "건이 새 형식에 맞지 않습니다(값은 그대로 둠)." : ""), n ? "warn" : "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  document.getElementById("user-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const employeeIdValue = document.getElementById("u-employee-id").value.trim();
    try {
      await api("POST", "/api/users", Object.assign({
        username: document.getElementById("u-username").value,
        password: document.getElementById("u-password").value,
        role: document.getElementById("u-role").value,
      }, employeeIdValue ? { employee_id: employeeIdValue } : {}));
      showMsg("global-msg", "생성했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  content.querySelectorAll("[data-set-role]").forEach(btn => {  // 계정 유형 바꾸기(2026-12-11)
    btn.onclick = async () => {
      const role = document.getElementById("role-" + btn.dataset.setRole).value;
      if (!(await confirmModal("이 계정의 유형을 " + ROLE_NAMES[role] + "(으)로 바꿉니다. 바로 적용됩니다. 계속할까요?"))) return;
      try {
        const res = await api("PATCH", "/api/users/" + btn.dataset.setRole + "/role", { role });
        showMsg("global-msg", "계정 유형을 바꿨습니다." + (res.approvals_released ? " 이 사람이 결정할 결재 " + res.approvals_released + "건은 누구나 처리할 수 있게 풀었습니다." : ""), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-hr]").forEach(btn => {
    btn.onclick = async () => {
      try {
        await api("PATCH", "/api/users/" + btn.dataset.setHr + "/hr", { is_hr: btn.dataset.on === "1" });
        showMsg("global-msg", btn.dataset.on === "1" ? "인사 관리자로 정했습니다." : "인사 관리자를 해제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-reset-password]").forEach(btn => {
    btn.onclick = async () => {
      const input = document.getElementById("pw-" + btn.dataset.resetPassword);
      const newPassword = input.value;
      if (!newPassword) { showMsg("global-msg", "새 비밀번호를 입력해야 합니다.", "error"); return; }
      if (!(await confirmModal("이 계정의 비밀번호를 초기화합니다. 새 비밀번호를 본인에게 안전하게 전달해야 합니다. 계속할까요?"))) return;
      try {
        await api("PATCH", "/api/users/" + btn.dataset.resetPassword + "/password", {
          password: newPassword,
        });
        showMsg("global-msg", "비밀번호를 초기화했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-user-employee-id]").forEach(btn => {
    btn.onclick = async () => {
      const input = document.getElementById("uempid-" + btn.dataset.setUserEmployeeId);
      const value = input.value.trim();
      if (!value) { showMsg("global-msg", "사번을 입력하세요.", "error"); return; }
      try {
        await api("PATCH", "/api/users/" + btn.dataset.setUserEmployeeId + "/employee-id", {
          employee_id: value,
        });
        showMsg("global-msg", "사번을 저장했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-status]").forEach(btn => {
    btn.onclick = async () => {
      const activate = btn.dataset.active === "1";
      const msg = activate
        ? "이 계정을 다시 활성화합니다. 계속할까요?"
        : "이 계정을 비활성화합니다 — 즉시 로그인이 막히고 기존 세션도 끊깁니다(계정과 이력은 삭제되지 않음). 계속할까요?";
      if (!(await confirmModal(msg))) return;
      try {
        await api("PATCH", "/api/users/" + btn.dataset.setStatus + "/status", {
          is_active: activate,
        });
        showMsg("global-msg", activate ? "재활성화했습니다." : "비활성화했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}



// 시스템 상태 한눈에(2026-11-27, 사용성 평가 11번 — `system_status.py`, admin). 30초마다 이 화면에 있는 동안만 다시 읽는다.
let _sysStatusTimer = null;
async function renderSystemStatus(content) {
  clearTimeout(_sysStatusTimer);
  const st = await api("GET", "/api/admin/system-status");
  const icon = { ok: "✓", warn: "⚠", error: "✗" };
  // 항목마다 기호만 있던 배지에 짧은 말(2026-11-30, 접근성 2차 — 색·기호만으로 상태를 알리지 않는다)
  const word = { ok: "정상", warn: "확인", error: "문제" };
  const cls = { ok: "gate-ok", warn: "gate-warn", error: "gate-warn sys-error" };
  const overall = { ok: "모두 정상", warn: "확인할 것이 있습니다", error: "문제가 있습니다" }[st.status];
  content.innerHTML =
    '<section class="card"><h2>시스템 상태</h2>' +
    helpBox('<ul class="muted help-list">' +
      "<li>서버·데이터베이스·디스크 여유·작업 큐·AI 모델 연결·외부 연결·기본 구성을 한 화면에 모았습니다. 이 화면에 있는 동안 30초마다 다시 확인합니다.</li>" +
      "<li>바깥 감시 도구(가동 모니터링)는 로그인 없이 <code>/health</code> 주소로 상태를 확인할 수 있습니다(DB를 읽을 수 없으면 503).</li>" +
      '<li>"넘어간 오류" 경고 옆 <b>확인</b> 버튼은 경고를 가라앉힐 뿐 원인을 고치지 않습니다 — 기록(횟수·마지막 오류)은 남고, 같은 오류가 다시 나면 바로 다시 경고합니다.</li>' +
      "</ul>") +
    '<p class="sys-overall"><span class="gate-badge ' + cls[st.status] + '">' + icon[st.status] + " " + overall + "</span> " +
    '<span class="muted">확인 ' + esc(st.checked_at) + '</span> <button class="small" id="sys-refresh">다시 확인</button></p>' +
    st.sections.map(sec =>
      "<h3>" + esc(sec.title) + '</h3><ul class="sys-list">' +
      sec.items.map(it => '<li class="sys-item sys-' + it.status + '"><span class="gate-badge ' + cls[it.status] + '">' + icon[it.status] + " " + word[it.status] + "</span> " +
        "<b>" + esc(it.label) + "</b> — " + esc(it.detail) +
        // 확인(ack, 2026-12-21) — 지금은 "넘어간 오류"(key=swallowed)만 지원. 기록은 남고 가라앉기만 한다.
        (it.status === "warn" && it.key === "swallowed" ? ' <button class="small sys-ack" data-key="' + esc(it.key) + '" title="가라앉히기만 합니다 — 원인은 그대로 있고, 같은 오류가 다시 나면 1시간을 기다리지 않고 바로 다시 경고합니다">확인</button>' : "") +
        "</li>").join("") + "</ul>"
    ).join("") +
    "</section>";
  document.getElementById("sys-refresh").onclick = () => refresh();
  content.querySelectorAll(".sys-ack").forEach(btn => btn.onclick = async () => {
    await api("POST", "/api/admin/system-status/" + encodeURIComponent(btn.dataset.key) + "/ack");
    refresh();
  });
  _sysStatusTimer = setTimeout(() => { if (currentTab === "systemstatus") refresh(); }, 30000);
  _renderUxMetrics(content);
}

// 사용 경험 지표(2026-12-07, UX 개선 P2-13) — 개선이 실제로 일을 빠르게 했는지, 쓰이지 않는 화면이 무엇인지.
// 개선 효과 기록(2026-12-18) — UX 분석 문서 "개선 효과를 재는 지표"의 목표와 나란히. 메뉴 찾기로 자주 가는 화면은 설정 메뉴 재편(P1-10)의 근거.
function _uxEffectHtml(e, h, pct) {
  if (!e) return "";
  const goal = (v, ok) => v === null || v === undefined ? "" : ' <span class="mini-badge ' + (ok ? "ok" : "warn") + '">' + (ok ? "목표 안" : "목표 밖") + "</span>";
  return "<h3>개선 효과</h3>" + table(["지표", "지금", "목표(제안)"], [
    ["맡기기 추천을 그대로 고른 비율", pct(e.wizard.accept_rate) + goal(e.wizard.accept_rate, e.wizard.accept_rate >= 0.8) +
      ' <span class="muted">추천 ' + e.wizard.shown + "번 · 맨 앞 " + e.wizard.picked_first + " · 다른 것 " + e.wizard.picked_other + "</span>", "80% 이상"],
    // "바로 대화하기"(2027-01-01, 진입 마찰 완화) 사용 횟수 — 추천 없이 바로 대화로 간 횟수. 목표는 없음(많을수록
    // 나쁘다고 볼 것도, 좋다고 볼 것도 아니다 — 추천을 덜 거친다는 뜻일 뿐, 참고용으로만 보여준다).
    ["바로 대화하기(추천 없이) 사용", String(e.wizard.quick_chat), "참고용"],
    ["결과 평가 응답률(끝난 실행 중 \"쓸 만했나\"에 답함)", pct(e.feedback.rate) + ' <span class="muted">' + e.feedback.answered + " / " + e.feedback.completed_runs + "</span>", "지금의 2배"],
    ["실패 뒤 이어서 실행까지(평균)", h(e.resume.mean_hours) + goal(e.resume.mean_hours, e.resume.mean_hours <= 24) + ' <span class="muted">' + e.resume.n + "번</span>", "하루 이내"],
    ["계정을 만든 뒤 첫 업무 요청까지(중앙값)", h(e.first_request.median_hours) + ' <span class="muted">새 계정 ' + e.first_request.new_users + " 중 " + e.first_request.n + "명</span>", "짧을수록"],
  ]) +
  "<h4>메뉴 찾기(Ctrl+K)로 자주 간 화면</h4>" +
  (e.menu_search.length
    ? table(["화면", "횟수"], e.menu_search.map(r => { const t = TABS.find(x => x.id === r.key); return [esc(t ? t.label : r.key), r.n]; })) +
      '<p class="muted">메뉴에서 못 찾아 검색으로 가는 화면입니다 — 위쪽에 설정 화면이 많으면 메뉴 구조를 다시 볼 때입니다. 검색어는 남기지 않습니다.</p>'
    : '<p class="muted">아직 기록이 없습니다.</p>');
}

async function _renderUxMetrics(content) {
  let m;
  try { m = await api("GET", "/api/admin/ux-metrics?days=30"); } catch (_) { return; }
  if (!content.isConnected) return;
  const h = v => v === null || v === undefined ? "-" : v < 1 ? Math.round(v * 60) + "분" : v < 48 ? v.toFixed(1) + "시간" : (v / 24).toFixed(1) + "일";
  const pct = v => v === null || v === undefined ? "-" : Math.round(v * 100) + "%";
  const used = new Set(m.screens.map(s => s.screen));
  const unused = TABS.filter(t => !used.has(t.id)).map(t => t.label);
  const sec = document.createElement("section");
  sec.className = "card";
  sec.innerHTML = "<h2>사용 경험 지표 <span class=\"muted\">최근 " + m.days + "일</span></h2>" +
    '<div class="home-stats">' +
    '<div class="home-stat"><b>' + h(m.first_result.median_hours) + "</b><span>요청 → 첫 결과(중앙값, " + m.first_result.n + "건 · 결과까지 간 요청 " + pct(m.first_result.reached_ratio) + ")</span></div>" +
    '<div class="home-stat"><b>' + h(m.approval.median_hours) + "</b><span>결재 대기(중앙값 · 75% " + h(m.approval.p75_hours) + ", " + m.approval.n + "건)</span></div>" +
    '<div class="home-stat"><b>' + m.approval.waiting_over_2_days + "</b><span>지금 이틀 넘게 기다리는 결재</span></div>" +
    '<div class="home-stat"><b>' + pct(m.rework.rate) + "</b><span>재작업률(반려 " + m.rework.rejected + " / 결정 " + m.rework.decided + ")</span></div></div>" +
    "<h3>화면 사용(연 횟수)</h3>" +
    (m.screens.length
      ? table(["화면", "전체", "관리자", "매니저", "구성원", "열람자"], m.screens.slice(0, 15).map(s => {
          const t = TABS.find(x => x.id === s.screen);
          return [esc(t ? t.label : s.screen), s.views, s.admin, s.manager, s.member, s.viewer];
        }))
      : '<p class="muted">아직 기록이 없습니다 — 사람들이 화면을 열면 쌓입니다.</p>') +
    (m.screens.length && unused.length ? '<p class="muted">이 기간에 아무도 열지 않은 화면: ' + unused.map(esc).join(" · ") + " — 메뉴를 정리할 때 참고하세요.</p>" : "") +
    _uxEffectHtml(m.effect, h, pct) +
    '<p class="muted">누가 열었는지는 남기지 않고 날·화면·역할별 횟수만 셉니다.</p>';
  content.appendChild(sec);
}


// ================================================================ 운영 표준 Stage D(2026-12-17) — 경영 화면·거버넌스
const _pctD = v => v === null || v === undefined ? "—" : Math.round(v * 100) + "%";

// 현황 › 운영 리뷰(2026-12-18, UX 개선 — 화면 중복 점검). 예전엔 사용자 관리 안의 두 구역이었다.
async function renderOpsReview(content) {
  content.innerHTML =
    '<section class="card"><h2>운영 리뷰</h2><p>AI 도입 단계·감독 부하·월간 포트폴리오(경영 화면)와 분기마다 볼 재인증·퇴역 심사·비용 7범주를 한곳에 모았습니다. 계정·정책은 설정 › 사용자 관리에 있습니다.</p></section>' +
    '<section class="card" id="operating-review-section"><h2>경영 화면</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="quarterly-review-section"><h2>분기 운영 리뷰</h2><p class="muted">불러오는 중…</p></section>' +
    // 2026-12-24 회귀 수정 — 화면 분리(2026-12-18) 때 이 여섯 칸을 채우는 renderQuarterlyReviewSection() 호출은
    // 여기로 옮겼는데, 그 함수가 채우는 빈 칸 자체는 옛 renderAdmin HTML에만 남아 있어 아무도 채우지 못하고
    // "불러오는 중…"에서 영영 멈췄다. 칸을 이 화면으로 함께 옮긴다.
    '<section class="card" id="sole-approver-section"><h2>자기요청승인금지 예외(5.3)</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="self-signed-section"><h2>에이전트 자기 서명 예외</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="incident-section"><h2>사고 대응 — 다섯 단계와 역할표</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="halt-drill-section"><h2>정지 훈련·대체 담당자</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="cross-check-section"><h2>이중 확인 체계(3.2)</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="postmortem-section"><h2>사고 포스트모템(3.5)</h2><p class="muted">불러오는 중…</p></section>';
  await Promise.all([renderOperatingReviewSection(), renderQuarterlyReviewSection()]);
  content.querySelectorAll("[data-go]").forEach(btn => { btn.onclick = () => selectTab(btn.dataset.go); });
}

async function renderOperatingReviewSection() {
  const box = document.getElementById("operating-review-section");
  if (!box) return;
  let g, axes, sup, pf;
  try {
    [g, axes, sup, pf] = await Promise.all(["stage-gate", "six-axes", "supervision", "portfolio"].map(p => api("GET", "/api/operating-review/" + p)));
  } catch (e) { box.innerHTML = "<h2>경영 화면</h2><p class=\"muted\">" + esc(e.message) + "</p>"; return; }
  const hrs = s => s === null || s === undefined ? "—" : (s / 3600).toFixed(1) + "시간";
  box.innerHTML = "<h2>경영 화면</h2>" +
    helpBox('<ul class="muted help-list"><li>단계를 넘길 때 함께 보는 다섯 지표, 6개 축, 감독 부하, 월간 포트폴리오를 한곳에 모았습니다. 새 알림을 만들지 않고 각 기능이 계산한 값을 모을 뿐입니다.</li></ul>') +
    "<h3>단계 전환 다섯 지표(최근 " + g.days + "일)</h3>" +
    table(["지표", "값", "근거"], [
      ["책임자 지정률", _pctD(g.owner_rate.rate), "운영 중 " + g.owner_rate.active + " 중 " + g.owner_rate.owned],
      ["결정 기록률", _pctD(g.decision_record_rate.rate), "승인돼 나간 결과물 " + g.decision_record_rate.deliverables + " 중 근거·책임자·결재가 다 있는 것 " + g.decision_record_rate.complete],
      ["강한 증거 비율", _pctD(g.strong_evidence_rate.rate), "자동 실행 " + g.strong_evidence_rate.auto + " 중 승인률·반복 벤치마크·보안 테스트를 다 갖춘 것 " + g.strong_evidence_rate.strong],
      ["지식 인용률", _pctD(g.knowledge_citation_rate.rate), "지식을 근거로 받은 답 " + g.knowledge_citation_rate.answers + " 중 출처를 밝힌 것 " + g.knowledge_citation_rate.cited],
      ["감독 부하(최대)", _pctD(g.supervision_load.max_ratio), "상한 " + _pctD(g.supervision_load.cap) + " · 넘은 감독자 " + g.supervision_load.over_cap + "명"],
    ]) +
    "<h3>6개 축(최근 " + axes.days + "일)</h3>" +
    table(["처리량", "품질", "속도", "비용", "위험", "사기"], [[
      (axes.throughput.completed || 0) + "/" + (axes.throughput.runs || 0) + "건 완료",
      "한 번에 통과 " + _pctD(axes.quality.first_pass_rate),
      "중앙 소요 " + hrs(axes.speed.lead_median_seconds),
      "순효과 " + (axes.cost.net_hours === null ? "—" : axes.cost.net_hours + "시간"),
      "정지 " + axes.risk.halted_agents + " · 진행 중 사고 " + axes.risk.open_incidents + " · 감독 상한 초과 " + axes.risk.supervision_over_cap,
      "점검 연체 " + axes.morale.overdue_checks + "/" + axes.morale.people + " · 번아웃 징후 " + axes.morale.burnout_signs,
    ]]) +
    "<h3>목표별 사업 성과</h3>" +
    table(["목표", "순효과(시간)", "사업 지표(가치 카드)"], axes.business.map(b => [esc(b.goal), b.net_hours === null ? "—" : String(b.net_hours),
      b.metrics.length ? b.metrics.map(m => esc(m.metric) + ": " + esc(m.baseline || "?") + " → " + esc(m.target || "?") + (m.deadline ? " (" + esc(m.deadline) + ")" : "")).join("<br>") : '<span class="muted">가치 카드 없음</span>']),
      { empty: "목표가 없습니다." }) +
    "<h3>감독 부하(최근 " + sup.days + "일, 결재 1건 " + sup.review_minutes + "분)</h3>" +
    table(["감독자", "결재", "검토 시간", "가용 시간", "비율", "안내"], sup.supervisors.map(s => [esc(s.username), String(s.decisions), s.review_hours + "시간",
      s.available_hours + "시간", s.over_cap ? '<span class="gate-warn">' + _pctD(s.ratio) + "</span>" : _pctD(s.ratio), s.advice ? esc(s.advice) : '<span class="muted">-</span>']),
      { empty: "최근 결재가 없습니다." }) +
    "<h3>월간 포트폴리오 리뷰(" + esc(pf.month) + ")</h3>" +
    // 책임이 한 사람에게 몰렸나(ACC-08, 2026-12-19)
    (pf.concentration ? '<p class="gate-warn">' + esc(pf.concentration.owner) + " 한 사람이 실제로 쓰는 에이전트 " + pf.concentration.total + "개 중 " + pf.concentration.owned + "개의 책임자입니다." +
      (pf.concentration.unprepared.length ? " 대체 담당자나 인계 메모가 없는 것: " + esc(pf.concentration.unprepared.map(x => x.name).join(", ")) : " 대체 담당자와 인계 메모는 모두 있습니다.") + "</p>" : "") +
    table(["에이전트", "책임자", "가치 카드", "비용(30일)", "결재", "위험 신호", "재인증·퇴역", "다음 결정"], pf.agents.map(a => [
      agentOverviewLink(a.agent_id, a.name) + '<div class="muted">' + esc(a.autonomy) + " · " + esc(a.status) + "</div>", esc(a.owner || "—"),
      a.value_cards.length ? a.value_cards.map(c => esc(c.metric || "(지표 없음)") + " → " + esc(c.target || "?") + _scaleHtml(c.scale)).join("<br>") : '<span class="muted">없음</span>',
      a.cost === null ? "—" : "$" + a.cost + (a.cost_partial ? "+" : ""), a.decided ? a.rejected + "/" + a.decided + " 반려" : "—",
      a.risks.length ? a.risks.map(x => '<span class="gate-badge gate-warn">' + esc(x.text) + "</span>").join(" ") : '<span class="muted">-</span>',
      [a.requalification_due ? "재인증 기한" : "", a.retirement_candidate ? "퇴역 심사" : ""].filter(Boolean).join(" · ") || '<span class="muted">-</span>',
      (a.decision ? esc(a.decision.decision) + '<div class="muted">' + esc(a.decision.decided_by_name || "") + "</div>" : "") +
        ' <button class="small" data-portfolio-decision="' + a.agent_id + '">' + (a.decision ? "고치기" : "적기") + "</button>",
    ]), { empty: "운영 중인 에이전트가 없습니다." });
}
// 확대를 검토할 때인가(VAL-04, 2026-12-19) — 편익(기준 시간 × 인건비)이 비용(AI 사용료 + 검토·재작업 인건비)을 두 달 연속 넘었나.
function _scaleHtml(s) {
  if (!s || !s.months.length) return "";
  const detail = s.months.map((m, i) => (i ? "최근 30일" : "그 앞 30일") + " 편익 $" + m.benefit + " / 비용 $" + m.cost + "(" + m.runs + "건)").join(" · ");
  return s.ok ? ' <span class="gate-badge gate-ok" title="' + escAttr(detail) + '">두 달 연속 편익 &gt; 비용 — 확대 검토</span>'
    : ' <span class="muted" title="' + escAttr(detail) + '">' + (s.ok === null ? "단가 없는 호출이 있어 판단 못 함" : "아직 두 달 연속 비용을 넘지 않음") + "</span>";
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-portfolio-decision]");
  if (!b) return;
  const text = await textInputModal({ title: "이번 달 다음 결정", label: "유지·확대·축소·재인증·퇴역 검토 등과 그 이유", okText: "저장", rows: 2 });
  if (!text) return;
  try { await api("PUT", "/api/operating-review/portfolio/" + b.dataset.portfolioDecision, { decision: text }); renderOperatingReviewSection(); }
  catch (e) { showMsg("global-msg", e.message, "error"); }
});

// 설정 네 가지(2026-12-19, 부합도 개선 2-3 — 운영 표준 "설정은 네 가지") — 금지선·감독 부하 상한·표본 검토율·기록 보존 기간. 예전엔 금지선만
// 있고 번호(id)로 넣어야 했으며, 나머지는 코드에 고정돼 있거나 조직 정책에 떨어져 있었다.
function _oversightHtml(lines, picks, admin) {
  const o = ORG_POLICY.oversight || { supervision_cap_pct: 30, sample_rate_pct: 10 };
  const r = ORG_POLICY.retention || { days: 365, min: 90, max: 3650 };
  const num = (id, val, min, max) => '<input type="number" id="' + id + '" min="' + min + '" max="' + max + '" value="' + val + '" class="u-px-70" required' + (admin ? "" : " disabled") + ">";
  const groups = {};
  picks.targets.forEach(t => { (groups[t.kind_label] = groups[t.kind_label] || []).push(t); });
  return "<h3>설정 네 가지</h3>" +
    '<p class="muted">사람이 정하는 기준은 이 네 가지뿐입니다. 회사 전체에 하나씩만 두고, 나머지 기준값은 정해진 값을 씁니다.</p>' +
    "<h4>1. 금지선</h4>" +
    helpBox('<ul class="muted help-list"><li>꼭 사람이 볼 결과와 에이전트가 건드릴 수 없는 자료를 관리자가 정합니다. 올리면 바로 적용됩니다: 도구는 사람 승인 필수, 에이전트는 고위험, 자료는 로컬 모델 전용.</li>' +
      "<li>오른 대상은 다른 설정 화면에서 풀 수 없습니다. 풀려면 사유를 적고 여기서 내려야 합니다.</li></ul>") +
    table(["종류", "대상", "이유", "정한 사람", "동작"], lines.map(l => [esc(l.kind_label), esc(l.name || "#" + l.ref_id), esc(l.note), esc((l.set_by_name || "") + " · " + fmtTime(l.set_at)),
      admin ? '<button class="small danger" data-red-line-remove="' + esc(l.kind) + ":" + l.ref_id + '">내리기</button>' : "-"]), { empty: "정한 금지선이 없습니다." }) +
    (admin ? '<form class="inline" id="red-line-form"><select id="rl-target" aria-label="금지선에 올릴 대상" required><option value="">대상 고르기</option>' +
      Object.entries(groups).map(([k, ts]) => '<optgroup label="' + escAttr(k) + '">' + ts.map(t => '<option value="' + t.kind + ":" + t.ref_id + '">' + esc(t.name) + "</option>").join("") + "</optgroup>").join("") +
      '</select><input id="rl-note" class="u-w-14" placeholder="정한 이유(예: 지급은 사람이 확인)" aria-label="정한 이유" minlength="5" required>' +
      '<button class="small" type="submit">금지선에 올리기</button></form>' +
      '<details id="rl-starters"><summary>처음에 정해 두기를 권하는 항목</summary><p class="muted">이름에 관련 낱말이 든 것을 찾은 후보입니다. 맞는지 확인하고 올리세요.</p><ul class="help-list">' +
      picks.starters.map(s => "<li><b>" + esc(s.label) + "</b> " + (s.set ? '<span class="gate-ok">' + s.set + "개 정함</span> " : "") +
        (s.candidates.length ? s.candidates.map(c => '<button type="button" class="small" data-rl-pick="' + c.kind + ":" + c.ref_id + '" data-rl-why="' + escAttr(s.label) + '">' + esc(c.name) + "</button>").join(" ") +
          (s.more ? ' <span class="muted">외 ' + s.more + "개</span>" : "") : s.set ? "" : '<span class="muted">이름이 맞는 도구·에이전트·자료가 없습니다</span>') + "</li>").join("") + "</ul></details>" : "") +
    "<h4>2·3. 감독 부하 상한과 표본 검토율</h4>" +
    '<p class="muted">감독 부하는 한 사람이 일하는 시간 가운데 결재에 쓰는 비율입니다. 상한을 넘으면 운영 리뷰에 표시합니다. 표본 검토율은 낮은 위험 자동 승인 가운데 사람이 다시 보는 비율의 처음 값이며, 반려가 잦으면 저절로 늘고 두 분기 동안 없으면 절반으로 줄어듭니다. 업무가 적어도 한 주에 5건은 봅니다.</p>' +
    '<form class="inline" id="oversight-form"><label>감독 부하 상한 ' + num("ov-cap", o.supervision_cap_pct, 10, 80) + "%</label> <label>표본 검토율 " + num("ov-sample", o.sample_rate_pct, 5, 100) + "%</label>" +
    (admin ? ' <button class="small" type="submit">저장</button>' : "") + "</form>" +
    "<h4>4. 기록 보존 기간</h4>" +
    '<p class="muted">이 기간이 지난 활동 기록과 배정 이력은 서버를 켤 때 자동으로 지웁니다. 에이전트에 대한 결정(등급·정지·퇴역 등)과 사고 기록은 기간과 상관없이 남습니다. 줄이면 그보다 오래된 기록은 다음에 켤 때 지워지고 되돌릴 수 없습니다.</p>' +
    '<form class="inline" id="retention-form"><label>' + num("op-retention", r.days, r.min, r.max) + "일</label>" + (admin ? ' <button class="small" type="submit">저장</button>' : "") + "</form>";
}

function bindOversightForms() {
  const on = (id, fn) => {
    const form = document.getElementById(id);
    if (form) form.addEventListener("submit", async ev => {
      ev.preventDefault();
      try { await fn(); } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  };
  const val = id => document.getElementById(id).value;
  on("red-line-form", async () => {
    const [kind, id] = val("rl-target").split(":");
    if (!id) { showMsg("global-msg", "금지선에 올릴 대상을 고르세요.", "error"); return; }
    await api("POST", "/api/red-lines", { kind, ref_id: Number(id), note: val("rl-note") });
    showMsg("global-msg", "금지선에 올렸습니다.", "ok");
    renderGovernanceSection();
  });
  document.querySelectorAll("[data-rl-pick]").forEach(b => b.onclick = () => {  // 바로 올리지 않고 위 양식을 채운다 — 이름만 보고 찾은 후보라 사람이 확인한다
    document.getElementById("rl-target").value = b.dataset.rlPick;
    document.getElementById("rl-note").value = b.dataset.rlWhy + " — 사람이 확인";
    document.getElementById("rl-note").focus();
  });
  on("oversight-form", async () => {
    ORG_POLICY.oversight = await api("PUT", "/api/org-policy/oversight", { supervision_cap_pct: val("ov-cap"), sample_rate_pct: val("ov-sample") });
    showMsg("global-msg", "감독 부하 상한과 표본 검토율을 저장했습니다.", "ok");
  });
  on("retention-form", async () => {
    const days = Number(val("op-retention")), now = (ORG_POLICY.retention || {}).days || 365;
    if (days < now && !(await confirmModal("보존 기간을 " + now + "일에서 " + days + "일로 줄입니다. " + days + "일보다 오래된 활동 기록은 다음에 서버를 켤 때 지워지고 되돌릴 수 없습니다. 계속할까요?", { danger: true, okText: "줄이기" }))) return;
    ORG_POLICY.retention = await api("PUT", "/api/org-policy/retention", { days });
    showMsg("global-msg", "활동 기록 보존 기간을 저장했습니다.", "ok");
  });
}

async function renderGovernanceSection() {
  const box = document.getElementById("governance-section");
  if (!box) return;
  let lines, tools, vend, checks, picks;
  try {
    [lines, tools, vend, checks, picks, ORG_POLICY] = await Promise.all([api("GET", "/api/red-lines"), api("GET", "/api/tool-provenance"),
      api("GET", "/api/vendor-contracts"), api("GET", "/api/org-checks"), api("GET", "/api/red-lines/targets").catch(() => ({ targets: [], starters: [] })),
      api("GET", "/api/org-policy")]);
  } catch (e) { box.innerHTML = "<h2>거버넌스</h2><p class=\"muted\">" + esc(e.message) + "</p>"; return; }
  const admin = ME.role === "admin";
  const ST = { done: '<span class="gate-ok">확인함</span>', not_applicable: '<span class="muted">해당 없음</span>' };
  box.innerHTML = "<h2>거버넌스 — 설정 네 가지·조직 확인·도구 출처·벤더 계약</h2>" +
    _oversightHtml(lines, picks, admin) +
    // 조직이 확인할 몫(2026-12-17) — 소프트웨어가 대신할 수 없는 조항. 확인·해당 없음 판단을 메모와 함께 남긴다.
    "<h3>조직이 확인할 몫</h3>" +
    helpBox('<ul class="muted help-list"><li>본인 승인 금지·수습 중 자동 실행 금지처럼 이 플랫폼이 자동으로 지키는 조항과 달리, 아래는 사람이 확인해야 합니다. 확인했거나 해당이 없다면 무엇을 봤는지 적어 두세요.</li></ul>') +
    table(["조항", "항목", "언제", "상태", "동작"], checks.map(c => [esc(c.clause), "<b>" + esc(c.title) + "</b><div class=\"muted\">" + esc(c.how) + "</div>", esc(c.when) + (c.recheck_days ? '<div class="muted">분기마다 다시</div>' : c.event ? '<div class="muted">일이 생길 때마다</div>' : ""),
      (c.stale ? '<span class="gate-warn">다시 확인할 때</span> ' : "") + (c.status ? ST[c.status] + '<div class="muted">' + esc(c.note || "") + (c.auto ? " (자동)" : " · " + esc(c.checked_by_name || "")) + "</div>" : c.event ? '<span class="muted">아직 없음</span>' : '<span class="gate-warn">확인 전</span>') +
        (c.history.length ? '<details><summary class="small">앞서 적은 것 ' + c.history.length + "건</summary>" + c.history.map(h => '<div class="muted">' + esc(fmtTime(h.at)) + " · " + esc(h.by || "") + " — " + esc(h.note) + "</div>").join("") + "</details>" : ""),
      admin && !c.auto ? '<button class="small" data-org-check="' + c.key + '" data-status="done">확인함</button> <button class="small" data-org-check="' + c.key +
        '" data-status="not_applicable">해당 없음</button>' + (c.status ? ' <button class="small" data-org-check="' + c.key + '" data-status="clear">되돌리기</button>' : "") : "-"])) +
    "<h3>외부 도구 출처·검토</h3>" +
    table(["도구", "종류", "출처", "검토", "동작"], tools.map(t => [esc(t.name), esc(t.kind), t.source_ref ? esc(t.source_ref) : '<span class="gate-warn">미확인</span>',
      t.reviewed ? esc((t.reviewed_by_name || "") + " · " + fmtTime(t.reviewed_at)) : "-",
      admin ? '<button class="small" data-tool-review="' + t.id + '">' + (t.reviewed ? "다시 검토" : "출처 확인·검토") + "</button>" : "-"]), { empty: "외부 도구(MCP·사용자 코드)가 없습니다." }) +
    "<h3>벤더 계약 일곱 항목</h3>" +
    helpBox('<ul class="muted help-list"><li>외부 모델 공급자마다 계약에서 확인한 항목에 체크하고, 협상할 수 없는 항목을 표시하세요. 확인하지 않았거나 협상할 수 없는 항목은 아래 위험 목록에 오릅니다.</li></ul>') +
    table(["공급자", ...vend.items.map(i => esc(i.label)), "동작"], vend.vendors.map(v => [esc(v.provider), ...v.items.map(i =>
      '<label><input type="checkbox" data-vendor-check="' + esc(v.provider) + '" value="' + i.key + '"' + (i.checked ? " checked" : "") + (admin ? "" : " disabled") + "> 확인</label>" +
      '<label><input type="checkbox" data-vendor-fixed="' + esc(v.provider) + '" value="' + i.key + '"' + (i.non_negotiable ? " checked" : "") + (admin ? "" : " disabled") + "> 협상 불가</label>"),
      admin ? '<button class="small" data-vendor-save="' + esc(v.provider) + '">저장</button>' : "-"]), { empty: "외부 모델 공급자가 없습니다." }) +
    "<h4>위험 목록</h4>" + (vend.risks.length ? "<ul class=\"muted help-list\">" + vend.risks.map(r => "<li>" + esc(r.provider) + " — " + esc(r.item) + " · " + esc(r.why) + "</li>").join("") + "</ul>" : '<p class="muted">없습니다.</p>');

  bindOversightForms();
  box.querySelectorAll("[data-vendor-save]").forEach(b => b.onclick = async () => {
    const p = b.dataset.vendorSave;
    const pick = attr => Array.from(box.querySelectorAll("[" + attr + "]")).filter(i => i.getAttribute(attr) === p && i.checked).map(i => i.value);
    try { await api("PUT", "/api/vendor-contracts/" + encodeURIComponent(p), { checked: pick("data-vendor-check"), non_negotiable: pick("data-vendor-fixed") }); renderGovernanceSection(); }
    catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}
document.addEventListener("click", async ev => {
  const t = ev.target.closest && ev.target;
  if (!t || !t.closest) return;
  const rm = t.closest("[data-red-line-remove]"), tr = t.closest("[data-tool-review]");
  const oc = t.closest("[data-org-check]");
  if (!rm && !tr && !oc) return;
  try {
    if (oc) {
      let note = "";
      if (oc.dataset.status !== "clear") {
        note = await textInputModal({ title: oc.dataset.status === "done" ? "확인함" : "해당 없음", rows: 2, okText: "기록",
          label: oc.dataset.status === "done" ? "무엇을 확인했는지(예: 2026-12 노사협의회 안건으로 협의 완료)" : "왜 해당이 없는지(예: 상시 근로자 20명)" });
        if (!note) return;
      }
      await api("PUT", "/api/org-checks/" + oc.dataset.orgCheck, { status: oc.dataset.status, note });
    } else if (rm) {
      const reason = await textInputModal({ title: "금지선 내리기", label: "내리는 사유(카운슬 결정 등)", okText: "내리기", rows: 2 });
      if (!reason) return;
      const [kind, id] = rm.dataset.redLineRemove.split(":");
      await api("POST", "/api/red-lines/" + kind + "/" + id + "/remove", { reason });
    } else {
      const src = await textInputModal({ title: "도구 출처 확인·검토", label: "출처(배포처 URL·저장소·만든 곳)", okText: "검토 완료", rows: 2 });
      if (!src) return;
      await api("PUT", "/api/tool-pool/" + tr.dataset.toolReview + "/provenance", { source_ref: src });
    }
    renderGovernanceSection();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});
