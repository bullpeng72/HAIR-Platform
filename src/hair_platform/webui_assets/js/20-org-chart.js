/* global ME, TABS, api, esc, escAttr, helpBox, label, selectTab, table */
/* exported ORG_CHART_COLOR, renderAssignmentMap, renderOrgChart */
/* ---------- 조직도·업무 배정 현황 ---------- */

// 흰 바탕 대비 3:1 이상(2026-12-19, 접근성 점검 — 파이프라인 주황 2.9:1이던 것을 짙게)
const ORG_CHART_COLOR = { human: "#3b7fc4", agent: "#8e5fd9", team: "#2f8a3e", pipeline: "#b8652f" };

// 사용자 요청(2026-10-13) — 조직도를 "매니저별 테이블 나열"에서 실제
// 트리 다이어그램으로 바꾼다. org-chart API는 매니저 1명 + 그 매니저에게
// 귀속된 리포트 목록(2단계)만 주므로, 버킷 하나당 루트(매니저) 1개 +
// 자식(리포트) 열 하나짜리 단순 트리를 그린다(의존관계 그래프의 다단 컬럼
// 레이아웃과 달리 깊이가 항상 2라 더 단순하게 구현했다).
function renderOrgChartTreeSvg(bucket) {
  const nodeW = 170, nodeH = 40, rowHeight = 52, padding = 16, gapX = 70;
  const reports = bucket.reports;
  const rootX = padding, childX = padding + nodeW + gapX;
  const height = padding * 2 + Math.max(1, reports.length) * rowHeight - (rowHeight - nodeH);
  const rootY = padding + (height - padding * 2) / 2 - nodeH / 2;
  const width = childX + nodeW + padding;

  const managerLabel = bucket.manager_username ? bucket.manager_username : "(지정된 관리자 없음)";
  const rootSvg = '<rect x="' + rootX + '" y="' + rootY + '" width="' + nodeW + '" height="' + nodeH +
    '" rx="6" fill="#fff" stroke="#333" stroke-width="2"/>' +
    '<text x="' + (rootX + nodeW / 2) + '" y="' + (rootY + nodeH / 2 + 4) +
    '" text-anchor="middle" font-size="12" font-weight="bold">' + esc(managerLabel) + '</text>';

  const childrenSvg = reports.map((r, i) => {
    const y = padding + i * rowHeight;
    const color = ORG_CHART_COLOR[r.resource_type] || "#999";
    const roleLabel20 = r.role_name.length > 18 ? r.role_name.slice(0, 17) + "…" : r.role_name;
    const nameLabel20 = (r.resource_name || "-").length > 20 ? r.resource_name.slice(0, 19) + "…" : (r.resource_name || "-");
    const x1 = rootX + nodeW, y1 = rootY + nodeH / 2;
    const x2 = childX, y2 = y + nodeH / 2;
    const midX = (x1 + x2) / 2;
    return '<path d="M' + x1 + ',' + y1 + ' C' + midX + ',' + y1 + ' ' + midX + ',' + y2 + ' ' + x2 + ',' + y2 +
      '" fill="none" stroke="#bbb" stroke-width="1.5" marker-end="url(#org-arrow)"/>' +
      '<g><title>' + esc(r.role_name) + " · " + esc(label(r.resource_type)) + " · " + esc(r.resource_name || "-") +
      " (배정 #" + r.assignment_id + ", 할 일 #" + r.task_id + ')</title>' +
      '<rect x="' + childX + '" y="' + y + '" width="' + nodeW + '" height="' + nodeH +
      '" rx="6" fill="#fff" stroke="' + color + '" stroke-width="2"/>' +
      '<text x="' + (childX + nodeW / 2) + '" y="' + (y + 16) +
      '" text-anchor="middle" font-size="11" font-weight="bold">' + esc(nameLabel20) + '</text>' +
      '<text x="' + (childX + nodeW / 2) + '" y="' + (y + 31) +
      '" text-anchor="middle" font-size="10" fill="#666">' + esc(roleLabel20) + '</text></g>';
  }).join("");

  return '<svg class="u-maxw-full" width="' + width + '" height="' + height + '">' +
    '<defs><marker id="org-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" ' +
    'markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#bbb"/></marker></defs>' +
    rootSvg + childrenSvg + '</svg>';
}

// 조직도(2026-12-11) — 부서 카드를 위에서 아래로 잇는 나무. 예전 "조직도"는 확정된 배정 그림이라 부서·부서장이 없고, 맡은 일이 없는
// 사람은 나오지 않았다. 맨 위 부서의 바로 아래는 옆으로, 그 아래는 세로로 늘어놓아 가로로 길어지지 않는다(휴대폰에서는 모두 세로).
const _OC_SHOW = 5;  // 카드에 바로 보이는 사람 수 — 나머지는 "더 보기"

