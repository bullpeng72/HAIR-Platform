/* global ME, ORG_POLICY, _homeWizardLink, _wsBack, _wsFocus, api, confirmModal, currentTab, esc, escAttr, fmtTime */
/* global helpBox, initSkillPicker, label, openTaskWorkspace, refresh, renderAssignPicker, renderCollabWorkspace */
/* global runFeedbackHtml, scrollMotion, selectTab, setScreenAddress, showMsg, skillDatalistHtml, skillPickerHtml */
/* global statusBadge, table, textInputModal */
/* exported _aiNeedsApproval, _briefTaskCount, briefConfirmButton, briefProgressBadge, newBriefCardHtml */
/* exported renderBriefs, renderTaskList, taskChangesButton */
/* ---------- 업무 요청/할 일 ---------- */

// 업무 요청의 진행(2026-12-10, 서버 `brief_flow.progress_map`) — [이름, 배지 색]
const BRIEF_PROGRESS = { waiting: ["접수 대기", "gate-info"], in_progress: ["진행 중", "gate-info"], approval: ["결재 대기", "gate-warn"],
  confirm: ["확인 필요", "gate-warn"], done: ["완료", "gate-ok"], declined: ["돌려받음", "gate-warn"], withdrawn: ["거둠", "gate-info"] };
function briefProgressBadge(p) {
  const [name, cls] = BRIEF_PROGRESS[p] || [p, "gate-info"];
  return '<span class="gate-badge ' + cls + '">' + esc(name) + "</span>";
}
// 상태 한 줄(2026-12-18, UX 개선 8번) — 목록의 진행 배지와 같은 다섯 단계를 업무 한 건 화면 머리에도. 지금 단계만 칠하고
// 지난 단계는 "지남"으로. 돌려받음·거둠은 흐름 밖이라 배지 하나로 둔다. 결재 단계는 결재가 없는 일이면 건너뛴 채로 지나간다.
const BRIEF_PHASES = ["waiting", "in_progress", "approval", "confirm", "done"];
function briefPhaseLine(p) {
  const at = BRIEF_PHASES.indexOf(p);
  if (at < 0) return briefProgressBadge(p);
  return '<ol class="brief-stepper brief-phases" aria-label="업무 진행 — 지금 ' + escAttr(BRIEF_PROGRESS[p][0]) + '">' + BRIEF_PHASES.map((k, i) =>
    '<li class="step step-' + (i < at || p === "done" ? "done" : i === at ? "part" : "todo") + '"' + (i === at ? ' aria-current="step"' : "") +
    '><span class="step-dot"></span>' + (i === at ? "<b>" + esc(BRIEF_PROGRESS[k][0]) + "</b>" : esc(BRIEF_PROGRESS[k][0])) + "</li>").join("") + "</ol>";
}
function _briefPlainText(t) { return String(t || "").replace(/\s*\[추천 실행 방식\].*$/s, ""); }
// 결재와 헷갈리지 않게(2026-12-22, IA·사용성 분석 P1) — 결재를 거친 일도 안 거친 일도 마지막엔 똑같이 이
// 단추가 뜬다. "결재까지 받았는데 왜 또 확인하나"는 의문이 들지 않도록, 결재와는 다른 절차임을 말로 밝힌다.
function briefConfirmButton(briefId, runId) {
  return briefId ? '<button type="button" class="small" data-brief-confirm="' + briefId + '"' + (runId ? ' data-confirm-run="' + runId + '"' : "") +
    ' title="결재와는 별개입니다 — 결과가 맞는지 요청한 사람이 마지막으로 보고 확인해야 업무가 끝납니다">확인했습니다 — 완료</button>' : "";
}
function taskChangesButton(taskId) {
  return taskId ? '<button type="button" class="small" data-task-changes="' + taskId + '">고쳐 주세요</button>' : "";
}
function _briefStartButton(briefId, tpl) {
  return tpl ? '<button type="button" class="small" data-brief-start="' + briefId + '" data-template="' + tpl.id + '">추천대로 바로 실행 — ' + esc(tpl.name) + "</button>" : "";
}
// 구성원이 올린 새 업무 요청 카드(인박스) — 추천 파이프라인으로 바로 시작하거나, 할 일로 나누거나, 돌려보낸다.
function newBriefCardHtml(item) {
  return '<div class="deliverable-card"><div><b>📥 새 업무 요청</b> · ' + esc(item.requested_by_username || "") + ' <span class="muted">' + esc(fmtTime(item.created_at)) + "</span></div>" +
    '<p class="u-prewrap">' + esc(item.brief_text || "") + "</p>" +
    '<div class="actions">' + _briefStartButton(item.brief_id, item.suggested_template) +
    '<button type="button" class="small" data-brief-split="' + item.brief_id + '">담당 정하기</button>' +
    '<button type="button" class="small" data-brief-decline="' + item.brief_id + '">돌려보내기</button></div></div>';
}
// 업무 요청 단추들 — 인박스·업무 요청 화면이 같이 쓴다(문서 하나에 한 번만 단다).
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-brief-start],[data-brief-split],[data-brief-decline],[data-brief-withdraw],[data-brief-edit],[data-brief-confirm],[data-assignment-decline],[data-task-changes]");
  if (!btn) return;
  const d = btn.dataset;
  const post = async (path, body, done) => {
    await api("POST", path, body || {});
    showMsg("global-msg", done, "ok");
    refresh();
  };
  btn.disabled = true;
  try {
    if (d.briefStart) {
      const r = await api("POST", "/api/briefs/" + d.briefStart + "/start-pipeline", { pipeline_template_id: Number(d.template) });
      showMsg("global-msg", r.status === "approval_requested" ? "결재를 올렸습니다 — 승인되면 저절로 시작합니다." : "시작했습니다 — 요청한 사람에게 진행 상황이 전달됩니다.", "ok");
      await openTaskWorkspace(r.task_id);
      return;
    }
    if (d.briefSplit) {
      await selectTab("briefs");
      const split = document.querySelector('[data-decompose="' + d.briefSplit + '"]');
      if (split) split.click();
      return;
    }
    if (d.briefDecline) {
      const reason = await textInputModal({ title: "업무 요청 돌려보내기", label: "사유 — 요청한 사람에게 전달됩니다", okText: "돌려보내기" });
      if (reason) await post("/api/briefs/" + d.briefDecline + "/decline", { reason }, "사유와 함께 돌려보냈습니다.");
    } else if (d.briefWithdraw) {
      if (await confirmModal("이 업무 요청을 거둡니다. 계속할까요?")) await post("/api/briefs/" + d.briefWithdraw + "/withdraw", null, "업무 요청을 거뒀습니다.");
    } else if (d.briefEdit) {
      const text = await textInputModal({ title: "업무 요청 고치기", label: "맡길 일", value: d.text || "", okText: "저장", rows: 6 });
      if (text) {
        await api("PATCH", "/api/briefs/" + d.briefEdit, { raw_text: text });
        showMsg("global-msg", "업무 요청을 고쳤습니다.", "ok");
        refresh();
      }
    } else if (d.briefConfirm) {
      await api("POST", "/api/briefs/" + d.briefConfirm + "/confirm", {});
      showMsg("global-msg", "업무를 완료로 닫았습니다.", "ok");
      await selectTab(currentTab, { preserveScroll: true });
      // 확인한 뒤에 한 번만 묻는다(2026-12-18, UX 개선 P1-6) — 예전엔 확인 카드마다 평가 단추가 함께 있었다
      const box = document.getElementById("content");
      if (d.confirmRun && box) box.insertAdjacentHTML("afterbegin", '<section class="card after-confirm">' + runFeedbackHtml(d.confirmRun, null) + "</section>");
    } else if (d.taskChanges) {
      const reason = await textInputModal({ title: "고쳐 주세요", label: "무엇을 어떻게 고칠까요? — 맡은 쪽에 전달됩니다", okText: "보내기", rows: 4 });
      if (reason) await post("/api/tasks/" + d.taskChanges + "/request-changes", { reason }, "고칠 점을 보냈습니다 — 새 결과가 나오면 다시 알려 드립니다.");
    } else if (d.assignmentDecline) {
      const reason = await textInputModal({ title: "맡기 어렵습니다", label: "사유 — 맡긴 사람에게 전달됩니다", okText: "돌려주기" });
      if (reason) await post("/api/assignments/" + d.assignmentDecline + "/decline", { reason }, "맡긴 사람에게 돌려줬습니다.");
    }
  } catch (e) { showMsg("global-msg", e.message, "error"); }
  btn.disabled = false;
});

