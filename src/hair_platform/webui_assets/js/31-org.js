/* global ME, _onboardTestHtml, agentChangeButtonsHtml, agentOverviewLink, api, bindAgentChangeButtons */
/* global confirmModal, esc, escAttr, fmtTime, helpBox, postWithReason, refresh, showMsg, table, textInputModal */
/* exported AUTONOMY_LABELS, _canHr, _orderMsg, _unitOptions, bindPersonnelButtons, personnelConfirmButtonsHtml */
/* exported probationErrorsHtml, renderAgentApprovals, renderAgentOwners, renderJobLevels, renderOrgUnits */
/* exported renderPersonnelOrders */
/* ---------- 조직·직급(2026-12-11, `org_structure`) — 사람 인력 관리 화면 위의 탭. 관리자와 인사 관리자만 고친다 ---------- */

function _canHr() { return ME.role === "admin" || !!ME.is_hr; }

function _unitOptions(units, selected, emptyLabel) {
  return '<option value="">' + esc(emptyLabel) + "</option>" + units.map(u => '<option value="' + u.id + '"' + (u.id === selected ? " selected" : "") + ">" +
    "  ".repeat(u.depth) + esc(u.name) + "</option>").join("");
}

function _orderMsg(res, done) {  // 발령이 확인을 기다리면 그렇게 알린다
  if (res && res.order && res.order.status === "waiting") return "발령을 냈습니다 — 다른 관리자나 인사 관리자가 확인하면 적용됩니다.";
  // 리스크 등급별 게이트(5.2, 2026-12-16) — 고위험 에이전트 등급 상향은 책임자 확인 전까지 적용되지 않는다.
  if (res && res.pending && res.needs === "other_admin") return "책임자가 아닌 다른 관리자가 서명해야 적용됩니다 — 그 관리자의 인박스에 올렸습니다.";
  if (res && res.pending && res.needs === "self_recheck") return "관리자가 한 명이라 하루 뒤에 적용할 수 있습니다 — 내일 인박스에서 근거를 다시 읽고 확인하세요.";
  if (res && res.pending) return "고위험 에이전트라 바로 올리지 않고 책임자 확인을 기다립니다.";
  return done;
}

async function _orgSave(call, done) {
  try { const res = await call(); showMsg("global-msg", _orderMsg(res, done) + (res && res.warning ? " " + res.warning : ""), "ok"); refresh(); }
  catch (e) { if (e.message) showMsg("global-msg", e.message, "error"); }
}

const _numOrNull = id => { const v = document.getElementById(id).value; return v ? Number(v) : null; };

