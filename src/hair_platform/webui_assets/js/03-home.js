/* global INBOX_LABELS, ME, _dueCell, _meIsDeveloper, api, approvalDecisionCardHtml, bindDecisionCards */
/* global bindResumeRunButtons, briefConfirmButton, briefProgressBadge, esc, escAttr, inboxBundles, inboxItemDetail */
/* global openTaskWorkspace, qs, refresh, renderConversationDetail, renderTaskList, scrollMotion, selectTab */
/* global showMsg, workTitleText */
/* exported _renderAgentDirectory, renderHome */
/* ---------- 홈(2026-11-23, P2-8) — 처리할 일 + AI에게 일을 맡기는 방법 + (admin) 관리 점검 ---------- */
async function renderHome(content) {
  const role = ME.role;
  const canManage = ["admin", "manager"].includes(role);
  const [inbox, cfg, notify, usage, worker, health, codeRun, myWork, briefs, started, aiValue, ctDaily] = await Promise.all([
    api("GET", "/api/inbox").catch(() => []),
    role === "admin" ? api("GET", "/api/admin/config-check").catch(() => null) : Promise.resolve(null),
    role === "admin" ? api("GET", "/api/integrations/notify").catch(() => null) : Promise.resolve(null),
    canManage ? api("GET", "/api/llm-usage?days=30").catch(() => null) : Promise.resolve(null),
    role === "admin" ? api("GET", "/api/admin/worker-status").catch(() => null) : Promise.resolve(null),  // P1-6 2단계
    role === "admin" ? api("GET", "/api/admin/connection-status").catch(() => null) : Promise.resolve(null),  // 연결 상태(2026-11-26, 2-3)
    role === "admin" ? api("GET", "/api/admin/code-run-status").catch(() => null) : Promise.resolve(null),  // 코드 테스트 실행(2026-11-28)
    api("GET", "/api/my-work").catch(() => []),  // 오늘 내 일(2026-11-28)
    api("GET", "/api/briefs?mine=true&limit=4").catch(() => []),  // 내가 낸 요청 네 건만(2026-11-28 — 예전엔 전체 목록)
    role !== "viewer" ? api("GET", "/api/me/getting-started").catch(() => null) : Promise.resolve(null),  // 첫날 점검표(역할별 — 2026-12-07)
    role !== "viewer" ? api("GET", "/api/me/ai-value?days=30").catch(() => null) : Promise.resolve(null),  // 내가 AI로 얻은 것(2026-12-01)
    // 관제 요약(2026-12-29, 개선 우선순위 제안 4번) — "지금 당장 문제 있나"는 관제 화면에만 있어 admin·manager가
    // 일부러 그 탭을 열어야만 알았다. 평소엔 아무것도 안 보여 "AI 처리 현황"처럼 늘 뜨는 배지로 무뎌지지 않게
    // 하고(2026-12-11 제거 사례), 최근 7일에 이상 징후가 있을 때만 한 줄 안내한다 — 짧은 기간만 보므로 가볍다.
    canManage ? api("GET", "/api/llm-usage/daily?days=7").catch(() => null) : Promise.resolve(null),
  ]);
  const count = type => inbox.filter(i => i.type === type).length;
  // 지금 내가 할 일(2026-12-07, UX P0-1) — 결재·사람 작업·실패·기한 같은 "내 차례"를 인박스와 같은 순서로 맨 위에.
  // 새로 맡은 일·기한은 아래 "내가 맡은 일" 목록에 기한과 함께 이미 있다 — 두 번 보이지 않게 뺀다.
  const myTurn = inbox.filter(i => i.section === "act" && !["assigned_to_me", "due_soon"].includes(i.type));
  const today = _homeTodayBlock(myWork, briefs, myTurn.length ? 0 : count("approval_pending"), myTurn,
    inbox.filter(i => i.section === "wait").length, inbox.filter(i => (i.section || "info") === "info").length);
  const ways = [
    { title: "빠르게 묻거나 초안 받기", when: "결재 없이 바로 답이 필요할 때 — 질문·요약·초안·코드 리뷰", how: "대화에서 그냥 묻거나 @에이전트이름으로 부르기 — 어떤 AI 에이전트가 있는지는 아래 \"누구에게 맡길까?\"", tab: "conversations", go: "대화 열기", show: true, dir: true },
    { title: "정식 업무로 맡기기", when: "결과를 결재받고 이력·품질 점검 점수를 남겨야 할 때", how: "위 입력창에 적고 원하는 결과를 \"검토받을 결과\"로 골라 [추천 받기] — 업무 요청으로 등록돼 담당 정하기·결과·확인으로 이어집니다(대화에서 「업무 요청으로 전환」도 가능)", tab: "briefs", go: "진행 중인 업무 요청 보기", show: role !== "viewer" },
    { title: "여러 단계를 자동으로", when: "보고서·제안서·사업 기획·소프트웨어 개발처럼 조사→작성→검증이 필요한 일", how: "위 입력창에서 원하는 결과를 \"정해진 절차대로\"로 골라 [추천 받기] — 맞는 기본 파이프라인으로 바로 실행하고, 계획 단계에서 한 번 승인한 뒤 끝나면 결과를 확인합니다", tab: "mywork", go: "맡은 일 열기", show: role !== "viewer" },
    { title: "반복 업무 자동화", when: "매주 실적 보고처럼 정해진 때마다 도는 일, 외부 시스템에서 호출", how: "연동 설정 — 정기 실행(admin/manager)·API 키·외부 알림(admin)", tab: "integrations", go: "연동 설정 열기", show: canManage },  // 정기 실행·외부 알림은 admin·manager 기능(2026-11-28)
  ].filter(w => w.show).map(w =>
    '<div class="home-way"><h3>' + esc(w.title) + '</h3><p class="muted">' + esc(w.when) + "</p><p>" + esc(w.how) + "</p>" +
    '<button class="small" data-go="' + w.tab + '">' + esc(w.go) + "</button>" +
"</div>"
  ).join("");
  const checks = [];
  if (cfg && cfg.length) checks.push('기본 구성과 다른 곳 ' + cfg.length + '건 — <button class="small" data-go="admin">사용자 관리에서 점검</button>');
  if (notify && !notify.webhook_url) checks.push('외부 알림 웹훅이 설정되지 않았습니다 — 결재 대기를 메신저로 받으려면 <button class="small" data-go="integrations">연동 설정</button>');
  (worker && worker.warnings || []).forEach(w => checks.push("⚠ " + esc(w)));
  (health && health.warnings || []).forEach(w => checks.push((w.startsWith("아직") ? "" : "⚠ ") + esc(w) + ' <button class="small" data-go="integrations">연동 설정</button>'));  // 작업 프로세스(2026-11-26, P1-6 2단계)
  if (codeRun && !codeRun.mode) checks.push("개발 결과물의 테스트를 실행하지 않습니다 — 격리 실행 환경(Docker)이 없어 테스트 결과가 늘 \"미평가\"입니다. 서버에 Docker를 설치하세요(위험을 알고 로컬 실행을 허용하려면 HAIR_ALLOW_LOCAL_CODE_RUN=1).");
    if (usage && usage.unpriced_models) checks.push("단가가 없는 모델 " + usage.unpriced_models + '개 — 실제 비용을 보려면 <button class="small" data-go="modelregistry">모델 등록</button>에서 단가 입력');
  const firstDay = _homeFirstDayBlock(started);
  const ctAnomalyDays = (ctDaily && ctDaily.daily || []).filter(d => d.anomaly);
  const ctNudge = canManage && ctAnomalyDays.length
    ? '<section class="card"><p><span class="gate-badge gate-warn">⚠ 최근 7일 중 ' + ctAnomalyDays.length + '일 비용·사용량 이상 징후(' +
      ctAnomalyDays.map(d => d.day.slice(5)).join(", ") + ')</span> <button class="small" data-go="controltower">관제에서 확인</button></p></section>'
    : "";
  content.innerHTML =
    // 맡은 일이 있으면 "오늘 내 일"이 먼저, 첫날 점검표는 그 다음(2026-11-28)
    // 제목도 다른 화면처럼 흰 상자 안에(2026-11-30, 사용자 보고 — "홈" 글자만 상자 밖에 나와 있었다)
    '<section class="card home-title"><h2>홈</h2><p class="muted">오늘 내 일과 AI에게 일 맡기기</p></section>' +
    // 맡기는 칸을 첫 화면 맨 위에(2026-12-18, UX 개선 P1-7) — 예전엔 할 일·첫날 점검표 아래 약 1,200px에 있어 처음 보는 화면 밖이었다.
    // AI에게 일 맡기기 마법사(2026-11-24, P2-8) — 한 문장으로 적으면 방법을 골라 주고 바로 시작한다.
    (role !== "viewer"
      ? '<section class="card home-ask"><h3>AI에게 일 맡기기</h3>' +
        '<p class="muted">한두 문장으로 적으면 맞는 방법을 이유와 함께 추천하고 바로 시작합니다.</p>' +
        // 2026-11-25(사용자 보고 — 입력창이 한쪽에 치우치고 버튼이 입력창에 붙어 어긋남): `.inline`이 flex가 아니라
        // `flex:1`이 안 먹었다. 입력창은 카드 너비 전체, 버튼은 그 아래 오른쪽에 따로 둔다(Ctrl/⌘+Enter로도 추천).
        // 원하는 결과(2026-12-07, UX 개선 P0-2b) — 방법이 아니라 받고 싶은 결과로 고른다(안 고르면 글로만 판단)
        '<div class="wizard-intent" role="radiogroup" aria-label="원하는 결과">' +
        [["", "알아서"], ["quick", "빠른 답·초안"], ["reviewed", "검토받을 결과"], ["process", "정해진 절차대로"]].map(([v, l]) =>
          '<label class="wizard-intent-opt"><input type="radio" name="wizard-intent" value="' + v + '"' + (v ? "" : " checked") + "> " + l + "</label>").join("") +
        "</div>" +
        '<div class="wizard-box"><textarea id="wizard-text" rows="3" placeholder="예: 3분기 부서 예산 집행 실적을 분석해 경영진 보고서를 써 줘 / 매주 월요일 지난주 실적 보고서 / 유지보수 계약서 손해배상 조항 검토"></textarea>' +
        // 바로 대화하기(2027-01-01, 사용성 개선 제안 — Claude·Muse처럼 결재·이력이 필요 없는 질문은 추천 단계 없이
        // 한 번에 대화를 연다. "추천 받기"는 결과를 결재·이력으로 남겨야 할 때만 쓰면 된다.
        '<div class="wizard-actions"><span class="muted">Ctrl(⌘)+Enter로도 추천받을 수 있습니다</span>' +
        '<button class="primary" id="wizard-go">추천 받기</button>' +
        '<button class="small" id="wizard-quick-chat" title="결재·이력이 필요 없는 질문이면 추천 단계 없이 바로 대화를 엽니다">바로 대화하기</button></div></div>' +
        '<div id="wizard-result"></div><p id="wizard-live" class="sr-only" aria-live="polite"></p></section>'
      : "") +
    ctNudge + today + firstDay +
    // "AI 처리 현황"(결재 대기·실패·미달 건수)은 없앴다(2026-12-11) — 위 "지금 내가 할 일"과 같은 것을 숫자로 한 번 더 보였다.
    _homeAiValueBlock(aiValue) +
    // 방법 설명은 접어 둔다(2026-12-18, UX 개선 P1-7 — 같은 설명이 첫날 점검표·입력 칸·이 카드에 세 번 나왔다)
    '<section class="card"><p><button class="small" data-agent-dir>🤖 누구에게 맡길까?</button> ' +
    '<span class="muted">어떤 AI 에이전트가 무슨 일을 하는지 찾아 바로 대화합니다.</span></p><div id="home-agent-dir"></div>' +
    '<details class="home-ways-more"><summary>AI에게 일을 맡기는 방법 — 네 가지 자세히</summary><div class="home-ways">' + ways + "</div>" +
    '<p class="muted">자세한 절차는 <button class="small" data-go="manual">이용 가이드</button>에 있습니다.</p></details></section>' +
    (role === "admin" ? '<section class="card"><h3>관리 점검</h3>' +
      (checks.length ? "<ul>" + checks.map(c => "<li>" + c + "</li>").join("") + "</ul>" : '<p class="muted">확인할 항목이 없습니다.</p>') +
      "</section>" : "");
  content.querySelectorAll("[data-go]").forEach(btn => btn.addEventListener("click", () => selectTab(btn.dataset.go)));
  content.querySelectorAll("[data-try-prompt]").forEach(b => b.addEventListener("click", () => {
    const box = document.getElementById("wizard-text");
    if (!box) return;
    box.value = b.dataset.tryPrompt;
    box.focus();
    box.scrollIntoView({ behavior: scrollMotion(), block: "center" });
  }));
  const fdClose = content.querySelector("[data-firstday-close]");
  if (fdClose) fdClose.onclick = () => { _lsSet("hair.firstday.hidden", "1"); fdClose.closest("section").remove(); };
  content.querySelectorAll("[data-agent-dir]").forEach(btn => btn.addEventListener("click", () => {
    const slot = document.getElementById("home-agent-dir");
    if (slot.innerHTML) { slot.innerHTML = ""; return; }
    _renderAgentDirectory(slot);
  }));
  _bindHomeMyTurn(content);
  bindResumeRunButtons(content);
  content.querySelectorAll("[data-open-task]").forEach(btn => btn.addEventListener("click", () => openTaskWorkspace(Number(btn.dataset.openTask))));
  const wizardBtn = document.getElementById("wizard-go");
  if (wizardBtn) wizardBtn.onclick = () => _runWizard(content);
  const wizardText = document.getElementById("wizard-text");
  if (wizardText && wizardBtn) wizardText.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); wizardBtn.click(); }
  });
  const quickChatBtn = document.getElementById("wizard-quick-chat");
  if (quickChatBtn) quickChatBtn.onclick = () => _quickChat(content);
}