async function renderBriefs(content) {
  const supervisor = ["admin", "manager"].includes(ME.role);
  const canWrite = ["admin", "manager", "member"].includes(ME.role);
  const isAdmin = ME.role === "admin";
  const [briefs, goals] = await Promise.all([api("GET", "/api/briefs"), api("GET", "/api/goals").catch(() => [])]);
  // 목표(2026-12-01, AI Native Phase N) — 목표가 하나라도 있으면 "목표" 칸. 낸 사람·admin·manager는 바로 고른다(viewer는 보기만).
  const goalName = id => (goals.find(g => g.id === id) || {}).name || "";
  const goalCell = b => {
    const canSet = ME.role !== "viewer" && (["admin", "manager"].includes(ME.role) || b.submitted_by === ME.id);
    if (!canSet) return esc(goalName(b.goal_id) || "—");
    return '<select data-brief-goal="' + b.id + '" aria-label="' + escAttr("업무 요청 #" + b.id + " — 목표") + '"><option value="">— 없음 —</option>' +
      goals.map(g => '<option value="' + g.id + '"' + (g.id === b.goal_id ? " selected" : "") + ">" + esc(g.name) + "</option>").join("") + "</select>";
  };
  // 일 맡기는 입구는 홈 하나로(2026-11-27, 사용성 평가 2번) — 홈·대화·업무 요청 세 곳이 같은 일을 다른 방식으로 받아
  // 무엇부터 할지 헷갈렸고, 여기 입력칸은 "한 줄에 역할 하나씩"처럼 시스템 구조를 먼저 알라고 했다. 새 일은 홈에서
  // 방식(빠른 질문·정식 업무·여러 단계·정기)을 추천받아 시작하고, 이 화면은 목록·진행 확인 중심으로 둔다. 역할을 이미 아는
  // 사람을 위한 직접 등록 폼은 "직접 등록(고급)"으로 접어 둔다.
  let html = "<section class=\"card\"><h2>" + (supervisor ? "업무 요청" : "맡긴 일") + "</h2>";
  if (canWrite) {
    html += '<div class="start-here"><p>새 일은 <b>홈</b>에서 맡기세요. 할 일을 한두 문장으로 적으면 빠른 질문·정식 업무·여러 단계 파이프라인·정기 실행 중 맞는 방식을 추천하고 바로 시작합니다.</p>' +
      '<button class="primary" data-go-tab="home">홈에서 일 맡기기</button></div>' +
      '<details class="brief-direct"><summary>직접 등록(고급) — 필요한 역할을 이미 알 때</summary>';
    html += helpBox(
      '<ul class="muted help-list">' +
      '<li>여기서 하는 일은 "제안된 역할" 칸을 채우는 것뿐입니다 — 짧은 줄로 역할을 나열하면 그 줄들이 그대로, 문장으로 업무를 적으면 업무 내용과 역할·스킬이 맞는 기존 에이전트 역할이 제안됩니다(AI를 쓰지 않는 규칙 기반이라 비용이 없고 즉시 끝납니다 — 맞는 역할이 없으면 줄 단위로 나눈 것이 뜹니다).</li>' +
      '<li>이 제안은 참고용입니다. 실제로 맡기는 것은 아래 목록의 "담당 정하기"에서 합니다.</li>' +
      '<li>열람 전용(viewer) 계정은 볼 수만 있고 제출은 못 합니다.</li>' +
      '</ul>'
    ) +
      '<form class="inline" id="brief-form">' +
      '<textarea id="brief-text" placeholder="맡길 일을 문장으로 적으세요. 예: 2027년 상반기 신입 개발자 채용 공고 2건 작성(백엔드·프론트엔드)&#10;필요한 역할을 이미 안다면 한 줄에 하나씩 적어도 됩니다(예: 백엔드 개발자 1명)." rows="3" style="flex:1;min-width:240px"></textarea>' +
      '<button class="primary" type="submit">등록</button></form></details>';
  }
  html += "</section><section class=\"card\"><h2>" + (supervisor ? "업무 요청 목록" : "내가 맡긴 일") + "</h2>" + (supervisor ? "" : '<p class="muted">올린 요청은 상사에게 전달됩니다. 추천 파이프라인이 있으면 기다리지 않고 바로 실행할 수 있습니다.</p>') +
    helpBox(
      '<ul class="muted help-list">' +
      '<li><b>접수 대기</b>(아직 시작 전 — 요청한 사람이 고치거나 거둘 수 있음) → <b>진행 중</b>·<b>결재 대기</b> → <b>확인 필요</b>(결과가 나옴 — 요청한 사람이 확인하면 <b>완료</b>, 고쳐 달라고 하면 다시 <b>진행 중</b>).</li>' +
      '<li><b>담당 정하기</b> — 사람·AI 에이전트·파이프라인·팀을 한 목록에서 골라 맡깁니다. 여럿이 나눠 할 일이면 그 아래 "여럿이 나눠서 하기"에서 할 일로 쪼갭니다.</li>' +
      '<li><b>삭제</b>(관리자 전용)는 이 업무 요청과 그 아래 할 일·배정·이력까지 전부 되돌릴 수 없게 지웁니다 — 확정된 배정이 하나라도 있거나 <b>실행 중인 파이프라인</b>이 있으면 막힙니다. 막히면 무엇이 막는지 보여 주고, <b>"정리하고 지우기"</b>로 배정 취소·실행 중단·삭제를 한 번에 합니다.</li>' +
      '</ul>'
    );
  const own = b => b.submitted_by === ME.id;
  html += table(["ID"].concat(supervisor ? ["요청자"] : [], ["내용", "진행"], supervisor ? ["제안된 역할"] : [], goals.length ? ["목표"] : [], ["동작"]), briefs.map(b => {
    const waiting = b.progress === "waiting";
    // 할 일로 나누기는 admin·manager 기능이라(서버도 막는다) 구성원에게는 누르면 실패하는 단추였다(2026-11-28)
    const actions = (waiting && (supervisor || own(b)) ? _briefStartButton(b.id, b.suggested_template) : "") +
      (b.progress === "confirm" && own(b) ? briefConfirmButton(b.id) : "") +
      (supervisor && !["declined", "withdrawn"].includes(b.progress) ? '<button class="small" data-decompose="' + b.id + '">' + (b.task_count ? "할 일 추가" : "담당 정하기") + "</button>" : "") +
      (b.task_count ? '<button class="small" data-viewtasks="' + b.id + '">진행 보기</button>' : "") +
      (waiting && own(b) ? '<button class="small" data-brief-edit="' + b.id + '" data-text="' + escAttr(_briefPlainText(b.raw_text)) + '">고치기</button>' +
        '<button class="small" data-brief-withdraw="' + b.id + '">거두기</button>' : "") +
      (waiting && supervisor && !own(b) ? '<button class="small" data-brief-decline="' + b.id + '">돌려보내기</button>' : "") +
      (isAdmin ? '<button class="small danger" data-delete-brief="' + b.id + '">삭제</button>' : "");
    const hint = b.progress === "declined" ? "사유: " + (b.status_note || "") : waiting ? (supervisor ? "아직 시작하지 않음" : "상사가 확인할 차례")
      : b.task_count ? "할 일 " + b.task_count + "개" : "";
    return [b.id].concat(supervisor ? [esc(b.submitted_by_username || ("#" + b.submitted_by))] : [],
      [esc(_briefPlainText(b.raw_text)), briefProgressBadge(b.progress) + '<div class="muted pm-note">' + esc(hint) + "</div>"],
      supervisor ? [esc(b.stub_roles.join(", "))] : [], goals.length ? [goalCell(b)] : [],
      [canWrite ? '<div class="actions">' + actions + "</div>" : ""]);
  }), { empty: canWrite ? "아직 업무 요청이 없습니다. 홈의 \"AI에게 일 맡기기\"에 할 일을 적으면 맞는 방식을 추천받아 바로 요청할 수 있습니다. " + _homeWizardLink() : "볼 수 있는 업무 요청이 없습니다." });
  html += '<div id="brief-detail"></div></section>';
  content.innerHTML = html;

  content.querySelectorAll("[data-brief-goal]").forEach(sel => sel.onchange = async () => {
    try {
      await api("PUT", "/api/briefs/" + sel.dataset.briefGoal + "/goal", { goal_id: sel.value ? Number(sel.value) : null });
      showMsg("global-msg", sel.value ? "업무 요청을 목표 「" + goalName(Number(sel.value)) + "」에 이었습니다." : "목표 연결을 풀었습니다.", "ok");
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  const form = document.getElementById("brief-form");
  if (form) {
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const rawText = document.getElementById("brief-text").value;
      if (!rawText.trim()) {
        showMsg("global-msg", "업무 요청 내용을 입력하세요.", "error");
        return;
      }
      try {
        await api("POST", "/api/briefs", { raw_text: rawText });
        showMsg("global-msg", supervisor ? "업무 요청을 등록했습니다." : "업무 요청을 올렸습니다 — 상사의 인박스에 전달됩니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    });
  }
  content.querySelectorAll("[data-decompose]").forEach(btn => {
    btn.onclick = () => {
      const brief = briefs.find(b => b.id === Number(btn.dataset.decompose));
      renderDecomposeForm(btn.dataset.decompose, brief ? brief.stub_roles : [], brief);
    };
  });
  content.querySelectorAll("[data-viewtasks]").forEach(btn => {
    btn.onclick = () => renderTaskList(btn.dataset.viewtasks);
  });
  content.querySelectorAll("[data-delete-brief]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 업무 요청과 그 아래 할 일·배정·결과물(산출물 평가 이력 포함)을 전부 지웁니다(되돌릴 수 없음). 계속할까요?"))) return;
      try {
        const id = btn.dataset.deleteBrief;
        if (!(await deleteWithCleanup("/api/briefs/" + id, "/api/briefs/" + id + "/stop-for-delete", "이 업무 요청"))) return;
        showMsg("global-msg", "업무 요청을 삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}

// 지우기 전에 정리하기(2026-12-09) — 삭제가 확정 배정·실행 중인 파이프라인으로 막히면(409 `blockers`) 무엇이 막는지 보여 주고,
// 동의하면 배정 취소·파이프라인 중단(`/stop-for-delete`) 뒤 지운다. 실행 중인 단계는 지금 만드는 응답이 끝나야 멈추므로, 멈출
// 때까지 15초마다 다시 지워 본다(화면을 열어 둔 동안, 최대 30분). 지워졌으면 true, 사용자가 그만두면 false.
function _deleteBlockers(err) {
  const b = err && err.body && err.body.blockers;
  if (!b) return null;
  const lines = [
    ...(b.running_pipelines || []).map(r => "실행 중인 파이프라인 #" + r.run_id + " — 할 일 '" + r.task + "'" +
      (r.cancel_requested ? " (중단 요청됨 — 지금 단계가 끝나면 멈춤)" : "")),
    ...(b.confirmed_assignments || []).map(a => "확정된 배정 #" + a.assignment_id + " — 할 일 '" + a.task + "' (" + a.resource + ")"),
  ];
  return lines.length ? lines : null;
}

async function deleteWithCleanup(deletePath, stopPath, what) {
  try {
    await api("DELETE", deletePath);
    return true;
  } catch (e) {
    const lines = _deleteBlockers(e);
    if (!lines) throw e;
    const ok = await confirmModal(what + "을(를) 지우려면 먼저 정리해야 합니다.\n\n• " + lines.join("\n• ") +
      "\n\n배정을 취소하고 파이프라인을 중단한 뒤 지울까요? 실행 중인 단계는 지금 만드는 응답이 끝나야 멈춥니다(몇 분 걸릴 수 있음).",
      { danger: true, okText: "정리하고 지우기" });
    if (!ok) return false;
  }
  const r = await api("POST", stopPath);
  for (let i = 0; i <= 120; i++) {
    try {
      await api("DELETE", deletePath);
      return true;
    } catch (e) {
      if (!_deleteBlockers(e)) throw e;
    }
    if (i === 0) {
      showMsg("global-msg", "파이프라인 #" + (r.stopping_runs || []).join(", #") + "에 중단을 요청했습니다 — 지금 단계가 끝나면 멈추고, " +
        "그때 지웁니다. 이 화면을 열어 두세요.", "warn");
    }
    await new Promise(res => setTimeout(res, 15000));
  }
  throw new Error("파이프라인이 30분 안에 멈추지 않았습니다 — 멈춘 뒤 다시 지우세요(중단 요청은 그대로 남아 있습니다).");
}

// 담당 정하기(2026-12-11) — 먼저 통째로 맡길 곳을 고르고, 여럿이 나눠 할 일만 아래에서 쪼갠다. 예전엔 무조건 할 일로 나눈 뒤 다시 배정했다.
async function renderDecomposeForm(briefId, stubRoles, brief) {
  const detail = document.getElementById("brief-detail");
  const suggestions = (stubRoles || []).length
    ? '<p class="muted">제안된 역할(클릭하면 아래 입력창에 채워집니다 — 업무 내용과 역할·스킬이 맞는 기존 에이전트 역할이며, 맞는 역할이 없으면 요청을 줄 단위로 나눈 것입니다): ' +
      stubRoles.map(r => '<button type="button" class="small" data-fill-role="' + esc(r) + '">' + esc(r) + '</button>').join(" ") +
      "</p>" +
      // 한 번에 나누기(2026-12-07, UX 개선 P0-3b) — 제안된 역할을 고르며 하나씩 추가하던 것을 한 번에(규칙 기반, 비용 없음)
      '<p><button type="button" class="small" id="decompose-all-stub">제안된 역할 ' + stubRoles.length + "개를 한 번에 할 일로</button></p>"
    : "";
  const skillDatalist = await skillDatalistHtml();
  const whole = !!brief && !brief.task_count;
  detail.innerHTML =
    (whole ? '<button type="button" class="small" data-pick-back>← 목록으로</button>' : "") +
    "<h3>업무 요청 #" + esc(briefId) + (whole ? " — 누구에게 맡길까요?" : " — 할 일 추가") + "</h3>" +
    (whole ? '<p class="u-prewrap">' + esc(_briefPlainText(brief.raw_text)) + '</p><div id="brief-picker"></div><details class="ws-more assign-split"><summary>여럿이 나눠서 하기 — 할 일로 나누기</summary>' : "") +
    suggestions +
    // 여러 역할·선행 관계가 필요한 일은 AI 제안이 먼저(2026-12-07, UX 개선 P0-3b) — 아래 직접 추가는 한두 개일 때
    '<div id="decompose-batch">' +
    '<button type="button" class="small" id="decompose-suggest-btn">AI로 나눠 제안 받기(역할·선행 관계까지 — 비용 발생)</button>' +
    '<div id="decompose-batch-rows"></div>' +
    "</div>" +
    "<h4>직접 하나씩 추가</h4>" +
    '<form class="inline" id="decompose-form">' +
    '<input id="d-role" placeholder="필요한 역할(예: 백엔드 개발자)" required>' +
    skillPickerHtml("d-skills-picker", "d-skills") +
    '<input id="d-headcount" type="number" min="1" value="1" class="u-px-70" title="인원 수">' +
    '<button class="primary" type="submit">할 일 추가</button></form>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>필요 스킬은 하나씩 입력 후 Enter 또는 "추가"로 칩에 담습니다(여러 개 등록 가능, 칩의 ×로 제거).</li>' +
      '<li>자동완성 중 "실시간웹검색"(Tavily, API 키 필요)과 "일반웹검색"(Parallel Search, MCP — 서버에 접속할 수 있을 때)은 대화·업무 실행·팀·파이프라인 어디서나 동작합니다.</li>' +
      '<li>목록에 없는 이름도 자유롭게 추가할 수 있습니다.</li>' +
      '</ul>'
    ) +
    (whole ? "</details>" : "") +
    skillDatalist;
  if (whole) {  // 긴 목록 아래가 아니라 이것만 보인다(작업 화면과 같은 방식)
    _wsFocus(detail);
    detail.querySelector("[data-pick-back]").onclick = () => _wsBack();
    renderAssignPicker(document.getElementById("brief-picker"), { briefId: Number(briefId), onDone: async () => {
      await selectTab("briefs", { preserveScroll: true });
      if (document.getElementById("brief-detail")) await renderTaskList(Number(briefId));
    } });
  }
  else detail.scrollIntoView({ block: "start", behavior: scrollMotion() });
  const skillPicker = initSkillPicker("d-skills-picker", "d-skills", []);
  detail.querySelectorAll("[data-fill-role]").forEach(btn => {
    btn.onclick = () => { document.getElementById("d-role").value = btn.dataset.fillRole; };
  });
  const allStub = document.getElementById("decompose-all-stub");
  if (allStub) allStub.onclick = async () => {
    allStub.disabled = true;
    try {
      const r = await api("POST", "/api/briefs/" + briefId + "/tasks", { tasks: stubRoles.map(role => ({ role_name: role, required_skills: [] })) });
      showMsg("global-msg", "할 일 " + (r.tasks || []).length + "개를 만들었습니다 — 진행 보기에서 배정하세요.", "ok");
      renderTaskList(Number(briefId));
    } catch (e) { allStub.disabled = false; showMsg("global-msg", e.message, "error"); }
  };
  document.getElementById("decompose-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    skillPicker.flush();
    const skills = document.getElementById("d-skills").value.split(",").map(s => s.trim()).filter(Boolean);
    try {
      await api("POST", "/api/briefs/" + briefId + "/tasks", {
        tasks: [{
          role_name: document.getElementById("d-role").value,
          required_skills: skills,
          headcount: Number(document.getElementById("d-headcount").value) || 1,
        }],
      });
      showMsg("global-msg", "할 일을 추가했습니다.", "ok");
      renderTaskList(briefId);
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  // 배치(LLM 제안) 행 상태 — "즉시 모드" UI: 배열을 고치고 매번
  // innerHTML을 통째로 다시 그린다(행 추가/삭제 시 선행업무 드롭다운의
  // 보기 목록 자체가 바뀌어야 하므로 부분 갱신보다 단순하고 안전함).
  let batchItems = [];

  function syncBatchItemsFromInputs() {
    batchItems = batchItems.map((item, i) => ({
      role_name: document.getElementById("db-role-" + i)?.value ?? item.role_name,
      required_skills: (document.getElementById("db-skills-" + i)?.value ?? "")
        .split(",").map(s => s.trim()).filter(Boolean),
      depends_on_index: (() => {
        const v = document.getElementById("db-dep-" + i)?.value ?? "";
        return v === "" ? null : Number(v);
      })(),
    }));
  }

  function renderBatchRows() {
    const container = document.getElementById("decompose-batch-rows");
    if (!batchItems.length) {
      container.innerHTML = "";
      return;
    }
    container.innerHTML =
      table(["역할", "필요 스킬(쉼표로 구분)", "선행 업무", "동작"], batchItems.map((item, i) => [
        '<input class="u-full" id="db-role-' + i + '" value="' + escAttr(item.role_name) + '">',
        '<input class="u-full" id="db-skills-' + i + '" value="' + escAttr(item.required_skills.join(", ")) + '">',
        '<select id="db-dep-' + i + '">' +
          '<option value="">(없음)</option>' +
          batchItems.map((other, j) => j === i ? "" :
            '<option value="' + j + '"' + (item.depends_on_index === j ? " selected" : "") + '>' +
            esc(other.role_name || ("#" + (j + 1))) + '</option>').join("") +
          '</select>',
        '<button type="button" class="small danger" data-batch-remove="' + i + '">삭제</button>',
      ])) +
      '<div class="inline">' +
      '<button type="button" class="small" id="decompose-batch-add-row">행 추가</button>' +
      '<button type="button" class="primary small" id="decompose-batch-submit">이 배치로 할 일 추가</button>' +
      '</div>';
    container.querySelectorAll("[data-batch-remove]").forEach(btn => {
      btn.onclick = () => {
        syncBatchItemsFromInputs();
        const removedIndex = Number(btn.dataset.batchRemove);
        batchItems.splice(removedIndex, 1);
        // 삭제된 행을 선행업무로 가리키던 항목은 다시 "(없음)"으로,
        // 뒤쪽 인덱스를 가리키던 항목은 한 칸씩 당겨준다.
        batchItems = batchItems.map(item => {
          if (item.depends_on_index === null) return item;
          if (item.depends_on_index === removedIndex) return { ...item, depends_on_index: null };
          if (item.depends_on_index > removedIndex) {
            return { ...item, depends_on_index: item.depends_on_index - 1 };
          }
          return item;
        });
        renderBatchRows();
      };
    });
    document.getElementById("decompose-batch-add-row").onclick = () => {
      syncBatchItemsFromInputs();
      batchItems.push({ role_name: "", required_skills: [], depends_on_index: null });
      renderBatchRows();
    };
    document.getElementById("decompose-batch-submit").onclick = async () => {
      syncBatchItemsFromInputs();
      if (batchItems.some(item => !item.role_name.trim())) {
        showMsg("global-msg", "역할명이 비어있는 행이 있습니다.", "error");
        return;
      }
      try {
        await api("POST", "/api/briefs/" + briefId + "/tasks", { tasks: batchItems });
        showMsg("global-msg", "배치로 할 일 " + batchItems.length + "건을 추가했습니다.", "ok");
        renderTaskList(briefId);
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  }

  document.getElementById("decompose-suggest-btn").addEventListener("click", async () => {
    try {
      const result = await api("POST", "/api/briefs/" + briefId + "/decompose-suggest", {});
      batchItems = result.tasks || [];
      if (!batchItems.length) {
        showMsg("global-msg", "AI 제안을 받지 못했습니다 — 수동으로 입력해주세요.", "error");
      }
      renderBatchRows();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}

// 업무 한 건의 흐름 한눈에(2026-11-27, 사용성 평가 8번) — 요청 → 할 일 → 배정 → 결과물 → 결재 단계를 한 줄로 보이고,
// 할 일마다 "다음에 할 일" 버튼을 둔다. 예전엔 진행을 보려면 업무 요청·사람·AI 배정·내 업무·결재 화면을 오가야 했다.
function _briefStepperHtml(tasks) {
  const n = tasks.length;
  const assigned = tasks.filter(t => t.assigned_count > 0).length;
  const produced = tasks.filter(t => t.deliverable_count > 0 || t.active_job).length;
  const approved = tasks.filter(t => t.has_final_result).length;
  const step = (label, done, total) => {
    const state = total === null ? "done" : (total > 0 && done === total ? "done" : (done > 0 ? "part" : "todo"));
    return '<li class="step step-' + state + '"><span class="step-dot"></span>' + label +
      (total === null ? "" : " <b>" + done + "/" + total + "</b>") + "</li>";
  };
  return '<p class="muted pm-note">할 일별 진행</p><ol class="brief-stepper" aria-label="할 일별 진행">' +
    step("요청", 0, null) +
    '<li class="step step-' + (n ? "done" : "todo") + '"><span class="step-dot"></span>할 일 <b>' + n + "</b></li>" +
    step("배정", assigned, n) + step("결과물", produced, n) + step("결재", approved, n) + "</ol>";
}

// AI에게 맡길 때 결재를 거치는 정책인가(관리 → 사용자 관리)
function _aiNeedsApproval() { return !!(ORG_POLICY && ORG_POLICY.ai_assignment && ORG_POLICY.ai_assignment.mode === "required"); }

function _taskNextAction(t) {
  const canAssign = ["admin", "manager"].includes(ME.role);
  // 워크스페이스를 열 수 없는 사람에게는 눌러야 "권한 없음"을 보게 하지 않고 처음부터 끈다(2026-12-03 — 서버 `can_open_workspace`).
  const ws = (label, primary) => t.can_open_workspace === false
    ? '<button class="small" disabled title="이 할 일을 맡은 사람·배정을 요청한 사람·팀원과 admin·manager만 열 수 있습니다">' + label + "</button>"
    // 업무 요청을 낸 사람은 읽기만(2026-12-06) — 행동을 부르는 이름("승인할 단계 보기"·"작업 시작") 대신 진행을 보는 단추로
    : t.workspace_read_only
      ? '<button class="small" data-task-workspace="' + t.id + '" title="요청하신 업무의 진행·결과물을 봅니다 — 처리는 맡은 사람과 admin·manager가 합니다">' +
        (t.has_final_result ? "결과 보기" : "진행 보기") + "(읽기 전용)</button>"
      : '<button class="small' + (primary ? " primary" : "") + '" data-task-workspace="' + t.id + '">' + label + "</button>";
  if (t.has_final_result) return (t.status === "done" ? '<span class="gate-badge gate-ok">✓ 완료</span> ' : "") + ws("결과 보기");
  if (t.active_job === "paused_for_approval") return ws("결재할 단계 보기", true);
  if (t.active_job) return ws("진행 보기");
  if (t.latest_status === "pending_review") return ws("결과물 검토·결재", true);
  if (t.deliverable_count > 0) return ws("결과물 보기");
  if (t.assigned_count > 0) return ws("작업 화면 열기", true);
  if (t.assignment_pending_count > 0) return '<button class="small" data-go-tab="approvals">배정 결재 대기</button>';
  return canAssign ? '<button class="small primary" data-task-detail="' + t.id + '">배정하기</button>'
    : '<span class="muted">배정 전 — 매니저가 배정합니다</span>';
}

// 업무 한 건 화면(2026-12-18, UX 개선 P0-2·P0-3) — 예전엔 "진행 보기"가 긴 요청 목록 아래(약 1,000px)에 열리고 화면은
// 그대로라 눌러도 안 열린 것처럼 보였다. 이제 작업 화면처럼 이것만 보이고, 요청 원문을 맨 위에 둔다. 할 일이 하나뿐이고
// 이미 누군가 맡았으면 그 작업 화면(결과·확인·고쳐 달라)을 바로 아래에 펼친다 — 요청한 사람이 화면 하나에서 끝낸다.
const _briefTaskCount = {};
async function renderTaskList(briefId, opts) {
  briefId = Number(briefId);
  const detail = document.getElementById("brief-detail");
  if (!detail) return;
  const isAdmin = ME.role === "admin";
  const [tasks, brief] = await Promise.all([
    api("GET", "/api/briefs/" + briefId + "/tasks"),
    api("GET", "/api/briefs/" + briefId).catch(() => null),
  ]);
  // 기다리는 사이 화면을 다시 그렸으면(옛 상자) 그리지 않는다 — 늦게 끝난 열기가 새 목록을 가리지 않게(2026-12-19)
  if (!detail.isConnected) return;
  _briefTaskCount[briefId] = tasks.length;
  const text = _briefPlainText(brief && brief.raw_text);
  const head = '<div class="ws-top"><button type="button" class="small" data-brief-back>← 목록으로</button>' +
    "<h3>" + esc((text.split("\n")[0] || "업무 요청 #" + briefId).slice(0, 80)) + "</h3>" +
    '<p class="muted">업무 요청 #' + briefId + (brief && brief.submitted_by_name ? " · 요청 " + esc(brief.submitted_by_name) : "") +
      " · 할 일 " + tasks.length + "개</p>" + (brief && brief.progress ? briefPhaseLine(brief.progress) : "") + "</div>" +
    (text.length > 80 || text.includes("\n") ? '<details class="brief-full"><summary>요청 원문 전체</summary><p class="u-prewrap">' + esc(text) + "</p></details>" : "");
  const startedOne = t => t.can_open_workspace && (t.assigned_count > 0 || t.deliverable_count > 0 || t.active_job);
  const picked = opts && opts.openTask ? tasks.find(t => t.id === Number(opts.openTask)) : null;
  const openOne = picked && picked.can_open_workspace ? picked : tasks.length === 1 && startedOne(tasks[0]) ? tasks[0] : null;
  const bindHead = () => {
    _wsFocus(detail);
    setScreenAddress("#brief-" + briefId);
    detail.querySelector("[data-brief-back]").onclick = () => _wsBack();
  };
  if (!tasks.length) {  // 빈 표 대신 지금 어떤 상태인지(2026-12-10)
    detail.innerHTML = head + '<p class="muted">아직 시작 전입니다 — ' +
      (["admin", "manager"].includes(ME.role) ? "\"담당 정하기\"로 맡길 곳을 고르세요." : "상사가 확인하면 시작합니다. 추천 파이프라인이 있으면 목록에서 바로 실행할 수 있습니다.") + "</p>";
    bindHead();
    return;
  }
  if (openOne && tasks.length === 1) {  // 할 일 하나 — 진행 표 없이 그 작업 화면을 바로
    // 원문은 아래 업무 화면의 "요청 내용"에 그대로 있다 — 머리글에서 한 번 더 펼치지 않는다
    detail.innerHTML = head.replace(/<details class="brief-full">[\s\S]*?<\/details>/, "") + '<div id="task-detail" data-embedded="1"></div>';
    bindHead();
    await renderCollabWorkspace(openOne.id, "task-detail");
    return;
  }
  detail.innerHTML = head + _briefStepperHtml(tasks) +
    // 사용자 요청(2026-09-29, "각 업무의 결과물을 어떻게 확인하는지...
    // 분석하고 부족한 기능을 개선해줘") — 이전엔 이 화면에서 할 일의
    // 결과물 진행 상태를 전혀 알 수 없어(id/역할/스킬/인원뿐), 확인하려면
    // "내 업무"에서 찾거나 배정·워크스페이스를 따로 추적해야 했다.
    table(["역할", "배정", "상태", "최종 결과물", "다음에 할 일", "동작"], tasks.map(t => [
      '<b>' + esc(t.role_name) + '</b><div class="muted">할 일 #' + t.id + (t.required_skills.length ? " · " + esc(t.required_skills.join(", ")) : "") +
        (t.headcount > 1 ? " · " + t.headcount + "명" : "") + "</div>",
      t.assigned_count > 0 ? "✓ 배정됨" + (t.assigned_count > 1 ? " " + t.assigned_count + "건" : "") : (t.assignment_pending_count > 0 ? '<span class="gate-badge gate-warn">결재 대기</span>' : '<span class="muted">배정 안 됨</span>'),
      // 사용자 요청(2026-11-12) — 요청을 막 제출한 바로 이 화면에서도
      // "실행 중"을 바로 볼 수 있어야 "내 업무" 탭까지 따로 찾아가지
      // 않아도 된다(renderMyWork()의 같은 로직, 백엔드 집계도 공유).
      t.active_job === "running" ? '<span class="gate-badge gate-warn">⏳ 실행 중</span>'
        : t.active_job === "paused_for_approval" ? '<span class="gate-badge gate-warn">🕐 결재 대기 중</span>'
        : t.latest_status ? statusBadge(t.latest_status) : '<span class="muted">아직 없음</span>',
      t.status === "done" ? '<span class="gate-badge gate-ok">✓ 완료</span>' : t.has_final_result ? '<span class="gate-badge gate-ok">결과 나옴</span>' : '<span class="muted">-</span>',
      _taskNextAction(t),
      '<div class="actions"><button class="small" data-task-detail="' + t.id + '">상세</button>' +
        (isAdmin ? '<button class="small danger" data-delete-task="' + t.id + '">삭제</button>' : "") +
        "</div>",
    ])) +
    // 사용자 요청(2026-10-06, "팀 구성과 협업 프로세스를 하나의 화면으로
    // 합치는 방안" → 옵션 C 채택) — "상세"를 누르면 이 할 일의 배정
    // 현황(+admin/manager는 매칭·배정 요청, 확정됐으면 협업 워크스페이스
    // 요약까지)을 아래에 바로 펼친다. "인력 매칭/배정"·"결재"·"내 업무"는
    // 여러 업무를 가로지르는 일괄 처리용으로 그대로 남겨둔다 — 완전
    // 통합은 매니저의 일괄 처리 효율을 떨어뜨릴 위험이 있어 기각했다.
    helpBox(
      '<ul class="muted help-list">' +
      '<li>"상세"에서 배정 현황을 보고 담당을 정하거나 더 붙입니다.</li>' +
      '<li>담당이 없는 업무만 모아 보려면 화면 위 "사람·AI 배정" 탭을 여세요.</li>' +
      '<li>내가 낸 업무 요청의 할 일은 맡지 않았어도 <b>"진행 보기(읽기 전용)"</b>로 진행·결과물을 보고 대화에 참여할 수 있습니다. 결과가 나오면 <b>확인했습니다</b> 또는 <b>고쳐 주세요</b>를 누릅니다. 처리는 맡은 사람과 admin·manager가 합니다.</li>' +
      '</ul>'
    ) +
    '<div id="task-detail"></div>';
  bindHead();
  if (openOne) renderCollabWorkspace(openOne.id, "task-detail");
  detail.querySelectorAll("[data-delete-task]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 할 일과 그 배정·결과물(산출물 평가 이력 포함)을 전부 지웁니다(되돌릴 수 없음). 계속할까요?"))) return;
      try {
        const path = "/api/briefs/" + briefId + "/tasks/" + btn.dataset.deleteTask;
        if (!(await deleteWithCleanup(path, path + "/stop-for-delete", "이 할 일"))) return;
        showMsg("global-msg", "할 일을 삭제했습니다.", "ok");
        renderTaskList(briefId);
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  detail.querySelectorAll("[data-task-workspace]").forEach(btn => {
    btn.onclick = () => {
      renderCollabWorkspace(Number(btn.dataset.taskWorkspace), "task-detail");
    };
  });
  detail.querySelectorAll("[data-task-detail]").forEach(btn => {
    btn.onclick = () => {
      const task = tasks.find(t => t.id === Number(btn.dataset.taskDetail));
      renderTaskDetailPanel({ ...task, brief_id: Number(briefId) });
    };
  });
}

/* 할 일 하나의 생애주기(배정 현황 → 매칭/배정 요청 → 확정 후 협업
   워크스페이스)를 한 화면에서 보여준다(옵션 C).
   매칭 폼·워크스페이스는 기존 "인력 매칭/배정"·"내 업무" 탭의 렌더
   함수를 containerId 파라미터로 그대로 재사용한다(중복 구현 금지) —
   admin/manager만 노출한다: 매칭 결과가 다른 후보의 비용을 보여주고,
   deliverables 조회는 admin/manager가 아니면 참가자 본인만 허용돼
   (403) 있어, 그 둘은 감독 권한이 있는 role에만 안전하게 임베드할 수
   있다. member/viewer는 배정 현황만 읽기 전용으로 본다(자기 업무
   처리는 기존처럼 "내 업무" 탭에서). */
// 배정이 바뀐 뒤 위의 요청 목록과 진행 표까지 함께 새로(2026-12-11) — 배정했는데 "접수 대기 · 배정 0/1"로 남아 있었다.
async function _afterAssign(task, forceWorkspace) {
  if (currentTab !== "briefs" || !task.brief_id) return renderTaskDetailPanel(task, forceWorkspace);
  await selectTab("briefs", { preserveScroll: true });
  await renderTaskList(task.brief_id);
  if (document.getElementById("task-detail")) await renderTaskDetailPanel(task, forceWorkspace);
}

async function renderTaskDetailPanel(task, forceWorkspace = false) {
  const container = document.getElementById("task-detail");
  const isSupervisor = ["admin", "manager"].includes(ME.role);
  container.innerHTML = '<p class="muted">불러오는 중...</p>';
  const assignments = await api("GET", "/api/tasks/" + task.id + "/assignments");
  // 사용자 요청(2026-10-06, 다자간 팀 협업 기획 Phase 1+2) — "다중
  // confirmed 허용"으로 바뀌면서 이 패널도 더 이상 .find()로 하나만
  // 골라 보여줄 수 없다. confirmed/requested 전부를 보여주고, 각 건에
  // 배정 ID를 노출해 팀 리더 변경·협업 워크스페이스 진입에 쓴다.
  const confirmedList = assignments.filter(a => a.status === "confirmed");
  const pendingList = assignments.filter(a => a.status === "requested");
  const historyList = assignments.filter(a => a.status !== "confirmed" && a.status !== "requested");

  const resourceLabel = (a) => esc(label(a.resource_type)) + " " +
    (a.resource_name ? esc(a.resource_name) : "#" + a.resource_id) +
    (a.resource_type === "team" ? ' <span class="muted">(팀 리더: #' + a.team_leader_id + ')</span>' : "");

  // 사용자 보고(2026-10-19, "업무 요청 삭제가 '확정된 배정이 있어
  // 삭제할 수 없습니다 — 먼저 정리하세요'로 막히는데 정리할 방법이
  // 없다") — 지금까지 이 에러 메시지만 "먼저 정리하세요"라 안내하고
  // 실제로 배정을 되돌릴 버튼이 화면 어디에도 없었다. 배정 현황을
  // 보여주는 바로 이 자리(admin/manager 전용)에 "배정 취소" 버튼을
  // 추가한다 — task/brief 삭제를 막는 confirmed 배정도 여기서 바로
  // cancelled로 되돌릴 수 있다.
  const cancelBtnHtml = (a) => isSupervisor
    ? ' <button class="small danger" data-cancel-assignment="' + a.id + '">배정 취소</button>'
    : "";
  const confirmedHtml = confirmedList.length
    ? confirmedList.map(a => '<p><span class="gate-badge gate-ok">확정됨</span> ' + resourceLabel(a) + "에게 배정됨" + cancelBtnHtml(a) + "</p>").join("")
    : "";
  const pendingHtml = pendingList.map(a =>
    '<p><span class="gate-badge gate-warn">결재 대기</span> ' + resourceLabel(a) +
    ' — <button class="small" data-goto-approvals="1">결재 탭에서 처리</button>' +
    cancelBtnHtml(a) +
    (isSupervisor && a.resource_type === "team"
      ? ' <span class="inline" style="display:inline-flex;gap:0.25rem">' +
        '<input type="number" min="1" step="1" placeholder="새 팀 리더 user ID" data-team-leader-input="' + a.id + '" class="u-px-140">' +
        '<button class="small" data-change-team-leader="' + a.id + '">팀 리더 변경</button></span>'
      : "") +
    "</p>"
  ).join("");
  const statusHtml = (confirmedHtml || pendingHtml)
    ? confirmedHtml + pendingHtml
    : '<p class="muted">아직 배정 요청이 없습니다.</p>';
  const historyHtml = historyList.length
    ? '<details class="muted"><summary>이전 배정 이력(' + historyList.length + '건)</summary>' +
      table(["타입", "대상", "상태"], historyList.map(a => [esc(label(a.resource_type)), esc(a.resource_name || ("#" + a.resource_id)), statusBadge(a.status)])) +
      "</details>"
    : "";

  // 실사용 리뷰로 발견한 갭(2026-10-07) — "다중 confirmed 허용" 이후
  // 이미 배정이 확정된 할 일에도 "후보 매칭하기"가 변함없이 1순위로
  // 노출돼, 이미 담당자가 있는 일도 아직 비어있는 것처럼 보였다(배정을
  // *추가*하는 것과 *처음* 배정하는 건 의도가 다르다). confirmed가
  // 하나라도 있으면 "<details>" 뒤로 접어 넣고 문구를 "추가 배정"으로
  // 바꿔 이게 보충 동작임을 분명히 한다.
  // 사람·에이전트·파이프라인·팀을 한 목록에서(2026-12-11 — 예전엔 후보 매칭·팀·파이프라인 칸이 셋이었다)
  const matchAndTeamHtml = isSupervisor ? '<div id="task-detail-match"></div>' : "";
  container.innerHTML =
    '<section class="card"><h4>할 일 #' + task.id + " — " + esc(task.role_name) + " 상세</h4>" +
    statusHtml + historyHtml +
    (isSupervisor && confirmedList.length
      ? '<details id="task-detail-more"><summary>담당 더 붙이기(사람·에이전트·팀을 더 투입할 때)</summary>' + matchAndTeamHtml + '</details>'
      : matchAndTeamHtml) +
    (isSupervisor && confirmedList.length ? '<div id="task-detail-workspace"></div>' : "") +
    "</section>";

  container.querySelectorAll("[data-goto-approvals]").forEach(btn => {
    btn.onclick = () => selectTab("approvals");
  });
  container.querySelectorAll("[data-cancel-assignment]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 배정을 취소합니다 — 되돌릴 수 없고, 다시 배정하려면 새로 요청해야 합니다. 계속할까요?"))) return;
      try {
        await api("POST", "/api/assignments/" + btn.dataset.cancelAssignment + "/cancel", {});
        showMsg("global-msg", "배정을 취소했습니다.", "ok");
        _afterAssign(task);
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  container.querySelectorAll("[data-change-team-leader]").forEach(btn => {
    btn.onclick = async () => {
      const assignmentId = btn.dataset.changeTeamLeader;
      const input = container.querySelector('[data-team-leader-input="' + assignmentId + '"]');
      const newLeaderId = Number(input.value);
      if (!Number.isInteger(newLeaderId) || newLeaderId < 1) {
        showMsg("global-msg", "새 팀 리더의 user ID를 입력하세요.", "error"); return;
      }
      try {
        await api("PATCH", "/api/assignments/" + assignmentId + "/team-leader", { team_leader_id: newLeaderId });
        showMsg("global-msg", "팀 리더를 변경했습니다.", "ok");
        _afterAssign(task);
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  if (isSupervisor) {
    const pick = () => renderAssignPicker(document.getElementById("task-detail-match"), { taskId: task.id, onDone: () => _afterAssign(task) });
    const moreBox = document.getElementById("task-detail-more");
    if (moreBox) moreBox.addEventListener("toggle", () => { if (moreBox.open) pick(); }, { once: true });
    else pick();
  }
  // 사용자 요청(2026-11-12, "업무를 요청하고, 협업공간에서 진행과정과
  // 결과물 확인이 어려워(숨겨져 있는 느낌)") — admin/manager는 확정된
  // 배정이 하나라도 있으면 항상 워크스페이스를 바로 보여줬지만, member가
  // 셀프배정으로 그 자리에서 즉시 confirmed가 될 때는(`forceWorkspace`)
  // 보여주지 않았다 — "결재" 탭조차 안 거치고 확정됐는데 "바로
  // 협업 워크스페이스에서 작업을 시작할 수 있습니다"라는 안내만 뜨고
  // 실제로는 "내 업무" 탭을 따로 찾아가야 했다. member가 참가자가 아닌
  // 남의 할 일까지 무조건 열면(권한 없음 에러만 뜸) 오히려 혼란이라,
  // "방금 내가 확정시킨 배정"일 때만 좁혀서 연다.
  // 상사는 여러 할 일을 이어서 배정하므로 작업 화면으로 데려가지 않고 여는 단추만 둔다(2026-12-11 — 예전엔 여기에 통째로 붙었다)
  if (isSupervisor && confirmedList.length) {
    const slot = document.getElementById("task-detail-workspace");
    slot.innerHTML = '<p><button class="small primary" type="button">작업 화면 열기</button></p>';
    slot.querySelector("button").onclick = () => renderCollabWorkspace(task.id, "task-detail");
  } else if (forceWorkspace && confirmedList.length) {
    renderCollabWorkspace(task.id, "task-detail");
  }
}

