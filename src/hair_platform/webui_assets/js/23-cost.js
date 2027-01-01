/* global ME, _costCategoriesHtml, api, esc, helpBox, label, showMsg, table */
/* exported renderCost */
/* ---------- 비용 ---------- */

// AI 사용 한도(2026-11-25, P2-14) — 이번 달 사용·한도. 변경은 admin.
function _aiBudgetCardHtml(b) {
  if (!b) return "";
  const c = b.config;
  const money = v => (v === null || v === undefined) ? "제한 없음" : "$" + Number(v).toFixed(2);
  const bar = r => (r === null || r === undefined) ? "" :
    '<div class="progress-bar u-maxw-16rem"><div class="progress-bar-fill" style="width:' + Math.min(100, Math.round(r * 100)) + '%;' +
    (r >= 1 ? "background:var(--danger, #c0392b)" : (r >= c.warn_ratio ? "background:var(--warn, #d68910)" : "")) + '"></div></div>';
  const warn = (b.org_ratio !== null && b.org_ratio >= c.warn_ratio) ? ' <span class="gate-badge gate-warn">한도의 ' + Math.round(b.org_ratio * 100) + "%</span>" : "";
  const rows = (b.users || []).map(u => [
    esc(u.username || ("#" + u.user_id)), esc(u.role || ""), "$" + Number(u.cost).toFixed(4),
    u.ratio === null ? '<span class="muted">' + (u.role === "admin" ? "admin(사용자별 한도 제외)" : "-") + "</span>" : Math.round(u.ratio * 100) + "% " + bar(u.ratio),
  ]);
  const editable = ME.role === "admin";
  const inp = (id, v, ph) => '<input type="number" min="0" step="0.01" id="' + id + '" value="' + (v === null || v === undefined ? "" : v) + '" placeholder="' + ph + '" class="u-w-8"' + (editable ? "" : " disabled") + ">";
  return '<section class="card"><h2>AI 사용 한도(이번 달)</h2>' +
    '<p class="muted">이번 달(UTC 1일부터) 실제 AI 호출 비용 = 토큰 × "모델 등록" 단가입니다. 단가를 등록하지 않은 모델(로컬 Ollama 등)은 0으로 셉니다. 한도에 도달하면 그 사람(또는 조직 전체)의 AI 호출을 하지 않고 이유를 보여 줍니다. admin은 사용자별 한도에서 빠지고 조직 전체 한도만 적용됩니다.</p>' +
    "<p><b>조직 전체</b> $" + Number(b.org_cost).toFixed(4) + " / " + money(c.org_monthly_usd) + warn + bar(b.org_ratio) + "</p>" +
    '<form id="aib-form" class="inline" style="flex-wrap:wrap;gap:0.6rem">' +
    "<label>사용자별 한 달 한도(USD) " + inp("aib-user", c.user_monthly_usd, "제한 없음") + "</label>" +
    "<label>조직 전체 한 달 한도(USD) " + inp("aib-org", c.org_monthly_usd, "제한 없음") + "</label>" +
    '<label>경고 비율 <input class="u-w-5" type="number" min="0.1" max="1" step="0.05" id="aib-warn" value="' + c.warn_ratio + '"' + (editable ? "" : " disabled") + "></label>" +
    '<label><input type="checkbox" id="aib-viewer"' + (c.viewer_ai_allowed ? " checked" : "") + (editable ? "" : " disabled") + "> viewer도 대화에서 AI 호출 허용</label>" +
    (editable ? '<button class="small primary" type="submit">저장</button>' : '<span class="muted">변경은 admin만 할 수 있습니다.</span>') +
    "</form>" +
    (rows.length ? table(["사용자", "역할", "이번 달 비용", "사용자별 한도 대비"], rows) : '<p class="muted">이번 달 사용자별 기록이 아직 없습니다.</p>') +
    "</section>";
}

