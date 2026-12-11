/* global _aiNeedsApproval, api, confirmModal, esc, escAttr, label, scrollMotion, selectTab, showMsg, table */
/* exported _fetchAllTasksGroupedByBrief, _taskPickerOptionsHtml, renderAssignPicker, renderMatch */
/* ---------- 인력 매칭·배정 ---------- */

// 사용자 보고(2026-10-13, "할일 ID의 경우 의미없는 숫자로 할일을 찾아야
// 해(할일 아이디를 사전에 모르면 사용 불가)") — 원래는 숫자 입력칸에
// Task ID를 직접 타이핑해야 했다(어디서도 그 ID를 보여주지 않음).
// `GET /api/briefs/{id}/tasks`의 docstring조차 "Web UI가 매칭/배분
// 화면에서 브리프별 Task 목록을 골라야 한다"고 적어뒀는데 이 화면만
// 그 엔드포인트를 안 쓰고 있었다 — 브리프별로 묶은 select로 바꾼다.
async function _fetchAllTasksGroupedByBrief() {
  const briefs = await api("GET", "/api/briefs");
  const taskLists = await Promise.all(
    briefs.map(b => api("GET", "/api/briefs/" + b.id + "/tasks").catch(() => []))
  );
  return briefs.map((b, i) => ({ brief: b, tasks: taskLists[i] }));
}

function _taskPickerOptionsHtml(groups) {
  return groups.map(g => {
    if (!g.tasks.length) return "";
    const briefLabel = "#" + g.brief.id + " " + (g.brief.raw_text.length > 24 ? g.brief.raw_text.slice(0, 24) + "…" : g.brief.raw_text);
    const options = g.tasks.map(t =>
      '<option value="' + t.id + '">#' + t.id + " " + esc(t.role_name) + " (" + esc(label(t.status)) + ")</option>"
    ).join("");
    return '<optgroup label="' + escAttr(briefLabel) + '">' + options + '</optgroup>';
  }).join("");
}

// 배정할 일(2026-12-11) — 예전엔 모든 할 일이 든 긴 목록에서 하나를 골라 "찾기"를 눌렀다. 아직 담당이 없는 것만 보여 준다.
async function renderMatch(content) {
  const briefs = (await api("GET", "/api/briefs")).filter(b => !["done", "declined", "withdrawn"].includes(b.progress));
  const lists = await Promise.all(briefs.map(b => b.task_count ? api("GET", "/api/briefs/" + b.id + "/tasks").catch(() => []) : []));
  const short = t => { const s = String(t || "").replace(/\s*\[추천 실행 방식\].*$/s, ""); return s.length > 60 ? s.slice(0, 60) + "…" : s; };
  const rows = briefs.flatMap((b, i) => b.task_count
    ? lists[i].filter(t => t.status !== "done" && !t.assigned_count && !t.assignment_pending_count).map(t => ({ taskId: t.id, name: t.role_name, brief: b }))
    : [{ briefId: b.id, name: "(요청 전체)", brief: b }]);
  content.innerHTML = '<section class="card"><h2>사람·AI 배정</h2><p class="muted">아직 담당이 없는 업무입니다. 한 건씩 골라 사람·AI 에이전트·파이프라인·팀에 맡기세요.</p>' +
    table(["할 일", "업무 요청", "요청한 사람", "동작"], rows.map((r, i) => ["<b>" + esc(r.name) + "</b>", "#" + r.brief.id + " " + esc(short(r.brief.raw_text)),
      esc(r.brief.submitted_by_username || ""), '<button type="button" class="small" data-match-row="' + i + '">담당 정하기</button>']),
    { empty: "담당이 없는 업무가 없습니다 — 모두 배정됐습니다." }) + '<div id="match-result"></div></section>';
  content.querySelectorAll("[data-match-row]").forEach(btn => btn.onclick = () => {
    const r = rows[Number(btn.dataset.matchRow)];
    const box = document.getElementById("match-result");
    box.innerHTML = "<h3>" + esc(r.taskId ? r.name : short(r.brief.raw_text)) + " — 누구에게 맡길까요?</h3><div></div>";
    renderAssignPicker(box.lastElementChild, { taskId: r.taskId, briefId: r.briefId, onDone: () => selectTab("match", { preserveScroll: true }) });
    box.scrollIntoView({ block: "start", behavior: scrollMotion() });
  });
}

