/* global _initGateRadarChart, _pmCost, _pmTile, api, esc, escAttr, helpBox, openWorkPanel, refresh */
/* global renderGateRadarChart, selectTab, table */
/* exported renderControlTower */
/* ---------- 통합 관제(2026-12-27, 사용자 요청 "현황 메뉴에 관제 항목 추가") ----------
   지금까지 "동작 중인 에이전트·토큰 소모량·부서별 활용·드리프트·보안 이슈"는 작업 목록 팝업(`openWorkPanel`)·
   모델 관리·비용·매니저 대시보드·운영 리뷰 다섯 화면에 흩어져 있었다. 이 화면은 그 다섯 화면을 대신하지
   않고(각 화면의 상세·조작 기능은 그대로 거기 둔다), 이미 있는 API 여덟 개를 한 화면에 요약판으로 모아
   "지금 뭐가 돌고 있고 어디에 문제가 있나"를 한눈에 보여 준 뒤, 더 볼 건 그 화면으로 보낸다(드릴다운).

   새로고침 — 1단(지금 이 순간)도 포함해 전부 "화면을 열거나 새로고침 버튼을 누를 때만" 값을 가져온다.
   1단만 몇 초 단위로 실시간 갱신하려면 헤더의 "⏳ 작업" 표시(`startWorkIndicator`, 8초 폴링)가 이미 있다 —
   같은 걸 이 화면에 또 두면 타이머 두 개를 탭을 벗어날 때마다 정리해야 해서, 범위를 좁혀 수동 새로고침만 둔다. */

let _ctDays = 30;
let _ctRiskFilter = "all";
let _ctDailyChart = null;

// 지연시간 표시(2026-12-27, 관제 개선 — `llm_usage.record`가 남기던 `duration_ms`를 처음으로 쓴다).
function _ctLatencyLabel(ms) {
  if (ms == null) return "—";
  return ms >= 1000 ? (ms / 1000).toFixed(1) + "초" : ms + "ms";
}

function _ctPeriodButtons() {
  return '<div class="pm-period" role="group" aria-label="기간">' + [7, 30, 90].map(d =>
    '<button class="small' + (d === _ctDays ? " active" : "") + '" data-ct-days="' + d + '" aria-pressed="' + (d === _ctDays) + '">' + d + "일</button>").join("") +
    ' <button class="small" id="ct-refresh">새로고침</button></div>';
}

// 이상 탐지 요약(2026-12-27, 관제 개선 — `daily_report()`의 `anomaly`: 그 전 7일 평균의 1.5배를 넘은 날).
function _ctAnomalyBadge(daily) {
  const flagged = daily.filter(d => d.anomaly);
  if (!flagged.length) return "";
  return ' <span class="gate-badge gate-warn">⚠ 이상 징후 ' + flagged.length + "일(" +
    flagged.map(d => d.day.slice(5)).join(", ") + ")</span>";
}

// 토큰 추이 — `llm_usage.daily_report()`. 입력·출력 토큰을 쌓은 막대(일자별). 이상 탐지된 날은 막대를 붉게.
function _ctInitDailyChart(daily) {
  const canvas = document.getElementById("ct-daily-canvas");
  if (!canvas) return;
  if (typeof Chart === "undefined") {
    canvas.insertAdjacentHTML("afterend", '<p class="muted">차트 라이브러리를 불러오지 못했습니다.</p>');
    return;
  }
  if (_ctDailyChart) { try { _ctDailyChart.destroy(); } catch (_) { /* 이미 사라진 canvas */ } }
  if (!daily.length) { canvas.insertAdjacentHTML("afterend", '<p class="muted">이 기간에 사용량이 없습니다.</p>'); return; }
  const barColor = (base) => daily.map(d => d.anomaly ? "rgba(217,74,74,0.85)" : base);
  _ctDailyChart = new Chart(canvas, {
    type: "bar",
    data: {
      labels: daily.map(d => d.day.slice(5)),
      datasets: [
        { label: "입력 토큰", data: daily.map(d => d.prompt_tokens), backgroundColor: barColor("rgba(74,144,217,0.75)"), stack: "tokens" },
        { label: "출력 토큰", data: daily.map(d => d.completion_tokens), backgroundColor: barColor("rgba(142,95,217,0.75)"), stack: "tokens" },
        { label: "평균 지연(초)", type: "line", yAxisID: "y1", data: daily.map(d => d.avg_latency_ms == null ? null : Math.round(d.avg_latency_ms / 100) / 10),
          borderColor: "rgba(217,95,74,0.9)", backgroundColor: "rgba(217,95,74,0.9)", spanGaps: true, tension: 0.2 },
      ],
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      scales: {
        x: { stacked: true },
        y: { stacked: true, beginAtZero: true, title: { display: true, text: "토큰" } },
        y1: { beginAtZero: true, position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "지연(초)" } },
      },
      plugins: {
        tooltip: {
          callbacks: {
            footer: (items) => {
              const d = daily[items[0].dataIndex];
              const costLine = d.cost_partial ? "그 날 비용은 단가 없는 모델이 섞여 일부만(" + _pmCost(d.cost, true) + ")" : "그 날 비용 " + _pmCost(d.cost, false);
              const lines = [costLine];
              if (d.avg_latency_ms != null) lines.push("평균 응답 지연 " + _ctLatencyLabel(d.avg_latency_ms));
              if (d.anomaly) lines.push("⚠ 평소(그 전 7일 평균)의 1.5배 넘게 썼습니다");
              return lines;
            },
          },
        },
      },
    },
  });
}

