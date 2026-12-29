/* global GATE_SHORT_NAMES, ME, _fmtTokens, api, confirmModal, esc, escAttr, fetchModelsByProvider, fmtTime */
/* global helpBox, label, refresh, selectTab, showMsg, table */
/* exported _initGateRadarChart, _pmCost, _pmDur, _pmPct, _pmTemplateId, _pmTile, renderAiAdoption, renderDashboard */
/* exported renderGateRadarChart, renderGoals, renderProcessMetrics */
/* ---------- 매니저 대시보드(Phase 5, 사용자 요청 2026-09-28) ---------- */

// 사용자 요청(2026-10-21, "Layer 3 — 데이터 시각화 정리") — 손수
// 좌표를 계산하던 SVG를 이미 로드된 Chart.js(CDN)로 교체한다.
// `renderGateRadarChart()`는 canvas 자리만 반환하고(HTML 문자열
// 조립 시점엔 아직 DOM에 안 붙어 있어 Chart.js를 바로 못 그린다),
// 실제 차트 생성은 `_initGateRadarChart()`가 `content.innerHTML = ...`
// 로 그 canvas가 실제 DOM에 붙은 **뒤에** 호출돼야 한다(`renderDashboard`
// 참고). not_measured(`null`)는 그래프 값은 기존처럼 0으로 클램프해
// "측정 안 됨이 낮게 보이도록" 하되, 그 점이 0이 아니라 "미측정"이라는
// 사실은 툴팁 콜백으로 전달한다(JSON만 주고받는 범용 `data-chart-config`
// 메커니즘, webui.py의 `_activateRichBlocks` 참고 — 은 함수 콜백을
// 못 담아서 여기선 못 쓴다, 그래서 직접 `new Chart()`를 호출한다).
function renderGateRadarChart() {
  return '<canvas class="u-maxw-full" id="gate-radar-canvas" width="220" height="230"></canvas>';
}

function _initGateRadarChart(gateAverages) {
  const canvas = document.getElementById("gate-radar-canvas");
  if (!canvas) return;
  if (typeof Chart === "undefined") {
    canvas.insertAdjacentHTML("afterend", '<p class="muted">차트 라이브러리를 불러오지 못했습니다.</p>');
    return;
  }
  const gates = ["A", "B", "C", "D", "E", "F", "G"];
  const rawValues = gates.map(g => gateAverages[g]);
  const plotValues = rawValues.map(v => Math.max(0, Math.min(1, v || 0)));
  new Chart(canvas, {
    type: "radar",
    data: {
      labels: gates.map(g => GATE_SHORT_NAMES[g]),  // 축 이름은 뜻으로(2026-11-27, 사용성 평가 4번)
      datasets: [{
        data: plotValues,
        backgroundColor: "rgba(74,144,217,0.25)",
        borderColor: "#4a90d9",
        pointBackgroundColor: "#4a90d9",
      }],
    },
    options: {
      responsive: false,
      scales: { r: { min: 0, max: 1, ticks: { display: false } } },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => {
              const v = rawValues[ctx.dataIndex];
              return GATE_SHORT_NAMES[gates[ctx.dataIndex]] + "(Gate " + gates[ctx.dataIndex] + "): " + (v === null ? "미측정" : v.toFixed(2));
            },
          },
        },
      },
    },
  });
}

// 사용자 요청(2026-10-21, "Layer 3") — "비용 변경 이력"을 Chart.js
// 멀티 데이터셋 라인 차트로. cost_trend는 최신순(DESC)·여러 리소스
// (subject_type+subject_id)가 뒤섞인 단가 변경 이벤트 목록이라,
// 리소스별로 데이터셋을 나누고 x축(이벤트의 시간순 인덱스)을
// 공유해 "누가 언제"를 같은 좌표계에서 비교할 수 있게 한다(기존 SVG
// 설계 그대로). **`responsive: false`가 핵심** — 이벤트가 많아지면
// canvas 자체를 넓게 그려 `overflow-x:auto`로 가로 스크롤하게 하려는
// 의도적 설계(기존 SVG도 `max-width:none`으로 똑같이 했다) — Chart.js
// 기본 반응형(컨테이너에 맞춰 쪼그라듦)을 그대로 두면 이 설계가 깨진다.
function renderCostTrendChart(trend) {
  if (!trend.length) return '<p class="muted">비용 변경 이력이 없습니다.</p>';
  const padding = 34;
  const width = Math.max(260, padding * 2 + (trend.length - 1) * 40);
  return '<div class="u-scroll-x"><canvas id="cost-trend-canvas" width="' + width + '" height="180"></canvas></div>';
}

function _initCostTrendChart(trend) {
  if (!trend.length) return;
  const canvas = document.getElementById("cost-trend-canvas");
  if (!canvas) return;
  if (typeof Chart === "undefined") {
    canvas.insertAdjacentHTML("afterend", '<p class="muted">차트 라이브러리를 불러오지 못했습니다.</p>');
    return;
  }
  const asc = trend.slice().reverse(); // DESC로 오므로 오래된 것 → 최신으로 뒤집는다
  const colors = ["#4a90d9", "#8e5fd9", "#3fa34d", "#e0a030", "#d9534f", "#2aa8a8", "#c2538f"];
  const bySeries = {};
  asc.forEach((t, i) => {
    const key = t.subject_type + ":" + t.subject_id;
    (bySeries[key] = bySeries[key] || []).push({ x: i, y: t.cost_estimate, t });
  });
  const datasets = Object.entries(bySeries).map(([key, pts], idx) => {
    const [stype, sid] = key.split(":");
    return {
      label: label(stype) + " #" + sid,
      data: pts,
      borderColor: colors[idx % colors.length],
      backgroundColor: colors[idx % colors.length],
      showLine: pts.length > 1,  // 포인트가 1개뿐인 시리즈는 점만(기존 SVG와 동일)
    };
  });
  new Chart(canvas, {
    type: "line",
    data: { datasets },
    options: {
      responsive: false,
      maintainAspectRatio: false,
      scales: { x: { type: "linear", ticks: { stepSize: 1, display: false } } },
      plugins: {
        tooltip: {
          callbacks: {
            label: (ctx) => {
              const t = ctx.raw.t;
              return label(t.subject_type) + " #" + t.subject_id + " · " + fmtTime(t.created_at) + " · " + t.cost_estimate;
            },
          },
        },
      },
    },
  });
}

// 업무 요청 전체 흐름(2026-12-29, 개선 우선순위 제안 5번) — 건 하나의 진행은 업무 요청 화면의 스테퍼로 보이지만,
// 조직 전체로 "지금 몇 건이 어디서 막혀 있나"를 보는 화면이 없었다. 접수 대기·진행 중·결재 대기·확인 필요·완료
// 순서(`brief_flow.FUNNEL_PHASES`와 같은 분류)로 막대를 그린다 — 돌려받음·거둠은 흐름 밖이라 따로 적는다.
const _BRIEF_FUNNEL_ORDER = [["waiting", "접수 대기"], ["in_progress", "진행 중"], ["approval", "결재 대기"],
  ["confirm", "확인 필요"], ["done", "완료"]];
function _briefFunnelHtml(counts, total) {
  const max = Math.max(1, ...(_BRIEF_FUNNEL_ORDER.map(([k]) => counts[k] || 0)));
  const bars = _BRIEF_FUNNEL_ORDER.map(([k, lbl]) => {
    const n = counts[k] || 0;
    return '<div class="stat-row"><span>' + lbl + '</span>' +
      '<span style="flex:1;margin:0 0.5rem;background:#eee;border-radius:3px">' +
      '<span style="display:block;height:0.8em;background:#4a90d9;border-radius:3px;width:' +
      Math.round((n / max) * 100) + '%"></span></span><span>' + n + '</span></div>';
  }).join("");
  const off = (counts.declined || 0) + (counts.withdrawn || 0);
  return bars + '<p class="muted">전체 ' + total + '건' + (off ? " · 돌려받음·거둠 " + off + "건(흐름 밖, 위 막대에 없음)" : "") + '</p>';
}

async function renderDashboard(content) {
  const [d, funnel] = await Promise.all([api("GET", "/api/dashboard"), api("GET", "/api/briefs/funnel")]);
  const gs = d.team_gate_scores;
  const gateRow = ["A", "B", "C", "D", "E", "F", "G"].map(g => {
    const v = gs.gate_averages[g];
    return '<div class="stat-row"><span title="Gate ' + g + '">' + GATE_SHORT_NAMES[g] + '</span><span>' + (v === null ? "-" : v.toFixed(2)) + '</span></div>';
  }).join("");

  // 사용자 요청(2026-10-27, "다룬 테이블도 ID 표기되는 것이 남아
  // 있는지 확인") — agent_pool/human_pool 변경 이력이라 code로 교체.
  const trendRows = d.cost_trend.map(t => [
    esc(fmtTime(t.created_at)), esc(label(t.subject_type)), esc(t.subject_code || ("#" + t.subject_id)), t.cost_estimate,
  ]);

  // 2026-10-08, Phase 4 — "팀 부하" 바
  // 차트(진행 중 Task 수를 막대 길이로 표현, 외부 차트 라이브러리 없이
  // div width%로 충분)와 "주의 필요" 목록.
  const maxWorkload = Math.max(1, ...d.workload.map(w => w.in_progress_count));
  const workloadRows = d.workload.map(w =>
    '<div class="stat-row"><span>' + esc(label(w.resource_type)) + " " + esc(w.name || "#" + w.resource_id) + '</span>' +
    '<span style="flex:1;margin:0 0.5rem;background:#eee;border-radius:3px">' +
    '<span style="display:block;height:0.8em;background:#4a90d9;border-radius:3px;width:' +
    Math.round((w.in_progress_count / maxWorkload) * 100) + '%"></span></span>' +
    '<span>' + w.in_progress_count + '</span></div>'
  ).join("") || '<p class="muted">진행 중인 업무가 없습니다.</p>';

  const bottleneckRows = d.bottlenecks.map(b =>
    '<li>#' + b.id + " " + esc(b.role_name) + " — " +
    esc(b.reasons.map(r => ({ blocked: "선행 작업 미완료로 대기 중", rejected_twice: "결과물 2회 이상 반려" })[r] || r).join(", ")) +
    '</li>'
  ).join("") || '<p class="muted">주의가 필요한 업무가 없습니다.</p>';

  // 사용자 요청(2026-10-13, "문서 내용에서 얻을 인사이트" → 1번 "Gate
  // 점수 기반 자동 경고") — 최근 Gate 평가가 연속으로 실패한 Agent를
  // "AI 에이전트 관리" 탭을 일일이 열어보지 않아도 여기서 바로 본다.
  const agentBottleneckRows = (d.agent_bottlenecks || []).map(a =>
    '<li>' + esc(a.agent_code || ("#" + a.agent_id)) + " " + esc(a.role_name) + " — 최근 " + a.recent_evaluation_count +
    '건 연속 품질 점검 미달</li>'
  ).join("") || '<p class="muted">최근 품질 점검에서 연속으로 미달한 에이전트가 없습니다.</p>';

  content.innerHTML =
    '<section class="card"><h2>매니저 대시보드</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>팀 전체 에이전트 Gate 점수 평균·대기 승인 건수·비용 변경 이력·팀 부하·주의 필요 업무를 한 화면에 모았습니다.</li>' +
      '<li>"업무 요청 흐름"은 조직 전체 업무 요청이 지금 어느 단계에 몇 건 있는지입니다 — 특정 단계에 쌓이면 그 단계(배정·결재 등)가 병목입니다.</li>' +
      '<li>Gate 점수는 실제로 측정된 산출물이 있을 때만 값이 나옵니다(재지 않은 항목은 평균에서 뺌).</li>' +
      '<li>비용 추이는 "AI 에이전트 관리"·"사람 인력 관리"에서 단가를 바꿀 때마다 남는 활동 기록입니다. 아무도 단가를 바꾼 적이 없으면 비어 있습니다.</li>' +
      '<li>"주의 필요"는 기한이 지난 할 일, 선행 작업이 끝나지 않아 막힌 할 일, 결과물이 2번 넘게 반려된 할 일입니다.</li>' +
      '<li>"에이전트 주의 필요"는 한 에이전트의 가장 최근 Gate 평가 3건이 전부 하나 이상의 Gate에서 실패한 경우입니다(평가가 3건 미만이면 표본 부족으로 판단하지 않습니다) — 자동으로 오프보딩하지는 않고 신호만 띄웁니다.</li>' +
      '</ul>'
    ) +
    '<div class="dashboard-grid">' +
    '<div class="card"><h3>팀 에이전트 평균 Gate 점수(표본 ' + gs.sample_count + '건)</h3>' +
    '<div class="u-text-center">' + renderGateRadarChart() + '</div>' +
    '<details class="muted"><summary>숫자로 보기</summary>' + gateRow + '</details>' +
    '<div class="stat-row"><span>평균 과업 완료율</span><span>' + (gs.avg_tcr === null ? "-" : gs.avg_tcr.toFixed(1) + "%") + '</span></div></div>' +
    '<div class="card"><h3>내가 결정할 결재</h3><p class="u-big-num">' + d.pending_approval_count + '</p><p class="muted">결재 › 내 결재 대기함과 같은 수</p></div>' +
    '<div class="card"><h3>예정 비용(단가 × 배정)</h3><p class="u-big-num">' + d.cost_snapshot.total_cost + '</p></div>' +
    '</div>' +
    '<h3>업무 요청 흐름(전체 ' + funnel.total + '건)</h3>' + _briefFunnelHtml(funnel.counts, funnel.total) +
    '<h3>팀 부하(진행 중인 할 일 건수)</h3>' + workloadRows +
    '<p class="muted">건수 기준입니다. 시간으로 본 활용도(앞으로 4주)는 <button class="small" data-go="resourceplanning">자원 운용</button>에 있습니다.</p>' +
    '<h3>주의 필요(' + d.bottlenecks.length + '건)</h3><ul>' + bottleneckRows + '</ul>' +
    '<h3>에이전트 주의 필요(' + (d.agent_bottlenecks || []).length + '건)</h3><ul>' + agentBottleneckRows + '</ul>' +
    '<h3>비용 변경 이력(최근 ' + d.cost_trend.length + '건)</h3>' +
    renderCostTrendChart(d.cost_trend) +
    '<details class="muted"><summary>표로 보기</summary>' +
    table(["시각", "대상 종류", "대상 ID", "변경된 단가"], trendRows) +
    '</details>' +
    '</section>';
  // 사용자 요청(2026-10-21, "Layer 3") — Chart.js는 실제 DOM에 붙은
  // <canvas>가 있어야 그릴 수 있다 — content.innerHTML 대입이 끝난
  // 뒤(canvas가 실제로 DOM에 붙은 뒤)에만 호출해야 한다.
  _initGateRadarChart(gs.gate_averages);
  _initCostTrendChart(d.cost_trend);
  content.querySelectorAll("[data-go]").forEach(b => { b.onclick = () => selectTab(b.dataset.go); });
}