// 바로 대화하기(2027-01-01, 사용성 개선 제안) — "추천 받기"의 `/api/wizard/recommend` 왕복 없이 바로 대화를 연다.
// `_startWizardPick`의 chat 경로를 그대로 쓴다(agent 전용 분기는 kind가 "agent"일 때만 타므로 안전하다).
async function _quickChat(content) {
  const text = document.getElementById("wizard-text").value.trim();
  if (!text) { showMsg("global-msg", "물어볼 내용을 먼저 적어 주세요", "error"); return; }
  const btn = document.getElementById("wizard-quick-chat");
  if (btn) btn.disabled = true;
  api("POST", "/api/ux/event", { kind: "home_quick_chat", key: "used" }).catch(() => {});
  try { await _startWizardPick({ kind: "chat" }, text); } catch (e) { showMsg("global-msg", e.message, "error"); }
  if (btn) btn.disabled = false;
}

// AI에게 일 맡기기(2026-11-24, P2-8) — 추천은 서버(`wizard.py`, LLM 없음), 실행은 기존 API를 이어 부른다
// (권한은 각 API가 그대로 확인). 대화 계열은 새 대화를 만들고(Agent면 초대까지) 입력창에 글을 채워 둔다 —
// 보내는 것은 사람이 확인하고 누른다.
async function _runWizard(content) {
  const text = document.getElementById("wizard-text").value.trim();
  const box = document.getElementById("wizard-result");
  if (!text) { showMsg("global-msg", "맡길 일을 먼저 적어 주세요", "error"); return; }
  let rec;
  const picked = content.querySelector('input[name="wizard-intent"]:checked');
  const intent = picked && picked.value ? picked.value : null;
  try { rec = await api("POST", "/api/wizard/recommend", intent ? { text, intent } : { text }); }
  catch (e) { showMsg("global-msg", e.message, "error"); return; }
  const icon = { chat: "💬", agent: "🤖", pipeline: "🔁", schedule: "⏰", brief: "📋" };
  const actionLabel = r => r.kind === "chat" ? "대화 열기" : r.kind === "agent" ? "이 에이전트와 대화 열기" : r.kind === "brief" ? "업무 요청으로 올리기"
    : r.kind === "schedule" ? "정기 실행 설정으로" : "업무로 만들고 바로 실행";
  box.innerHTML = (rec.tip ? '<p class="wizard-tip">💡 ' + esc(rec.tip) + "</p>" : "") +
    '<div class="u-mt-06 home-ways">' + rec.recommendations.map((r, i) =>
    '<div class="home-way"' + (r.recommended ? ' style="border-color:#2563eb"' : "") + ">" +
    "<h3>" + '<span aria-hidden="true">' + icon[r.kind] + "</span> " + esc(r.title) + (r.recommended ? ' <span class="badge-adminonly" style="background:#2563eb">추천</span>' : "") + "</h3>" +
    "<p>" + esc(r.why) + "</p>" + (r.note ? '<p class="muted">' + esc(r.note) + "</p>" : "") +
    (r.allowed ? '<button class="small' + (r.recommended ? " primary" : "") + '" data-wizard-pick="' + i + '">' + actionLabel(r) + "</button>" : "") +
    "</div>"
  ).join("") + "</div>";
  // 추천 수락률(2026-12-18, 개선 효과 기록) — 추천을 받았고, 고른 것이 맨 앞 추천이었나. 합계만.
  const top = rec.recommendations.find(x => x.recommended) || rec.recommendations[0];
  if (top) api("POST", "/api/ux/event", { kind: "wizard_shown", key: ["chat", "agent", "pipeline", "brief", "schedule"].includes(top.kind) ? top.kind : "other" }).catch(() => {});
  // 결과가 나왔다는 것을 화면 낭독기에 알리고, 키보드로 맡긴 사람은 바로 고를 수 있게 추천 버튼으로 옮긴다(2026-12-19, 접근성 점검)
  const live = document.getElementById("wizard-live");
  if (live) live.textContent = "추천 " + rec.recommendations.length + "가지" + (top ? " — 맨 앞 추천: " + top.title : "");
  const firstPick = box.querySelector("[data-wizard-pick].primary") || box.querySelector("[data-wizard-pick]");
  if (firstPick && document.activeElement && document.activeElement.id === "wizard-go") firstPick.focus();
  box.querySelectorAll("[data-wizard-pick]").forEach(b => b.onclick = async () => {
    const r = rec.recommendations[Number(b.dataset.wizardPick)];
    api("POST", "/api/ux/event", { kind: "wizard_pick", key: r === top ? "first" : "other" }).catch(() => {});
    b.disabled = true;
    try { await _startWizardPick(r, text); } catch (e) { showMsg("global-msg", e.message, "error"); b.disabled = false; }
  });
}

