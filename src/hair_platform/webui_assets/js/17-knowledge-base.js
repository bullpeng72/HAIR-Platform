/* global LABELS, ME, ORG_CHART_COLOR, api, apiUpload, confirmModal, esc, escAttr, fmtTime, helpBox, label */
/* global localOnlyToggleHtml, qs, refresh, sectionTabs, selectTab, showMsg, table, textInputModal, withBusy */
/* exported renderKnowledgeBase */
/* ---------- 지식 베이스(VectorDB/GraphDB 관리) ---------- */

// 사용자 요청(2026-10-26, "공통의 지식을 관리하기 위해 Admin에 VectorDB,
// GraphDB 관리 기능을 추가해줘") — 페이지네이션 offset을 탭 밖(모듈
// 스코프)에 둔다. `refresh()`는 `selectTab()`으로 이 함수를 처음부터
// 다시 부르므로(Crew 빌더의 `_pendingCrewBuilderTaskId`와 같은 이유),
// "다음" 버튼을 눌렀을 때 이 값이 0으로 되돌아가면 페이지 이동이 전혀
// 안 되는 것처럼 보인다.
let _kbChunkOffset = 0;
const _KB_CHUNK_LIMIT = 20;

// 지식 등록 요청 목록의 상태 필터(2026-11-20) — 화면을 다시 그려도 유지.
let _kbSubmissionFilter = "pending";
const _KB_SUBMISSION_FILTERS = [
  ["pending", "결재 대기"], ["registering", "등록 중"], ["registered", "등록됨"],
  ["rejected", "반려"], ["failed", "실패"], ["withdrawn", "회수"], ["", "전체"],
];

function _knowledgeSubmissionsSection(submissions) {
  const counts = {};
  submissions.forEach(s => { counts[s.status] = (counts[s.status] || 0) + 1; });
  const rows = submissions.filter(s => !_kbSubmissionFilter || s.status === _kbSubmissionFilter);
  const isAdmin = ME.role === "admin";
  const filterBar = '<div class="inline" style="margin-bottom:0.5rem;gap:0.3rem;flex-wrap:wrap">' +
    _KB_SUBMISSION_FILTERS.map(([value, text]) => {
      const n = value ? (counts[value] || 0) : submissions.length;
      return '<button type="button" class="small" aria-pressed="' + (_kbSubmissionFilter === value) +
        '" data-kb-sub-filter="' + value + '">' + text + " " + n + '</button>';
    }).join("") + '</div>';
  const actionsFor = (s) => {
    let html = "";
    if (s.status === "pending" && isAdmin) html += '<button class="small" data-goto-approvals>결재 화면으로</button>';
    if (s.status === "pending" && s.submitted_by === ME.id) html += '<button class="small" data-kb-sub-withdraw="' + s.id + '">회수</button>';
    if (s.status === "failed" && isAdmin) html += '<button class="small" data-kb-sub-retry="' + s.id + '">재시도</button>';
    return html ? '<div class="actions">' + html + '</div>' : '<span class="muted">-</span>';
  };
  const decisionCell = (s) => {
    if (s.status === "rejected") return esc(s.decided_by_username || "") + " · 사유: " + esc(s.reject_reason || "");
    if (s.status === "failed") return '<span class="muted">' + esc(s.error || "") + '</span>';
    if (s.decided_by_username) return esc(s.decided_by_username) + " · " + esc(fmtTime(s.decided_at));
    return '<span class="muted">-</span>';
  };
  // 구역 탭(2026-12-21, 사용성 개선 — 화면이 카드 9개짜리 한 줄 스크롤이라 구조를 나눴다. §12/§28과 같은 sectionTabs()).
  return '<section class="card" data-section-group="manage"><h2>지식 등록 요청</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>대화 메시지·승인된 산출물의 "지식베이스로 보내기"로 들어온 요청입니다 — admin이 <b>결재</b> 탭에서 승인해야 지식베이스에 등록(임베딩)됩니다. 반려할 때는 사유가 필요합니다.</li>' +
      '<li>등록되는 내용은 <b>제출 시점의 스냅샷</b>입니다 — 원본 메시지/산출물을 나중에 고치거나 지워도 등록된 지식은 바뀌지 않습니다. 바뀐 내용을 반영하려면 원본에서 다시 보내면 "갱신 요청"이 되고, 승인 시 기존 지식을 대체합니다.</li>' +
      '<li>admin이 직접 보낸 건과 아래 "지식 자료실"/"텍스트 직접 입력"은 결재 없이 바로 등록됩니다.</li>' +
      '</ul>'
    ) +
    filterBar +
    table(["ID", "제목", "출처", "제출자", "상태", "제출일", "처리", "동작"], rows.map(s => [
      s.id,
      esc(s.title) + (s.supersedes_id ? ' <span class="gate-badge gate-warn">갱신</span>' : ''),
      esc(s.source_label),
      esc(s.submitted_by_username || ("#" + s.submitted_by)),
      esc(label(s.status)),
      esc(fmtTime(s.created_at)),
      decisionCell(s),
      actionsFor(s),
    ]), { empty: _kbSubmissionFilter ? "이 상태의 지식 등록 요청이 없습니다 — 위에서 다른 상태(또는 \"전체\")를 골라 보세요." : "아직 지식 등록 요청이 없습니다 — 대화나 결과물에서 \"지식으로 등록\"을 누르면 여기로 옵니다." }) +
    '</section>';
}

// 지식 문서 공개 범위 선택(2026-11-25, P1-5) — manager는 "admin만"을 고르거나 그 상태를 바꿀 수 없다(서버도 막음).
function _kbVisibilitySelectHtml(d, teams) {
  const v = d.visibility || "all";
  const locked = ME.role !== "admin" && v === "admin";
  const opts = [["all", "전체"], ["manager", "manager 이상"]];
  if (ME.role === "admin" || v === "admin") opts.push(["admin", "admin만"]);
  (teams || []).forEach(t => opts.push(["team:" + t.id, "팀: " + t.name]));
  if (!opts.some(o => o[0] === v)) opts.push([v, v]);
  return '<select data-kb-visibility="' + d.id + '" aria-label="공개 범위"' + (locked ? " disabled" : "") + '>' +
    opts.map(o => '<option value="' + escAttr(o[0]) + '"' + (o[0] === v ? " selected" : "") + ">" + esc(o[1]) + "</option>").join("") +
    "</select>" + localOnlyToggleHtml("document", d);  // 로컬 모델 전용(2026-11-29)
}