// 부서별 합계(2026-12-11) — 사람은 배치된 부서, 에이전트는 소속 부서(없으면 전사 공용)
function _costByDepartmentHtml(resources) {
  const sums = new Map();
  resources.filter(r => r.total_cost !== null && ["human", "agent"].includes(r.type)).forEach(r => {
    const key = r.department || (r.type === "agent" ? "전사 공용" : "부서 미지정");
    const row = sums.get(key) || { human: 0, agent: 0 };
    row[r.type] += r.total_cost;
    sums.set(key, row);
  });
  if (![...sums.values()].some(v => v.human || v.agent)) return "";
  return "<h3>부서별</h3>" + table(["부서", "사람", "AI 에이전트", "합계"], [...sums].map(([k, v]) => [esc(k), v.human, v.agent, v.human + v.agent]));
}

// 일별 비용 추이(2026-12-29, 개선 우선순위 제안 2번 — `llm_usage.daily_report()`는 이미 있어 관제 화면이
// 토큰 막대로 쓰고 있었는데, 정작 비용 화면엔 "최근 30일 합계" 한 숫자만 있고 날짜별로 늘고 있는지
// 줄고 있는지 볼 길이 없었다. 같은 API를 금액 축으로 다시 그린다. 막대 색으로 단가 미입력 날
// (cost_partial — 금액이 실제보다 적게 잡힘)과 이상 급증일(그 전 7일 평균의 1.5배, `llm_usage._ANOMALY_RATIO`)을
// 구분한다(관제 화면의 같은 판정을 재사용 — API가 이미 계산해 보내 준다).
function _costAnomalyBadge(daily) {
  const flagged = daily.filter(d => d.anomaly);
  if (!flagged.length) return "";
  return ' <span class="gate-badge gate-warn">⚠ 이상 급증 ' + flagged.length + "일(" +
    flagged.map(d => d.day.slice(5)).join(", ") + ")</span>";
}

function _costRenderDailyChart(daily) {
  if (!daily.length) return '<p class="muted">이 기간에 사용량이 없습니다.</p>';
  return '<div class="pm-chart"><canvas id="cost-daily-canvas"></canvas></div>';
}

let _costDailyChart = null;
function _costInitDailyChart(daily) {
  const canvas = document.getElementById("cost-daily-canvas");
  if (!canvas || !daily.length) return;
  if (typeof Chart === "undefined") {
    canvas.insertAdjacentHTML("afterend", '<p class="muted">차트 라이브러리를 불러오지 못했습니다.</p>');
    return;
  }
  if (_costDailyChart) { try { _costDailyChart.destroy(); } catch (_) { /* 이미 사라진 canvas */ } }
  _costDailyChart = new Chart(canvas, {
    type: "bar",
    data: {
      labels: daily.map(d => d.day.slice(5)),
      datasets: [{
        label: "일별 비용($)",
        data: daily.map(d => d.cost),
        backgroundColor: daily.map(d => d.anomaly ? "rgba(217,74,74,0.85)" : d.cost_partial ? "rgba(214,145,32,0.75)" : "rgba(63,163,77,0.75)"),
      }],
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      scales: { y: { beginAtZero: true, title: { display: true, text: "$" } } },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => "$" + ctx.parsed.y.toFixed(4),
            footer: (items) => {
              const d = daily[items[0].dataIndex];
              const notes = [];
              if (d.cost_partial) notes.push("단가 없는 모델이 섞여 실제보다 적게 잡힘");
              if (d.anomaly) notes.push("⚠ 평소(그 전 7일 평균)의 1.5배 넘게 썼습니다");
              return notes.join(" · ");
            },
          },
        },
      },
    },
  });
}