async function _startWizardPick(r, text) {
  if (r.kind === "chat" || r.kind === "agent") {
    const conv = await api("POST", "/api/conversations", { title: text.slice(0, 40) });
    if (r.kind === "agent") {
      await api("POST", "/api/conversations/" + conv.id + "/participants", { participant_type: "agent", participant_id: r.agent_id });
    }
    await selectTab("conversations");
    await renderConversationDetail(conv.id, "conversation-detail");
    const input = document.getElementById("conv-message-input");
    if (input) {
      input.value = (r.kind === "agent" ? "@" + r.role_name + " " : "") + text;
      input.focus();
    }
    showMsg("global-msg", "대화를 열고 메시지를 채워 두었습니다 — 확인 후 보내기를 누르세요.", "ok");
    return;
  }
  if (r.kind === "schedule") {
    await selectTab("integrations");
    const brief = document.getElementById("sch-brief");
    if (brief) { brief.value = text; brief.scrollIntoView({ block: "center" }); }
    showMsg("global-msg", "정기 실행 칸에 업무 내용을 채웠습니다 — 파이프라인·주기·시각을 고르고 추가하세요.", "ok");
    return;
  }
  if (r.kind === "brief") {  // 정식 업무(2026-12-07, P0-2b) — 업무 요청을 올리고 진행 보기로
    const brief = await api("POST", "/api/briefs", { raw_text: text });
    showMsg("global-msg", "업무 요청 #" + brief.id + "를 올렸습니다 — " + (["admin", "manager"].includes(ME.role)
      ? "아래에서 할 일로 나눠 배정하세요." : "상사의 인박스에 전달됩니다."), "ok");
    await selectTab("briefs");
    renderTaskList(brief.id);
    return;
  }
  // pipeline — 구성원도 바로 실행한다(2026-12-10). 시작하지 못하면(한도 등) 업무 요청은 남아 상사에게 전달된다.
  const brief = await api("POST", "/api/briefs", { raw_text: text });
  try {
    const run = await api("POST", "/api/briefs/" + brief.id + "/start-pipeline", { pipeline_template_id: r.template_id });
    showMsg("global-msg", run.status === "approval_requested" ? "업무 요청 #" + brief.id + "의 결재를 올렸습니다 — 승인되면 저절로 시작합니다."
      : "업무 요청 #" + brief.id + "로 '" + r.template_name + "'을 시작했습니다 — 아래 진행 화면에서 지켜보고, AI가 물으면 답해 주세요.", "ok");
    await openTaskWorkspace(run.task_id);  // 목록이 아니라 방금 시작한 업무로(2026-12-10)
  } catch (e) {
    await selectTab("briefs");
    showMsg("global-msg", "업무 요청 #" + brief.id + "는 올렸지만 바로 실행하지 못했습니다 — " + e.message, "error");
  }
}