async function renderOrgUnits(content) {
  const [units, people] = await Promise.all([api("GET", "/api/org-units"), api("GET", "/api/human-pool")]);
  const can = _canHr();
  const heads = people.filter(p => p.user_id !== null && p.availability !== "offboarded");
  const headOptions = sel => '<option value="">(없음)</option>' + heads.map(p => '<option value="' + p.id + '"' + (p.id === sel ? " selected" : "") + ">" + esc(p.name) + " · " + esc(p.role) + "</option>").join("");
  content.innerHTML = (can ? '<section class="card"><h2>부서 만들기</h2><form class="inline" id="ou-form"><input id="ou-name" placeholder="부서 이름" maxlength="40" required aria-label="부서 이름">' +
    '<select id="ou-parent" aria-label="위 부서">' + _unitOptions(units, null, "(맨 위 부서)") + '</select><button class="primary" type="submit">만들기</button></form></section>' : "") +
    '<section class="card"><h2>조직</h2>' + helpBox('<ul class="muted help-list">' +
      "<li><b>부서장</b>을 정하면 그 부서 사람의 상사가 됩니다. 결재와 새 업무 요청이 부서장에게 갑니다. 부서장 본인과 부서장이 없는 부서는 위 부서의 부서장에게 갑니다.</li>" +
      "<li>부서장이 될 사람은 로그인 계정이 연결돼 있어야 합니다. 아직 부서가 없으면 그 부서에 자동으로 배치됩니다. 계정 유형이 매니저나 관리자가 아니면 결재는 그 윗사람에게 갑니다.</li>" +
      "<li>부서 이름을 바꾸거나 옮기면 그 부서 사람 모두에게 바로 반영됩니다.</li>" +
      "<li>사람이나 아래 부서가 있는 부서를 없애려면 옮길 부서를 고르세요(통합).</li></ul>") +
    table(["부서", "부서장", "사람", "동작"], units.map(u => [
      '<span>' + "\u00a0\u00a0\u00a0\u00a0".repeat(u.depth) + (u.depth ? "└ " : "") + esc(u.name) + "</span>",
      u.head_name ? esc(u.head_name) : '<span class="muted">없음</span>', u.members + "명" + (u.concurrent.length ? '<div class="muted">겸직 ' + esc(u.concurrent.join(", ")) + "</div>" : ""),
      !can ? "" : '<details class="hp-edit"><summary class="small">편집 ▾</summary><div class="hp-edit-body">' +
        '<label>이름 <input id="ou-name-' + u.id + '" maxlength="40" value="' + escAttr(u.name) + '"></label>' +
        '<label>위 부서 <select id="ou-parent-' + u.id + '">' + _unitOptions(units.filter(x => x.id !== u.id && !x.path.startsWith(u.path + "/")), u.parent_id, "(맨 위 부서)") + "</select></label>" +
        '<label>부서장 <select id="ou-head-' + u.id + '">' + headOptions(u.head_human_id) + "</select></label>" +
        '<button class="small" data-ou-save="' + u.id + '">저장</button>' +
        '<label>없애고 옮길 부서 <span class="pair"><select id="ou-move-' + u.id + '">' + _unitOptions(units.filter(x => x.id !== u.id && !x.path.startsWith(u.path + "/")), null, "(옮길 것 없음)") +
        '</select><button class="small danger" data-ou-close="' + u.id + '">없애기</button></span></label></div></details>',
    ]), { empty: can ? "아직 부서가 없습니다 — 위에서 맨 위 부서부터 만드세요." : "아직 부서가 없습니다." }) + "</section>";
  if (!can) return;
  document.getElementById("ou-form").addEventListener("submit", ev => {
    ev.preventDefault();
    _orgSave(() => api("POST", "/api/org-units", { name: document.getElementById("ou-name").value, parent_id: _numOrNull("ou-parent") }), "부서를 만들었습니다.");
  });
  content.querySelectorAll("[data-ou-save]").forEach(b => b.onclick = () => {
    const id = b.dataset.ouSave;
    _orgSave(() => api("PATCH", "/api/org-units/" + id, { name: document.getElementById("ou-name-" + id).value,
      parent_id: _numOrNull("ou-parent-" + id), head_human_id: _numOrNull("ou-head-" + id), reason: "조직 관리에서 부서장 변경" }), "부서를 저장했습니다.");
  });
  content.querySelectorAll("[data-ou-close]").forEach(b => b.onclick = async () => {
    if (!(await confirmModal("이 부서를 없앱니다. 사람과 아래 부서는 고른 부서로 옮깁니다. 계속할까요?", { danger: true, okText: "없애기" }))) return;
    const id = b.dataset.ouClose;
    _orgSave(() => api("POST", "/api/org-units/" + id + "/close", { move_to: _numOrNull("ou-move-" + id), reason: "조직 관리에서 부서 폐지" }), "부서를 없앴습니다.");
  });
}

async function renderJobLevels(content) {
  const levels = await api("GET", "/api/job-levels");
  const can = _canHr();
  const block = (kind, title, note) => '<section class="card"><h2>' + title + '</h2><p class="muted">' + note + "</p>" +
    table(["순서", "이름", "쓰는 사람", "동작"], levels.filter(l => l.kind === kind).map(l => can ? [
      '<input class="u-w-45" type="number" min="0" max="99" id="jl-rank-' + l.id + '" value="' + l.rank + '" aria-label="순서">',
      '<input id="jl-name-' + l.id + '" maxlength="40" value="' + escAttr(l.name) + '" aria-label="이름">', l.people + "명",
      '<div class="actions"><button class="small" data-jl-save="' + l.id + '" data-kind="' + kind + '">저장</button><button class="small danger" data-jl-del="' + l.id + '">지우기</button></div>',
    ] : [l.rank, esc(l.name), l.people + "명", ""]), { empty: "아직 없습니다." }) +
    (can ? '<form class="inline" data-jl-form="' + kind + '"><input class="u-w-45" type="number" min="0" max="99" value="' + (levels.filter(l => l.kind === kind).length + 1) + '" aria-label="순서">' +
      '<input placeholder="새 ' + title + '" maxlength="40" required aria-label="새 ' + title + '"><button class="small primary" type="submit">추가</button></form>' : "") + "</section>";
  content.innerHTML = block("grade", "직급", "회사 안의 단계입니다(사원·대리·과장…). 숫자가 클수록 높습니다.") +
    block("title", "직책", "맡은 자리입니다(팀장·본부장…). 결재선은 직책이 아니라 조직 화면의 <b>부서장</b>을 따릅니다.");
  content.querySelectorAll("[data-jl-form]").forEach(f => f.addEventListener("submit", ev => {
    ev.preventDefault();
    const [rank, name] = f.querySelectorAll("input");
    _orgSave(() => api("POST", "/api/job-levels", { kind: f.dataset.jlForm, name: name.value, rank: Number(rank.value) || 0 }), "추가했습니다.");
  }));
  content.querySelectorAll("[data-jl-save]").forEach(b => b.onclick = () => _orgSave(() => api("PATCH", "/api/job-levels/" + b.dataset.jlSave, {
    kind: b.dataset.kind, name: document.getElementById("jl-name-" + b.dataset.jlSave).value, rank: Number(document.getElementById("jl-rank-" + b.dataset.jlSave).value) || 0 }), "저장했습니다."));
  content.querySelectorAll("[data-jl-del]").forEach(b => b.onclick = () => _orgSave(() => api("DELETE", "/api/job-levels/" + b.dataset.jlDel), "지웠습니다."));
}