// 퍼센트 막대 한 칸(2026-12-27) — 폭(width)만 값마다 다르니 그 한 줄만 inline style, 나머지는 app.css의
// .ct-bar-track/.ct-bar-fill(색은 수정자 클래스) — 인라인 style을 늘리지 않는다(CI 상한, `test_phase259_ux_p2`).
// 색만으로 값을 전달하지 않도록(WCAG 1.4.1) role="img"+aria-label에 값을 그대로 적는다(`pm-bar`와 같은 방식).
function _ctBarHtml(pct, colorClass, label) {
  return '<span class="ct-bar-track" role="img" aria-label="' + escAttr(label) + '">' +
    '<span class="ct-bar-fill ' + colorClass + '" style="width:' + Math.round(pct * 100) + '%"></span></span>';
}

// 업무별 토큰 Top 10 — `llm_usage.work_report()`의 tasks를 그대로(이미 토큰 많은 순으로 정렬돼 온다).
function _ctTopTasksHtml(tasks) {
  const top = tasks.slice(0, 10);
  if (!top.length) return '<p class="muted">이 기간에 업무 맥락이 있는 호출이 없습니다.</p>';
  const max = Math.max(1, ...top.map(t => t.tokens));
  return top.map(t =>
    '<div class="stat-row"><span>#' + t.task_id + " " + esc(t.role_name || "") + (t.brief ? '<span class="muted"> · ' + esc(t.brief) + "</span>" : "") + '</span>' +
    _ctBarHtml(t.tokens / max, "ct-bar-blue", t.tokens.toLocaleString() + " 토큰") +
    '<span>' + t.tokens.toLocaleString() + (t.cost_partial ? "+" : "") + '</span></div>'
  ).join("");
}

// 부서별 AI 비중 — `ai_adoption.report()`. 길이는 AI 비중(파이프라인+Agent 직접 / 전체).
function _ctDeptRowsHtml(departments) {
  if (!departments.length) return '<p class="muted">부서가 지정된 사람이 없습니다.</p>';
  return departments.map(d =>
    '<div class="stat-row"><span>' + esc(d.department) + (d.not_started ? ' <span class="gate-badge gate-warn">시작 안 함</span>' : "") + '</span>' +
    _ctBarHtml(d.ai_share || 0, "ct-bar-green", "AI 비중 " + (d.ai_share === null ? "없음" : Math.round(d.ai_share * 100) + "%")) +
    '<span>' + (d.ai_share === null ? "—" : Math.round(d.ai_share * 100) + "%") + '</span></div>'
  ).join("");
}

// 드리프트·보안·품질 리스크 — `operating_review.portfolio()`의 `risks`가 2026-12-27부터 각 항목에
// `{kind, text}`를 담아 준다(예전엔 문장뿐이라 화면이 문구로 종류를 추정했다 — 그 휴리스틱은 지웠다).
const _CT_RISK_FILTERS = [["all", "전체"], ["drift", "드리프트"], ["security", "보안"], ["quality", "품질"]];
function _ctRiskFilterButtons() {
  return '<div class="pm-period" role="group" aria-label="리스크 종류">' + _CT_RISK_FILTERS.map(([k, l]) =>
    '<button class="small' + (k === _ctRiskFilter ? " active" : "") + '" data-ct-risk="' + k + '" aria-pressed="' + (k === _ctRiskFilter) + '">' + l + "</button>").join("") + "</div>";
}
function _ctRiskChip(r) {
  const cls = r.kind === "drift" ? "gate-warn" : r.kind === "security" ? "gate-warn" : r.kind === "quality" ? "gate-info" : "";
  return '<span class="gate-badge ' + cls + '">' + esc(r.text) + "</span>";
}
function _ctRiskRowsHtml(agents) {
  const withRisk = agents.filter(a => a.risks.length);
  const shown = _ctRiskFilter === "all" ? withRisk : withRisk.filter(a => a.risks.some(r => r.kind === _ctRiskFilter));
  return table(["에이전트", "책임자", "비용(" + _ctDays + "일)", "반려", "리스크"],
    shown.map(a => [
      esc(a.name || "#" + a.agent_id) + (a.status === "halted" ? ' <span class="gate-badge gate-warn">정지됨</span>' : ""),
      a.owner ? esc(a.owner) : '<span class="muted">없음</span>',
      _pmCost(a.cost, a.cost_partial),
      a.decided ? a.rejected + "/" + a.decided : "—",
      a.risks.map(_ctRiskChip).join(" "),
    ]),
    { empty: _ctRiskFilter === "all" ? "지금 리스크가 있는 에이전트가 없습니다." : "이 종류의 리스크가 있는 에이전트가 없습니다." });
}