/* 오늘 내 일(2026-11-28, 일반 사용자·신입 관점 Phase A-3) — 홈 첫 화면이 AI 운영 지표(실패·품질 점검)만 보여 "오늘 내가 할 일"이
   없었다. 내게 배정된 끝나지 않은 일(기한 지남 → 가까운 기한 순), 내 결재 대기, 내가 낸 업무 요청의 진행을 모은다. */
// 지금 내가 할 일(2026-12-07, UX P0-1) — 홈·인박스·결재·내 업무에 흩어져 있던 "내 차례"를 한 목록으로. 결재는 이 자리에서
// 판단 카드를 펼쳐 바로 결정하고, 나머지는 그 일을 여는 버튼 하나.
const HOME_MY_TURN_MAX = 5;

function _homeMyTurnPart(act) {
  if (!act.length) return "";
  const total = act.length;  // 건수는 인박스와 같게, 줄은 에이전트 알림을 묶음마다 하나로(2026-12-19)
  act = inboxBundles(act);
  const rest = act.slice(HOME_MY_TURN_MAX).reduce((n, i) => n + (i.items ? i.items.length : 1), 0);
  const rows = act.slice(0, HOME_MY_TURN_MAX).map(i => {
    const what = (INBOX_LABELS[i.type] || i.type) + (inboxItemDetail(i) ? " — " + inboxItemDetail(i) : "");
    const late = i.overdue ? ' <span class="gate-badge gate-warn">기한 지남</span>' : "";
    let action;
    if (i.type === "approval_pending") {
      action = '<button class="small" data-myturn-decide="' + i.approval_id + '">결정하기</button>';
    } else if (String(i.type).startsWith("human_step") && i.human_step_id) {
      // 사람 작업 단계(2026-12-07, UX 개선 P0-1b) — 인박스의 그 단계 입력 칸으로 바로(커서까지)
      action = '<button class="small" data-myturn-step="' + i.human_step_id + '">결과 적기</button>';
    } else if (i.type === "brief_new" && i.brief_id) {  // 새 업무 요청은 바로 담당 정하기로(2026-12-11)
      action = '<button class="small" data-brief-split="' + i.brief_id + '">담당 정하기</button>';
    } else if (i.type === "result_confirm") {
      action = '<span class="actions"><button class="small" data-open-task="' + i.task_id + '">결과 보기</button>' + briefConfirmButton(i.brief_id, i.run_id) + "</span>";
    } else if (i.type === "pipeline_failed" && i.run_id && ME.role !== "viewer") {  // 실패는 이유와 함께 바로 이어서(2026-12-18, P1-5)
      action = '<span class="actions"><button class="small" data-resume-run="' + i.run_id + '" data-resume-task="' + i.task_id + '">이어서 실행</button>' +
        '<button class="small" data-open-task="' + i.task_id + '">업무 열기</button></span>';
    } else if (i.task_id && !String(i.type).startsWith("human_step")) {
      action = '<button class="small" data-open-task="' + i.task_id + '">업무 열기</button>';
    } else {
      action = '<button class="small" data-go="inbox">처리하기</button>';
    }
    const why = i.type === "pipeline_failed" && i.reason ? '<div class="muted">' + esc(i.reason) + "</div>" : "";
    return "<li><span>" + (i.type === "pipeline_failed" ? "⚠ " : "") + esc(what) + late + why + "</span>" + action + "</li>" +
      (i.type === "approval_pending" ? '<li class="my-turn-slot" data-myturn-slot="' + i.approval_id + '" hidden></li>' : "");
  }).join("");
  return '<h4>지금 내가 할 일 ' + total + "건</h4>" +
    '<ul class="my-turn-list">' + rows + "</ul>" +
    (rest ? '<p><button class="small" data-go="inbox">나머지 ' + rest + "건 — 인박스에서 보기</button></p>" : "");
}