// containerId/onAssigned: 사용자 요청(2026-10-06, "팀 구성과 협업
// 프로세스를 하나의 화면으로 합치는 방안" → 옵션 C) — "업무 요청" 탭의
// 할 일 상세 패널에서도 같은 매칭 결과 표를 재사용하기 위해 일반화했다.
// 기본값을 기존 id로 둬서 "인력 매칭/배정" 탭의 기존 호출부는 그대로
// 둔다. `onAssigned`는 배정 요청 성공 직후 호출돼, 임베드한 쪽(할 일
// 상세 패널)이 자기 상태를 새로고침할 수 있게 한다(이 함수 자체는 그
// 화면 구조를 몰라도 된다).
// 사용자 요청(2026-11-02, "LLM judge로 추천 인력을 찾도록 개선,
// 추천인력이 없는 경우 기존의 사람/에이전트를 지정해 찾을 수 있도록
// 개선") — 배정 요청 버튼 클릭 처리를 공용 헬퍼로 뺐다. 원래
// `renderMatchResult()`의 매칭 결과 테이블에서만 쓰던 로직인데, 아래
// 수동 검색 결과 테이블에도 똑같이 필요해져 중복을 피하려고 분리했다
// (동작은 그대로 — 계정 미연결 경고 confirm, 배정 요청 POST, 성공 시
// onAssigned 콜백).
// 맡긴 뒤 무슨 일이 일어났는지 한 문장으로. 용량·부재 경고(2026-11-27, Phase A)는 막지 않고 알려 준다.
function _assignDoneMsg(result) {
  const warnings = [...(result.warnings || []), ...(result.start_error ? [result.start_error + " — 작업 화면에서 실행하세요."] : [])];
  showMsg("global-msg",
    (result.start_error ? "AI 에이전트에 맡겼습니다."
      : (result.waiting_for || []).length ? "맡겼습니다 — 앞선 할 일(" + result.waiting_for.join(", ") + ")이 끝나면 저절로 시작합니다."
      : result.job_id ? "AI 에이전트가 일을 시작했습니다 — 결과가 나오면 결재를 거쳐 알려 드립니다."
      : result.pipeline_run_id || result.run_id ? "파이프라인을 시작했습니다 — 계획이 나오면 결재를 거칩니다."
      : result.confirmed_by === "policy" ? "AI 에이전트 배정이 바로 확정됐습니다(조직 정책: AI 배정은 결재 없이 확정) — 결과물은 결재를 받습니다."
      : result.status === "confirmed" ? "배정이 결재 없이 바로 확정됐습니다 — 맡은 사람의 인박스에 전달됩니다."
      : "배정 요청을 보냈습니다 — 결재가 끝나면 시작합니다.") + (warnings.length ? " ⚠ " + warnings.join(" ") : ""),
    warnings.length ? "error" : "ok");
}