/* ---------- 인사 발령(2026-12-11, `personnel_orders`) ---------- */
const _ORDER_FIELDS = {  // 발령 종류마다 보일 칸
  place: ["human", "place", "agents"], concurrent: ["human", "unit", "on"], leave: ["human", "until"], retire: ["human", "handover", "agents"], head: ["unit", "head"], close: ["unit", "move"],
};

function personnelConfirmButtonsHtml(id) {
  return '<div class="actions"><button class="small" data-po-decide="' + id + '" data-approve="1">확인(승인)</button><button class="small" data-po-decide="' + id + '" data-approve="0">반려</button></div>';
}
function bindPersonnelButtons(root) {
  root.querySelectorAll("[data-po-decide]").forEach(b => b.onclick = () => _orgSave(() =>
    api("POST", "/api/personnel-orders/" + b.dataset.poDecide + "/decide", { approve: b.dataset.approve === "1" }), b.dataset.approve === "1" ? "발령을 확인했습니다." : "발령을 반려했습니다."));
  root.querySelectorAll("[data-po-cancel]").forEach(b => b.onclick = () => _orgSave(() => api("POST", "/api/personnel-orders/" + b.dataset.poCancel + "/cancel"), "발령을 취소했습니다."));
  root.querySelectorAll("[data-po-reverse]").forEach(b => b.onclick = async () => {
    if (!(await confirmModal("바꾸기 전 값으로 되돌리는 정정 발령을 오늘 날짜로 냅니다. 계속할까요?", { okText: "정정 발령" }))) return;
    _orgSave(async () => ({ order: await api("POST", "/api/personnel-orders/" + b.dataset.poReverse + "/reverse") }), "정정 발령을 냈습니다.");
  });
  root.querySelectorAll("[data-make-manager]").forEach(b => b.onclick = () => _orgSave(() => api("PATCH", "/api/users/" + b.dataset.makeManager + "/role", { role: "manager" }), "매니저로 바꿨습니다."));
  root.querySelectorAll("[data-account-off]").forEach(b => b.onclick = () => _orgSave(() => api("PATCH", "/api/users/" + b.dataset.accountOff + "/status", { is_active: false }), "계정을 껐습니다."));
}