function _bindHomeMyTurn(content) {
  content.querySelectorAll("[data-myturn-step]").forEach(btn => btn.addEventListener("click", async () => {
    const id = btn.dataset.myturnStep;
    if ((await selectTab("inbox")) === false) return;
    const box = document.querySelector('#content [data-human-step-output="' + id + '"]');
    if (!box) { showMsg("global-msg", "이 단계는 이미 처리됐습니다.", "ok"); return; }
    const item = box.closest(".inbox-item");
    if (item) {
      item.hidden = false;
      const sec = item.closest(".inbox-section");
      if (sec) sec.hidden = false;
      item.classList.add("deep-hit");
    }
    box.scrollIntoView({ block: "center", behavior: scrollMotion() });
    box.focus({ preventScroll: true });
  }));
  let rows = null;
  content.querySelectorAll("[data-myturn-decide]").forEach(btn => btn.addEventListener("click", async () => {
    const id = Number(btn.dataset.myturnDecide);
    const slot = content.querySelector('[data-myturn-slot="' + id + '"]');
    if (!slot) return;
    if (!slot.hidden) { slot.hidden = true; slot.innerHTML = ""; return; }
    if (rows === null) {
      try { rows = await api("GET", qs("/api/approvals", { scope: "inbox" })); } catch (e) { showMsg("global-msg", e.message, "error"); return; }
    }
    const a = rows.find(r => r.id === id);
    if (!a) { selectTab("approvals"); return; }
    slot.hidden = false;
    slot.innerHTML = approvalDecisionCardHtml(a);
    bindDecisionCards(slot, [a], () => refresh(), { autoBriefs: 1 });
  }));
}