/* ---------- 프로세스 성과(2026-11-27, AI Native 분석 1단계 — 1번 성과 측정·8번 전체 흐름) ---------- */
// 파이프라인(=업무 프로세스)마다 "얼마나 빨리·한 번에·사람 손을 얼마나 덜 거쳐" 끝나는지와, 어느 단계에서 시간을
// 쓰고 되돌아가는지를 보여 준다. 숫자는 이미 쌓인 실행 기록에서 계산한다(`process_metrics.py`). 새로 적는 값은
// "기준 시간"(예전 방식으로 한 건에 걸리던 시간) 하나뿐이다.
let _pmDays = 30;
let _pmTemplateId = null;
let _pmChart = null;

function _pmDur(sec) {
  if (sec === null || sec === undefined) return "—";
  const m = Math.round(sec / 60);
  if (m < 1) return Math.round(sec) + "초";
  if (m < 60) return m + "분";
  const h = Math.floor(m / 60), mm = m % 60;
  if (h < 48) return h + "시간" + (mm ? " " + mm + "분" : "");
  return Math.round(h / 24) + "일";
}

function _pmPct(v) { return v === null || v === undefined ? "—" : Math.round(v * 100) + "%"; }

function _pmCost(v, partial) {
  if (v === null || v === undefined) return "—";
  if (v === 0 && partial) return "단가 없음";
  return "$" + (v < 0.01 && v > 0 ? v.toFixed(4) : v.toFixed(2)) + (partial ? "+" : "");
}

// 리드타임 구성 막대 — AI 작업 / 사람 대기 / 그 밖(작업 순서 대기 등)
// human — 사람 작업 단계에서 사람이 일한 시간(2026-11-29, AI Native 프로세스 혁신 Phase B — 결재 대기와 다르다)
function _pmTimeBar(ai, wait, other, human) {
  const a = ai || 0, w = wait || 0, o = other || 0, h = human || 0, total = a + w + o + h;
  if (!total) return '<span class="muted">—</span>';
  const seg = (v, cls, label) => v > 0
    ? '<span class="pm-seg ' + cls + '" style="width:' + (v / total * 100).toFixed(1) + '%" title="' + label + " " + _pmDur(v) + '"></span>' : "";
  return '<span class="pm-bar" role="img" aria-label="AI ' + _pmDur(a) + (h ? ", 사람 작업 " + _pmDur(h) : "") + ", 사람 대기 " + _pmDur(w) + ", 그 밖 " + _pmDur(o) + '">' +
    seg(a, "pm-ai", "AI 작업") + seg(h, "pm-human", "사람 작업") + seg(w, "pm-wait", "사람 대기") + seg(o, "pm-other", "그 밖") + "</span>";
}

function _pmSignals(list) {
  if (!list || !list.length) return '<span class="muted">—</span>';
  return list.map(s => '<span class="gate-badge ' + (s.level === "warn" ? "gate-warn" : "gate-info") + ' pm-signal">' + esc(s.text) + "</span>").join(" ");
}

function _pmTile(label, value, sub) {
  return '<div class="pm-tile"><div class="pm-tile-label">' + esc(label) + '</div><div class="pm-tile-value">' + value +
    "</div>" + (sub ? '<div class="pm-tile-sub muted">' + sub + "</div>" : "") + "</div>";
}

// 보이는 열(2026-11-30, 사용성 Phase C) — 16열 표가 한 화면에 안 들어왔다. 기본은 핵심 8열, "모든 열"은 이 브라우저에 기억.
const _PM_CORE_COLS = ["파이프라인", "책임자", "완료까지", "한 번에 완료", "쓸 만했나", "먼저 손볼 곳", "개선 제안", "동작"];
function _pmColsMode() {
  try { return localStorage.getItem("hair.pm.cols") === "all" ? "all" : "core"; } catch (e) { return "core"; }
}
function _pmPickCols(headers, rows, opts) {
  if (_pmColsMode() === "all") return table(headers, rows, opts);
  const keep = headers.map((h, i) => _PM_CORE_COLS.includes(h) ? i : -1).filter(i => i >= 0);
  return table(keep.map(i => headers[i]), rows.map(r => keep.map(i => r[i])), opts);
}

function _pmTiles(s, withBaseline) {
  return '<div class="pm-tiles">' +
    _pmTile("완료", String(s.completed), "실행 " + s.runs + "건 · 실패 " + s.failed + "건") +
    _pmTile("완료까지(중앙값)", _pmDur(s.lead_median_seconds), "AI " + _pmDur(s.ai_mean_seconds) + " · 사람 대기 " + _pmDur(s.wait_mean_seconds)) +
    _pmTile("한 번에 완료", _pmPct(s.first_pass_rate), "다시 작성·사람 검토 없이 끝난 비율") +
    _pmTile("자동 처리율", _pmPct(s.automation_rate), "사람 결재 없이 넘어간 단계 비율") +
    _pmTile("지금 결재 대기", String(s.waiting_for_human), "진행 중 " + s.running + "건") +
    (withBaseline ? _pmTile("AI가 맡은 작업량", s.baseline_hours_covered ? s.baseline_hours_covered.toFixed(1) + "시간" : "—",
      s.baseline_hours_covered ? "기준 시간 × 완료 건수(추정)" : "기준 시간을 넣으면 계산됩니다") : "") +
    // 순효과(2026-12-17, 운영 표준 EVD-07) — 아낀 시간에서 사람이 검토·재작업에 쓴 시간(결재 1건 10분 추정)을 뺀다.
    (withBaseline && s.net_hours !== null && s.net_hours !== undefined ? _pmTile("순효과(시간)", s.net_hours.toFixed(1) + "시간",
      "아낀 " + (s.baseline_hours_covered || 0).toFixed(1) + " − 검토 " + (s.review_hours || 0).toFixed(1) + " − 재작업 " + (s.rework_hours || 0).toFixed(1) + "시간") : "") +
    (s.net_value !== null && s.net_value !== undefined ? _pmTile("추정 순절감", "$" + Math.round(s.net_value).toLocaleString(),
      "(기준 시간 × 시간당 $" + s.hourly_cost + " − AI 비용) × 완료 건수 − 검토·재작업 시간 비용") : "") +
    "</div>";
}

function _pmPeriodButtons() {
  return '<div class="pm-period" role="group" aria-label="기간">' + [[7, "7일"], [30, "30일"], [90, "90일"], [0, "전체"]].map(([d, l]) =>
    '<button class="small' + (d === _pmDays ? " active" : "") + '" data-pm-days="' + d + '" aria-pressed="' + (d === _pmDays) + '">' + l + "</button>").join("") + "</div>";
}

function _pmInitTrend(trend) {
  const canvas = document.getElementById("pm-trend-canvas");
  if (!canvas) return;
  if (typeof Chart === "undefined") {
    canvas.insertAdjacentHTML("afterend", '<p class="muted">차트 라이브러리를 불러오지 못했습니다.</p>');
    return;
  }
  if (_pmChart) { try { _pmChart.destroy(); } catch (_) { /* 이미 사라진 canvas */ } }
  _pmChart = new Chart(canvas, {
    data: {
      labels: trend.map(w => w.week_start.slice(5) + "주"),
      datasets: [
        { type: "bar", label: "완료 건수", data: trend.map(w => w.completed), backgroundColor: "rgba(74,144,217,0.55)", yAxisID: "y" },
        { type: "line", label: "완료까지(분, 중앙값)", data: trend.map(w => w.lead_median_seconds === null ? null : Math.round(w.lead_median_seconds / 60)),
          borderColor: "#fca311", backgroundColor: "#fca311", spanGaps: true, yAxisID: "y1" },
      ],
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      scales: {
        y: { beginAtZero: true, ticks: { precision: 0 }, title: { display: true, text: "건" } },
        y1: { beginAtZero: true, position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "분" } },
      },
    },
  });
}