async function renderPersonnelOrders(content) {
  const [orders, units, people, levels, names] = await Promise.all([api("GET", "/api/personnel-orders"), api("GET", "/api/org-units"), api("GET", "/api/human-pool"),
    api("GET", "/api/job-levels"), api("GET", "/api/users/names").catch(() => [])]);
  const can = _canHr();
  const staff = people.filter(p => p.availability !== "offboarded");
  const opt = (v, t) => '<option value="' + v + '">' + esc(t) + "</option>";
  const keep = opt("keep", "그대로"), none = opt("", "(없음)");
  const lv = kind => levels.filter(l => l.kind === kind).map(l => opt(l.id, l.name)).join("");
  const field = (name, html) => '<span data-po-field="' + name + '">' + html + "</span>";
  const kinds = [["place", "부서 이동·승진·상사 변경"], ["leave", "휴직"], ["concurrent", "겸직"], ["retire", "퇴사"]].concat(can ? [["head", "부서장 변경"], ["close", "부서 폐지·통합"]] : []);
  const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);  // 이 지역 날짜
  content.innerHTML = '<section class="card"><h2>' + (can ? "발령 내기" : "발령 요청하기") + "</h2>" + helpBox('<ul class="muted help-list">' +
      "<li><b>발령일</b>이 오늘이거나 지났으면 바로, 앞날이면 그날 자동으로 적용됩니다.</li>" +
      "<li><b>퇴사·부서장 교체·부서 폐지</b>는 다른 관리자나 인사 관리자가 확인해야 적용됩니다. 확인할 사람이 없으면 사유를 적고 진행합니다.</li>" +
      "<li><b>퇴사</b>하면 배정 후보에서 빠지고, 부서장·상사 자리가 비고, 기다리는 결재와 자동화가 상사에게 넘어갑니다. 관리자가 내거나 확인한 퇴사는 계정도 꺼집니다. 먼저 사람 인력 관리의 <b>인계 점검</b>으로 남은 일을 넘기세요.</li>" +
      "<li>매니저는 자기 부서 사람의 발령을 <b>요청</b>할 수 있습니다.</li>" +
      "<li>적용한 발령은 지우지 않습니다. 잘못 냈으면 <b>정정</b>을 누르세요.</li></ul>") +
    '<form id="po-form" class="po-form"><label>종류 <select id="po-kind">' + kinds.map(k => opt(k[0], k[1])).join("") + "</select></label>" +
    field("human", '<label>사람 <select id="po-human">' + staff.map(p => opt(p.id, p.name + " · " + p.role)).join("") + "</select></label>") +
    field("unit", '<label>부서 <select id="po-unit">' + units.map(u => opt(u.id, u.path.split("/").join(" › "))).join("") + "</select></label>") +
    field("place", '<label>새 부서 <select id="po-org">' + keep + none + units.map(u => opt(u.id, u.path.split("/").join(" › "))).join("") + "</select></label>" +
      '<label>새 직급 <select id="po-grade">' + keep + none + lv("grade") + '</select></label><label>새 직책 <select id="po-title">' + keep + none + lv("title") + "</select></label>" +
      '<label>새 상사 <select id="po-boss">' + keep + opt("", "부서장을 따름") + names.map(u => opt(u.id, u.username)).join("") + "</select></label>") +
    field("until", '<label>휴직 마지막 날 <input type="date" id="po-until" min="' + today + '"></label>') +
    field("on", '<label>겸직 <select id="po-on">' + opt("1", "시작") + opt("0", "해제") + "</select></label>") +
    field("handover", '<label>결재·자동화를 넘겨받을 사람 <select id="po-handover">' + opt("", "상사(없으면 누구나)") + names.filter(u => ["admin", "manager"].includes(u.role)).map(u => opt(u.id, u.username)).join("") + "</select></label>") +
    field("agents", '<label>책임지던 에이전트의 새 책임자 <select id="po-agents">' + opt("", "(책임지는 에이전트 없음)") + names.filter(u => u.role !== "viewer").map(u => opt(u.id, u.username)).join("") + "</select></label>") +
    field("head", '<label>새 부서장 <select id="po-head">' + none + staff.filter(p => p.user_id !== null).map(p => opt(p.id, p.name)).join("") + "</select></label>") +
    field("move", '<label>사람과 아래 부서를 옮길 곳 <select id="po-move">' + opt("", "(옮길 것 없음)") + units.map(u => opt(u.id, u.path.split("/").join(" › "))).join("") + "</select></label>") +
    '<label>발령일 <input type="date" id="po-day" value="' + today + '" required></label><label>사유 <input id="po-reason" maxlength="300" placeholder="예: 2027년 정기 인사"></label>' +
    // 업무 변경·감축(2026-12-17, 운영 표준 PPL-01) — 에이전트가 일을 넘겨받는다면 그 에이전트의 재인증을 먼저 확인한다.
    '<label title="사람의 일을 AI 에이전트가 넘겨받아 업무가 바뀌거나 줄어드는 발령"><input type="checkbox" id="po-reduction"> 업무 변경·감축(에이전트가 일을 넘겨받음)</label>' +
    '<label>재인증 미충족 시 진행 사유 <input id="po-reduction-reason" maxlength="300" placeholder="관련 에이전트가 재인증 전이면 적어야 진행됩니다"></label>' +
    '<button class="primary" type="submit">' + (can ? "발령 내기" : "요청하기") + "</button></form></section>" +
    '<section class="card"><h2>발령 기록</h2>' + table(["발령일", "종류", "대상", "내용", "상태", "낸 사람", "동작"], orders.map(o => {
      const acts = [];
      if (o.status === "waiting" && can && o.requested_by !== ME.id) acts.push(personnelConfirmButtonsHtml(o.id));
      if (["waiting", "scheduled", "failed"].includes(o.status) && (can || o.requested_by === ME.id)) acts.push('<button class="small" data-po-cancel="' + o.id + '">취소</button>');
      if (o.reversible && can) acts.push('<button class="small" data-po-reverse="' + o.id + '">정정</button>');
      const cls = o.status === "applied" ? "gate-ok" : ["failed", "waiting"].includes(o.status) ? "gate-warn" : "gate-info";
      return [esc(o.effective_on), esc(o.kind_label), esc(o.target), esc(o.summary) + (o.reason ? '<div class="muted">' + esc(o.reason) + "</div>" : ""),
        '<span class="gate-badge ' + cls + '">' + esc(o.status_label) + "</span>" + (o.error ? '<div class="muted">' + esc(o.error) + "</div>" : ""),
        esc(o.requester || "") + (o.confirmer ? '<div class="muted">확인 ' + esc(o.confirmer) + "</div>" : ""), acts.join(" ")];
    }), { empty: "아직 발령이 없습니다." }) + "</section>";
  const kindSel = document.getElementById("po-kind");
  const sync = () => content.querySelectorAll("[data-po-field]").forEach(f => { f.hidden = !_ORDER_FIELDS[kindSel.value].includes(f.dataset.poField); });
  kindSel.onchange = sync;
  sync();
  const val = id => document.getElementById(id).value;
  document.getElementById("po-form").addEventListener("submit", async ev => {
    ev.preventDefault();
    const kind = kindSel.value, has = _ORDER_FIELDS[kind];
    const body = { kind, effective_on: val("po-day"), reason: val("po-reason") };
    if (has.includes("human")) body.human_id = _numOrNull("po-human");
    if (has.includes("unit")) body.unit_id = _numOrNull("po-unit");
    if (kind === "place") [["org_unit_id", "po-org"], ["grade_id", "po-grade"], ["title_id", "po-title"], ["boss_user_id", "po-boss"]].forEach(([k, id]) => { if (val(id) !== "keep") body[k] = _numOrNull(id); });
    if (has.includes("agents")) body.agents_to = _numOrNull("po-agents");
    if (kind === "leave") body.until = val("po-until");
    if (kind === "concurrent") body.on = val("po-on") === "1";
    if (kind === "retire") body.handover_to = _numOrNull("po-handover");
    if (kind === "head") body.head_human_id = _numOrNull("po-head");
    if (kind === "close") body.move_to = _numOrNull("po-move");
    if (["place", "leave", "retire"].includes(kind) && document.getElementById("po-reduction").checked) {
      body.work_reduction = true;
      body.reduction_override_reason = val("po-reduction-reason");
    }
    if (kind === "retire" && !(await confirmModal("퇴사 발령을 냅니다. 적용되면 배정 후보에서 빠지고 부서장·상사 자리가 비며, 결재와 자동화가 넘어갑니다. 계속할까요?", { danger: true, okText: "퇴사 발령" }))) return;
    _orgSave(async () => ({ order: await api("POST", "/api/personnel-orders", body) }), body.effective_on > today ? "발령을 예약했습니다." : "발령을 적용했습니다.");
  });
  bindPersonnelButtons(content);
}