function _homeTodayBlock(myWork, briefs, approvalsWaiting, myTurn, waiting, notices) {
  const todayStr = new Date().toISOString().slice(0, 10);
  // 승인된 최종 결과가 있으면 끝난 일로 본다(2026-11-28 — 상태는 자동으로 '완료'가 되지 않는다)
  // 내가 낸 요청을 AI에 맡긴 일은 "내가 맡은 일"이 아니다(2026-12-18, 화면 중복 점검 — 맡긴 실패 건이 "내가 맡은 일 1건"으로 보였다)
  const open = (myWork || []).filter(w => w.task_status !== "done" && !w.has_final_result && !w.delegated_own_request);
  const seen = new Set();
  const tasks = open.filter(w => !seen.has(w.task_id) && seen.add(w.task_id)).sort((a, b) =>
    (a.due_date || "9999") < (b.due_date || "9999") ? -1 : (a.due_date || "9999") > (b.due_date || "9999") ? 1 : a.task_id - b.task_id);
  const overdue = tasks.filter(w => w.due_date && w.due_date < todayStr).length;
  const taskRows = tasks.slice(0, 6).map(w => "<li>" + esc(workTitleText(w.brief_title, w.role_name)) + " " + _dueCell(w.due_date, w.estimate_hours).replace(/<div[^>]*>.*<\/div>/, "") +
    ' <button class="small" data-open-task="' + w.task_id + '">열기</button></li>').join("");
  // 위 "지금 내가 할 일"에 이미 나온 요청은 다시 적지 않는다(2026-12-18, 화면 중복 점검 — 같은 요청이 홈 안에서 두 번 보였다)
  const inTurn = new Set((myTurn || []).map(i => i.brief_id || i.confirm_brief_id).filter(Boolean));
  const mine = (briefs || []).filter(b => b.submitted_by === ME.id && !inTurn.has(b.id)).slice(0, 4);
  const briefRows = mine.map(b => "<li>" + esc((b.raw_text || "").slice(0, 40)) + ((b.raw_text || "").length > 40 ? "…" : "") +
    " — " + briefProgressBadge(b.progress) + "</li>").join("");
  const parts = [];
  const turnPart = _homeMyTurnPart(myTurn || []);  // 결재·사람 작업·실패 같은 내 차례가 먼저(2026-12-07, UX P0-1)
  if (turnPart) parts.push(turnPart);
  if (tasks.length || !turnPart) parts.push("<h4>내가 맡은 일 " + tasks.length + "건" + (overdue ? ' <span class="gate-badge gate-warn">기한 지남 ' + overdue + "</span>" : "") + "</h4>" +
    (taskRows ? '<ul class="home-today-list">' + taskRows + "</ul>" + (tasks.length > 6 ? '<button class="small" data-go="mywork">전부 보기</button>' : "")
      : '<p class="muted">지금 맡은 일이 없습니다. 배정되면 기한과 함께 여기에 보입니다.</p>'));
  if (approvalsWaiting) parts.push('<h4>내 결재를 기다리는 건 ' + approvalsWaiting + '건</h4><button class="small primary" data-go="approvals">결재하러 가기</button>');
  if (mine.length) parts.push("<h4>내가 낸 업무 요청</h4><ul class=\"home-today-list\">" + briefRows + '</ul><button class="small" data-go="briefs">업무 요청 보기</button>');
  // 인박스에만 있는 것 — 내 차례가 아닌 기다리는 중·알림(2026-12-11)
  if (waiting || notices) parts.push('<p class="muted">인박스에 ' + [waiting ? "기다리는 중 " + waiting + "건" : "", notices ? "알림 " + notices + "건" : ""].filter(Boolean).join(" · ") +
    ' <button class="small" data-go="inbox">인박스 열기</button></p>');
  return '<section class="card home-today"><h3>오늘 내 일</h3>' + parts.join("") + "</section>";
}