// Gate 통과율 추세(2026-12-27, 관제 개선 — `scorecard()`가 이미 계산하던 `trend`를 `dashboard.team_average_gate_scores()`가
// 처음으로 돌려준다). 판정된 실행이 6건 미만이면 평가 도구가 `trend`를 안 준다 — 추세를 지어내지 않는다.
function _ctGateTrendHtml(tgs) {
  if (!tgs.trend) {
    return '<p class="muted">판정된 실행이 ' + (tgs.judged_runs || 0) + "건뿐입니다 — 추세는 6건부터 보여줍니다.</p>";
  }
  const pct = (x) => (x == null ? "—" : Math.round(x * 100) + "%");
  const changePts = Math.round(tgs.trend.change * 100);
  const degrading = changePts <= -5;  // 통과율이 5%p 넘게 떨어지면 경고
  const chip = '<span class="gate-badge' + (degrading ? " gate-warn" : "") + '">' +
    (degrading ? "내려가는 중" : "안정적") + "(" + (changePts > 0 ? "+" : "") + changePts + "%p)</span>";
  return '<p>통과율 추세(판정 ' + tgs.judged_runs + "건 중 앞/뒤 절반) " + pct(tgs.trend.earlier) + " → " + pct(tgs.trend.recent) + " " + chip + "</p>" +
    '<p class="muted">전체 통과율 ' + pct(tgs.pass_rate) + "</p>";
}

// 최근 실패한 작업(2026-12-27, 관제 개선 — `job_queue.failure_report`). 실패가 없으면 아무것도 안 그린다
// (타일의 "실패 0건"으로 이미 충분 — 빈 표를 또 보여줄 필요 없음).
function _ctFailureRowsHtml(failures) {
  if (!failures.recent.length) return "";
  return "<h3>최근 실패한 작업(" + failures.hours + "시간)</h3>" +
    table(["작업", "상태", "끝난 시각", "오류"], failures.recent.map(r =>
      [esc(r.kind), r.status === "interrupted" ? "서버 재시작으로 끊김" : "오류로 실패", esc(r.finished_at || ""), esc(r.error)]));
}