async function renderCost(content) {
  const [report, aiBudget] = await Promise.all([
    api("GET", "/api/cost-report"),
    api("GET", "/api/ai-budget").catch(() => null),
  ]);
  content.innerHTML = _aiBudgetCardHtml(aiBudget) + '<section class="card"><h2>예정 비용 — 단가 × 확정 배정(합계 ' + report.total_cost + ')</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>이 "합계"는 "단가(사람 인력·AI 에이전트 관리 화면에서 직접 넣는 값)" × "확정 배정 수"입니다.</li>' +
      '<li>실제로 AI 모델 사용료로 나간 금액이 아닙니다(에이전트 만들기·팀 실행·에이전트 실행 때 실제로 나간 API 비용은 이 리포트에 잡히지 않습니다).</li>' +
      '<li>즉 "일 시켰을 때 실제 API 비용"이 아니라 "이 인력을 계속 쓰면 예상되는 인건비/도입비" 관점의 숫자입니다.</li>' +
      '<li>팀(Team) 행은 단가·합계 개념이 없어("-") 확정 배정 수만 보여줍니다 — 팀의 비용은 그 멤버 에이전트/사람 행에 이미 개별로 집계돼 있습니다(중복 합산 방지).</li>' +
      '</ul>'
    ) +
    // 사용자 요청(2026-10-27, "비용의 ID도 agent code로 변경") — agent는
    // code, human은 employee_id(둘 다 없으면 "#id" 폴백).
    table(["타입", "코드", "이름", "역할", "단가", "확정 배정 수", "합계"], report.resources.map(r => [
      esc(label(r.type)), esc(r.code || ("#" + r.id)), esc(r.name || r.role), esc(r.role),
      r.cost_estimate === null ? "-" : r.cost_estimate, r.confirmed_assignments,
      r.total_cost === null ? "-" : r.total_cost,
    ])) + _costByDepartmentHtml(report.resources) + "</section>" +
    '<section class="card" id="cost-categories-section"><h2>비용 7범주</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="cost-daily-section"><h2>일별 비용 추이(최근 30일)</h2><p class="muted">불러오는 중…</p></section>' +
    '<section class="card" id="work-usage-section"><h2>실제 AI 사용료 — 업무별·에이전트별(최근 30일)</h2><p class="muted">불러오는 중…</p></section>';
  // 업무별 효율·비용(2026-11-23, P2-11 — `llm_usage.work_report`). 위 표(수동 단가 추정)와 달리
  // 실제 AI 모델 호출 기록을 업무·Agent에 붙여 센다.
  // 비용 7범주의 기준 화면(2026-12-18, 화면 중복 점검) — 자원 운용·분기 운영 리뷰는 한 줄과 이 화면 링크만 둔다
  api("GET", "/api/cost-categories").then(cats => {
    const sec = document.getElementById("cost-categories-section");
    if (sec) sec.innerHTML = "<h2>비용 7범주</h2>" + helpBox('<ul class="muted help-list"><li>AI 사용료·인건비처럼 금액으로 셀 수 있는 것만 금액을 보이고, 나머지는 0이 아니라 "측정 안 함"으로 둡니다.</li></ul>') +
      _costCategoriesHtml(cats).replace("<h4>비용 7범주</h4>", "");
  }).catch(e => { const sec = document.getElementById("cost-categories-section"); if (sec) sec.innerHTML = '<h2>비용 7범주</h2><p class="muted">' + esc(e.message) + "</p>"; });
  const box = document.getElementById("work-usage-section");
  const dailyBox = document.getElementById("cost-daily-section");
  try {
    const [w, daily] = await Promise.all([
      api("GET", "/api/llm-usage/work?days=30"),
      api("GET", "/api/llm-usage/daily?days=30"),
    ]);
    if (dailyBox) {
      dailyBox.innerHTML = "<h2>일별 비용 추이(최근 30일)" + _costAnomalyBadge(daily.daily) + "</h2>" +
        helpBox('<ul class="muted help-list"><li>그날 실제로 쓴 AI 모델 호출 금액의 합계입니다(아래 "업무별·에이전트별"과 같은 실제 사용료 — 위 표의 수동 단가 추정이 아닙니다).</li>' +
          '<li><span class="gate-badge gate-warn" style="background:rgba(214,145,32,0.75)" aria-label="주황 표시">■</span> 단가를 등록하지 않은 모델이 섞인 날 — 그만큼 금액이 실제보다 적게 잡힙니다.</li>' +
          '<li><span class="gate-badge gate-warn" style="background:rgba(217,74,74,0.85)" aria-label="빨강 표시">■</span> 그 전 7일 평균의 1.5배를 넘게 쓴 날(관제 화면과 같은 기준).</li></ul>') +
        _costRenderDailyChart(daily.daily);
      _costInitDailyChart(daily.daily);
    }
    const money = r => r.cost_partial ? (r.cost > 0 ? r.cost.toFixed(2) + " + 단가 미입력분" : "단가 미입력") : r.cost.toFixed(2);
    const fmtTok = n => n.toLocaleString();
    box.innerHTML = "<h2>실제 AI 사용료 — 업무별·에이전트별(최근 30일)</h2>" +
      helpBox(
        '<ul class="muted help-list">' +
        "<li>실제 AI 모델 호출 기록을 그 호출이 일어난 업무(할 일)·에이전트에 붙여 셉니다 — 위 표의 수동 단가 추정과 다른, 실제 사용량입니다.</li>" +
        '<li>금액은 "모델 등록"에 단가(100만 토큰당)를 입력한 모델만 계산합니다 — 단가가 없는 모델이 섞이면 "단가 미입력분"으로 표시합니다(금액을 지어내지 않습니다).</li>' +
        "<li>사람 결재는 이 업무의 결과물·파이프라인 단계 결재 중 실제로 승인/반려된 건수입니다 — 많을수록 사람 손이 많이 간 업무입니다.</li>" +
        "<li>이 기능이 생기기 전의 사용량과, 업무 밖에서 쓴 호출(대화의 기본 AI 등)은 아래 '업무에 연결되지 않은 사용량'으로 따로 셉니다.</li>" +
        "</ul>"
      ) +
      "<h3>업무별</h3>" +
      (w.tasks.length ? table(["할 일", "업무 요청", "LLM 호출", "토큰", "금액", "파이프라인 실행", "평균 소요(분)", "사람 결재", "결과물"],
        w.tasks.map(t => [
          "#" + t.task_id + " " + esc(t.role_name || ""), esc(t.brief || ""), t.calls, fmtTok(t.tokens), money(t),
          t.pipeline_runs, t.avg_run_minutes === null ? "-" : t.avg_run_minutes, t.human_decisions, t.deliverables,
        ])) : '<p class="muted">업무에 연결된 사용량이 아직 없습니다.</p>') +
      "<h3>에이전트별</h3>" +
      (w.agents.length ? table(["에이전트", "LLM 호출", "토큰", "금액"],
        w.agents.map(a => [esc(a.name || ("#" + a.agent_id)), a.calls, fmtTok(a.tokens), money(a)]))
        : '<p class="muted">에이전트에 연결된 사용량이 아직 없습니다.</p>') +
      '<p class="muted">업무에 연결되지 않은 사용량: 호출 ' + w.unattributed.calls + "건 · 토큰 " + fmtTok(w.unattributed.tokens) + "</p>";
  } catch (e) {
    if (dailyBox) dailyBox.innerHTML = '<h2>일별 비용 추이</h2><p class="muted">' + esc(e.message) + "</p>";
    box.innerHTML = '<h2>실제 AI 사용료</h2><p class="muted">' + esc(e.message) + "</p>";
  }
  const aibForm = document.getElementById("aib-form");
  if (aibForm && ME.role === "admin") aibForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const val = id => { const v = document.getElementById(id).value; return v === "" ? null : Number(v); };
    try {
      await api("PUT", "/api/ai-budget", {
        user_monthly_usd: val("aib-user"), org_monthly_usd: val("aib-org"),
        warn_ratio: Number(document.getElementById("aib-warn").value),
        viewer_ai_allowed: document.getElementById("aib-viewer").checked,
      });
      showMsg("global-msg", "AI 사용 한도를 저장했습니다 — 다음 AI 호출부터 적용됩니다.", "ok");
      renderCost(content);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