/* 누구에게 맡길까(2026-11-28, 신입·일반 사용자 관점 Phase B-2) — 대화에서 @이름으로 부르려면 어떤 Agent가 무엇을 하는지
   알아야 하는데 Agent 목록은 admin·manager 전용이었다. 이름·하는 일·스킬로 찾고 바로 대화를 연다. 홈·대화 탭이 함께 쓴다. */
async function _renderAgentDirectory(slot) {
  slot.innerHTML = '<p class="muted">불러오는 중…</p>';
  let list;
  try { list = await api("GET", "/api/agent-directory"); } catch (e) { slot.innerHTML = '<p class="msg error">' + esc(e.message || "") + "</p>"; return; }
  const devDefault = await _meIsDeveloper();  // 개발자는 개발 Agent도 기본으로 보인다(2026-11-28)
  slot.innerHTML = '<div class="card agent-dir"><div class="ab-head"><b>누구에게 맡길까? — 에이전트 ' + list.filter(a => devDefault || !a.dev).length + "명</b>" +
    ' <button class="small" data-agent-dir-close>닫기</button></div>' +
    '<input type="search" class="agent-dir-q" placeholder="하고 싶은 일이나 낱말로 찾기 — 예: 요약, 메일, 계약, 엑셀" aria-label="에이전트 찾기">' +
    (list.some(a => a.dev) ? '<label class="muted"><input type="checkbox" class="agent-dir-dev"' + (devDefault ? " checked" : "") + '> 개발 에이전트도 보기(' + list.filter(a => a.dev).length + ")</label>" : "") +
    '<div class="agent-dir-list"></div></div>';
  const listEl = slot.querySelector(".agent-dir-list");
  const draw = (q) => {
    const k = (q || "").trim().toLowerCase();
    const showDev = !!(slot.querySelector(".agent-dir-dev") || {}).checked;
    const rows = list.filter(a => (showDev || !a.dev) && (!k || (a.role_name + " " + a.does + " " + a.skills.join(" ")).toLowerCase().includes(k)));
    listEl.innerHTML = rows.length ? rows.map(a =>
      '<div class="agent-dir-item"><div><b>@' + esc(a.role_name) + "</b>" + (a.does ? '<div class="muted">' + esc(a.does) + "</div>" : "") +
      (a.skills.length ? '<div class="agent-dir-skills">' + a.skills.map(s => '<span class="chip">' + esc(s) + "</span>").join("") + "</div>" : "") +
      '</div><button class="small" data-agent-dir-open="' + a.id + '">대화 열기</button></div>').join("")
      : '<p class="muted">맞는 에이전트가 없습니다 — 다른 낱말로 찾거나, 대화의 기본 AI에 그냥 물어보세요.</p>';
    listEl.querySelectorAll("[data-agent-dir-open]").forEach(b => b.onclick = async () => {
      const a = list.find(x => x.id === Number(b.dataset.agentDirOpen));
      b.disabled = true;
      try { await _startWizardPick({ kind: "agent", agent_id: a.id, role_name: a.role_name }, ""); }
      catch (e) { showMsg("global-msg", e.message, "error"); b.disabled = false; }
    });
  };
  draw("");
  slot.querySelector(".agent-dir-q").addEventListener("input", (ev) => draw(ev.target.value));
  const devBox = slot.querySelector(".agent-dir-dev");
  if (devBox) devBox.addEventListener("change", () => draw(slot.querySelector(".agent-dir-q").value));
  slot.querySelector("[data-agent-dir-close]").onclick = () => { slot.innerHTML = ""; };
}


/* 처음 써 보기(2026-11-28, 신입·일반 사용자 관점 Phase D-8) — 첫 화면에서 무엇부터 해 볼지 세 가지와 바로 넣어 볼 예시.
   1·2는 서버 기록으로, 3(Word로 받기·서식 복사)은 이 브라우저에 기억한다. 다 하거나 "그만 보기"면 숨긴다. */
function _lsGet(k) { try { return localStorage.getItem(k); } catch (_) { return null; } }
function _lsSet(k, v) { try { localStorage.setItem(k, v); } catch (_) { /* 저장 안 되는 브라우저 — 무시 */ } }