// 온톨로지 확인(2026-12-21, 사용자 요청) — 상태 줄 문구 3가지(미설치/설치됐지만 0건/데이터 있음)를 갈라서
// "고장"과 "아직 비어 있음"을 헷갈리지 않게 한다.
function _ontologyStatusLine(s) {
  if (!s.available) return '⚠ 온톨로지 추출이 꺼져 있습니다 — 선택 설치가 필요합니다: <code>pip install "hair-platform[ontology]"</code>';
  if (!s.concept_count) return "아직 추출된 개념이 없습니다 — 새 문서를 올리면 자동으로 뽑힙니다.";
  return "개념 <b>" + s.concept_count + "</b>개 · 관계 <b>" + s.relation_count + "</b>개(문서 <b>" + s.document_count + "</b>건에서 추출)";
}
// 찾은 개념 하나의 지역 그래프(2026-12-29, "찾기 방법 이외의 시각화" 제안 3번) — "관련 개념(1단계)"이 텍스트
// 나열("A(포함한다) · B(적용받는다)")이라 많으면 한눈에 안 들어왔다. 찾은 개념을 가운데 두고 관련 개념을
// 둘레에 배치하는 작은 그래프로 바꾼다. 전체 그래프(`_ontologyGraphSvg`)와 같은 색·레이아웃 감각을 쓰되,
// 중심이 하나뿐이라 훨씬 단순하다(원형 배치 중심에 노드 하나만 고정).
function _ontologyEgoSvg(center, centerType, centerSnippet, related) {
  if (!related.length) return '<span class="muted">-</span>';
  const n = related.length, R = Math.max(54, n * 16), pad = 50;
  const cx = R + pad, cy = R + pad, size = (R + pad) * 2;
  const centerColor = _ONTOLOGY_TYPE_COLOR[centerType] || _ONTOLOGY_TYPE_COLOR["기타"];
  const sats = related.map((r, i) => {
    const angle = (2 * Math.PI * i) / n - Math.PI / 2;
    return { x: Math.round(cx + R * Math.cos(angle)), y: Math.round(cy + R * Math.sin(angle)) };
  });
  const edgesSvg = sats.map((p, i) =>
    '<line x1="' + cx + '" y1="' + cy + '" x2="' + p.x + '" y2="' + p.y + '" stroke="#ccc" stroke-width="1.5">' +
    "<title>" + esc(center) + " — " + esc(related[i].predicate) + " → " + esc(related[i].name) + "</title></line>"
  ).join("");
  // 근거 문장(2026-12-29, 사용자 요청 "온톨로지 내용이 좀 더 의미 있는 설명이 되도록")도 호버에 같이 보인다 —
  // 왜 이 개념이 나왔는지 바로 확인 가능.
  const nodesSvg = sats.map((p, i) => {
    const shortName = related[i].name.length > 9 ? related[i].name.slice(0, 8) + "…" : related[i].name;
    const tip = esc(related[i].name) + "(" + esc(related[i].predicate) + ")" + (related[i].snippet ? "\n" + esc(related[i].snippet) : "");
    return '<g><circle cx="' + p.x + '" cy="' + p.y + '" r="7" fill="#999" stroke="#fff" stroke-width="1.5">' +
      "<title>" + tip + "</title></circle>" +
      '<text x="' + p.x + '" y="' + (p.y + 18) + '" text-anchor="middle" font-size="10">' + esc(shortName) + "</text></g>";
  }).join("");
  const centerTip = esc(center) + (centerSnippet ? "\n" + esc(centerSnippet) : "");
  return '<svg width="' + size + '" height="' + size + '">' + edgesSvg +
    '<circle cx="' + cx + '" cy="' + cy + '" r="10" fill="' + centerColor + '" stroke="#fff" stroke-width="2"><title>' + centerTip + "</title></circle>" +
    '<text x="' + cx + '" y="' + (cy - 16) + '" text-anchor="middle" font-size="11" font-weight="bold">' + esc(center) + "</text>" +
    nodesSvg + "</svg>";
}
function _ontologySearchRowsHtml(results) {
  return table(["개념", "타입", "나온 문서", "관련 개념(1단계)"], results.map(r => [
    esc(r.name) + (r.snippet ? '<br><span class="muted" style="font-size:.85em">"' + esc(r.snippet) + '"</span>' : ""),
    esc(r.type),
    r.documents.length ? r.documents.map(esc).join(", ") : '<span class="muted">-</span>',
    r.related.length
      ? _ontologyEgoSvg(r.name, r.type, r.snippet, r.related) +
        '<details class="muted"><summary>글로 보기</summary>' + r.related.map(x => esc(x.name) + "(" + esc(x.predicate) + ")").join(" · ") + "</details>"
      : '<span class="muted">-</span>',
  ]), { empty: "일치하는 개념이 없습니다 — 띄어쓰기·철자를 확인해 보세요.", noFilter: true });
}

// 전체 그래프(2026-12-29, "찾기 방법 이외의 시각화" 제안 1번) — 이름을 몰라도 전체 구조를 한 번에 본다.
// §20 renderOrgChartTreeSvg와 같이 외부 그래프 라이브러리 없이 SVG로 직접 그린다. 조직도는 깊이 2인 트리라
// 좌표를 바로 계산했지만, 이건 트리가 아니라 그래프(순환 가능)라 원 둘레에 고르게 배치하는 원형 배치를
// 쓴다 — 물리 시뮬레이션 없이도 지금 규모(수십 개)에서 겹침 없이 안정적으로 그려진다.
const _ONTOLOGY_TYPE_COLOR = {
  "조직": "#3b7fc4", "사람": "#2f8a3e", "제품": "#8e5fd9", "프로세스": "#b8652f",
  "정책": "#c2538f", "시스템": "#2aa8a8", "기타": "#888",
};
function _ontologyGraphSvg(graph) {
  const nodes = graph.nodes;
  if (!nodes.length) return "";
  const n = nodes.length;
  const R = Math.max(110, Math.round(n * 9));  // 개념이 많을수록 원을 키워 이름표가 덜 겹치게
  const pad = 64;
  const cx = R + pad, cy = R + pad, size = (R + pad) * 2;
  const pos = nodes.map((node, i) => {
    const angle = (2 * Math.PI * i) / n - Math.PI / 2;
    return { x: Math.round(cx + R * Math.cos(angle)), y: Math.round(cy + R * Math.sin(angle)) };
  });
  const idx = {};
  nodes.forEach((node, i) => { idx[node.name] = i; });
  const maxDeg = Math.max(1, ...nodes.map(nd => nd.degree));
  const edgesSvg = graph.edges.map(e => {
    const a = pos[idx[e.source]], b = pos[idx[e.target]];
    if (!a || !b) return "";
    return '<line x1="' + a.x + '" y1="' + a.y + '" x2="' + b.x + '" y2="' + b.y + '" stroke="#ccc" stroke-width="1.5" ' +
      'data-source="' + escAttr(e.source) + '" data-target="' + escAttr(e.target) + '"><title>' +
      esc(e.source) + " — " + esc(e.predicate) + " → " + esc(e.target) + "</title></line>";
  }).join("");
  const nodesSvg = nodes.map((node, i) => {
    const p = pos[i], r = 5 + Math.round((node.degree / maxDeg) * 9);
    const color = _ONTOLOGY_TYPE_COLOR[node.type] || _ONTOLOGY_TYPE_COLOR["기타"];
    const shortName = node.name.length > 10 ? node.name.slice(0, 9) + "…" : node.name;
    return '<g class="ontology-node" data-node="' + escAttr(node.name) + '" tabindex="0">' +
      '<circle cx="' + p.x + '" cy="' + p.y + '" r="' + r + '" fill="' + color + '" stroke="#fff" stroke-width="1.5">' +
      "<title>" + esc(node.name) + "(" + esc(node.type) + ") — 연결 " + node.degree + "개" +
      (node.snippet ? "\n" + esc(node.snippet) : "") + "</title></circle>" +
      '<text x="' + p.x + '" y="' + (p.y + r + 12) + '" text-anchor="middle" font-size="10">' + esc(shortName) + "</text></g>";
  }).join("");
  const legend = Object.keys(_ONTOLOGY_TYPE_COLOR).filter(t => nodes.some(nd => nd.type === t)).map(t =>
    '<span class="u-mr-05"><span style="display:inline-block;width:0.8em;height:0.8em;border-radius:50%;' +
    "background:" + _ONTOLOGY_TYPE_COLOR[t] + ';vertical-align:middle;margin-right:0.25em"></span>' + esc(t) + "</span>"
  ).join(" ");
  return '<div class="muted u-mb-03">' + legend + "</div>" +
    '<svg class="u-maxw-full" width="' + size + '" height="' + size + '" id="ontology-graph-svg">' + edgesSvg + nodesSvg + "</svg>" +
    '<p class="muted">마우스를 올리면 그 개념과 바로 이어진 관계만 도드라집니다.' +
    (graph.truncated ? " 연결이 가장 많은 " + nodes.length + "개만 그렸습니다 — 나머지는 위 \"찾기\"로 확인하세요." : "") + "</p>";
}
// 노드에 마우스를 올리면 그 1단계 이웃만 진하게, 나머지는 흐리게 — 동적 opacity 조작이라 분리.
function _ontologyGraphBind(content, graph) {
  const svg = content.querySelector("#ontology-graph-svg");
  if (!svg) return;
  const adj = {};
  graph.nodes.forEach(nd => { adj[nd.name] = new Set(); });
  graph.edges.forEach(e => { adj[e.source]?.add(e.target); adj[e.target]?.add(e.source); });
  const nodeEls = [...svg.querySelectorAll(".ontology-node")];
  const lineEls = [...svg.querySelectorAll("line")];
  const focus = name => {
    const keep = adj[name] || new Set();
    nodeEls.forEach(g => { g.style.opacity = (g.dataset.node === name || keep.has(g.dataset.node)) ? "1" : "0.2"; });
    lineEls.forEach(l => {
      const on = l.dataset.source === name || l.dataset.target === name;
      l.style.opacity = on ? "1" : "0.08";
      l.setAttribute("stroke-width", on ? "2.5" : "1.5");
    });
  };
  const clear = () => {
    nodeEls.forEach(g => { g.style.opacity = "1"; });
    lineEls.forEach(l => { l.style.opacity = "1"; l.setAttribute("stroke-width", "1.5"); });
  };
  nodeEls.forEach(g => {
    g.addEventListener("mouseenter", () => focus(g.dataset.node));
    g.addEventListener("focus", () => focus(g.dataset.node));  // 키보드 접근(tabindex)
    g.addEventListener("mouseleave", clear);
    g.addEventListener("blur", clear);
  });
}