function _ocPersonHtml(p) {
  const rank = [p.title, p.grade].filter(Boolean).join(" · ");
  const sub = [rank, p.role !== p.title ? p.role : ""].filter(Boolean).join(" · ");
  return '<li class="oc-person' + (p.is_head ? " oc-head" : "") + (p.is_me ? " oc-me" : "") + '" data-oc-name="' + escAttr((p.name + " " + sub).toLowerCase()) + '">' +
    '<span class="oc-avatar" aria-hidden="true">' + esc([...p.name.trim()][0] || "?") + '</span><span class="oc-who"><span class="oc-name">' + esc(p.name) +
    (p.is_head ? ' <span class="oc-tag oc-tag-head">부서장</span>' : "") + (p.concurrent ? ' <span class="oc-tag">겸직</span>' : "") + (p.is_me ? ' <span class="oc-tag oc-tag-me">나</span>' : "") +
    '</span><span class="oc-sub">' + esc(sub) + "</span></span></li>";
}
function _ocPeopleHtml(people) {
  const rows = people.map(_ocPersonHtml);
  if (rows.length <= _OC_SHOW + 1) return rows.length ? '<ul class="oc-people">' + rows.join("") + "</ul>" : "";
  return '<ul class="oc-people">' + rows.slice(0, _OC_SHOW).join("") + '</ul><details class="oc-more"><summary>' + (rows.length - _OC_SHOW) + '명 더 보기</summary><ul class="oc-people">' +
    rows.slice(_OC_SHOW).join("") + "</ul></details>";
}
function _ocAgentsHtml(agents, title) {
  if (!agents.length) return "";
  return '<details class="oc-agents"><summary><span class="oc-ai" aria-hidden="true">AI</span>' + esc(title) + " " + agents.length + '개</summary><ul class="oc-agent-list">' +
    agents.map(a => '<li data-oc-name="' + escAttr(a.name.toLowerCase()) + '">' + esc(a.name) + (a.owner ? '<span class="oc-sub">책임자 ' + esc(a.owner) + "</span>" : "") + "</li>").join("") + "</ul></details>";
}

async function renderOrgChart(content) {
  const d = await api("GET", "/api/org-structure");
  const canEdit = TABS.some(t => t.id === "orgunits" && t.roles.includes(ME.role));
  const kids = new Map();
  d.units.forEach(u => kids.set(u.parent_id, [...(kids.get(u.parent_id) || []), u]));
  const total = u => u.members.filter(m => !m.concurrent).length + (kids.get(u.id) || []).reduce((n, c) => n + total(c), 0);
  const roots = kids.get(null) || [];
  const card = (u, depth) => '<div class="oc-card oc-d' + Math.min(depth, 2) + (u.members.some(m => m.is_me) ? " oc-mine" : "") + '"><div class="oc-title"><h3>' + esc(u.name) + '</h3><span class="oc-count">' + total(u) + "명</span></div>" +
    (u.members.some(m => m.is_head) ? "" : '<p class="oc-vacant">부서장 공석</p>') +
    (u.members.length ? _ocPeopleHtml(u.members) : '<p class="oc-empty">배치된 사람이 없습니다</p>') + _ocAgentsHtml(u.agents, "에이전트") + "</div>";
  const branch = (u, depth, wide) => {
    const below = kids.get(u.id) || [];
    return '<li class="oc-node">' + card(u, depth) + (below.length ? '<details class="oc-branch' + (wide && below.length > 1 ? "" : " oc-down") + '" open><summary>하위 부서 ' + below.length + "개</summary>" +
      '<ul class="' + (wide && below.length > 1 ? "oc-cols" : "oc-stack") + '">' + below.map(c => branch(c, depth + 1, false)).join("") + "</ul></details>" : "") + "</li>";
  };
  const stat = (n, unit, name) => '<li><b>' + n + "</b>" + unit + " <span>" + name + "</span></li>";
  // 미배치 — 고칠 수 있는 사람에게는 맨 위에, 나머지에게는 아래에
  const unplaced = (d.unplaced.length ? '<div class="oc-unplaced"><div class="oc-title"><h3>미배치 ' + d.unplaced.length + "명</h3>" + (canEdit ? '<button class="small" data-oc-place="1">부서 정하기</button>' : "") + "</div>" + _ocPeopleHtml(d.unplaced) + "</div>" : "");
  content.innerHTML = '<section class="card oc"><div class="oc-top"><h2>조직도</h2><ul class="oc-stats">' + stat(d.counts.units, "개", "부서") + stat(d.counts.people, "명", "사람") + stat(d.counts.agents, "개", "AI 에이전트") + "</ul>" +
      (canEdit ? '<button class="small" data-oc-edit="1">조직 관리</button>' : "") + "</div>" +
    (d.me ? '<p class="oc-mybar"><span>내 부서</span> <b>' + esc(d.me.unit ? d.me.unit.split("/").join(" › ") : "미배치") + "</b><span>상사</span> <b>" + esc(d.me.boss || "없음") + "</b></p>" : "") +
    (d.counts.people || d.units.length ? '<div class="oc-tools"><input type="search" id="oc-find" placeholder="이름·직급·역할·에이전트 찾기" aria-label="조직도에서 찾기"><span id="oc-found" class="muted" role="status"></span>' +
      (kids.size > 1 ? '<button class="small" data-oc-fold="1" aria-pressed="false">하위 부서 접기</button>' : "") + "</div>" : "") +
    (canEdit ? unplaced : "") +
    (roots.length ? '<ul class="oc-roots' + (roots.length === 1 ? " oc-one" : "") + '">' + roots.map(u => branch(u, 0, roots.length === 1)).join("") + "</ul>"
      : '<div class="oc-blank"><p><b>아직 부서가 없습니다.</b></p><p class="muted">' + (canEdit ? "조직 관리에서 맨 위 부서부터 만드세요." : "관리자나 인사 관리자가 부서를 만들면 여기에 보입니다.") + "</p></div>") +
    (canEdit ? "" : unplaced) +
    (d.shared_agents.length ? '<div class="oc-shared">' + _ocAgentsHtml(d.shared_agents, "전사 공용 에이전트") + "</div>" : "") + "</section>";
  content.querySelectorAll("[data-oc-edit]").forEach(b => { b.onclick = () => selectTab("orgunits"); });
  content.querySelectorAll("[data-oc-place]").forEach(b => { b.onclick = () => selectTab("humanpool"); });
  const fold = content.querySelector("[data-oc-fold]");
  if (fold) fold.onclick = () => {
    const close = fold.getAttribute("aria-pressed") !== "true";
    content.querySelectorAll(".oc-branch").forEach(x => { x.open = !close; });
    fold.setAttribute("aria-pressed", String(close));
    fold.textContent = close ? "하위 부서 펼치기" : "하위 부서 접기";
  };
  const find = content.querySelector("#oc-find");
  if (find) find.oninput = () => {  // 맞는 이름만 또렷하게, 접힌 곳에 있으면 펼친다
    const q = find.value.trim().toLowerCase();
    let hits = 0;
    content.querySelectorAll("[data-oc-name]").forEach(el => {
      const hit = !!q && el.dataset.ocName.includes(q);
      el.classList.toggle("oc-hit", hit);
      el.classList.toggle("oc-dim", !!q && !hit);
      if (!hit) return;
      hits += 1;
      for (let x = el.closest("details"); x; x = x.parentElement.closest("details")) x.open = true;
    });
    content.querySelector("#oc-found").textContent = q ? hits + "건" : "";
  };
}