function _homeFirstDayBlock(started) {
  if (!started || _lsGet("hair.firstday.hidden")) return "";
  // 매니저·관리자(2026-12-07, UX 개선 P2-12) — 역할별 처음 할 일. 기록으로 체크되고, 다 하면 숨는다.
  if (started.steps && started.steps.length) {
    if (started.steps.every(s => s.done)) return "";
    const doneN = started.steps.filter(s => s.done).length;
    return '<section class="card home-firstday"><div class="ab-head"><h3>처음이라면 — ' + (ME.role === "admin" ? "관리자" : "매니저") +
      "가 먼저 할 일 " + doneN + "/" + started.steps.length + "</h3>" +
      ' <button class="small" data-firstday-close>그만 보기</button></div><ol>' +
      started.steps.map(s => "<li" + (s.done ? ' class="done"' : "") + ">" + (s.done ? "✅ " : "⬜ ") + "<b>" + esc(s.title) + "</b> — " + esc(s.how) +
        (s.done ? "" : ' <button class="small" data-go="' + escAttr(s.go) + '">열기</button>') + "</li>").join("") +
      "</ol></section>";
  }
  const saved = !!_lsGet("hair.firstday.saved");
  if (started.asked && started.delegated && saved) return "";
  const examples = ["이번 주 회의록을 정리해서 팀에 보낼 메일 초안을 써 줘", "엑셀에서 두 표를 사번으로 합치는 방법 알려 줘",
    "출장비 규정이 어떻게 돼?", "거래처 견적서 비교표를 만들어 줘"];
  const step = (done, title, how) => "<li" + (done ? ' class="done"' : "") + ">" + (done ? "✅ " : "⬜ ") + "<b>" + title + "</b> — " + how + "</li>";
  return '<section class="card home-firstday"><div class="ab-head"><h3>처음이라면 — 세 가지만 해 보세요</h3>' +
    ' <button class="small" data-firstday-close>그만 보기</button></div><ol>' +
    step(started.asked, "AI에게 물어보기", '대화를 열고 궁금한 것을 그냥 적어 보세요. <button class="small" data-go="conversations">대화 열기</button>') +
    step(started.delegated, "일 맡겨 보기", "아래 \"AI에게 일 맡기기\"에 할 일을 적고 [추천 받기] — 맞는 AI 에이전트·방법을 골라 줍니다.") +
    step(saved, "결과를 내 문서로", "AI 답변 옆 <b>Word로 받기</b>나 <b>복사</b>(서식째)로 메일·보고서에 바로 쓰세요.") +
    '</ol><p class="muted">예시를 누르면 입력창에 채워집니다: ' +
    examples.map(e => '<button class="small" data-try-prompt="' + escAttr(e) + '">' + esc(e) + "</button>").join(" ") + "</p></section>";
}


// 내가 AI로 얻은 것(2026-12-01, AI Native Phase P — `my_ai_value.py`) — 목표별 성과·AI 활용 현황은 관리자 화면이라 구성원은
// 자기 몫을 볼 곳이 없었다. 쓴 적이 없으면 상자를 그리지 않는다(빈 0 줄로 홈을 채우지 않게).
function _homeAiValueBlock(v) {
  if (!v || (!v.requests && !v.chats && !v.runs_completed)) return "";
  // "$0"·"—" 대신 무엇이 빠졌는지(2026-12-18, UX 개선 P2-13) — 단가를 모르면 "계산 안 됨", 기준 시간 없이 추정한 것은 "추정"이라고.
  const money = x => "$" + (x < 10 ? x.toFixed(2) : Math.round(x).toLocaleString());
  const costText = v.cost ? money(v.cost) + (v.unpriced_calls ? " + 계산 안 됨 " + v.unpriced_calls + "건" : "")
    : v.unpriced_calls ? "계산 안 됨 " + v.unpriced_calls + "건" : "$0";
  // 검토·재작업에 든 사람 시간을 뺀 순효과를 앞세운다(EVD-07, 2026-12-19) — 아낀 시간만 보이면 효과가 부풀려 보인다.
  const hoursText = v.hours_saved ? "약 " + v.net_hours + "시간" + (v.hours_estimated ? "(추정 " + v.hours_estimated + "시간 포함)" : "")
    : v.runs_without_baseline ? "기준 시간 없음" : "—";
  const stat = (n, label) => '<div class="home-stat"><b>' + n + "</b><span>" + label + "</span></div>";
  return '<section class="card"><h3>최근 ' + v.period_days + "일 내가 AI로 얻은 것</h3>" +
    '<div class="home-stats">' +
    stat(v.ai_requests + " / " + v.requests, "AI가 맡은 내 업무 요청") +
    stat(v.chats, "AI와 나눈 대화") +
    stat(esc(hoursText), "아낀 시간 − 검토 시간(끝난 실행 " + v.runs_completed + "건)") +
    stat(esc(costText), "쓴 AI 사용료") + "</div>" +
    '<p class="muted">아낀 시간은 파이프라인마다 적은 기준 시간(사람이 직접 하면 걸리는 시간)으로 세고, 사람이 검토·재작업한 시간(결재 1건 10분 추정)을 뺍니다' +
    (v.hours_saved ? " — " + v.hours_saved + "시간 − " + v.review_hours + "시간" : "") +
    (v.runs_estimated ? " — 기준 시간이 없는 " + v.runs_estimated + "건은 비슷한 요청의 실제 작업 시간으로 추정했습니다" : "") +
    (v.runs_without_baseline ? " — 기준 시간도 비슷한 기록도 없는 " + v.runs_without_baseline + "건은 세지 않았습니다(파이프라인 책임자가 기준 시간을 정하면 반영)" : "") +
    (v.unpriced_calls ? " · 모델 단가가 없는 AI 호출 " + v.unpriced_calls + "건은 사용료를 계산하지 못했습니다(모델 등록에서 단가 입력)" : "") + ".</p></section>";
}