// 분포 막대(2026-12-21, 사용성 개선 "시각화를 적용시킬 방안") — §24 renderFairnessBarSvg와 같은 패턴을
// "항목별 건수 비교"로 일반화. 비율(0~1)이 아니라 건수라 막대 길이는 그 안의 최댓값 기준으로 스케일한다.
function _kbDistBarSvg(rows) {
  // 라벨을 막대 왼쪽 고정폭 칸에 끝맞춤하면 "openai/text-embedding-3-small"처럼 긴 모델명이 SVG 왼쪽
  // 바깥으로 잘려 보인다(실측 — 스크린샷에서 "openai/"가 통째로 안 보임). 라벨을 막대 "위"에 따로 한
  // 줄로 두면 길이에 영향을 받지 않는다.
  const chartW = 260, barH = 18, labelH = 16, rowBlock = labelH + barH + 10;
  const width = chartW + 90;
  const max = Math.max(1, ...rows.map(r => r.count));
  const total = rows.reduce((s, r) => s + r.count, 0);
  const height = rows.length * rowBlock;
  const palette = [ORG_CHART_COLOR.human, ORG_CHART_COLOR.agent, ORG_CHART_COLOR.team, ORG_CHART_COLOR.pipeline];
  const bars = rows.map((r, i) => {
    const yLabel = i * rowBlock + 11;
    const yBar = i * rowBlock + labelH;
    const w = r.count ? Math.max(2, Math.round((r.count / max) * chartW)) : 0;
    const pct = total ? Math.round((r.count / total) * 100) : 0;
    const color = palette[i % palette.length];
    return '<text x="0" y="' + yLabel + '" font-size="11" font-weight="bold">' + esc(r.label) + '</text>' +
      '<rect x="0" y="' + yBar + '" width="' + chartW + '" height="' + barH + '" rx="4" fill="#eee"/>' +
      '<rect x="0" y="' + yBar + '" width="' + w + '" height="' + barH + '" rx="4" fill="' + color + '"/>' +
      '<text x="' + (w + 6) + '" y="' + (yBar + barH / 2 + 4) + '" font-size="11" fill="#333">' + r.count + '건(' + pct + '%)</text>';
  }).join("");
  return '<svg class="u-maxw-full" width="' + width + '" height="' + height + '">' + bars + '</svg>';
}
// 차트를 못 읽는 경우를 위한 숫자 대체 표현(§22 renderGateRadarChart의 "숫자로 보기"와 같은 방식).
function _kbDistSection(title, rows) {
  if (!rows.length || !rows.some(r => r.count)) return '<h3>' + esc(title) + '</h3><p class="muted">데이터가 없습니다.</p>';
  return '<h3>' + esc(title) + '</h3>' + _kbDistBarSvg(rows) +
    '<details class="muted"><summary>숫자로 보기</summary><ul>' +
    rows.map(r => '<li>' + esc(r.label) + ": " + r.count + "건</li>").join("") + '</ul></details>';
}
// 온톨로지 분포 막대 전용(2026-12-29, 사용자 지적 — "프로세스 3건이 어떤 내용인지 표시 안 됨", "그래프
// 내용과 숫자로 보기 내용 동일(중복기능)") — `_kbDistSection()`의 "숫자로 보기"는 막대 옆 숫자를 글로 또
// 한 번 반복할 뿐이라 여기서는 의미가 없었다. 대신 버킷을 펼치면 실제 멤버(개념 이름·관계 양끝)를 보여줘
// "어떤 내용인지"에 바로 답한다.
function _ontologyTypeDistSection(rows) {
  if (!rows.length || !rows.some(r => r.count)) return "<h3>개념 — 타입별</h3><p class=\"muted\">데이터가 없습니다.</p>";
  return "<h3>개념 — 타입별</h3>" + _kbDistBarSvg(rows) + rows.filter(r => r.count).map(r =>
    '<details class="muted"><summary>' + esc(r.label) + " " + r.count + "건 — 어떤 개념인지 보기</summary><ul>" +
    r.items.map(n => "<li>" + esc(n) + "</li>").join("") +
    (r.truncated ? '<li class="muted">…더 있음 — 위 "이름으로 찾기"로 확인</li>' : "") + "</ul></details>"
  ).join("");
}
function _ontologyPredicateDistSection(rows) {
  if (!rows.length || !rows.some(r => r.count)) return "<h3>관계 — 종류별</h3><p class=\"muted\">데이터가 없습니다.</p>";
  return "<h3>관계 — 종류별</h3>" + _kbDistBarSvg(rows) + rows.filter(r => r.count).map(r =>
    '<details class="muted"><summary>' + esc(r.label) + " " + r.count + "건 — 어떤 관계인지 보기</summary><ul>" +
    r.items.map(e => "<li>" + esc(e.source) + " — " + esc(r.label) + " → " + esc(e.target) + "</li>").join("") +
    (r.truncated ? '<li class="muted">…더 있음 — 위 "이름으로 찾기"로 확인</li>' : "") + "</ul></details>"
  ).join("");
}