/* ---------- 에이전트 승인 대기·소속·책임자·자율 등급(2026-12-11, `agent_ownership`·`agent_change_requests`) ---------- */
const AUTONOMY_LABELS = { draft: "초안만", shadow: "관찰만(섀도)", review: "검토 후 사용", auto: "자동 실행" };

async function renderAgentApprovals(content) {
  const [agents, requests] = await Promise.all([api("GET", "/api/agent-pool"), api("GET", "/api/agent-change-requests")]);
  const isAdmin = ME.role === "admin";
  const waiting = agents.filter(a => a.status === "pending_onboarding");
  const wait = '<span class="muted">관리자 확인 대기</span>';
  content.innerHTML = '<section class="card"><h2>새 에이전트</h2><p class="muted">승인하면 배정·실행·대화에 쓸 수 있습니다. 먼저 AI 에이전트 관리의 ⚙ 설정 → 품질에서 테스트해 보세요.</p>' +
    table(["에이전트", "스킬", "최근 테스트", ""], waiting.map(a => [esc(a.name || a.role_name), esc(a.skill_tags.join(", ")), _onboardTestHtml(a) || '<span class="muted">-</span>',
      isAdmin ? '<button class="small" data-approve-agent="' + a.id + '">온보딩 승인</button>' : wait]), { empty: "승인을 기다리는 에이전트가 없습니다." }) + "</section>" +
    '<section class="card"><h2>쓰는 중인 에이전트의 변경</h2><p class="muted">도구나 MCP 서버를 붙이는 요청입니다. 관리자가 승인하기 전까지는 지금 설정대로 일합니다.</p>' +
    table(["에이전트", "변경", "요청한 사람", ""], requests.map(q => [esc(q.agent_name), esc(q.summary), esc(q.requester || ""), isAdmin ? agentChangeButtonsHtml(q.id) : wait]), { empty: "확인을 기다리는 변경이 없습니다." }) + "</section>";
  content.querySelectorAll("[data-approve-agent]").forEach(b => b.onclick = () => _orgSave(() => postWithReason("/api/agent-pool/" + b.dataset.approveAgent + "/onboard", "온보딩 승인"), "온보딩을 승인했습니다."));
  bindAgentChangeButtons(content);
}