// 누구에게 맡길까 — 사람·AI 에이전트·파이프라인·팀을 한 목록에서(2026-12-11). 업무 요청을 통째로 맡기면(briefId) 할 일을 하나 만들어
// 배정까지 한 번에 하고, 할 일(taskId)이면 그 할 일에 배정한다. onDone(result)은 맡긴 뒤 부른다.
const _PICK_KINDS = { human: "사람", agent: "AI 에이전트", pipeline: "파이프라인", team: "팀" };
const _PICK_SHOW = 8;
async function renderAssignPicker(box, opts) {
  if (!box) return;
  box.innerHTML = '<p class="muted">맡길 곳을 찾는 중…</p>';
  let data;
  try {
    data = await api("GET", (opts.taskId ? "/api/tasks/" + opts.taskId : "/api/briefs/" + opts.briefId) + "/assign-options");
  } catch (e) { box.innerHTML = '<p class="msg error">' + esc(e.message) + "</p>"; return; }
  if (!box.isConnected) return;
  const items = data.items;
  let kind = "", query = "", all = false;
  const count = k => items.filter(i => i.type === k).length;
  box.innerHTML = '<div class="pick"><div class="pick-bar"><span class="pick-kinds" role="group" aria-label="종류">' +
    '<button type="button" class="small active" data-pick-kind="" aria-pressed="true">전체</button>' +
    Object.entries(_PICK_KINDS).filter(([k]) => count(k)).map(([k, l]) => '<button type="button" class="small" data-pick-kind="' + k + '" aria-pressed="false">' + l + " " + count(k) + "</button>").join("") +
    '</span><label><input type="checkbox" data-pick-important' + (data.important ? " checked" : "") + '> 중요한 업무 — 최종본도 상사들이 결재</label>' +
    '<input type="search" data-pick-q placeholder="이름·역할로 찾기" aria-label="이름·역할로 찾기"></div><ul class="pick-list"></ul><div class="pick-more"></div>' +
    (opts.taskId ? '<p class="muted">맞는 곳이 없나요? <button type="button" class="small" data-pick-llm>AI로 추천 받기(비용 발생)</button> ' : '<p class="muted">맞는 곳이 없나요? ') +
    '<button type="button" class="small" data-pick-new>새 AI 에이전트 만들기</button></p><div id="pick-llm-result"></div></div>';
  const list = box.querySelector(".pick-list"), more = box.querySelector(".pick-more");
  const draw = () => {
    const q = query.trim().toLowerCase();
    const found = items.filter(i => (!kind || i.type === kind) && (!q || (i.name + " " + i.detail + " " + (i.role || "")).toLowerCase().includes(q)));
    const shown = all || q ? found : found.slice(0, _PICK_SHOW);
    list.innerHTML = shown.map(i => {
      const btn = (text, start) => '<button type="button" class="small" data-pick="' + i.type + ":" + i.id + '" data-start="' + (start ? 1 : 0) + '" aria-label="' + escAttr(i.name + " — " + text) + '">' + esc(text) + "</button>";
      const actions = i.state ? '<span class="gate-badge ' + (i.state === "confirmed" ? 'gate-ok">배정됨' : 'gate-warn">결재 대기') + "</span>"
        : btn("맡기기 — " + i.effect + (i.cloud ? " · 비용 발생" : ""), true) + (i.type === "agent" && opts.taskId ? btn("배정만", false) : "");
      return '<li class="pick-row' + (i.recommended ? " pick-rec" : "") + '"><span class="pick-kind">' + _PICK_KINDS[i.type] + '</span><div class="pick-main"><b>' + esc(i.name) + "</b>" +
        (i.recommended ? ' <span class="gate-badge gate-ok">추천</span>' : "") + (i.over_capacity ? ' <span class="gate-badge gate-warn">업무 한도 초과</span>' : "") +
        (i.unlinked ? ' <span class="gate-badge gate-warn">계정 없음</span>' : "") + (i.detail ? '<div class="muted">' + esc(i.detail) + "</div>" : "") +
        '</div><div class="actions">' + actions + "</div></li>";
    }).join("") || '<li class="muted">맞는 것이 없습니다.</li>';
    more.innerHTML = found.length > shown.length ? '<button type="button" class="small">나머지 ' + (found.length - shown.length) + "개 보기</button>" : "";
    const moreBtn = more.querySelector("button");
    if (moreBtn) moreBtn.onclick = () => { all = true; draw(); };
    list.querySelectorAll("[data-pick]").forEach(b => b.onclick = () => assign(b));
  };
  const assign = async (btn) => {
    const [type, rawId] = btn.dataset.pick.split(":");
    const id = Number(rawId), item = items.find(i => i.type === type && i.id === id);
    if (item.unlinked && !(await confirmModal("이 사람은 로그인 계정이 연결돼 있지 않습니다 — 맡겨도 본인이 볼 방법이 없습니다(\"사람 인력 관리\"에서 계정을 먼저 연결하세요). 그래도 맡길까요?"))) return;
    box.querySelectorAll("[data-pick]").forEach(b => { b.disabled = true; });  // 두 번 눌러 할 일이 둘 생기지 않게
    const important = box.querySelector("[data-pick-important]").checked;
    const markImportant = async taskId => { if (important !== !!data.important) await api("PATCH", "/api/tasks/" + taskId + "/full-approval-line", { enabled: important }); };
    try {
      let result;
      if (!opts.taskId && type === "pipeline") {  // 요청한 사람의 이름으로 돈다
        result = await api("POST", "/api/briefs/" + opts.briefId + "/start-pipeline", { pipeline_template_id: id });
        await markImportant(result.task_id);
      } else {
        let taskId = opts.taskId;
        if (!taskId) taskId = opts.taskId = (await api("POST", "/api/briefs/" + opts.briefId + "/tasks", { tasks: [{ role_name: item.role || data.title }] })).tasks[0].id;
        await markImportant(taskId);
        result = await api("POST", "/api/tasks/" + taskId + "/assignments", { resource_type: type, resource_id: id, start: btn.dataset.start === "1" });
      }
      _assignDoneMsg(result);
      if (opts.onDone) await opts.onDone(result);
    } catch (e) {
      showMsg("global-msg", e.message, "error");
      box.querySelectorAll("[data-pick]").forEach(b => { b.disabled = false; });
    }
  };
  box.querySelectorAll("[data-pick-kind]").forEach(b => b.onclick = () => {
    kind = b.dataset.pickKind; all = false;
    box.querySelectorAll("[data-pick-kind]").forEach(x => { x.classList.toggle("active", x === b); x.setAttribute("aria-pressed", String(x === b)); });
    draw();
  });
  box.querySelector("[data-pick-q]").oninput = (e) => { query = e.target.value; draw(); };
  box.querySelector("[data-pick-new]").onclick = () => selectTab("jobs");
  const llm = box.querySelector("[data-pick-llm]");
  if (llm) llm.onclick = async () => {
    llm.disabled = true;
    try { renderMatchResult(opts.taskId, await api("POST", "/api/tasks/" + opts.taskId + "/match?use_llm_judge=true"), "pick-llm-result", opts.onDone); }
    catch (e) { showMsg("global-msg", e.message, "error"); }
    llm.disabled = false;
  };
  draw();
}