async function renderControlTower(content) {
  let work, daily, workUsage, adoption, dash, axes, portfolio, failures;
  try {
    [work, daily, workUsage, adoption, dash, axes, portfolio, failures] = await Promise.all([
      api("GET", "/api/work"),
      api("GET", "/api/llm-usage/daily?days=" + _ctDays),
      api("GET", "/api/llm-usage/work?days=" + _ctDays),
      api("GET", "/api/reports/ai-adoption?days=" + _ctDays),
      api("GET", "/api/dashboard"),
      api("GET", "/api/operating-review/six-axes"),
      api("GET", "/api/operating-review/portfolio"),
      api("GET", "/api/work/failures?hours=24"),
    ]);
  } catch (e) {
    content.innerHTML = '<section class="card"><h2>통합 관제</h2><p class="muted">불러오지 못했습니다: ' + esc(e.message) + "</p></section>";
    return;
  }
  const callsRunning = work.model_calls.filter(c => c.state === "running").length;
  const callsWaiting = work.model_calls.length - callsRunning;

  content.innerHTML =
    '<section class="card"><h2>통합 관제</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      "<li>지금 동작 중인 작업·토큰 소모량·부서별 AI 활용·운영 품질·드리프트·보안 신호를 한 화면에 모았습니다. 숫자는 화면을 열거나 새로고침을 누를 때 다시 가져옵니다(실시간 폴링 아님).</li>" +
      '<li>자세한 조작(작업 중단·드릴다운)은 각 화면으로 — 작업 중단은 <button class="small" data-ct-work>작업 목록</button>, 토큰·부서 상세는 "비용"·"AI 활용 현황", 품질·리스크 상세는 "운영 리뷰"에 그대로 있습니다.</li>' +
      "<li>드리프트·보안·품질 구분은 백엔드(운영 리뷰)가 매긴 것입니다 — 정지·책임자·수습 등 그 밖의 신호는 \"전체\"에서만 보입니다.</li>" +
      "<li>\"작업 실패율\"은 기간 선택과 무관하게 항상 최근 24시간 고정입니다 — 사람이 직접 중단한 작업은 실패로 세지 않습니다.</li>" +
      "<li>토큰 추이의 빨간 막대는 그 날 토큰 합계가 그 전 7일 평균의 1.5배를 넘은 날입니다 — 과거 기록이 7일치가 안 되면(서비스 초기 등) 표시하지 않습니다.</li>" +
      "</ul>"
    ) +
    '<div class="pm-tiles">' +
    _pmTile("실행 중인 작업", String(work.jobs.filter(j => j.status === "running").length), "대기 " + work.jobs.filter(j => j.status === "queued").length + "건") +
    _pmTile("모델 호출", String(callsRunning), "생성 중 · 대기 " + callsWaiting + "건") +
    _pmTile("결재 대기로 멈춤", String((work.waiting_approval || []).length), "파이프라인") +
    _pmTile("긴급정지된 에이전트", String(axes.risk.halted_agents), axes.risk.halted_agents ? "확인 필요" : "없음") +
    _pmTile("미해결 사고", String(axes.risk.open_incidents), "사고 대응 기록") +
    _pmTile("평균 응답 지연(" + _ctDays + "일)", _ctLatencyLabel(daily.avg_latency_ms), "모델 호출 하나당") +
    _pmTile("작업 실패율(24시간)", failures.failure_rate == null ? "—" : Math.round(failures.failure_rate * 100) + "%",
      failures.failed + "건 실패" + (failures.cancelled ? " · 중단 " + failures.cancelled + "건" : "")) +
    "</div>" +
    '<p><button type="button" class="small" data-ct-work>작업 목록 열기(중단 가능)</button></p>' +
    _ctFailureRowsHtml(failures) +
    "<h3>토큰 소모량 추이" + _ctAnomalyBadge(daily.daily) + "</h3>" + _ctPeriodButtons() +
    '<div class="pm-chart"><canvas id="ct-daily-canvas"></canvas></div>' +
    "<h3>업무별 토큰 Top 10(" + _ctDays + "일)</h3>" + _ctTopTasksHtml(workUsage.tasks) +
    (workUsage.unattributed.calls ? '<p class="muted">업무 맥락 없이 기록된 호출 ' + workUsage.unattributed.calls + "건(합계 " + workUsage.unattributed.tokens.toLocaleString() + " 토큰)은 위 목록에 안 들어갑니다.</p>" : "") +
    "<h3>부서별 AI 비중(" + _ctDays + "일)</h3>" + _ctDeptRowsHtml(adoption.departments) +
    '<p class="muted">인원 ' + adoption.total.people + "명 중 활동 " + adoption.total.active_people + "명" +
    (adoption.total.not_started.length ? " · 아직 시작 안 한 부서 " + adoption.total.not_started.length + "개" : "") +
    ' · <button class="small" data-go="aiadoption">AI 활용 현황에서 자세히</button></p>' +
    '<div class="dashboard-grid"><div class="card"><h3>조직 전체 평균 Gate 점수(표본 ' + dash.team_gate_scores.sample_count + "건)</h3>" +
    '<div class="u-text-center">' + renderGateRadarChart() + "</div>" +
    _ctGateTrendHtml(dash.team_gate_scores) + "</div></div>" +
    "<h3>드리프트·보안·품질 리스크(" + portfolio.agents.filter(a => a.risks.length).length + "/" + portfolio.agents.length + "개 에이전트)</h3>" +
    _ctRiskFilterButtons() +
    '<div id="ct-risk-table">' + _ctRiskRowsHtml(portfolio.agents) + "</div>" +
    '<p class="muted"><button class="small" data-go="opsreview">운영 리뷰에서 포트폴리오 전체 보기</button></p>' +
    "</section>";

  _initGateRadarChart(dash.team_gate_scores.gate_averages);
  _ctInitDailyChart(daily.daily);
  content.querySelectorAll("[data-go]").forEach(b => { b.onclick = () => selectTab(b.dataset.go); });
  content.querySelectorAll("[data-ct-work]").forEach(b => { b.onclick = openWorkPanel; });
  content.querySelectorAll("[data-ct-days]").forEach(b => { b.onclick = () => { _ctDays = Number(b.dataset.ctDays); refresh(); }; });
  content.querySelector("#ct-refresh").onclick = refresh;
  content.querySelectorAll("[data-ct-risk]").forEach(b => { b.onclick = () => { _ctRiskFilter = b.dataset.ctRisk; refresh(); }; });
}