async function renderProcessMetrics(content) {
  if (_pmTemplateId !== null) return renderProcessMetricsDetail(content, _pmTemplateId);
  const d = await api("GET", "/api/process-metrics?days=" + _pmDays);
  const t = d.total;
  content.innerHTML =
    '<section class="card"><h2>프로세스 성과</h2>' +
    helpBox('<ul class="muted help-list">' +
      "<li>파이프라인(업무 프로세스)마다 <b>얼마나 빨리, 한 번에, 사람 손을 얼마나 덜 거쳐</b> 끝나는지 보여 줍니다. 숫자는 지금까지의 실행 기록에서 계산합니다.</li>" +
      "<li><b>완료까지</b> = 실행 시작부터 완료까지. <b>AI 작업</b>(단계가 실제로 돈 시간)·<b>사람 대기</b>(결재를 기다린 시간)·<b>그 밖</b>(작업 순서 대기·단계 사이 준비)으로 나눠 봅니다.</li>" +
      "<li><b>한 번에 완료</b> = 품질 검사 실패로 다시 쓰거나 사람에게 넘어가지 않고 끝난 비율. <b>자동 처리율</b> = 통과한 단계 중 사람 결재 없이 넘어간 비율.</li>" +
      "<li><b>기준 시간</b>(예전 방식으로 한 건에 걸리던 시간)을 파이프라인 자세히 화면에서 넣으면 AI가 맡은 작업량과 속도 비교가 나옵니다.</li>" +
      "<li>완료 3건 이상 쌓이면 <b>먼저 손볼 곳</b>(실패·재작업·결재 병목 등)을 근거 숫자와 함께 알려 줍니다.</li>" +
      "<li><b>개선 제안</b> = '배운 점' 후보입니다. 사람이 반려하며 적은 사유, 자주 미달하는 품질 기준, 사람이 AI 결과를 되풀이해 고친 내용에서 나옵니다. 자세히 화면에서 적용하면 다음 실행부터 그 단계 지시문에 들어갑니다.</li>" +
      "<li>자세히 화면에서 <b>끝난 결과를 지식 후보로 올리기</b>를 켜면, 끝난 실행의 결과가 책임자 인박스에 지식 후보로 모입니다.</li>" +
      "</ul>") +
    '<div class="pm-head">' + _pmPeriodButtons() + '<span class="muted">기준 ' + esc(fmtTime(d.generated_at)) + "</span></div>" +
    (ME.role === "admin" ? '<p class="pm-hourly"><label for="pm-hourly">사람 1시간 비용(USD)</label> <input id="pm-hourly" type="number" min="0" step="1" value="' +
      (t.hourly_cost || "") + '" placeholder="예: 40"> <button class="small" id="pm-hourly-save">저장</button> <span class="muted" id="pm-hourly-msg">' +
      "기준 시간과 곱해 건당 가치·순절감을 계산합니다(AI 비용과 같은 USD).</span></p>" : "") +
    _pmTiles(t, true) +
    '<div class="pm-legend muted"><span aria-hidden="true" class="pm-seg pm-ai"></span> AI 작업 <span aria-hidden="true" class="pm-seg pm-human"></span> 사람 작업 <span aria-hidden="true" class="pm-seg pm-wait"></span> 사람 대기(결재) <span aria-hidden="true" class="pm-seg pm-other"></span> 그 밖</div>' +
    '<div class="pm-head"><h3 class="u-m-0">파이프라인별</h3><div class="pm-period" role="group" aria-label="보이는 열">' +
      [["core", "핵심만"], ["all", "모든 열"]].map(([k, l]) => '<button class="small' + (k === _pmColsMode() ? " active" : "") + '" data-pm-cols="' + k +
        '" aria-pressed="' + (k === _pmColsMode()) + '">' + l + "</button>").join("") + "</div></div>" +
    '<div class="pm-wide' + (_pmColsMode() === "core" ? " pm-core" : "") + '">' + _pmPickCols(["파이프라인", "책임자", "실행", "완료율", "완료까지", "시간 구성", "한 번에 완료", "재작업/건", "자동 처리율", "쓸 만했나", "건당 비용", "기준 시간", "지금 맡기면", "먼저 손볼 곳", "개선 제안", "동작"],
      d.templates.map(p => [
        esc(p.name) + (p.is_active ? "" : ' <span class="muted">(비활성)</span>'),
        (p.owner_name ? esc(p.owner_name) : '<span class="muted">없음</span>') + (p.review_due ? ' <span class="gate-badge gate-warn">검토할 때</span>' : ""),
        String(p.runs), _pmPct(p.completion_rate), _pmDur(p.lead_median_seconds),
        _pmTimeBar(p.ai_mean_seconds, p.wait_mean_seconds, p.other_mean_seconds, p.human_work_mean_seconds),
        _pmPct(p.first_pass_rate), p.rework_per_run === null ? "—" : p.rework_per_run.toFixed(1),
        _pmPct(p.automation_rate),
        p.feedback && p.feedback.rated ? _pmPct(p.feedback.usable_rate) + ' <span class="muted">(' + p.feedback.rated + "건 답함)</span>" : '<span class="muted">답 없음</span>',
        (p.tokens_per_run ? _pmCost(p.cost_per_run, p.cost_partial) : "—") +
          (p.value_ratio !== null && p.value_ratio !== undefined ? '<div class="muted pm-note">가치 ×' + (p.value_ratio >= 100 ? Math.round(p.value_ratio) : p.value_ratio.toFixed(1)) + "</div>" : ""),
        p.baseline_minutes ? _pmDur(p.baseline_minutes * 60) : '<span class="muted">없음</span>',
        _pmEstimate(p.estimate),
        _pmSignals(p.signals),
        p.lesson_candidates ? '<span class="gate-badge gate-info">' + p.lesson_candidates + "건</span>" : '<span class="muted">—</span>',
        '<button class="small" data-pm-open="' + p.template_id + '">자세히</button>',
      ]),
      { empty: '이 기간에 실행된 파이프라인이 없습니다. <button class="small" data-go-tab="home">홈에서 AI에게 일 맡기기</button>' }) + "</div>" +
    "<h3>지금 결재를 기다리는 파이프라인 실행(조직 전체)</h3>" +
    '<div class="pm-wide-sm">' + table(["파이프라인", "단계", "기다린 시간", "구분", "동작"],
      d.waiting.map(w => [
        esc(w.template_name), esc(w.stage_name), _pmDur(w.waiting_seconds),
        w.escalated ? '<span class="gate-badge gate-warn">자동 재시도 실패 → 사람 검토</span>' : "결재 대기",
        '<button class="small" data-go-tab="approvals">결재함</button>',
      ]),
      { empty: "결재를 기다리는 실행이 없습니다." }) + "</div>" +
    "<h3>주별 추이(최근 8주)</h3>" +
    '<div class="pm-chart"><canvas id="pm-trend-canvas"></canvas></div>' +
    _pmCapacityHtml(d.capacity) +
    "</section>" +
    // 자동화 후보(2026-11-29, AI Native 프로세스 혁신 Phase A) — 파이프라인 없이 반복되는 요청.
    '<section class="card"><details id="pm-candidates"><summary><h2>자동화 후보 — 파이프라인 없이 자주 반복되는 일</h2></summary>' +
    '<p class="muted">최근 90일 동안 업무 요청·대화로 비슷하게 여러 번(3건 이상·2명 이상, 또는 5건 이상) 맡긴 일입니다. 파이프라인으로 만들면 ' +
    "단계·검토·결재가 정해지고 성과가 측정됩니다. 대화 내용은 보여 주지 않고 건수에만 셉니다(예시는 업무 요청에서만).</p>" +
    '<div id="pm-candidates-body" class="muted">펼치면 불러옵니다.</div></details></section>';
  _pmBindCommon(content);
  _pmBindCandidates(content);
  const hs = content.querySelector("#pm-hourly-save");
  if (hs) hs.onclick = async () => {
    const raw = content.querySelector("#pm-hourly").value.trim();
    try {
      await api("PUT", "/api/process-metrics/hourly-cost", { hourly_cost: raw === "" ? null : Number(raw) });
      refresh();
    } catch (e) { content.querySelector("#pm-hourly-msg").textContent = "저장하지 못했습니다: " + (e.message || e); }
  };
  content.querySelectorAll("[data-pm-open]").forEach(b => b.onclick = () => { _pmTemplateId = Number(b.dataset.pmOpen); refresh(); });
  _pmInitTrend(d.trend);
}