async function renderKnowledgeBase(content) {
  const [embeddingConfig, knowledgeDocs, chunkStats, chunkPage, graphStats, relationships, knowledgeSubmissions, kbTeams, ontologyStatus, ontologyGraph, ontologyDist] = await Promise.all([
    api("GET", "/api/embedding-config"),
    api("GET", "/api/documents"),
    api("GET", "/api/knowledge-chunks/stats"),
    api("GET", qs("/api/knowledge-chunks", { limit: _KB_CHUNK_LIMIT, offset: _kbChunkOffset })),
    api("GET", "/api/graph/stats"),
    api("GET", "/api/graph/relationships"),
    api("GET", "/api/knowledge-submissions"),
    api("GET", "/api/teams").catch(() => []),  // 공개 범위 "팀" 선택지(2026-11-25, P1-5)
    api("GET", "/api/ontology/status"),  // 온톨로지 확인(2026-12-21, 사용자 요청) — SPARQL COUNT만, LLM 호출 없음
    api("GET", "/api/ontology/graph").catch(() => ({ nodes: [], edges: [], truncated: false })),  // 전체 그래프(2026-12-29, "찾기 이외의 시각화" 제안 1번)
    api("GET", "/api/ontology/distribution").catch(() => ({ types: [], predicates: [] })),  // 분포 막대(2026-12-29, 제안 2번)
  ]);

  const modelBreakdown = chunkStats.by_model.length
    ? chunkStats.by_model.map(m => esc(m.embedding_provider) + "/" + esc(m.embedding_model) + ": " + m.count + "건").join(", ")
    : "없음";
  const chunkRows = chunkPage.items.map(c => [
    c.source_document_filename ? ("문서: " + esc(c.source_document_filename))
      : (c.source_agent_role_name ? ("에이전트: " + esc(c.source_agent_role_name)) : "기타"),
    esc(c.text.length > 80 ? c.text.slice(0, 80) + "…" : c.text),
    String(c.text.length),
    esc(c.embedding_provider) + "/" + esc(c.embedding_model),
    esc(fmtTime(c.created_at)),
    ME.role === "admin"
      ? '<button class="small danger" data-delete-chunk="' + c.id + '">삭제</button>'
      : '<span class="muted">-</span>',
  ]);
  const pageStart = chunkPage.total ? _kbChunkOffset + 1 : 0;
  const pageEnd = Math.min(_kbChunkOffset + _KB_CHUNK_LIMIT, chunkPage.total);

  // 지식 분포(2026-12-21, 사용성 개선) — 이미 받아온 chunkStats·knowledgeDocs를 그대로 집계한다(새 API 없음).
  const modelDistRows = chunkStats.by_model.map(m => ({ label: m.embedding_provider + "/" + m.embedding_model, count: m.count }));
  const sourceDistRows = [
    { label: "에이전트 산출물", count: chunkStats.by_source.agent_output },
    { label: "업로드/직접입력", count: chunkStats.by_source.uploaded_document },
    { label: "기타", count: chunkStats.by_source.other },
  ];
  const _kbVisBucket = v => v === "all" || !v ? "전체" : v === "manager" ? "manager 이상" : v === "admin" ? "admin만" : "팀 지정";
  const visCounts = {};
  knowledgeDocs.forEach(d => { const l = _kbVisBucket(d.visibility); visCounts[l] = (visCounts[l] || 0) + 1; });
  const visDistRows = Object.entries(visCounts).map(([label, count]) => ({ label, count }));
  const tierCounts = {};
  knowledgeDocs.forEach(d => { const l = (d.tier && d.tier.tier_label) || "단기"; tierCounts[l] = (tierCounts[l] || 0) + 1; });
  const tierDistRows = Object.entries(tierCounts).map(([label, count]) => ({ label, count }));

  content.innerHTML =
    _knowledgeSubmissionsSection(knowledgeSubmissions) +
    // 사용자 요청(2026-12-21, "모든 모델 설정을 한곳에서") — 임베딩·RAG 검색 설정 폼 자체는 "모델 설정"
    // 묶음의 "임베딩·RAG 설정" 탭으로 옮겼다(모델 목록·모델 추천·최적화와 나란히, 32-embedding-config.js).
    // 여기는 지금 값 요약 + 바로가기만 남긴다.
    '<section class="card"><h2>임베딩 모델 설정(VectorDB 검색용)</h2>' +
    '<p>' + (embeddingConfig.is_explicit ? '<b>설정됨</b>' : '<span class="muted">자동판별 중(아직 명시적으로 설정 안 함)</span>') +
    ' — provider: <b>' + esc(embeddingConfig.provider) + '</b>, 모델: <b>' + esc(embeddingConfig.model) + '</b>' +
    ' <button type="button" class="small" data-go="embeddingconfig">모델 설정에서 바꾸기</button></p>' +
    "</section>" +
    // 사용자 요청(2026-10-26, "대화창 및 에이전트로 구성된 업무에서
    // 외부 자료(마크다운, pdf, html)를 입력받을 수 있도록") — 역시
    // 코드는 그대로, 위치만 이동.
    '<section class="card" data-section-group="manage"><h2>지식 자료실(RAG 참고 자료 — 파일 업로드)</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>여기 올린 자료는 대화와 무관하게 전체 시스템에서 공유됩니다 — "내부지식검색" 스킬을 가진 모든 에이전트가 검색할 수 있습니다(대화창·AI 에이전트 관리에서 올린 파일도 똑같은 곳에 쌓입니다).</li>' +
      '<li>지원 형식: .md / .markdown / .txt / .html / .htm / .pdf / .csv / .xlsx / .docx (각 최대 10MB) / .pptx(최대 25MB). 엑셀은 시트당 5,000행까지만 읽습니다(초과분은 "생략" 표시).</li>' +
      '<li>문서마다 <b>검토 주기</b>(기본 180일)가 있습니다. 기한이 지나면 책임자의 인박스에 알림이 가고, AI는 그 문서를 근거로 쓸 때 "검토 기한 지남"을 함께 밝힙니다. 내용이 지금도 맞으면 목록의 <b>검토함</b>을 누르세요.</li>' +
      '</ul>'
    ) +
    // 직접 등록(업로드·텍스트 입력·삭제)은 admin 전용(2026-11-20 개편) —
    // manager는 조회만 하고, 지식은 "지식베이스로 보내기"(결재)로 넣는다.
    (ME.role === "admin"
      ? '<form class="inline" id="kd-upload-form">' +
        '<input type="file" id="kd-file-input" aria-label="올릴 문서 파일" accept=".md,.markdown,.txt,.html,.htm,.pdf,.csv,.xlsx,.docx,.pptx" required>' +
        '<button type="submit" class="small primary">업로드·색인</button>' +
        '</form>'
      : '<p class="muted">자료 직접 등록·삭제는 admin만 할 수 있습니다 — 지식을 추가하려면 대화 메시지나 승인된 산출물에서 "지식베이스로 보내기"를 쓰세요(admin 결재 후 등록).</p>') +
    '<p class="muted">🔒 <b>공개 범위</b> — 그 문서를 검색 근거로 쓸 수 있는 사람(요청한 사람 기준)입니다. 기본은 전체 공개이고, admin은 늘 전부 봅니다. "admin만"은 admin만 정할 수 있습니다.</p>' +
    table(["파일명", "출처", "업로더", "글자수", "조각수", "업로드일", "공개 범위", "검토", "티어", "동작"], knowledgeDocs.map(d => [
      esc(d.filename),
      (d.source_type === "submission"
        ? "결재 등록(요청 #" + esc(d.submission_id) + ")"
        : "직접 등록") + _kbSourceRefHtml(d),
      esc(d.uploaded_by_username),
      String(d.char_count),
      String(d.chunk_count),
      esc(fmtTime(d.created_at)),
      _kbVisibilitySelectHtml(d, kbTeams),
      _kbReviewCellHtml(d),
      _kbTierCellHtml(d),
      ME.role === "admin"
        ? '<button class="small danger" data-delete-document="' + d.id + '">삭제</button>'
        : '<span class="muted">-</span>',
    ]), { empty: "올린 문서가 없습니다 — 위 <b>업로드·색인</b>으로 문서를 올리면 AI 에이전트가 일할 때 근거로 찾아 씁니다." }) +
    (knowledgeDocs.length ? "" : '<p class="muted">아직 올린 자료가 없습니다.</p>') +
    "</section>" +
    // 신규 — 파일 없이 텍스트를 바로 붙여넣어 색인(admin 전용, 위와 같은 이유).
    (ME.role === "admin"
      ? '<section class="card" data-section-group="manage"><h2>텍스트 직접 입력</h2>' +
        '<p class="muted">파일을 만들기 번거로운 짧은 메모·정책 요약 등을 그대로 붙여넣어 색인합니다. 파일 업로드와 같은 전역 VectorDB에 들어갑니다.</p>' +
        '<form id="kb-text-form">' +
        '<input id="kb-text-label" placeholder="라벨(예: 2026 휴가 정책 요약 — 비우면 &quot;직접 입력&quot;)" style="width:100%;box-sizing:border-box;margin-bottom:0.4rem">' +
        '<textarea class="u-full" id="kb-text-body" placeholder="색인할 텍스트를 붙여넣으세요" rows="4" required></textarea>' +
        '<button type="submit" class="u-mt-04 small primary">저장·색인</button>' +
        '</form>' +
        "</section>"
      : "") +
    // 신규 — 낱개 조각 조회/삭제 + 통계.
    '<section class="card" data-section-group="manage"><h2>저장된 지식 조각(Chunk)</h2>' +
    '<p class="muted">전체 ' + chunkStats.total_chunks + '개 조각 · ' + chunkStats.total_characters + '자 · 모델별 ' + modelBreakdown + ' · 검색 엔진 ' + esc(chunkStats.vector_backend || 'sqlite') + (chunkStats.vector_backend === 'chroma' ? '(벡터 DB)' : '(전체 비교)') + '</p>' +
    '<p class="muted">출처 — 에이전트 산출물: ' + chunkStats.by_source.agent_output + '건, 업로드/직접입력: ' + chunkStats.by_source.uploaded_document + '건, 기타: ' + chunkStats.by_source.other + '건</p>' +
    table(["출처", "내용(미리보기)", "글자수", "모델", "생성일", "동작"], chunkRows, { empty: "검색할 조각이 없습니다 — 문서를 올리거나 지식 등록이 승인되면 자동으로 잘게 나뉘어 여기에 보입니다." }) +
    (chunkRows.length ? "" : '<p class="muted">저장된 조각이 없습니다.</p>') +
    '<div class="inline">' +
    '<button type="button" class="small" id="kb-chunks-prev"' + (_kbChunkOffset <= 0 ? " disabled" : "") + '>이전</button>' +
    '<span class="muted">' + pageStart + '–' + pageEnd + ' / ' + chunkPage.total + '</span>' +
    '<button type="button" class="small" id="kb-chunks-next"' + (_kbChunkOffset + _KB_CHUNK_LIMIT >= chunkPage.total ? " disabled" : "") + '>다음</button>' +
    '</div>' +
    "</section>" +
    // kb-metrics·kb-retention은 구역 탭이 통째로 숨길 수 있어야 하므로(2026-12-21) "저장된 지식 조각" 카드
    // 안이 아니라 content의 최상위 형제로 뺀다 — sectionTabs()는 root의 직계 자식 단위로만 구역을 나눈다.
    '<div id="kb-metrics" data-section-group="insights"></div>' +
    // 지식 분포(2026-12-21, 사용성 개선) — §24(공정성 막대)와 같은 패턴. 모델·출처는 조각(Chunk) 기준,
    // 공개 범위·티어는 문서 기준이라 라벨로 구분해 한 카드에 네 개를 나란히 둔다.
    '<section class="card" data-section-group="insights"><h2>지식 분포</h2>' +
    helpBox('<ul class="muted help-list"><li>지금 쌓인 지식이 모델·출처·공개 범위·티어별로 어떻게 나뉘어 있는지 한눈에 봅니다 — 전부 읽기 전용입니다.</li></ul>') +
    _kbDistSection("저장된 조각 — 모델별", modelDistRows) +
    _kbDistSection("저장된 조각 — 출처별", sourceDistRows) +
    _kbDistSection("문서 — 공개 범위별", visDistRows) +
    _kbDistSection("문서 — 티어별", tierDistRows) +
    "</section>" +
    '<div id="kb-retention" data-section-group="manage"></div>' +
    // 신규 — GraphDB는 별도 저장소가 없어 조회+통계만 제공.
    '<section class="card" data-section-group="graph"><h2>GraphDB 관계 조회</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>GraphDB는 별도 저장소가 없습니다 — "사람 인력 관리"(상사 지정)·"결재"(배정 승인) 데이터를 관계로 읽어 보여주는 것뿐이라, 여기서 입력/삭제할 대상이 없습니다.</li>' +
      '<li>관계 자체를 바꾸려면 "사람 인력 관리"에서 상사를 지정하거나, 배정을 승인/반려하세요.</li>' +
      '</ul>'
    ) +
    '<p class="muted">상사가 지정된 사용자 ' + graphStats.users_with_manager_count + '명 · 직속 관리자 ' + graphStats.distinct_managers_count + '명 · 확정된 배정 ' + graphStats.confirmed_assignments_count + '건</p>' +
    // 사용자 요청(2026-11-03, "요청자ID, 리소스, Task ID만으로는 관계를
    // 파악하기 어려워... 가독성 높고 의미있는 정보전달이 되기 위한
    // 노출 항목을 제안해줘" → "그렇게 수정해줘") — 원시 ID 대신
    // 사람이 읽을 이름/상태로 바꾼다. Task ID는 업무명 옆 괄호로
    // 축소 표기(별도 컬럼으로 안 둠 — 매니저가 "몇 번"보다 "뭘 하는
    // 업무인지"를 먼저 읽는 게 자연스러움).
    table(["요청자", "업무명", "배정된 리소스", "업무 상태"], relationships.map(r => [
      esc(r.requested_by_username) + " (user#" + r.requested_by + ")",
      esc(r.role_name) + " (#" + r.task_id + ")",
      esc(LABELS[r.resource_type] || r.resource_type) + ": " + esc(r.resource_name || (r.resource_type + " #" + r.resource_id)),
      esc(LABELS[r.task_status] || r.task_status),
    ]), { empty: "업무 배정 관계가 아직 없습니다 — 할 일에 사람이나 AI 에이전트가 확정 배정되면 생깁니다." }) +
    (relationships.length ? "" : '<p class="muted">확정된 배정 관계가 없습니다.</p>') +
    "</section>" +
    // 온톨로지 확인(2026-12-21, 사용자 요청) — 문서에서 자동으로 뽑힌 개념·관계는 지금까지 API도 화면도
    // 없어 "되고 있나?"를 확인할 방법이 없었다. GraphDB 카드 바로 옆에 — 둘 다 "그래프형 지식, 읽기 전용".
    '<section class="card" data-section-group="graph"><h2>온톨로지(지식 그래프)</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li><b>개념</b>이란 — 문서 안에서 AI가 고른 핵심 명사입니다. 조직·사람·제품·프로세스·정책·시스템·기타, 7가지 중 하나로 분류됩니다.</li>' +
      '<li><b>관계</b>란 — "A — 포함한다 → B"처럼 개념 둘을 잇는 (주어-동사-목적어) 묶음입니다. 동사(관계말)는 정해진 목록이 아니라 AI가 문맥에서 그때그때 고른 표현이라, 같은 뜻이어도 문서마다 다르게 적힐 수 있습니다.</li>' +
      '<li>문서를 등록할 때 AI가 <b>한 번</b> 읽고 뽑습니다(문서가 길면 앞부분만 분석 — 비용·안정성 때문) — 문서당 개념·관계 각각 최대 30개까지만 저장됩니다.</li>' +
      '<li>원문에 글자 그대로 없는 이름은 자동으로 걸러지므로(근거 없는 개념 방지), 뽑힌 개념은 모두 원문에서 확인할 수 있습니다 — 그래프·검색 결과에 뜨는 짧은 인용이 그 근거입니다.</li>' +
      '<li>검색 순위를 살짝 올리는 보조 신호로만 쓰이고, 검색 결과를 걸러내지는 않습니다.</li>' +
      '<li>같은 대상이라도 표현이 다르면(예: "HAIR-Platform" vs "본 시스템") 서로 다른 개념으로 남습니다 — 비슷한 이름이 여러 개 보이면 이 때문입니다.</li>' +
      '<li>여기서는 보기만 합니다 — 내용을 바꾸려면 원본 문서를 고치고 다시 등록하세요.</li>' +
      '</ul>'
    ) +
    '<p class="muted">' + _ontologyStatusLine(ontologyStatus) + '</p>' +
    (ontologyStatus.available
      ? (ontologyGraph.nodes.length ? "<h3>전체 그래프</h3>" + _ontologyGraphSvg(ontologyGraph) : "") +
        _ontologyTypeDistSection(ontologyDist.types) +
        _ontologyPredicateDistSection(ontologyDist.predicates) +
        '<h3>이름으로 찾기</h3>' +
        '<form class="inline" id="ontology-search-form">' +
        '<input id="ontology-search-q" placeholder="개념 이름으로 찾기(예: 2026 휴가 정책)" aria-label="개념 이름으로 찾기" style="flex:1;min-width:220px">' +
        '<button type="submit" class="small primary">찾기</button>' +
        '</form>' +
        '<div id="ontology-search-results"></div>'
      : "") +
    "</section>";

  // 구역 탭(2026-12-21, 사용성 개선) — 등록·자료 관리 / 지표·시각화 / 그래프형 지식. 임베딩 모델 설정 요약은
  // 탭 밖에(위에) 둔다 — 어느 구역을 보든 "지금 뭘로 검색하는지"가 늘 보이는 게 맞다.
  sectionTabs(content, "knowledgebase", [
    { key: "manage", label: "등록·자료 관리", heads: [] },
    { key: "insights", label: "지표·시각화", heads: [] },
    { key: "graph", label: "그래프형 지식", heads: [] },
  ]);

  content.querySelectorAll("[data-go]").forEach(btn => { btn.onclick = () => selectTab(btn.dataset.go); });
  _ontologyGraphBind(content, ontologyGraph);

  document.getElementById("ontology-search-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const q = document.getElementById("ontology-search-q").value.trim();
    const box = document.getElementById("ontology-search-results");
    // 빈 입력 그대로 보내면 `qs()`가 빈 문자열을 지워 `q` 자체가 안 붙고, 서버가 필수 파라미터 누락(422)을
    // 그대로 돌려줘 화면에 생 JSON 오류가 떴다(2026-12-29, 사용자 제보) — 보내기 전에 막는다.
    if (!q) { box.innerHTML = '<p class="muted">찾을 개념 이름을 입력해 주세요.</p>'; return; }
    box.innerHTML = '<p class="muted">찾는 중…</p>';
    try {
      const results = await api("GET", qs("/api/ontology/search", { q }));
      box.innerHTML = _ontologySearchRowsHtml(results);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  _kbLoadRetention();
  _kbLoadMetrics();
  document.getElementById("kd-upload-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fileInput = document.getElementById("kd-file-input");
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    const formData = new FormData();
    formData.append("file", file);
    try {
      const result = await apiUpload("/api/documents", formData);
      showMsg("global-msg", result.filename + " 업로드 완료(" + result.char_count + "자, " + result.chunk_count + "개 조각으로 색인됨).", "ok");
      _kbChunkOffset = 0;
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  content.querySelectorAll("[data-kb-visibility]").forEach(sel => {
    sel.onchange = async () => {
      try {
        await api("PATCH", "/api/documents/" + sel.dataset.kbVisibility + "/visibility", { visibility: sel.value });
        showMsg("global-msg", "공개 범위를 바꿨습니다.", "ok");
      } catch (e) { showMsg("global-msg", e.message, "error"); refresh(); }
    };
  });
  content.querySelectorAll("[data-delete-document]").forEach(btn => {
    btn.addEventListener("click", async () => {
      if (!(await confirmModal("이 자료를 삭제합니다(색인된 조각도 함께 지워집니다). 계속할까요?"))) return;
      try {
        await api("DELETE", "/api/documents/" + btn.getAttribute("data-delete-document"));
        showMsg("global-msg", "삭제했습니다.", "ok");
        _kbChunkOffset = 0;
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  });

  // 지식 등록 요청(2026-11-20) — 상태 필터/회수/재시도/결재 화면 이동.
  content.querySelectorAll("[data-kb-sub-filter]").forEach(btn => {
    btn.addEventListener("click", () => {
      _kbSubmissionFilter = btn.dataset.kbSubFilter;
      refresh();
    });
  });
  content.querySelectorAll("[data-goto-approvals]").forEach(btn => {
    btn.addEventListener("click", () => selectTab("approvals"));
  });
  content.querySelectorAll("[data-kb-sub-withdraw]").forEach(btn => {
    btn.addEventListener("click", async () => {
      if (!(await confirmModal("이 지식 등록 요청을 회수합니다. 계속할까요?"))) return;
      try {
        await api("POST", "/api/knowledge-submissions/" + btn.dataset.kbSubWithdraw + "/withdraw");
        showMsg("global-msg", "회수했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  });
  content.querySelectorAll("[data-kb-sub-retry]").forEach(btn => {
    btn.addEventListener("click", async () => {
      try {
        await withBusy(btn, "재시도 중…", () =>
          api("POST", "/api/knowledge-submissions/" + btn.dataset.kbSubRetry + "/retry"));
        showMsg("global-msg", "다시 등록을 시작했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  });

  document.getElementById("kb-text-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const text = document.getElementById("kb-text-body").value;
    const label = document.getElementById("kb-text-label").value;
    try {
      const result = await api("POST", "/api/documents/text", label ? { text, label } : { text });
      showMsg("global-msg", "저장 완료(" + result.char_count + "자, " + result.chunk_count + "개 조각으로 색인됨).", "ok");
      _kbChunkOffset = 0;
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  content.querySelectorAll("[data-delete-chunk]").forEach(btn => {
    btn.addEventListener("click", async () => {
      if (!(await confirmModal("이 조각을 삭제합니다. 계속할까요?"))) return;
      try {
        await api("DELETE", "/api/knowledge-chunks/" + btn.getAttribute("data-delete-chunk"));
        showMsg("global-msg", "삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  });

  const prevBtn = document.getElementById("kb-chunks-prev");
  if (prevBtn) prevBtn.addEventListener("click", () => {
    _kbChunkOffset = Math.max(0, _kbChunkOffset - _KB_CHUNK_LIMIT);
    refresh();
  });
  const nextBtn = document.getElementById("kb-chunks-next");
  if (nextBtn) nextBtn.addEventListener("click", () => {
    _kbChunkOffset += _KB_CHUNK_LIMIT;
    refresh();
  });
}



// 지식 검토 주기(2026-12-01, AI Native Phase O — `knowledge_freshness.py`) — 지난 규정·가격표가 언제까지나 근거로 쓰이지 않게.
const _KB_REVIEW_DAYS = [[30, "30일"], [90, "90일"], [180, "180일"], [365, "1년"], [0, "검토 안 함"]];
function _kbReviewCellHtml(d) {
  const r = d.review || {};
  const state = !r.every_days ? '<span class="muted">검토 안 함</span>'
    : r.stale ? '<span class="gate-badge gate-warn">⚠️ 검토 필요</span> <span class="muted">마지막 ' + esc(r.last_reviewed || "") + "</span>"
    : '<span class="muted">다음 ' + esc(r.due_on || "") + "</span>";
  return '<div class="kb-review">' + state +
    (r.every_days ? ' <button class="small" data-kb-reviewed="' + d.id + '">검토함</button>' : "") +
    ' <select data-kb-review-cycle="' + d.id + '" aria-label="' + escAttr(d.filename + " — 검토 주기") + '">' +
    _KB_REVIEW_DAYS.map(([v, l]) => '<option value="' + v + '"' + (v === r.every_days ? " selected" : "") + ">" + l + "</option>").join("") +
    "</select></div>";
}
// 원문 출처·검증자(2026-12-17, 운영 표준 KNW-01) — 지식 항목마다 어디서 왔고 누가 마지막으로 맞다고 확인했는지.
function _kbSourceRefHtml(d) {
  const ref = d.source_ref ? '<div class="muted">원문: ' + esc(d.source_ref) + "</div>" : "";
  const who = d.last_verified_by_username ? '<div class="muted">마지막 검증: ' + esc(d.last_verified_by_username) + "</div>" : "";
  return ref + who + ' <button class="small" data-kb-source="' + d.id + '" data-current="' + escAttr(d.source_ref || "") + '">원문 출처</button>' +
    (d.source_ref ? ' <button class="small" data-kb-source-clear="' + d.id + '">출처 지우기</button>' : "");
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-kb-source-clear]");
  if (!b) return;
  try {
    await api("PUT", "/api/documents/" + b.dataset.kbSourceClear + "/source", { source_ref: "" });
    showMsg("global-msg", "원문 출처를 지웠습니다.", "ok");
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-kb-source]");
  if (!b) return;
  const v = await textInputModal({ title: "원문 출처", label: "URL·문서 번호·담당 부서", value: b.dataset.current || "", okText: "저장", rows: 2 });
  if (v === null) return;  // 취소 — 지우기는 옆의 "출처 지우기"
  try {
    await api("PUT", "/api/documents/" + b.dataset.kbSource + "/source", { source_ref: v });
    showMsg("global-msg", "원문 출처를 저장했습니다.", "ok");
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});

// 지식 네 지표(2026-12-17, 운영 표준 KNW-04)
// 사용자 요청(2026-12-21, "시각화를 적용시킬 방안") — 3열 표 대신 매니저 현황판(22-manager-dashboard.js)과
// 같은 지표 타일(.dashboard-grid·.u-big-num)로. 값이 커서 한눈에 들어오고, 근거는 타일 아래 보조 설명으로.
function _kbMetricTile(label, value, reason) {
  return '<div class="card"><h3>' + esc(label) + '</h3><p class="u-big-num">' + esc(value) + '</p><p class="muted">' + reason + '</p></div>';
}
async function _kbLoadMetrics() {
  const box = document.getElementById("kb-metrics");
  if (!box) return;
  const m = await api("GET", "/api/knowledge-metrics").catch(() => null);
  if (!m) return;
  const pct = v => v === null || v === undefined ? "—" : Math.round(v * 100) + "%";
  box.innerHTML = '<section class="card"><h2>지식 지표(최근 ' + m.days + "일)</h2>" +
    '<div class="dashboard-grid">' +
    _kbMetricTile("반복률", pct(m.repeat.rate), "비슷한 요청이 3건 이상 모인 묶음 " + m.repeat.repeated + " / 첫 요청 " + m.repeat.requests + "건 — 높으면 지식이 그 답을 담지 못한 것") +
    _kbMetricTile("인용 정확도", pct(m.citation.rate), "근거로 확인된 인용·숫자 " + m.citation.supported + " / " + m.citation.checked + "건") +
    _kbMetricTile("만료 지식 비율", pct(m.expiry.rate), "검토 기한 지난 문서 " + m.expiry.stale + " / " + m.expiry.documents + "건") +
    _kbMetricTile("인수인계 리드타임", m.handover.median_days === null ? "—" : m.handover.median_days + "일", "떠난 사람의 지식 재검토 완료 " + m.handover.done + "건 · 남음 " + m.handover.pending + "건") +
    "</div></section>";
}

// 티어별 보존기한(2026-12-17, 운영 표준 KNW-06) — 단기·중기는 기한이 지나면 만료(삭제), 장기는 재검토 요청.
async function _kbLoadRetention() {
  const box = document.getElementById("kb-retention");
  if (!box) return;
  const p = await api("GET", "/api/knowledge-retention").catch(() => null);
  if (!p) return;
  const admin = ME.role === "admin";
  const field = (t, l) => '<label>' + l + ' <input type="number" min="7" max="7300" class="u-w-6" data-kb-ret="' + t + '" value="' +
    (p.days[t] == null ? "" : p.days[t]) + '"' + (admin ? "" : " disabled") + '> 일</label> ';
  box.innerHTML = '<section class="card"><h2>티어별 보존기한·퇴사자 지식</h2><p class="muted">단기·중기 지식은 그 티어에 머문 지 기한이 지나면 지식 조각까지 지웁니다(서버를 켤 때 정리). ' +
    '장기 지식은 지우지 않고 책임자에게 재검토를 요청합니다. 비우면 그 티어는 기한 없음. 기한을 정하려면 사업장 법역의 보존 기준(개인정보 보존기간 등)을 확인한 내용을 함께 적어야 합니다.</p>' +
    field("short", "단기") + field("medium", "중기") + field("long", "장기") +
    '<textarea class="u-full" id="kb-ret-note" rows="2" placeholder="확인한 법역 기준(예: 국내 개인정보보호법 — 목적 달성 후 지체 없이 파기, 사내 문서관리 규정 5년)"' + (admin ? "" : " disabled") + ">" + esc(p.jurisdiction_note || "") + "</textarea>" +
    // 제출자가 떠났을 때 그 사람이 남긴 지식(2026-12-17, 운영 표준 KNW-07)
    '<label>떠난 사람이 남긴 지식 <select id="kb-ret-leaver"' + (admin ? "" : " disabled") + ">" +
    [["review", "재검토 요청(책임자를 비우고 검토 대상으로)"], ["keep", "그대로 유지"], ["delete", "삭제"]].map(([v, l]) =>
      '<option value="' + v + '"' + (v === p.leaver_policy ? " selected" : "") + ">" + l + "</option>").join("") + "</select></label> " +
    (admin ? '<button class="small primary" id="kb-ret-save">저장</button>' : "") +
    (p.due.length ? '<p class="muted">기한이 지난 문서 ' + p.due.length + "건: " + p.due.slice(0, 10).map(d => esc(d.filename) + "(" + (d.action === "expire" ? "만료 예정" : "재검토") + ")").join(", ") + "</p>" : "") +
    "</section>";
  const save = document.getElementById("kb-ret-save");
  if (save) save.addEventListener("click", async () => {
    const days = {};
    box.querySelectorAll("[data-kb-ret]").forEach(i => { days[i.dataset.kbRet] = i.value === "" ? null : Number(i.value); });
    try {
      await api("PUT", "/api/knowledge-retention", { days, jurisdiction_note: document.getElementById("kb-ret-note").value,
        leaver_policy: document.getElementById("kb-ret-leaver").value });
      showMsg("global-msg", "보존기한을 저장했습니다.", "ok");
      _kbLoadRetention();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-kb-reviewed]");
  if (!b) return;
  try {
    await api("POST", "/api/documents/" + b.dataset.kbReviewed + "/review");
    showMsg("global-msg", "검토했습니다 — 다음 검토 기한이 새로 시작됩니다.", "ok");
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});
document.addEventListener("change", async ev => {
  const sel = ev.target.closest && ev.target.closest("[data-kb-review-cycle]");
  if (!sel) return;
  try {
    await api("PUT", "/api/documents/" + sel.dataset.kbReviewCycle + "/review-cycle", { days: Number(sel.value) });
    showMsg("global-msg", "검토 주기를 바꿨습니다.", "ok");
    refresh();
  } catch (e) { showMsg("global-msg", e.message, "error"); }
});

// 지식 3단 티어(1.3)·장기 승급 2인 확인(3.3, 2026-12-16) — `knowledge_freshness.py`.
const _KB_NEXT_TIER_LABEL = { medium: "중기", long: "장기" };
function _kbTierCellHtml(d) {
  const t = d.tier || {};
  const due = t.promotion_due ? ' <span class="gate-badge gate-warn">승급 검토(' + esc(t.due_on || "") + ")</span>" : "";
  // 1인·2인 조직 재확인 예외(2026-12-28) — 확인할 다른 admin·manager가 없어 본인이 시간을 두고 다시 확인하는 중.
  const sr = t.self_recheck;
  const pending = !t.pending_confirm_by ? "" :
    (sr && sr.ready_at ? ' <span class="muted">' + (sr.ready ? "본인 재확인 가능" : "본인 재확인 " + esc(sr.ready_at) + "(UTC) 이후") + "</span>"
      : ' <span class="muted">확인 1/2</span>');
  const btnLabel = !t.pending_confirm_by ? _KB_NEXT_TIER_LABEL[t.next_tier] + "로 승급"
    : (sr && sr.ready_at && sr.ready ? "재확인하고 승급" : "2번째 확인");
  const btn = t.next_tier ? ' <button class="small" data-kb-promote-tier="' + d.id + '">' + btnLabel + "</button>" : "";
  return '<div class="kb-tier">' + esc(t.tier_label || "단기") + due + pending + btn + "</div>";
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-kb-promote-tier]");
  if (!b) return;
  const docId = b.dataset.kbPromoteTier;
  try {
    const r = await api("POST", "/api/documents/" + docId + "/promote-tier");
    showMsg("global-msg", r.confirmed ? "확인했습니다 — 다른 사람이 한 번 더 확인해야 장기로 올라갑니다." : "티어를 승급했습니다.", "ok");
    refresh();
  } catch (e) {
    const msg = String(e.message || "");
    if (msg.startsWith("self_recheck_reason_required")) {
      const hours = msg.split(":")[1] || "24";
      const reason = await textInputModal({
        title: "확인할 다른 담당자가 없습니다",
        label: "혼자 승급을 진행하는 이유 (" + hours + "시간 뒤 본인이 근거를 다시 읽고 확인해야 승급됩니다)",
        okText: "재확인 요청", rows: 3,
      });
      if (reason == null) return;
      try {
        const r2 = await api("POST", "/api/documents/" + docId + "/promote-tier", { reason });
        showMsg("global-msg", r2.needs === "self_recheck" ? hours + "시간 뒤 본인이 다시 확인하면 승급됩니다." : "티어를 승급했습니다.", "ok");
        refresh();
      } catch (e2) { showMsg("global-msg", e2.message, "error"); }
      return;
    }
    if (msg.startsWith("self_recheck_not_ready")) {
      showMsg("global-msg", "아직 재확인할 수 없습니다 — " + msg.split(":").slice(1).join(":") + "(UTC) 이후 다시 시도하세요.", "error");
      return;
    }
    showMsg("global-msg", msg, "error");
  }
});