async function renderAgentOwners(content) {
  const [agents, units, names] = await Promise.all([api("GET", "/api/agent-pool"), api("GET", "/api/org-units"), api("GET", "/api/users/names")]);
  const isAdmin = ME.role === "admin";
  const rank = { draft: 0, shadow: 1, review: 2, auto: 3 };
  const userName = id => { const u = names.find(x => x.id === id); return u ? u.username : null; };
  const unitName = id => { const u = units.find(x => x.id === id); return u ? u.path.split("/").join(" › ") : "전사 공용"; };
  const live = agents.filter(a => a.status !== "deprecated");
  content.innerHTML = '<section class="card"><h2>에이전트 소속·책임자</h2>' + helpBox('<ul class="muted help-list">' +
      "<li><b>책임자</b>는 그 에이전트가 한 일에 책임지는 사람입니다. 책임자가 없으면 '검토 후 사용'까지만 쓰고 자동 실행으로 올릴 수 없습니다. 새 에이전트는 책임자가 있어야 온보딩 승인됩니다. 책임자가 퇴사하면 새 책임자를 정해야 퇴사 발령이 끝나고, 책임자 계정이 꺼지면 자동 실행 에이전트는 '검토 후 사용'으로 내려갑니다.</li>" +
      "<li><b>대체 담당자</b>는 이 에이전트를 멈추면 남은 일을 넘겨받을 사람이고, <b>정지 훈련</b>은 잠깐 멈춰 실제로 실행이 막히는지 확인한 뒤 바로 되돌립니다(분기마다 한 번 권장).</li>" +
      "<li><b>소속 부서</b>는 비용과 관리를 맡는 부서입니다. 다른 부서도 그 에이전트를 쓸 수 있습니다.</li>" +
      "<li><b>자율 등급</b>은 메일 보내기처럼 바깥에 쓰거나 실행하는 도구를 어디까지 혼자 쓰는지입니다. <b>초안만</b>은 쓰지 못하고, <b>관찰만(섀도)</b>은 실제 업무에 투입하되 결과가 결재선에 오르지 않아(비교용으로만 남음) 신규·변경 에이전트를 검증하는 단계이고, " +
      "<b>검토 후 사용</b>은 쓸 때마다 사람이 확인하고, <b>자동 실행</b>은 도구마다 정한 설정을 따릅니다(고위험 에이전트·고위험 도구·검토하지 않은 외부 도구로 쓰는 일은 자동 실행이어도 사람이 확인합니다). 글을 쓰고 조사하는 일은 등급과 상관없이 합니다.</li>" +
      "<li>등급은 관리자만 올립니다. 성적이 모자라면 이유를 적어야 하고, 그때와 책임자 본인이 올릴 때는 다른 관리자가 서명해야 적용됩니다. 관리자가 한 명뿐이면 한 단계씩만 올리고 하루 뒤 다시 확인해야 적용되며, 고위험은 자동 실행으로 올릴 수 없습니다. 매니저·책임자·결과물을 받는 사람은 내릴 수만 있습니다. <b>고위험</b>(AI 자산 인벤토리) 에이전트는 admin이 올려도 바로 적용되지 않고 책임자가 확인해야 끝납니다(5.2).</li>" +
      "<li>새로 배치한 에이전트는 <b>수습</b>부터 시작합니다. 사람이 결재한 결과물이 연속 30건(고위험 60건) 반려 없이 쌓이면 관리자가 수습을 끝내고, 그전에는 자동 실행으로 올릴 수 없습니다. 결과를 바꾸는 오류로 반려되면 원인을 적고 처음부터 다시 세고, 표기만 고친 것이라고 관리자·매니저가 판정하면 이어서 셉니다.</li></ul>") +
    table(["에이전트", "책임자", "소속 부서", "자율 등급", "동작"], live.map(a => [
      "<b>" + agentOverviewLink(a.id, a.name || a.role_name) + '</b><div class="muted">' + esc(a.code || "") + "</div>",
      a.owner_user_id === null ? '<span class="gate-badge gate-warn">정하지 않음</span>' : userName(a.owner_user_id) ? esc(userName(a.owner_user_id)) : '<span class="gate-badge gate-warn">없어진 계정</span>',
      esc(unitName(a.org_unit_id)), esc(AUTONOMY_LABELS[a.autonomy] || a.autonomy) +
        (a.level_pending ? '<div class="muted">→ ' + esc(AUTONOMY_LABELS[a.level_pending] || a.level_pending) + " 확인 대기" +
          ((a.owner_user_id === ME.id || isAdmin) ? ' <button class="small" data-ao-confirm-level="' + a.id + '">확인</button>' : "") + "</div>" : "") +
        // 수습(LCY-03·04, 2026-12-17) — 사람이 결재한 결과물 연속 n건 무오류를 채우면 관리자가 끝낸다. 그전엔 자동 실행 불가.
        (a.drift ? '<div class="gate-warn" title="' + escAttr(a.drift.reasons.join(", ")) + '">재점검 필요 — 바뀐 뒤 테스트를 다시 통과할 때까지 검토 후 사용으로 돕니다</div>' : "") +
        (a.probation ? '<div class="muted">수습 중 — 연속 무오류 결재 ' + a.probation.streak + "/" + a.probation.need + "건" +
          (isAdmin && a.probation.ready ? ' <button class="small" data-ao-end-probation="' + a.id + '">수습 종료</button>' : "") + "</div>" + probationErrorsHtml(a.id, a.probation, a.owner_user_id !== ME.id) : ""),
      '<details class="hp-edit" data-owner-row="' + a.id + '"><summary class="small">편집 ▾</summary><div class="hp-edit-body">' +
        (isAdmin ? '<label>책임자 <select id="ao-owner-' + a.id + '"><option value="">정하지 않음</option>' + names.filter(u => u.role !== "viewer").map(u => '<option value="' + u.id + '"' + (u.id === a.owner_user_id ? " selected" : "") + ">" + esc(u.username) + "</option>").join("") + "</select></label>" +
          '<label>소속 부서 <select id="ao-unit-' + a.id + '">' + _unitOptions(units, a.org_unit_id, "전사 공용") + '</select></label><button class="small" data-ao-save="' + a.id + '">저장</button>' : "") +
        '<label>자율 등급 <select id="ao-level-' + a.id + '">' + Object.keys(AUTONOMY_LABELS).filter(k => isAdmin || rank[k] <= rank[a.autonomy]).map(k => '<option value="' + k + '"' + (k === a.autonomy ? " selected" : "") + ">" + AUTONOMY_LABELS[k] + "</option>").join("") + "</select></label>" +
        (isAdmin ? '<label>올리는 이유(기준에 못 미칠 때) <input id="ao-why-' + a.id + '" maxlength="300"></label>' : "") +
        '<button class="small" data-ao-level="' + a.id + '">등급 저장</button><div class="muted" data-ao-evidence="' + a.id + '"></div>' +
        // 대체 담당자·정지 훈련(LCY-09, 2026-12-17) — 관리자나 책임자가.
        ((isAdmin || a.owner_user_id === ME.id) ? '<label>대체 담당자(멈추면 일을 넘겨받을 사람) <select id="ao-fallback-' + a.id + '"><option value="">정하지 않음</option>' +
          names.filter(u => u.role !== "viewer").map(u => '<option value="' + u.id + '"' + (u.id === a.fallback_user_id ? " selected" : "") + ">" + esc(u.username) + "</option>").join("") +
          '</select></label><button class="small" data-ao-fallback="' + a.id + '">대체 담당자 저장</button>' +
          (a.status === "active" ? ' <button class="small" data-ao-drill="' + a.id + '" title="멈춘 상태로 바꿔 실제로 막히는지 확인하고 곧바로 되돌립니다">정지 훈련</button>' : "") +
          // 인계 메모(ACC-08·LCY-09, 2026-12-19) — 모두 볼 수 있고 관리자·책임자가 적는다
          '<label>인계 메모(멈추는 방법·예외 목록·넘겨받을 사람이 알 것) <textarea id="ao-note-' + a.id + '" rows="3" maxlength="3000">' + esc(a.ops_note || "") + "</textarea></label>" +
          '<label>이상을 알아채고 멈추기까지 걸린 시간(분, 직접 재서) <input type="number" min="0.1" step="any" class="u-px-70" id="ao-stop-' + a.id + '" value="' + escAttr(String(a.stop_minutes ?? "")) + '"></label>' +
          '<label><input type="checkbox" id="ao-wfi-' + a.id + '"' + (a.workforce_impact ? " checked" : "") +
          '> 사람이 하던 반복 업무를 이 에이전트가 넘겨받았다(인력 영향 — 켜면 재인증을 분기마다 봅니다)</label>' +
          '<button class="small" data-ao-note="' + a.id + '">인계 메모 저장</button>'
          : (a.ops_note ? '<div class="muted"><b>인계 메모</b> ' + esc(a.ops_note) + "</div>" : "")) +
        "</div></details>",
    ]), { cap: true }) + "</section>";
  content.querySelectorAll("[data-ao-save]").forEach(b => b.onclick = () => _orgSave(() => api("PUT", "/api/agent-pool/" + b.dataset.aoSave + "/ownership",
    { owner_user_id: _numOrNull("ao-owner-" + b.dataset.aoSave), org_unit_id: _numOrNull("ao-unit-" + b.dataset.aoSave) }), "책임자와 소속을 저장했습니다."));
  content.querySelectorAll("[data-ao-level]").forEach(b => b.onclick = () => {
    const id = b.dataset.aoLevel, why = document.getElementById("ao-why-" + id);
    _orgSave(() => api("PUT", "/api/agent-pool/" + id + "/autonomy", { level: document.getElementById("ao-level-" + id).value, reason: why ? why.value : "" }), "자율 등급을 저장했습니다.");
  });
  content.querySelectorAll("[data-owner-row]").forEach(d => d.addEventListener("toggle", async () => {  // 펼치면 자동 실행 기준을 보여 준다
    const box = d.querySelector("[data-ao-evidence]");
    if (!d.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    try {
      const e = await api("GET", "/api/agent-pool/" + d.dataset.ownerRow + "/autonomy");
      box.innerHTML = "자동 실행 기준: " + e.checks.map(c => (c.ok ? "✓ " : "✗ ") + esc(c.label) + " " + esc(c.now) + (c.ok ? "" : "(" + esc(c.need) + ")")).join(" · ");
    } catch (err) { box.textContent = err.message; }
  }));
}

// 고위험 에이전트 등급 상향 — 책임자 확인(5.2, 2026-12-16). 전역 위임 — "에이전트 소속·책임자" 화면과 인박스 카드
// 양쪽에서 같은 단추가 뜬다(화면마다 따로 바인딩하지 않는다).
document.addEventListener("click", ev => {
  const b = ev.target.closest && ev.target.closest("[data-ao-confirm-level]");
  if (!b) return;
  _orgSave(() => api("POST", "/api/agent-pool/" + b.dataset.aoConfirmLevel + "/confirm-level"), "등급 상향을 확인했습니다.");
});

document.addEventListener("click", ev => {
  const f = ev.target.closest && ev.target.closest("[data-ao-fallback]");
  if (f) {
    const sel = document.getElementById("ao-fallback-" + f.dataset.aoFallback);
    _orgSave(() => api("PUT", "/api/agent-pool/" + f.dataset.aoFallback + "/fallback", { user_id: sel && sel.value ? Number(sel.value) : null }), "대체 담당자를 저장했습니다.");
    return;
  }
  const n = ev.target.closest && ev.target.closest("[data-ao-note]");
  if (n) {
    const id = n.dataset.aoNote, stop = document.getElementById("ao-stop-" + id).value;
    _orgSave(() => api("PUT", "/api/agent-pool/" + id + "/ops-note", { note: document.getElementById("ao-note-" + id).value, stop_minutes: stop === "" ? null : Number(stop),
      workforce_impact: document.getElementById("ao-wfi-" + id).checked }), "인계 메모를 저장했습니다.");
    return;
  }
  const d = ev.target.closest && ev.target.closest("[data-ao-drill]");
  if (d) {
    api("POST", "/api/agent-pool/" + d.dataset.aoDrill + "/halt-drill")
      .then(r => showMsg("global-msg", r.blocked ? "정지 훈련 — 실행이 막히는 것을 확인했습니다(" + r.elapsed_ms + "ms). 원래대로 되돌렸습니다." : "정지 훈련 — 멈춘 상태인데도 실행이 막히지 않았습니다. 관리자에게 알리세요.", r.blocked ? "ok" : "error"))
      .catch(e => showMsg("global-msg", e.message, "error"));
  }
});

document.addEventListener("click", ev => {
  const b = ev.target.closest && ev.target.closest("[data-ao-end-probation]");
  if (!b) return;
  _orgSave(() => postWithReason("/api/agent-pool/" + b.dataset.aoEndProbation + "/end-probation", "수습 종료"), "수습을 끝냈습니다 — 이제 자동 실행으로 올릴 수 있습니다.");
});

// 수습 중 반려 판정(LCY-03, 2026-12-19) — 인박스 카드와 "에이전트 소속·책임자" 화면이 함께 쓴다.
function probationErrorsHtml(agentId, p, canFormat) {
  const btn = (e, kind, text) => '<button class="small" data-probation-error="' + agentId + '" data-deliverable="' + e.deliverable_id + '" data-kind="' + kind + '">' + text + "</button>";
  return (p.rethink ? '<div class="gate-warn">수습을 ' + p.resets + "번 다시 세었습니다 — 업무의 범위나 방식을 바꾸는 것을 검토하세요.</div>" : "") +
    (p.open_errors || []).slice(0, 5).map(e => '<div class="muted">반려된 결과물 #' + e.deliverable_id + " · " + esc(fmtTime(e.at)) + " " +
      btn(e, "result", "원인 적기") + (canFormat ? " " + btn(e, "format", "표기만 고침") : "") + "</div>").join("");
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-probation-error]");
  if (!b) return;
  const format = b.dataset.kind === "format";
  const cause = await textInputModal({ title: format ? "표기만 고친 오류" : "반려된 원인", rows: 3, okText: "남기기",
    label: format ? "무엇을 고쳤는지 — 결과를 바꾸지 않는 표기·서식일 때만 고르세요. 무오류 건수를 이어서 셉니다."
      : "무엇이 문제였고 무엇을 고쳤는지 — 무오류 건수를 처음부터 다시 셉니다." });
  if (!cause) return;
  _orgSave(() => api("POST", "/api/agent-pool/" + b.dataset.probationError + "/probation-errors/" + b.dataset.deliverable, { kind: b.dataset.kind, cause }), "남겼습니다.");
});

// 이중 확인 체계 — 킬스위치·재인증 강등 재확인(3.2, 2026-12-16). 인박스 카드에서 바로 누른다.
document.addEventListener("click", ev => {
  const b = ev.target.closest && ev.target.closest("[data-cross-check]");
  if (!b) return;
  _orgSave(() => api("POST", "/api/agent-pool/" + b.dataset.crossCheck + "/cross-check", { action: b.dataset.crossCheckAction }),
    "재확인했습니다.");
});