function _wireMatchAssignButtons(container, taskId, onAssigned) {
  container.querySelectorAll("[data-assign-id]").forEach(btn => {
    btn.onclick = async () => {
      if (btn.dataset.unlinked === "1" && !(await confirmModal(
        "이 사람은 로그인 계정이 연결돼 있지 않습니다 — 배정이 승인돼도 본인이 \"내 업무\"에서 확인할 방법이 없습니다. \"사람 인력 관리\"에서 계정을 먼저 연결하는 걸 권장합니다. 그래도 배정 요청하시겠습니까?"
      ))) return;
      try {
        const result = await api("POST", "/api/tasks/" + taskId + "/assignments", {
          resource_type: btn.dataset.assignType, resource_id: Number(btn.dataset.assignId), start: btn.dataset.assignStart === "1",
        });
        _assignDoneMsg(result);
        // 사용자 요청(2026-11-12, "업무를 요청하고, 협업공간에서
        // 진행과정과 결과물 확인이 어려워") — 결과(특히 셀프배정
        // 즉시확정 여부)를 콜백에 넘겨, 호출부가 "방금 확정됐으면
        // 바로 워크스페이스를 보여준다" 같은 판단을 할 수 있게 한다.
        if (onAssigned) onAssigned(result);
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}

// 점수의 까닭을 사람이 읽는 말로(2026-12-11 — {"availability":0.6,"cost":0.4}가 그대로 보였다)
const _MATCH_PARTS = { availability: "가용성", performance: "적합도", cost: "비용", skill_level: "스킬 수준", skill: "스킬" };
function _matchWhy(sc) {
  return Object.entries(sc.breakdown || {}).filter(([, v]) => typeof v === "number").map(([k, v]) => (_MATCH_PARTS[k] || k) + " " + Math.round(v * 100) + "점").join(" · ") || "-";
}
// 누르면 실제로 일어날 일을 단추에 적는다(2026-12-11 — "상사 결재"라고 적힌 단추가 바로 확정되기도 했다)
function _assignButtonsHtml(sc) {
  const c = sc.candidate;
  const btn = (text, start) => '<button class="small" data-assign-type="' + esc(c.type) + '" data-assign-id="' + c.id + '"' + (start ? ' data-assign-start="1"' : "") +
    ' data-unlinked="' + (c.type === "human" && c.user_id == null ? "1" : "0") + '">' + text + "</button>";
  if (c.type === "human") return btn(sc.direct ? "배정(바로 확정)" : "배정 요청(맡을 사람의 상사 결재)");
  if (c.type !== "agent") return btn("배정");
  const cost = sc.cloud ? " · 비용 발생" : "";
  const text = _aiNeedsApproval() ? "맡기기(결재 뒤 시작" + cost + ")" : "맡기고 바로 시작" + (sc.cloud ? "(비용 발생)" : "");
  return btn(text, true) + btn("배정만");
}

function renderMatchResult(taskId, result, containerId = "match-result", onAssigned) {
  const box = document.getElementById(containerId);
  // 사용자 보고(2026-11-02, 스크린샷 — "Cannot set properties of null
  // (setting 'innerHTML')") — 실측 원인: "AI로 추천 받기"에 진행 중
  // 표시가 없어 사용자가 응답을 기다리다 여러 번 눌렀고(서버 로그에
  // use_llm_judge=true 요청이 연달아 5건 찍힘), 그중 하나가 응답을
  // 기다리는 동안 다른 탭으로 이동해 이 컨테이너가 DOM에서 사라진
  // 뒤에 뒤늦게 응답이 와서 `box.innerHTML = ...`가 null에 쓰려다
  // 터졌다. 화면을 이미 벗어났으면 반영할 대상이 없으니 조용히
  // 무시한다(에러 아님).
  if (!box) return;
  if (result.generate_new) {
    const triedLlm = result.match_mode === "llm_judge_failed";
    box.innerHTML =
      '<p class="msg error">' + (triedLlm ? "AI 추천도 적합한 후보를 찾지 못했습니다." : "매칭되는 후보가 없습니다.") + '</p>' +
      (triedLlm
        ? ""
        : '<button class="small" id="' + containerId + '-llm-judge-btn">AI로 추천 받기(LLM 호출, 비용 발생 가능)</button>') +
      '<p class="muted">위 목록에서 직접 고르거나, 설정 → 리소스 관리에서 새 에이전트·사람을 등록하세요.</p>';
    const llmBtn = document.getElementById(containerId + "-llm-judge-btn");
    if (llmBtn) {
      llmBtn.onclick = async () => {
        // 위 버그의 근본 원인 수정 — 요청 중엔 버튼을 비활성화하고
        // 진행 중임을 표시해, 응답을 못 받았다고 오해해 여러 번
        // 누르는 일을 막는다.
        llmBtn.disabled = true;
        llmBtn.textContent = "AI 추천 받는 중…";
        try {
          const r2 = await api("POST", "/api/tasks/" + taskId + "/match?use_llm_judge=true");
          renderMatchResult(taskId, r2, containerId, onAssigned);
        } catch (e) {
          showMsg("global-msg", e.message, "error");
          llmBtn.disabled = false;
          llmBtn.textContent = "AI로 추천 받기(LLM 호출, 비용 발생 가능)";
        }
      };
    }
    return;
  }
  // 사용자 보고(2026-10-06, "매칭/배정 화면에도 계정 미연결 경고
  // 추가해줘") — 사람 후보가 로그인 계정과 연결 안 돼 있으면 배정·승인이
  // 돼도 당사자가 "내 업무"에서 그 일을 볼 방법이 없다. Agent는
  // 로그인 계정 개념이 없어 "해당없음"으로 둔다.
  const accountCell = (c) => {
    if (c.type !== "human") return '<span class="muted">해당없음</span>';
    return c.user_id != null
      ? "연결됨"
      : '<span class="gate-badge gate-warn">⚠ 미연결</span>';
  };
  // 사용자 보고(2026-10-13, "에이전트 ID만 노출되고 사람이름이나
  // 에이전트명이 표시되지 않는 경우도 있어") — `role`은 직무 타이틀이라
  // 같은 역할의 사람이 여럿이면 ID 숫자로만 구분해야 했다. "인력 검색"
  // 탭은 이미 사람 이름을 보여주고 있었는데(백엔드가 따로 조회해 끼워
  // 넣음) 이 매칭 결과 테이블만 빠져 있었다 — `ResourceCandidate.name`을
  // 추가해(`models.py`/`pool.py`) 똑같이 보여준다. Agent는 역할명이
  // 곧 식별자라 "-"로 둔다.
  // 사용자 요청(2026-10-27, "다룬 테이블도 ID 표기되는 것이 남아
  // 있는지 확인") — ResourceCandidate.code(human=employee_id,
  // agent=code)로 교체.
  box.innerHTML = table(
    ["순위", "타입", "코드", "이름", "역할", "가용", "비용", "점수", "근거", "계정", "동작"],
    result.top.map((sc, i) => [
      i + 1, esc(label(sc.candidate.type)), esc(sc.candidate.code || ("#" + sc.candidate.id)), esc(sc.candidate.name || sc.candidate.role), esc(sc.candidate.role),
      // 부하·부재·모델 대기(2026-11-27, Resource Management Phase A)
      (sc.candidate.is_available ? "가능" : "불가") +
        (sc.over_capacity ? ' <span class="gate-badge gate-warn">업무 한도 초과</span>' : "") +
        ((sc.notes || []).length ? '<div class="muted pm-note">' + sc.notes.map(esc).join(" · ") + "</div>" : ""),
      sc.candidate.cost,
      sc.score.toFixed(3) + (sc.exact_match ? " (역할 일치)" : (sc.rationale ? " (AI 추천)" : "")),
      // 사용자 요청(2026-11-02, "LLM judge로 추천 인력을 찾도록 개선") —
      // LLM이 근거(rationale)를 줬으면 그걸 사람이 읽는 문장으로
      // 보여주고, 기존 결정론적 매칭(rationale 없음)은 그대로 점수
      // breakdown JSON을 보여준다.
      esc(sc.rationale || _matchWhy(sc)) +
        (sc.candidate.performance_source ? '<div class="muted pm-note">적합도: ' + esc(sc.candidate.performance_source) + "</div>" : ""),
      accountCell(sc.candidate),
      '<div class="actions">' +
      _assignButtonsHtml(sc) +
      // "위임" 단추는 없앴다(2026-12-10) — AI 배정이 결재 없이 확정되면서 배정과 같은 일을 하는 단추가 둘이 됐다.
      '</div>',
    ])
  );
  _wireMatchAssignButtons(box, taskId, onAssigned);
}