/* ---------- 처리 용량(2026-11-27, AI Native 분석 4단계 — 7번) ---------- */
// 프로세스 책임자·검토(2026-11-29, AI Native 프로세스 혁신 Phase A) — 책임자는 이 프로세스의 '먼저 손볼 곳'·개선 제안·검토 알림을
// 인박스로 받는다. 검토 완료는 책임자나 admin.
async function _pmLoadOwner(content, templateId) {
  const box = content.querySelector("#pm-owner");
  if (!box) return;
  let st, names = [];
  try {
    [st, names] = await Promise.all([api("GET", "/api/process-metrics/templates/" + templateId + "/owner"),
      api("GET", "/api/users/names").catch(() => [])]);
  } catch (e) { box.textContent = "책임자를 불러오지 못했습니다: " + e.message; return; }
  const opts = '<option value="">(없음)</option>' + names.filter(u => u.role === "admin" || u.role === "manager").map(u =>
    '<option value="' + u.id + '"' + (u.id === st.owner_id ? " selected" : "") + ">" + esc(u.username) + "</option>").join("");
  const canReview = ME.role === "admin" || ME.id === st.owner_id;
  box.innerHTML = '<label for="pm-owner-select"><b>책임자</b></label> <select id="pm-owner-select">' + opts + "</select> " +
    '<span class="muted">— "먼저 손볼 곳"·개선 제안·검토 알림이 책임자의 인박스로 갑니다.</span><br>' +
    "<b>마지막 검토</b> " + (st.reviewed_at ? esc(fmtTime(st.reviewed_at)) + (st.reviewed_by_name ? " · " + esc(st.reviewed_by_name) : "") : '<span class="muted">없음</span>') +
    " · 그 뒤 끝난 실행 " + st.runs_since_review + "건" + (st.review_due ? ' <span class="gate-badge gate-warn">검토할 때</span>' : "") +
    (canReview ? ' <input id="pm-review-note" placeholder="검토 메모(선택)" class="u-w-12"> <button class="small" id="pm-reviewed">검토 완료</button>' : "");
  box.querySelector("#pm-owner-select").onchange = async (ev) => {
    try {
      await api("PUT", "/api/process-metrics/templates/" + templateId + "/owner", { owner_id: ev.target.value ? Number(ev.target.value) : null });
      showMsg("global-msg", "책임자를 저장했습니다.", "ok");
      _pmLoadOwner(content, templateId);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  };
  const rv = box.querySelector("#pm-reviewed");
  if (rv) rv.onclick = async () => {
    try {
      await api("POST", "/api/process-metrics/templates/" + templateId + "/reviewed", { note: box.querySelector("#pm-review-note").value });
      showMsg("global-msg", "검토 완료로 표시했습니다.", "ok");
      _pmLoadOwner(content, templateId);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  };
}

// 자동화 후보(2026-11-29, Phase A).
// 묶는 방식(2026-11-30) — 글자 겹침 또는 뜻(로컬 임베딩). admin만 켜고 끈다.
function _pmGroupingHtml(g) {
  if (!g) return "";
  const mode = g.active ? "<b>뜻</b>(임베딩 " + esc(g.model) + ")" : "<b>글자 겹침</b>" +
    (g.enabled ? " — 뜻으로 묶기 준비 중: 임베딩 " + g.embedded + "/" + g.total + "건(자동화 루프가 차례마다 20건씩)" : "");
  const btn = ME.role !== "admin" ? "" : g.enabled
    ? ' <button class="small" data-pm-group-toggle="0">뜻으로 묶기 끄기</button>'
    : g.local ? ' <button class="small" data-pm-group-toggle="1">뜻으로 묶기 켜기</button>'
    : ' <span class="muted">(뜻으로 묶기는 로컬 임베딩 모델일 때만 — 지금 ' + esc(g.provider) + ")</span>";
  return '<p class="pm-grouping muted">묶는 방식: ' + mode + btn + "</p>";
}
function _pmCandidatesHtml(rows) {
  if (!rows.length) return '<p class="muted">지금은 후보가 없습니다 — 비슷한 요청이 여러 사람에게서 반복되면 여기 나옵니다.</p>';
  return rows.map((c, i) => '<div class="deliverable-card pm-candidate"><div><b>' + esc(c.label) + "</b> " +
    '<span class="gate-badge gate-info">' + c.count + "건 · " + c.people + "명</span>" +
    ' <span class="muted">업무 요청 ' + c.briefs + " · 대화 " + c.conversations + (c.last_at ? " · 최근 " + esc(fmtTime(c.last_at)) : "") +
    (c.hours_logged ? " · 기록된 작업 " + c.hours_logged + "시간" : "") + (c.chat_tokens ? " · 대화 AI " + _fmtTokens(c.chat_tokens) + " 토큰" : "") + "</span></div>" +
    (c.examples.length ? '<ul class="ab-list">' + c.examples.map(e => "<li>" + esc(e) + "</li>").join("") + "</ul>" : "") +
    '<div class="actions"><button class="small primary" data-pm-cand-draft="' + i + '">파이프라인 초안 만들기</button>' +
    '<button class="small" data-pm-cand-dismiss="' + i + '">자동화 안 함</button></div></div>').join("");
}
function _pmBindCandidates(content) {
  const box = content.querySelector("#pm-candidates");
  if (!box) return;
  let rows = [];
  const body = content.querySelector("#pm-candidates-body");
  const load = async () => {
    body.textContent = "불러오는 중…";
    try {
      let g = null;
      [rows, g] = await Promise.all([api("GET", "/api/process-metrics/automation-candidates"),
        api("GET", "/api/process-metrics/automation-candidates/grouping").catch(() => null)]);
      body.innerHTML = _pmGroupingHtml(g) + _pmCandidatesHtml(rows);
      body.classList.remove("muted");
    } catch (e) { body.textContent = "불러오지 못했습니다: " + e.message; }
  };
  box.addEventListener("toggle", () => { if (box.open) load(); });
  body.addEventListener("click", async (ev) => {
    const toggle = ev.target.closest("[data-pm-group-toggle]");
    if (toggle) {
      try { await api("PUT", "/api/process-metrics/automation-candidates/grouping", { semantic: toggle.dataset.pmGroupToggle === "1" }); load(); }
      catch (e) { showMsg("global-msg", e.message, "error"); }
      return;
    }
    const draft = ev.target.closest("[data-pm-cand-draft]");
    const dismiss = ev.target.closest("[data-pm-cand-dismiss]");
    if (draft) {
      window._plDraftPrefill = rows[Number(draft.dataset.pmCandDraft)].draft_description;  // 파이프라인 관리의 초안 칸에 채운다
      selectTab("pipelines");
    } else if (dismiss) {
      if (!(await confirmModal("이 묶음을 자동화 후보에서 뺍니다 — 같은 종류의 새 요청이 쌓이면 다시 나옵니다. 계속할까요?"))) return;
      try {
        await api("POST", "/api/process-metrics/automation-candidates/dismiss", { items: rows[Number(dismiss.dataset.pmCandDismiss)].items });
        showMsg("global-msg", "이 묶음을 후보에서 뺐습니다 — 같은 종류의 새 요청이 쌓이면 다시 나옵니다.", "ok");
        load();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    }
  });
}

function _pmEstimate(e) {
  if (!e) return '<span class="muted">—</span>';
  if (e.total_seconds === null || e.total_seconds === undefined) return '<span class="muted" title="완료 기록이 없어 추정할 수 없습니다">기록 없음</span>';
  return "약 " + _pmDur(e.total_seconds) + (e.queue_wait_seconds ? '<div class="muted pm-note">대기 ' + _pmDur(e.queue_wait_seconds) + " + 실행 " + _pmDur(e.run_seconds) + "</div>" : "");
}

function _pmCapacityHtml(c) {
  if (!c) return "";
  const q = c.now.queued, r = c.now.running;
  const rows = c.lanes.map(l => [esc(l.label), String(l.jobs), String(l.failed), _pmDur(l.wait_avg_seconds), _pmDur(l.wait_p90_seconds), _pmDur(l.run_avg_seconds), _pmDur(l.run_p90_seconds)]);
  return "<h3>처리 용량(최근 " + c.window_days + "일)</h3>" +
    '<p class="muted">작업 큐 기록으로 계산합니다. <b>지금 맡기면</b>(파이프라인 표) = 앞에 선 긴 작업이 끝나길 기다리는 시간 + 그 파이프라인의 최근 완료 실행에서 사람 결재 대기를 뺀 시간(중앙값). 사람이 결재하는 시간은 들어가지 않은 추정치입니다. 기본 모델 ' +
    esc(c.default_model) + (c.slots ? " · 동시 처리 " + c.slots + "개" : " · 동시 처리 상한 없음(클라우드)") + ".</p>" +
    (c.signals.length ? '<p class="pm-signals">' + _pmSignals(c.signals) + "</p>" : "") +
    '<div class="pm-tiles">' +
    _pmTile("바쁜 정도", _pmPct(c.busy_fraction), "작업이 하나라도 돌고 있던 시간 비율") +
    _pmTile("지금 대기", String(Object.values(q).reduce((a, b) => a + b, 0)), Object.entries(q).map(([k, v]) => esc(k) + " " + v).join(" · ")) +
    _pmTile("지금 실행 중", String(Object.values(r).reduce((a, b) => a + b, 0)), "작업 프로세스 " + c.now.workers + "개(" + esc(c.now.worker_mode) + ")") +
    _pmTile("파이프라인 시작까지", c.pipeline_queue_wait_seconds === null ? "—" : _pmDur(c.pipeline_queue_wait_seconds), "앞에 " + c.pipeline_jobs_ahead + "건") +
    "</div>" +
    '<div class="pm-wide">' + table(["줄", "작업", "실패·중단", "시작까지(평균)", "시작까지(90%가 이 안)", "실행(평균)", "실행(90%)"], rows) + "</div>";
}

function _pmBindCommon(content) {
  content.querySelectorAll("[data-pm-days]").forEach(b => b.onclick = () => { _pmDays = Number(b.dataset.pmDays); refresh(); });
  content.querySelectorAll("[data-pm-cols]").forEach(b => b.onclick = () => {
    try { localStorage.setItem("hair.pm.cols", b.dataset.pmCols); } catch (e) { /* 이번에만 */ }
    refresh();
  });
}

async function renderProcessMetricsDetail(content, templateId) {
  let d;
  try {
    d = await api("GET", "/api/process-metrics/templates/" + templateId + "?days=" + _pmDays);
    [d.lessons, d.changes, d.policy, d.examples] = await Promise.all([
      api("GET", "/api/process-metrics/templates/" + templateId + "/lessons"),
      api("GET", "/api/process-metrics/templates/" + templateId + "/changes"),
      api("GET", "/api/process-metrics/templates/" + templateId + "/approval-policy"),
      api("GET", "/api/process-metrics/templates/" + templateId + "/examples"),
    ]);
  } catch (e) {
    _pmTemplateId = null;
    return renderProcessMetrics(content);
  }
  const s = d.summary;
  const flowRows = d.stages.map(f => [
    f.seq_order + ". " + esc(f.name) + (f.requires_human_approval ? ' <span class="muted">(사람 승인)</span>' : "") +
      (f.bottleneck ? ' <span class="gate-badge gate-warn">병목</span>' : ""),
    String(f.runs_reached), String(f.attempts),
    f.attempts ? f.first_try_passed + "건" : "—",
    f.rework ? '<b>' + f.rework + "</b>건 (" + _pmPct(f.rework_rate) + ")" : "0",
    f.human_reviews ? f.human_reviews + "건" + (f.human_rejections ? " · 반려 " + f.human_rejections : "") + (f.escalated ? " · 넘어감 " + f.escalated : "") : "0",
    _pmDur(f.ai_mean_seconds), _pmDur(f.wait_mean_seconds),
    f.time_share === null ? "—" : '<span class="pm-share" aria-hidden="true"><span style="width:' + Math.round(f.time_share * 100) + '%"></span></span> ' + _pmPct(f.time_share),
    (f.now_running ? "진행 " + f.now_running : "") + (f.now_running && f.now_waiting ? " · " : "") + (f.now_waiting ? '<b>대기 ' + f.now_waiting + "</b>" : "") || '<span class="muted">—</span>',
  ]);
  const statusName = { completed: "완료", failed: "실패", cancelled: "취소", running: "진행 중", paused_for_approval: "결재 대기" };
  content.innerHTML =
    '<section class="card"><p><button class="small" id="pm-back">← 프로세스 성과</button> <button class="small" data-open-guide="' + templateId + '">업무 안내서</button></p>' +
    "<h2>" + esc(d.name) + ' <span class="muted pm-domain">' + esc(d.domain) + "</span></h2>" +
    '<div class="pm-head">' + _pmPeriodButtons() + '<span class="muted">기준 ' + esc(fmtTime(d.generated_at)) + "</span></div>" +
    _pmTiles(s, true) +
    (s.signals.length ? '<p class="pm-signals"><b>먼저 손볼 곳</b> ' + _pmSignals(s.signals) + "</p>" : "") +
    '<div class="pm-owner" id="pm-owner" data-template="' + templateId + '"><span class="muted">책임자 불러오는 중…</span></div>' +
    '<div class="pm-baseline"><label for="pm-baseline-input"><b>기준 시간</b> — 예전 방식(사람이 직접)으로 이 업무 한 건에 걸리던 시간</label> ' +
    '<input id="pm-baseline-input" type="number" min="1" step="1" inputmode="numeric" value="' + (s.baseline_minutes || "") + '" placeholder="예: 120"> 분 ' +
    '<button class="small" id="pm-baseline-save">저장</button> ' +
    (s.baseline_minutes ? '<button class="small" id="pm-baseline-clear">지우기</button> ' : "") +
    '<span class="muted" id="pm-baseline-msg">' +
    (s.baseline_minutes && s.lead_vs_baseline !== null
      ? "완료까지 걸린 시간(중앙값)은 기준의 " + Math.round(s.lead_vs_baseline * 100) + "%입니다" + (s.lead_vs_baseline < 1 ? " — 더 빠릅니다." : " — 더 느립니다.") +
        " (사람이 결과를 검토한 시간은 빼지 않은 추정입니다)"
      : "") + "</span></div>" +
    "<h3>단계별 흐름</h3>" +
    '<p class="muted">어느 단계에서 시간을 쓰고, 다시 쓰고, 사람에게 넘어가는지 봅니다. 시간 비중이 40% 이상인 단계는 <b>병목</b>으로 표시합니다.</p>' +
'<div class="pm-wide">' + table(["단계", "지나간 실행", "시도", "처음에 통과", "다시 작성", "사람 검토", "AI 작업(평균)", "사람 대기(평균)", "시간 비중", "지금"], flowRows,
      { empty: "단계가 없습니다." }) + "</div>" +
    _pmLessonsHtml(d) +
    '<div id="pm-outcomes"></div>' +  // 쓸 만했나·잰 시간(2026-11-30)
    '<div id="pm-exp"></div>' +  // 비교 실행(2026-11-29, AI Native Phase D)
    _pmExamplesHtml(d.examples) +
    _pmPolicyHtml(d.policy) + _pmKnowledgeHtml(d) +
    _pmChangesHtml(d.changes) +
    "<h3>최근 실행</h3>" +
'<div class="pm-wide">' + table(["실행", "상태", "시작", "완료까지", "시간 구성", "다시 작성", "사람 결정", "토큰"],
      d.recent_runs.map(r => [
        "#" + r.run_id, esc(statusName[r.status] || r.status) + (r.first_pass ? ' <span class="gate-badge gate-ok">한 번에</span>' : ""),
        esc(fmtTime(r.created_at)), _pmDur(r.lead_seconds),
        _pmTimeBar(r.ai_seconds, r.wait_seconds, r.lead_seconds === null ? 0 : Math.max(0, r.lead_seconds - r.ai_seconds - r.wait_seconds)),
        String(r.rework), String(r.human_decisions), r.tokens ? r.tokens.toLocaleString() : "—",
      ]),
      { empty: "이 기간에 실행이 없습니다." }) + "</div>" +
    "<h3>주별 추이(최근 8주)</h3>" +
    '<div class="pm-chart"><canvas id="pm-trend-canvas"></canvas></div>' +
    "</section>";
  _pmBindCommon(content);
  document.getElementById("pm-back").onclick = () => { _pmTemplateId = null; refresh(); };
  _pmLoadOwner(content, templateId);
  _pmLoadExperiments(content.querySelector("#pm-exp"), templateId);
  _pmLoadOutcomes(content.querySelector("#pm-outcomes"), templateId);
  const save = async (minutes) => {
    const msg = document.getElementById("pm-baseline-msg");
    try {
      await api("PUT", "/api/process-metrics/templates/" + templateId + "/baseline", { minutes });
      refresh();
    } catch (e) {
      msg.textContent = "저장하지 못했습니다: " + (e.message || e);
    }
  };
  document.getElementById("pm-baseline-save").onclick = () => {
    const raw = document.getElementById("pm-baseline-input").value.trim();
    const n = Number(raw);
    if (!raw || !Number.isInteger(n) || n <= 0) {
      document.getElementById("pm-baseline-msg").textContent = "1 이상의 분 단위 숫자를 넣으세요.";
      return;
    }
    save(n);
  };
  const clear = document.getElementById("pm-baseline-clear");
  if (clear) clear.onclick = () => save(null);
  _pmBindLearning(content);
  _pmBindExamples(content);
  _pmBindPolicy(content, templateId);
  _pmBindKnowledge(content, templateId);
  _pmInitTrend(d.trend);
}

/* ---------- 좋은 결과 예시(2026-11-27, AI Native 분석 5단계 — 2번 학습 루프 3단계) ---------- */
function _pmExamplesHtml(ex) {
  if (!ex) return "";
  const card = (e, actions) => '<details class="pm-example"><summary><b>' + e.seq_order + ". " + esc(e.stage_name) + "</b> " +
    '<span class="muted">' + esc(fmtTime(e.source_at)) + " 승인 · " + e.full_chars.toLocaleString() + "자</span> " + actions + "</summary>" +
    '<pre class="ab-diff">' + esc(e.excerpt) + (e.full_chars > e.excerpt.length ? "\n…" : "") + "</pre></details>";
  return "<h4>좋은 결과 예시</h4>" +
    '<p class="muted">사람이 승인했고(자동 승인 제외), 한 번에 통과했고, 품질 점검 미달이 없는 결과를 예시 후보로 올립니다. <b>예시로 쓰기</b>를 누르면(단계마다 ' +
    ex.max_active_per_stage + "개까지) 다음 실행부터 형식·구성·깊이 참고용으로 지시문에 붙습니다(내용·숫자는 옮겨 쓰지 말라고 함). " +
    "<b>외부 데이터(고객 메일·사내 DB 등)를 읽은 실행의 결과는 후보로 올리지 않습니다.</b></p>" +
    (ex.active.length ? ex.active.map(e => card(e, '<span class="gate-badge gate-ok">사용 중</span> <button class="small" data-ex-act="retire" data-ex="' + e.id + '">끄기</button>')).join("") : "") +
    (ex.candidates.length ? ex.candidates.map(e => card(e, '<button class="small" data-ex-act="use" data-ex="' + e.id + '">예시로 쓰기</button> <button class="small" data-ex-act="dismiss" data-ex="' + e.id + '">무시</button>')).join("")
      : '<p class="muted">아직 예시 후보가 없습니다 — 사람이 승인한 결과가 쌓이면 나옵니다.</p>') +
    '<span class="muted" id="pm-ex-msg"></span>';
}

function _pmBindExamples(content) {
  content.querySelectorAll("[data-ex-act]").forEach(b => b.onclick = async (ev) => {
    ev.preventDefault();  // <summary> 안의 버튼 — 접고 펴지 않게
    try { await api("POST", "/api/process-examples/" + b.dataset.ex + "/" + b.dataset.exAct); refresh(); }
    catch (e) { const m = content.querySelector("#pm-ex-msg"); if (m) m.textContent = "처리하지 못했습니다: " + (e.message || e); }
  });
}

/* ---------- 결재 정책(2026-11-27, AI Native 분석 3단계 — 4번 위험 기반 결재) ---------- */
function _pmPolicyHtml(p) {
  if (!p) return "";
  const names = { low: "낮음", medium: "보통", high: "높음" };
  const rows = ["low", "medium", "high"].map(l => [names[l], String(p.by_level[l].decisions), String(p.by_level[l].approved), _pmPct(p.by_level[l].approval_rate)]);
  const r = p.requirement;
  const state = p.active ? '<span class="gate-badge gate-ok">자동 승인 중</span>'
    : p.enabled ? '<span class="gate-badge gate-warn">켜져 있지만 검증 조건 미달 — 지금은 모두 사람이 결재</span>'
    : '<span class="gate-badge">꺼짐 — 모두 사람이 결재</span>';
  const isAdmin = ME.role === "admin";
  const btn = !isAdmin ? '<span class="muted">(켜고 끄기는 admin)</span>'
    : p.enabled ? '<button class="small" id="pm-policy-toggle" data-on="0">자동 승인 끄기</button>'
    : '<button class="small" id="pm-policy-toggle" data-on="1"' + (p.eligible ? "" : " disabled") + ">낮은 위험 자동 승인 켜기</button>";
  return "<h3>결재 정책</h3>" +
    '<p class="muted">결재마다 위험도(낮음·보통·높음)와 추천을 계산해 결재 도우미에 보여 주고, 사람이 실제로 어떻게 결정했는지 함께 남깁니다(최근 ' + r.lookback_days + "일). " +
    "'낮음' 추천을 사람이 " + r.min_decisions + "건 이상 결정했고 그중 " + Math.round(r.min_approval_rate * 100) + "% 이상 승인했으면 admin이 <b>낮은 위험 자동 승인</b>을 켤 수 있습니다(가치 가설 카드를 다 채운 파이프라인만). " +
    "켜도 사람 판단 필수 업무·자동 재시도 실패·외부 데이터로 쓰기가 막힌 경우·점검기와 검토 판정이 다른 경우·근거로 재현되지 않은 숫자가 있는 경우·위험 보통/높음, " +
    "그리고 되돌리기 어려운 결과(법무·인사·재무 업무·자동화된 결정·고위험 에이전트 단계)는 항상 사람에게 갑니다. 낮음 " + r.sample_every + "건마다 1건은 표본으로 사람이 봅니다" +
    (r.sample_why ? "(" + esc(r.sample_why) + ")" : "") + " 업무가 적어도 회사 전체에서 한 주에 5건은 봅니다" + ". 조건이 깨지면 저절로 멈춥니다.</p>" +
    '<div class="pm-wide-sm">' + table(["추천 위험도", "사람 결정", "승인", "승인율"], rows) + "</div>" +
    '<p class="pm-policy">' + state + " 자동 승인 " + p.auto_approved + "건 " + btn + ' <span class="muted" id="pm-policy-msg"></span></p>' +
    _pmNumericReviewHtml(p.numeric_review, r.lookback_days);
}

// 숫자 확인 결과(2026-12-03) — 결재자가 "맞음"이라고 한 숫자가 많으면 검사가 헛걸리는 것이라 규칙을 다듬을 근거가 된다.
function _pmNumericReviewHtml(n, days) {
  if (!n || !n.flagged) return "";
  return '<p class="muted">숫자 확인(최근 ' + days + "일, 모든 파이프라인): 결재자가 확인한 숫자 " + n.flagged + "개 중 " +
    "<b>맞음 " + n.confirmed_correct + "개</b>(검사가 헛걸림 " + _pmPct(n.false_alarm_rate) + ") · <b>고침 " + n.corrected + "개</b></p>";
}

function _pmBindPolicy(content, templateId) {
  const b = content.querySelector("#pm-policy-toggle");
  if (!b) return;
  const msg = content.querySelector("#pm-policy-msg");  // 기다리기 전에(위 `_pmBindKnowledge`와 같은 이유)
  b.onclick = async () => {
    try {
      await api("PUT", "/api/process-metrics/templates/" + templateId + "/approval-policy", { auto_approve_low_risk: b.dataset.on === "1" });
      refresh();
    } catch (e) { if (msg) msg.textContent = "바꾸지 못했습니다: " + (e.message || e); }
  };
}

/* ---------- 끝난 결과를 지식 후보로(2026-12-01, AI Native Phase P — `knowledge_candidates.py`) ---------- */
function _pmKnowledgeHtml(d) {
  return "<h3>끝난 결과를 지식 후보로</h3>" +
    '<p class="muted">켜 두면 그 뒤에 끝난 실행의 마지막 결과(승인된 것)가 <b>지식 후보</b>로 모여, 프로세스 책임자의 인박스에 뜹니다. ' +
    "<b>지식으로 보내기</b>를 누르면 결과물의 \"지식베이스로 보내기\"와 같은 길로 갑니다(admin이면 바로 등록, 아니면 admin 결재). 저절로 등록하지는 않습니다.</p>" +
    '<p><label><input type="checkbox" id="pm-results-knowledge"' + (d.results_to_knowledge ? " checked" : "") + "> 끝난 결과를 지식 후보로 올리기</label>" +
    (d.knowledge_candidates_pending ? ' <span class="muted">· 아직 정하지 않은 후보 ' + d.knowledge_candidates_pending + "건(인박스)</span>" : "") +
    ' <span class="muted" id="pm-results-knowledge-msg" role="status"></span></p>';
}

function _pmBindKnowledge(content, templateId) {
  const box = content.querySelector("#pm-results-knowledge");
  if (!box) return;
  // 메시지 칸은 기다리기 전에 잡아 둔다(2026-12-02, CI 실측) — 응답 전에 다른 화면으로 가면 id로 다시 찾을 때 없어
  // "Cannot set properties of null"이 났다. 떨어져 나간 칸에 쓰는 것은 무해하다.
  const msg = content.querySelector("#pm-results-knowledge-msg");
  box.onchange = async () => {
    try {
      await api("PUT", "/api/pipeline-templates/" + templateId + "/results-to-knowledge", { on: box.checked });
      if (msg) msg.textContent = box.checked ? "켰습니다 — 이제부터 끝나는 실행부터 후보가 됩니다." : "껐습니다.";
    } catch (e) {
      box.checked = !box.checked;
      if (msg) msg.textContent = "바꾸지 못했습니다: " + (e.message || e);
    }
  };
}

/* ---------- 배운 점·변경 기록(2026-11-27, AI Native 분석 2단계 — 2번 학습 루프·10번 변경 효과) ---------- */
function _pmLessonSource(l) {
  const ev = l.evidence || {};
  if (l.source === "human_rejection") return "사람 반려 사유" + (l.hits > 1 ? " · " + l.hits + "번" : "");
  if (l.source === "human_edit") return "사람이 고친 결과에서 · " + (ev.repeats || l.hits) + "번 / 고친 결과 " + (ev.edits || "") + "건(최근 " + (ev.days || 60) + "일)";  // 2026-12-01
  if (ev.kind === "finding_pattern") return "검토에서 되풀이된 지적 · 실행 " + (ev.runs || l.hits) + "건(최근 " + (ev.days || 60) + "일)";  // 2026-12-10
  if (l.source === "gate_pattern") return "품질 기준 '" + esc(ev.gate_name || ev.gate || "") + "' 미달 " + (ev.failures || l.hits) + "번 / 시도 " + (ev.attempts || "?") + "번(최근 " + (ev.days || 60) + "일)";
  return "직접 입력";
}

function _pmLessonsHtml(d) {
  const L = d.lessons || { candidates: [], active: [] };
  const cand = L.candidates.map(l =>
    '<div class="pm-lesson" data-lesson="' + l.id + '"><div class="pm-lesson-head"><b>' + l.seq_order + ". " + esc(l.stage_name) + "</b> " +
    '<span class="muted">' + _pmLessonSource(l) + "</span></div>" +
    '<textarea class="pm-lesson-text" rows="2" maxlength="300" aria-label="적용할 글">' + esc(l.text) + "</textarea>" +
    '<div class="pm-lesson-actions"><button class="small" data-lesson-apply="' + l.id + '">적용</button> ' +
    '<button class="small" data-lesson-dismiss="' + l.id + '">무시</button> <span class="muted pm-lesson-msg"></span></div></div>').join("");
  const active = L.active.map(l => [
    l.seq_order + ". " + esc(l.stage_name), esc(l.text), _pmLessonSource(l),
    esc(fmtTime(l.decided_at)) + (l.decided_by_name ? " · " + esc(l.decided_by_name) : ""),
    '<button class="small" data-lesson-retire="' + l.id + '">끄기</button>',
  ]);
  const stageOpts = (d.stages || []).map(st => '<option value="' + st.stage_id + '">' + st.seq_order + ". " + esc(st.name) + "</option>").join("");
  return "<h3>배운 점</h3>" +
    '<p class="muted">사람이 반려하며 적은 사유와 자주 미달하는 품질 기준에서 <b>개선 제안</b>을 모읍니다. <b>적용</b>하면(글을 고쳐도 됩니다) 다음 실행부터 그 단계 지시문 끝에 들어가고, 아래 변경 기록에서 효과를 비교할 수 있습니다. 단계마다 ' + (L.max_active_per_stage || 8) + "개까지.</p>" +
    (cand ? '<h4>개선 제안 <span class="gate-badge gate-info">' + L.candidates.length + "건</span></h4>" + cand
      : '<p class="muted">아직 개선 제안이 없습니다. 결재함에서 파이프라인 단계를 반려할 때 사유를 구체적으로 적으면 여기에 모입니다.</p>') +
    "<h4>적용 중</h4>" +
    '<div class="pm-wide pm-wrap">' + table(["단계", "배운 점", "출처", "적용", "동작"], active, { empty: "적용 중인 배운 점이 없습니다." }) + "</div>" +
    '<div class="pm-lesson-add"><label for="pm-lesson-stage">직접 추가</label> <select id="pm-lesson-stage">' + stageOpts + "</select> " +
    '<input id="pm-lesson-new" maxlength="300" placeholder="예: 금액은 천 원 단위로 반올림해 표기하세요"> ' +
    '<button class="small" id="pm-lesson-add-btn">바로 적용</button> <span class="muted" id="pm-lesson-add-msg"></span></div>';
}

function _pmWindowCell(w, withStage) {
  if (!w || !w.runs) return '<span class="muted">실행 없음</span>';
  return w.runs + "건 · 한 번에 " + _pmPct(w.first_pass_rate) + " · 완료까지 " + _pmDur(w.lead_median_seconds) +
    (withStage && w.stage_attempts ? '<br><span class="muted">이 단계 다시 작성 ' + _pmPct(w.stage_rework_rate) + "</span>" : "");
}

function _pmChangesHtml(changes) {
  const lv = { ok: "gate-ok", warn: "gate-warn", muted: "" };
  const rows = (changes || []).map(c => [
    esc(fmtTime(c.created_at)),
    esc(c.summary) + (c.reverted_by ? ' <span class="muted">(되돌림)</span>' : ""),
    esc(c.actor_name || ""),
    _pmWindowCell(c.before, !!c.stage_id),
    _pmWindowCell(c.after, !!c.stage_id) + (c.after_window_ends_at_next_change ? '<br><span class="muted">다음 변경 전까지</span>' : ""),
    '<span class="gate-badge ' + (lv[c.verdict.level] || "") + '">' + esc(c.verdict.label) + "</span>" +
      (c.verdict.note ? '<div class="muted pm-note">' + esc(c.verdict.note) + "</div>" : ""),
    c.revertible ? '<button class="small" data-change-revert="' + c.id + '">되돌리기</button>' : '<span class="muted">—</span>',
  ]);
  return "<h3>변경 기록과 효과</h3>" +
    '<p class="muted">단계 설정을 바꾸거나 배운 점을 켜고 끈 기록입니다. 변경마다 <b>그 전 30일</b>과 <b>그 뒤(다음 변경 전까지, 최대 30일)</b>에 시작한 실행을 같은 기준으로 비교합니다. 양쪽 모두 끝난 실행이 3건 이상일 때만 좋아짐·나빠짐을 판정합니다(다른 요인도 섞일 수 있는 참고값).</p>' +
    '<div class="pm-wide pm-wrap">' + table(["시각", "변경", "누가", "전(30일)", "후", "판정", "동작"], rows,
      { empty: "아직 변경 기록이 없습니다. 파이프라인 관리에서 단계 설정을 바꾸거나 배운 점을 적용하면 여기에 남습니다." }) + "</div>";
}

function _pmBindLearning(content) {
  const act = async (fn, msgEl) => {
    try { await fn(); refresh(); } catch (e) { if (msgEl) msgEl.textContent = "처리하지 못했습니다: " + (e.message || e); }
  };
  content.querySelectorAll("[data-lesson-apply]").forEach(b => b.onclick = () => {
    const box = b.closest(".pm-lesson");
    const text = box.querySelector(".pm-lesson-text").value.trim();
    act(() => api("POST", "/api/process-lessons/" + b.dataset.lessonApply + "/activate", { text }), box.querySelector(".pm-lesson-msg"));
  });
  content.querySelectorAll("[data-lesson-dismiss]").forEach(b => b.onclick = () =>
    act(() => api("POST", "/api/process-lessons/" + b.dataset.lessonDismiss + "/dismiss"), b.closest(".pm-lesson").querySelector(".pm-lesson-msg")));
  content.querySelectorAll("[data-lesson-retire]").forEach(b => b.onclick = () =>
    act(() => api("POST", "/api/process-lessons/" + b.dataset.lessonRetire + "/retire"), null));
  // 되돌리기 확인(2026-11-30 — 예전엔 두 번 누르기, 이제 모든 화면이 같은 확인 창)
  content.querySelectorAll("[data-change-revert]").forEach(b => b.onclick = async () => {
    if (!(await confirmModal("이 변경을 되돌려 바꾸기 전 값으로 돌립니다. 계속할까요?", { danger: true }))) return;
    act(() => api("POST", "/api/process-changes/" + b.dataset.changeRevert + "/revert"), b.parentElement);
  });
  const add = document.getElementById("pm-lesson-add-btn");
  if (add) add.onclick = () => {
    const text = document.getElementById("pm-lesson-new").value.trim();
    const msg = document.getElementById("pm-lesson-add-msg");
    if (text.length < 4) { msg.textContent = "네 글자 이상 적어 주세요."; return; }
    act(() => api("POST", "/api/process-metrics/stages/" + document.getElementById("pm-lesson-stage").value + "/lessons", { text }), msg);
  };
}

// ── 회사 전체 AI 활용 현황(2026-11-29, AI Native 프로세스 혁신 Phase C — `ai_adoption`) ──
// 프로세스 성과는 파이프라인 하나하나만 보여 줬다 — 부서별로 얼마나 AI로 일하는지·아낀 시간·비용·아직 시작 안 한 부서를 한 화면에.
let _adDays = 30;
let _adLevel = null;  // 부서 단계(2026-11-30) — null이면 적은 그대로, 1이면 맨 위(본부)까지 합쳐서
function _adWayBar(r) {
  const p = r.pipeline || 0, a = r.agent || 0, m = r.manual || 0, total = p + a + m;
  if (!total) return '<span class="muted">—</span>';
  const seg = (v, cls, label) => v > 0 ? '<span class="pm-seg ' + cls + '" style="width:' + (v / total * 100).toFixed(1) + '%" title="' + label + " " + v + '건"></span>' : "";
  return '<span class="pm-bar" role="img" aria-label="파이프라인 ' + p + "건, 에이전트 직접 " + a + "건, AI 없이 " + m + '건">' +
    seg(p, "pm-ai", "파이프라인") + seg(a, "ad-agent", "에이전트 직접") + seg(m, "pm-other", "AI 없이") + "</span>";
}
function _adMoney(v) { return v ? "$" + (v < 10 ? v.toFixed(2) : Math.round(v).toLocaleString()) : "—"; }
async function renderAiAdoption(content) {
  const d = await api("GET", "/api/reports/ai-adoption?days=" + _adDays + (_adLevel ? "&level=" + _adLevel : ""));
  const t = d.total;
  const peak = Math.max(1, ...d.trend.map(w => w.active_people));
  content.innerHTML =
    '<section class="card"><h2>AI 활용 현황</h2>' +
    helpBox('<ul class="muted help-list">' +
      "<li>회사 전체와 <b>부서별</b>로 얼마나 AI와 함께 일하는지 봅니다. 부서는 <b>사람 인력</b> 화면에서 사람마다 정합니다(비어 있으면 “부서 미지정”).</li>" +
      "<li><b>활동한 사람</b> = 기간 안에 업무를 요청했거나 AI와 대화한 사람(열람 전용 계정 제외). <b>일하는 방식</b> = 기간 안에 들어온 업무 요청이 파이프라인으로·에이전트에게 바로·AI 없이 처리된 비율.</li>" +
      "<li><b>AI가 맡은 작업량</b> = 완료된 파이프라인 실행마다 그 프로세스의 기준 시간(예전 방식으로 걸리던 시간)을 더한 추정치. 기준 시간은 프로세스 성과 화면에서 넣습니다.</li>" +
      "<li><b>AI 비용</b> = 그 부서 사람이 시작한 모델 호출 금액(단가가 등록된 모델만). 로컬 모델은 0입니다.</li>" +
      "</ul>") +
    '<div class="pm-head"><div class="pm-period" role="group" aria-label="기간">' + [7, 30, 90].map(n =>
      '<button class="small' + (n === _adDays ? " active" : "") + '" data-ad-days="' + n + '" aria-pressed="' + (n === _adDays) + '">' + n + "일</button>").join("") + "</div>" +
      (d.max_depth > 1 ? '<div class="pm-period" role="group" aria-label="부서 단계">' + [null].concat(Array.from({ length: d.max_depth - 1 }, (_, i) => i + 1)).map(lv =>
        '<button class="small' + (lv === _adLevel ? " active" : "") + '" data-ad-level="' + (lv || "") + '" aria-pressed="' + (lv === _adLevel) + '">' +
        (lv ? lv + "단계까지 합쳐" : "적은 그대로") + "</button>").join("") + "</div>" : "") + "</div>" +
    '<div class="pm-tiles">' +
      _pmTile("활동한 사람", t.active_people + " / " + t.people, "채택률 " + _pmPct(t.adoption_rate)) +
      _pmTile("AI로 처리된 업무", _pmPct(t.ai_share), "업무 요청 " + t.requests + "건 중 파이프라인 " + t.pipeline + " · 에이전트 " + t.agent) +
      _pmTile("프로세스로 처리", _pmPct(t.pipeline_share), "완료된 파이프라인 실행 " + t.runs_completed + "건") +
      _pmTile("AI 대화", String(t.chats), "AI가 답한 대화") +
      _pmTile("AI가 맡은 작업량", t.baseline_hours ? t.baseline_hours.toFixed(1) + "시간" : "—", t.baseline_hours ? "기준 시간 × 완료 건수(추정)" : "기준 시간을 넣으면 계산됩니다") +
      _pmTile("실제 AI 사용료", _adMoney(t.cost), "단가가 등록된 모델 호출") +
    "</div>" +
    (t.not_started.length ? '<p class="ad-note"><span class="gate-badge gate-warn">아직 시작 안 함</span> ' + t.not_started.map(esc).join(", ") +
      " — 이 기간에 업무 요청도 AI 대화도 없습니다.</p>" : "") +
    (t.unassigned_people ? '<p class="muted ad-note">부서가 정해지지 않은 사람 ' + t.unassigned_people + '명 — <a href="#" data-ad-goto-humans>사람 인력</a>에서 부서를 넣으면 부서별로 나뉩니다.</p>' : "") +
    "<h3>최근 8주 활동한 사람</h3>" +
    '<div class="ad-trend" role="img" aria-label="' + escAttr(d.trend.map(w => w.week_start + " " + w.active_people + "명").join(", ")) + '">' +
      d.trend.map(w => '<div class="ad-trend-col"><span class="ad-trend-n">' + w.active_people + '</span><span class="ad-trend-bar" style="height:' +
        Math.round(w.active_people / peak * 100) + '%"></span><span class="ad-trend-w">' + esc(w.week_start.slice(5)) + "</span></div>").join("") + "</div>" +
    "<h3>부서별</h3>" +
    '<div class="pm-legend muted"><span aria-hidden="true" class="pm-seg pm-ai"></span> 파이프라인 <span aria-hidden="true" class="pm-seg ad-agent"></span> 에이전트 직접 <span aria-hidden="true" class="pm-seg pm-other"></span> AI 없이</div>' +
    '<div class="pm-wide">' + table(["부서", "사람", "활동한 사람", "업무 요청", "일하는 방식", "AI 대화", "완료 실행", "AI가 맡은 작업량", "AI 비용"],
      d.departments.map(r => [
        esc(r.department.split("/").join(" › ")) + (r.not_started ? ' <span class="gate-badge gate-warn">시작 안 함</span>' : ""),
        String(r.people),
        r.people ? r.active_people + ' <span class="pm-share" aria-hidden="true" title="채택률"><span style="width:' + Math.round((r.adoption_rate || 0) * 100) + '%"></span></span> ' + _pmPct(r.adoption_rate) : "—",
        String(r.requests), _adWayBar(r) + (r.ai_share !== null ? " " + _pmPct(r.ai_share) : ""), String(r.chats), String(r.runs_completed),
        r.baseline_hours ? r.baseline_hours.toFixed(1) + "시간" + (r.runs_without_baseline ? ' <span class="muted">(+기준 없음 ' + r.runs_without_baseline + "건)</span>" : "")
          : (r.runs_without_baseline ? '<span class="muted">기준 시간 없음 ' + r.runs_without_baseline + "건</span>" : "—"),
        _adMoney(r.cost),
      ])) + "</div></section>";
  content.querySelectorAll("[data-ad-days]").forEach(b => b.onclick = () => { _adDays = Number(b.dataset.adDays); refresh(); });
  content.querySelectorAll("[data-ad-level]").forEach(b => b.onclick = () => { _adLevel = b.dataset.adLevel ? Number(b.dataset.adLevel) : null; refresh(); });
  const goto = content.querySelector("[data-ad-goto-humans]");
  if (goto) goto.onclick = e => { e.preventDefault(); selectTab("humanpool"); };
}

// ── 비교 실행(2026-11-29, AI Native 프로세스 혁신 Phase D — `process_experiments`) ──
// 단계 하나의 지시문·기대 산출물·모델을 바꾼 변경안을 실행 일부에만 써서, 지금 방식과 같은 기간에 견준다.
function _pmExpArmRow(label, a) {
  return [label, String(a.runs), String(a.finished), _pmPct(a.first_pass_rate), _pmDur(a.lead_median_seconds), _pmPct(a.usable_rate),
    a.rework_per_run === null || a.rework_per_run === undefined ? "—" : a.rework_per_run.toFixed(2),
    _pmPct(a.stage_rework_rate), String(a.stage_rejections), a.cost_per_run ? "$" + a.cost_per_run.toFixed(3) : "—"];
}
function _pmExpShow(field, v) {
  if (field === "model") return v ? esc(v.replace("|", " · ")) : "대표 에이전트의 모델";
  return '<span class="pm-exp-text">' + esc(v || "(비어 있음)") + "</span>";
}
async function _pmLoadExperiments(slot, templateId) {
  if (!slot) return;
  let x;
  try { x = await api("GET", "/api/process-metrics/templates/" + templateId + "/experiments"); }
  catch (e) { slot.innerHTML = '<p class="muted">' + esc(e.message) + "</p>"; return; }
  const a = x.active;
  let html = "<h3>비교 실행</h3>" +
    '<p class="muted">단계 하나를 바꾼 <b>변경안</b>을 실행의 일부에만 쓰고, 나머지는 지금 방식 그대로 돌려 <b>같은 기간</b>에 견줍니다 — 변경 전·후 비교와 달리 그 사이 일의 양·종류 변화가 양쪽에 똑같이 듭니다. ' +
    "양쪽 다 끝난 실행이 " + x.min_finished + "건 이상이면 판정합니다.</p>";
  if (a) {
    html += '<div class="pm-exp-box"><p><span class="gate-badge gate-info">진행 중</span> <b>' + esc(a.stage_name) + "</b> 단계의 " + esc(a.field_label) +
      " · 실행의 " + a.share + "%가 변경안 · " + esc(fmtTime(a.created_at)) + " 시작" + (a.created_by_name ? "(" + esc(a.created_by_name) + ")" : "") + "</p>" +
      (a.note ? '<p class="muted">' + esc(a.note) + "</p>" : "") +
      '<details><summary class="muted">지금 방식과 변경안 보기</summary><p><b>지금</b>: ' + _pmExpShow(a.field, a.baseline_value) + "</p><p><b>변경안</b>: " +
        _pmExpShow(a.field, a.variant_value) + "</p></details>" +
      '<div class="pm-wide-sm">' + table(["", "실행", "끝남", "한 번에 완료", "완료까지(중앙값)", "쓸 만했나", "재작업/건", "이 단계 다시 작성", "이 단계 반려", "건당 비용"],
        [_pmExpArmRow("지금 방식", a.current), _pmExpArmRow("변경안", a.variant)]) + "</div>" +
      '<p class="pm-exp-verdict pm-exp-' + a.verdict.state + '">' + esc(a.verdict.text) + "</p>" +
      '<div class="actions"><button class="small primary" data-exp-end="adopt">변경안 채택</button>' +
      '<button class="small" data-exp-end="stop">비교 중단</button> <span class="muted" id="pm-exp-msg">채택하면 변경안이 단계 설정에 저장되고(변경 기록에 남음) 모든 실행에 쓰입니다.</span></div></div>';
  } else if (!x.stages.length) {
    html += '<p class="muted">비교할 AI 단계가 없습니다.</p>';
  } else {
    const models = await fetchModelsByProvider().catch(() => ({}));
    const modelOpts = Object.entries(models).flatMap(([p, names]) => (names || []).map(n =>
      '<option value="' + escAttr(p + "|" + n) + '">' + esc(p + " · " + n) + "</option>")).join("");
    html += '<form class="pm-exp-form" id="pm-exp-form">' +
      '<div class="inline" style="flex-wrap:wrap;gap:0.4rem">' +
      '<label>단계 <select id="pm-exp-stage">' + x.stages.map(st => '<option value="' + st.id + '">' + st.seq_order + ". " + esc(st.name) + "</option>").join("") + "</select></label>" +
      '<label>바꿀 것 <select id="pm-exp-field">' + Object.entries(x.fields).map(([k, l]) => '<option value="' + k + '">' + esc(l) + "</option>").join("") + "</select></label>" +
      '<label>변경안 비율 <input class="u-w-45" id="pm-exp-share" type="number" min="' + x.share_range[0] + '" max="' + x.share_range[1] + '" value="20"> %</label></div>' +
      '<textarea id="pm-exp-value" rows="4" class="u-full u-mt-03" aria-label="변경안"></textarea>' +
      '<select id="pm-exp-model" hidden aria-label="변경안 모델"><option value="">모델 고르기</option>' + modelOpts + "</select>" +
      '<input id="pm-exp-note" placeholder="무엇을 기대하는지(선택 — 예: 검토 반려가 줄어드는지)" class="u-full u-mt-03">' +
      '<div class="actions"><button class="small primary" type="submit">비교 시작</button> <span class="muted" id="pm-exp-msg"></span></div></form>';
  }
  if (x.past.length) {
    const st = { adopted: "채택", stopped: "중단" };
    html += '<details><summary class="muted">지난 비교 실행 ' + x.past.length + "건</summary><ul>" + x.past.map(p =>
      "<li>" + esc(p.stage_name) + " · " + esc(p.field_label) + " · " + (st[p.status] || esc(p.status)) + " · " + esc(fmtTime(p.ended_at || p.created_at)) + "</li>").join("") + "</ul></details>";
  }
  slot.innerHTML = html;
  const msg = t => { const m = slot.querySelector("#pm-exp-msg"); if (m) m.textContent = t; };
  slot.querySelectorAll("[data-exp-end]").forEach(b => {
    b.onclick = async () => {
      const adopt = b.dataset.expEnd === "adopt";
      if (!(await confirmModal(adopt ? "변경안을 이 단계 설정에 저장하고 모든 실행에 쓰며 비교를 끝냅니다(변경 기록에 남아 되돌릴 수 있음). 계속할까요?"
        : "비교를 끝냅니다 — 단계 설정은 그대로입니다. 계속할까요?", { danger: !adopt }))) return;  // 같은 확인 창(2026-11-30)
      try { await api("POST", "/api/process-metrics/experiments/" + a.id + "/end", { adopt }); _pmLoadExperiments(slot, templateId); }
      catch (e) { msg(e.message); }
    };
  });
  const form = slot.querySelector("#pm-exp-form");
  if (!form) return;
  const fill = () => {
    const stage = x.stages.find(st => String(st.id) === form.querySelector("#pm-exp-stage").value);
    const field = form.querySelector("#pm-exp-field").value;
    const isModel = field === "model";
    form.querySelector("#pm-exp-value").hidden = isModel;
    form.querySelector("#pm-exp-model").hidden = !isModel;
    if (!isModel) form.querySelector("#pm-exp-value").value = stage ? stage[field] : "";  // 지금 값에서 고쳐 쓴다
  };
  form.querySelector("#pm-exp-stage").onchange = fill;
  form.querySelector("#pm-exp-field").onchange = fill;
  fill();
  form.onsubmit = async e => {
    e.preventDefault();
    const field = form.querySelector("#pm-exp-field").value;
    try {
      await api("POST", "/api/process-metrics/templates/" + templateId + "/experiments", {
        stage_id: Number(form.querySelector("#pm-exp-stage").value), field,
        value: field === "model" ? form.querySelector("#pm-exp-model").value : form.querySelector("#pm-exp-value").value,
        share: Number(form.querySelector("#pm-exp-share").value), note: form.querySelector("#pm-exp-note").value,
      });
      _pmLoadExperiments(slot, templateId);
    } catch (err) { msg(err.message); }
  };
}

// ── 결과가 쓸 만했나·잰 시간으로 본 가치(2026-11-30, AI Native 재분석 Phase C — `run_outcomes`) ──
async function _pmLoadOutcomes(slot, templateId) {
  if (!slot) return;
  let o;
  try { o = await api("GET", "/api/process-metrics/templates/" + templateId + "/outcomes?days=" + _pmDays); }
  catch (e) { slot.innerHTML = '<p class="muted">' + esc(e.message) + "</p>"; return; }
  const f = o.feedback, lg = o.logged, sg = o.suggestion;
  const vl = { edited: "고쳐 씀", unused: "못 씀" };
  const stageOpts = o.stages.map(s => '<option value="' + s.id + '">' + s.seq_order + ". " + esc(s.name) + "</option>").join("");
  slot.innerHTML = "<h3>결과가 쓸 만했나</h3>" +
    '<p class="muted">끝난 실행을 맡긴 사람이 업무 화면·인박스에서 답합니다. 맡긴 사람이 둘이면 더 나쁜 쪽으로 셉니다.</p>' +
    (f.rated ? '<div class="pm-tiles">' + _pmTile("쓸 만한 결과", _pmPct(f.usable_rate), "답한 " + f.rated + "건 / 완료 " + f.completed + "건") +
      _pmTile("그대로 씀", _pmPct(f.as_is_rate), f.as_is + "건") + _pmTile("고쳐 씀", String(f.edited), "건") + _pmTile("못 씀", String(f.unused), "건") + "</div>"
      : '<p class="muted">아직 답한 실행이 없습니다.</p>') +
    (f.reasons.length ? '<ul class="pm-fb-reasons">' + f.reasons.map(r => '<li><span class="gate-badge ' + (r.verdict === "unused" ? "gate-warn" : "gate-info") + '">' +
      vl[r.verdict] + "</span> " + esc(r.reason) + ' <span class="muted">' + esc(fmtTime(r.updated_at)) + "</span>" +
      (stageOpts ? ' <select data-fb-stage="' + r.run_id + '" aria-label="배운 점을 붙일 단계">' + stageOpts + '</select><button class="small" data-fb-lesson="' + r.run_id + '">배운 점 후보로</button>' : "") +
      "</li>").join("") + "</ul>" : "") +
    "<h3>잰 시간</h3>" +
    // 목표 시간(2026-11-30, `run_deadline`) — 넘길 것 같은 진행 중 실행을 맡긴 사람·책임자에게 알린다
    '<p class="pm-target"><label for="pm-target-input"><b>목표 시간</b> — 한 건을 이 안에 끝내야 함</label> <input class="u-w-6" id="pm-target-input" type="number" min="1" step="1" value="' +
      (o.target.target_minutes || "") + '" placeholder="분"> 분 <button class="small" id="pm-target-save">저장</button> ' +
      (o.target.target_minutes && o.target.completed ? '<span class="muted">목표 안에 끝남 ' + _pmPct(o.target.rate) + "(" + o.target.within + "/" + o.target.completed + "건)</span>" : "") +
      (o.typical_seconds ? ' <span class="muted">· 보통 완료까지 ' + _pmDur(o.typical_seconds) + "</span>" : "") + ' <span class="muted" id="pm-target-msg"></span></p>' +
    "<p>기준 시간: " + (o.baseline_minutes ? "<b>" + _pmDur(o.baseline_minutes * 60) + "</b> " + (o.baseline_source === "measured"
      ? '<span class="gate-badge gate-ok">기록 기반</span>' : '<span class="gate-badge">추정(직접 입력)</span>') : '<span class="muted">없음</span>') +
    (lg.runs_with_entries ? " · 이 프로세스 실행에 사람이 기록한 작업 시간 평균 <b>" + lg.mean_hours + "시간</b>(" + lg.runs_with_entries + "건)" : "") + "</p>" +
    (sg.minutes ? '<p class="pm-suggest">💡 <b>기준 시간 제안: ' + _pmDur(sg.minutes * 60) + "</b> — 파이프라인 없이 처리된 비슷한 요청 " + sg.similar +
      '건의 기록된 작업 시간 중앙값. <button class="small" id="pm-sg-apply">이 값으로 정하기</button> <span class="muted" id="pm-sg-msg"></span></p>'
      : '<p class="muted">기준 시간 제안: ' + esc(sg.reason || "") + "</p>");
  slot.querySelector("#pm-target-save").onclick = async () => {
    const raw = slot.querySelector("#pm-target-input").value.trim();
    try { await api("PUT", "/api/process-metrics/templates/" + templateId + "/target", { minutes: raw === "" ? null : Number(raw) }); _pmLoadOutcomes(slot, templateId); }
    catch (e) { slot.querySelector("#pm-target-msg").textContent = e.message; }
  };
  const apply = slot.querySelector("#pm-sg-apply");
  if (apply) apply.onclick = async () => {
    try { await api("POST", "/api/process-metrics/templates/" + templateId + "/baseline-suggestion/apply"); refresh(); }
    catch (e) { slot.querySelector("#pm-sg-msg").textContent = e.message; }
  };
  slot.querySelectorAll("[data-fb-lesson]").forEach(b => b.onclick = async () => {
    const runId = b.dataset.fbLesson, stage = slot.querySelector('[data-fb-stage="' + runId + '"]').value;
    try {
      await api("POST", "/api/process-metrics/templates/" + templateId + "/feedback-lesson", { run_id: Number(runId), stage_id: Number(stage) });
      b.disabled = true; b.textContent = "후보로 만듦 — 개선 제안에서 적용";
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

/* ---------- 목표별 성과(2026-12-01, AI Native Phase N — `goals.py`) ----------
   업무 요청·파이프라인을 회사 목표에 이어, 목표마다 아낀 시간·비용·순가치를 본다. 값은 프로세스 성과·자원 운용의 계산을 그대로 더한다. */
async function renderGoals(content) {
  const [rep, templates] = await Promise.all([api("GET", "/api/goals/report"), api("GET", "/api/pipeline-templates")]);
  const goals = rep.goals;
  const active = goals.filter(g => g.is_active);
  const hours = v => v === null || v === undefined ? "—" : v + "시간";
  const goalOpts = sel => '<option value="">— 목표 없음 —</option>' + active.map(g =>
    '<option value="' + g.id + '"' + (g.id === sel ? " selected" : "") + ">" + esc(g.name) + "</option>").join("");
  content.innerHTML =
    '<section class="card"><h2>목표별 성과</h2>' +
    helpBox('<ul class="muted help-list">' +
      "<li>회사 목표(예: 고객 응대 시간 30% 단축)를 만들고 <b>업무 요청</b>(업무 요청 목록의 \"목표\" 칸)과 <b>파이프라인</b>(아래 표)을 이으면, 목표마다 요청·끝난 일·아낀 시간·비용이 모입니다.</li>" +
      "<li><b>아낀 시간·순가치</b>는 이은 파이프라인의 프로세스 성과(기준 시간 × 끝난 실행, 최근 " + rep.period_days + "일), <b>비용</b>은 이은 업무 요청 할 일들의 AI 실측·인건비입니다.</li>" +
      "<li>다 끝난 목표는 <b>보관</b>하면 고르는 목록에서 빠지고 이 표에는 흐리게 남습니다.</li></ul>") +
    '<form class="inline" id="goal-form">' +
    '<input class="u-minw-16" id="goal-name" placeholder="목표 이름(예: 고객 응대 시간 단축)" required maxlength="80">' +
    '<input class="u-minw-16" id="goal-target" placeholder="목표치(선택 — 예: 2027년 상반기까지 30% 단축)" maxlength="200">' +
    '<button class="primary" type="submit">목표 만들기</button></form>' +
    table(["목표", "목표치", "업무 요청", "할 일(끝남/진행)", "파이프라인(실행)", "아낀 시간", "순가치", "비용(AI / 인건비)", "동작"],
      goals.map(g => [
        "<b>" + esc(g.name) + "</b>" + (g.is_active ? "" : ' <span class="gate-badge">보관됨</span>'),
        esc(g.target_note || "—"), String(g.briefs), g.tasks_done + " / " + g.tasks_open,
        g.pipelines + "개 (" + g.pipeline_runs + "건)", hours(g.hours_saved) + (g.net_hours !== null && g.net_hours !== undefined ? '<div class="muted">순효과 ' + hours(g.net_hours) + "</div>" : ""), _adMoney(g.net_value),
        _adMoney(g.ai_cost) + " / " + _adMoney(g.labor_cost),
        '<button class="small" data-goal-active="' + g.id + '" data-active="' + (g.is_active ? 0 : 1) + '">' + (g.is_active ? "보관" : "다시 쓰기") + "</button>",
      ]), { empty: "아직 목표가 없습니다 — 위에 이름을 적고 <b>목표 만들기</b>를 누르세요. 그다음 업무 요청과 파이프라인을 이으면 여기에 성과가 모입니다." }) +
    "</section>" +
    '<section class="card"><h3>파이프라인을 목표에 잇기</h3>' +
    // 가치 가설 카드(2026-12-17, 운영 표준 VAL-01·03) — 빈칸이 있어도 목표에 이을 수 있고 알리기만 한다(2026-12-19). 자동 승인은 다 채워야 켠다.
    '<p class="muted">파이프라인마다 <b>가치 가설 카드</b>를 채웁니다(낮은 위험 자동 승인은 다 채워야 켤 수 있습니다) — 무엇으로 가치를 내는지, 어떤 지표로 재는지, 지금 값과 목표·기한, 언제 그만둘지(손절 기준), 그만두면 어떻게 되돌리는지. 손절 기준을 바꾸면 이력이 남습니다.</p>' +
    table(["파이프라인", "목표", "가치 가설"], templates.filter(t => t.is_active).map(t => [esc(t.name),
      active.length ? '<select data-tpl-goal="' + t.id + '" data-prev="' + (t.goal_id || "") + '" aria-label="' + escAttr(t.name + " — 목표") + '">' + goalOpts(t.goal_id) + "</select>" : '<span class="muted">목표를 먼저 만드세요</span>',
      '<details data-vh="' + t.id + '"><summary class="small">카드 ▾</summary><div class="vh-body muted">펼치면 불러옵니다.</div></details>']),
      { empty: "파이프라인이 없습니다." }) +
    "</section>";

  document.getElementById("goal-form").addEventListener("submit", async ev => {
    ev.preventDefault();
    try {
      await api("POST", "/api/goals", { name: document.getElementById("goal-name").value, target_note: document.getElementById("goal-target").value });
      showMsg("global-msg", "목표를 만들었습니다 — 업무 요청 목록과 아래 표에서 이을 수 있습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  content.querySelectorAll("[data-goal-active]").forEach(btn => btn.onclick = async () => {
    try { await api("PATCH", "/api/goals/" + btn.dataset.goalActive, { is_active: btn.dataset.active === "1" }); refresh(); }
    catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  content.querySelectorAll("[data-tpl-goal]").forEach(sel => sel.onchange = async () => {
    try {
      const r = await api("PUT", "/api/pipeline-templates/" + sel.dataset.tplGoal + "/goal", { goal_id: sel.value ? Number(sel.value) : null });
      sel.dataset.prev = sel.value;
      const empty = r.value_card_missing || [];
      showMsg("global-msg", "파이프라인의 목표를 바꿨습니다." + (empty.length ? " 가치 가설 카드에 빈칸이 있습니다 — " + empty.join(", ") + "." : ""), "ok");
    } catch (e) { showMsg("global-msg", e.message, "error"); sel.value = sel.dataset.prev || ""; }
  });
  content.querySelectorAll("[data-vh]").forEach(box => box.addEventListener("toggle", () => { if (box.open) _loadValueHypothesis(box); }));
}

const _VH_FIELDS = [["value_source", "가치 원천", "예: 견적 작성 시간 단축"], ["metric", "지표", "예: 견적 1건 처리 시간"], ["baseline", "기준선", "예: 지금 평균 3시간(4주 측정)"],
  ["target", "목표", "예: 1시간 이하"], ["deadline", "기한", "예: 2027-03-31"], ["stop_rule", "손절 기준", "예: 기한까지 2시간 아래로 못 내리면 중단"],
  ["rollback", "되돌리는 방법", "예: 자동 승인 끄고 담당자 수작업으로"],
  // 비워도 카드는 다 채운 것으로 본다(VAL-09·02, 2026-12-19)
  ["start_check", "시작 조건(선택) — 책임자·반복 업무·기준선 잴 방법이 있나", "예: 책임자 김OO, 주 30건, 4주 처리 시간 기록"],
  ["candidate_note", "후보 비교(선택) — 가치·실현 가능성·위험·되돌림 점수", "예: 견적 4·4·3·5, 계약 검토 5·2·1·2 → 1점이 있어 제외"]];
async function _loadValueHypothesis(box) {
  const id = box.dataset.vh, body = box.querySelector(".vh-body");
  try {
    const [c, ad] = await Promise.all([api("GET", "/api/pipeline-templates/" + id + "/value-hypothesis"),
      api("GET", "/api/automated-decision-templates").catch(() => ({ template_ids: [], response_days: 30 }))]);
    const isAuto = ad.template_ids.includes(Number(id));
    body.classList.remove("muted");
    body.innerHTML = _VH_FIELDS.map(([k, label, ph]) => '<label>' + label + ' <input data-vh-field="' + k + '" maxlength="1000" value="' + escAttr(c[k] || "") + '" placeholder="' + escAttr(ph) + '"></label>').join("") +
      '<button class="small primary" data-vh-save>저장</button> ' + (c.complete ? '<span class="gate-ok">다 채움</span>' : '<span class="muted">빠진 칸: ' + esc(c.missing.join(", ")) + "</span>") +
      (c.stop_rule_history.length > 1 ? '<div class="muted">손절 기준 이력: ' + c.stop_rule_history.map(h => esc(h.after) + " (" + esc(h.by || "") + " · " + esc(fmtTime(h.at)) + ")").join(" → ") + "</div>" : "") +
      // 자동화된 결정 표시(2026-12-17, 운영 표준 PPL-05) — admin만 바꾼다
      '<div><label><input type="checkbox" data-ad-flag' + (isAuto ? " checked" : "") + (ME.role === "admin" ? "" : " disabled") +
      '> 개인에게 중대한 결정을 에이전트가 확정하는 파이프라인(자동화된 결정)</label> <span class="muted">켜면 결과물마다 대상자가 거부·설명을 요구할 수 있고, ' +
      ad.response_days + "일 안에 답해야 합니다.</span></div>";
    body.querySelector("[data-ad-flag]").onchange = async ev => {
      try { await api("PUT", "/api/pipeline-templates/" + id + "/automated-decision", { on: ev.target.checked }); showMsg("global-msg", "저장했습니다.", "ok"); }
      catch (e) { ev.target.checked = !ev.target.checked; showMsg("global-msg", e.message, "error"); }
    };
    body.querySelector("[data-vh-save]").onclick = async () => {
      const payload = {};
      body.querySelectorAll("[data-vh-field]").forEach(i => { payload[i.dataset.vhField] = i.value; });
      try { await api("PUT", "/api/pipeline-templates/" + id + "/value-hypothesis", payload); showMsg("global-msg", "가치 가설 카드를 저장했습니다.", "ok"); _loadValueHypothesis(box); }
      catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  } catch (e) { body.textContent = "불러오지 못했습니다: " + e.message; }
}