async function renderAssignmentMap(content) {
  const chart = await api("GET", "/api/org-chart");
  let html = '<section class="card"><h2>업무 배정 현황</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>여기 나오는 건 결재까지 끝나 확정된 배정뿐입니다 — 아직 결재를 기다리는 건은 승인되기 전까지 이 화면에 나타나지 않습니다.</li>' +
      '<li>묶는 기준(관리자)이 사람과 AI 에이전트가 다릅니다: 사람 배정은 그 사람의 "상사"(사람 인력 관리에서 지정)로, AI 에이전트 배정은 에이전트에게 상사가 없으므로 그 배정을 요청한 사람으로 귀속시킵니다.</li>' +
      '<li>상사가 없으면 "(지정된 관리자 없음)" 묶음에 들어갑니다.</li>' +
      '<li>끝난 일은 나오지 않습니다. 부서와 사람의 소속은 <b>조직도</b> 탭에서 봅니다.</li>' +
      '</ul>'
    );
  if (chart.length) {
    html += '<p class="muted">' +
      '<span style="color:' + ORG_CHART_COLOR.human + '" aria-hidden="true">■</span> 사람 &nbsp;' +
      '<span style="color:' + ORG_CHART_COLOR.agent + '" aria-hidden="true">■</span> AI 에이전트 &nbsp;' +
      '<span style="color:' + ORG_CHART_COLOR.team + '" aria-hidden="true">■</span> 팀 &nbsp;' +
      '<span style="color:' + ORG_CHART_COLOR.pipeline + '" aria-hidden="true">■</span> 파이프라인' +
      ' — 카드에 마우스를 올리면 배정 ID·할 일 ID가 보입니다.</p>';
  }
  for (const bucket of chart) {
    html += '<div class="u-scroll-x card">' +
      renderOrgChartTreeSvg(bucket) +
      '<details class="muted"><summary>표로 보기</summary>' +
      table(["배정 ID", "할 일 ID", "역할", "타입", "리소스"], bucket.reports.map(r => [
        r.assignment_id, r.task_id, esc(r.role_name), esc(label(r.resource_type)), esc(r.resource_name || "-"),
      ])) +
      '</details></div>';
  }
  if (!chart.length) html += '<p class="muted">지금 진행 중인 배정이 없습니다.</p>';
  html += "</section>";
  content.innerHTML = html;
}

