/* global ME, _canHr, _orderMsg, _renderSkillLevels, _unitOptions, api, confirmModal, empIdHint, empIdInputAttrs */
/* global esc, escAttr, fmtTime, helpBox, initSkillPicker, label, refresh, scrollMotion, selectTab, showMsg */
/* global skillDatalistHtml, skillPickerHtml, statusBadge, table */
/* exported _costCategoriesHtml, _costCategoriesLine, renderHumanPool, renderResourceInsights */
/* exported renderResourcePlanning */
/* ---------- 사람 인력 ---------- */

async function renderHumanPool(content) {
  const [people, skillDatalist, userNames, units, levels] = await Promise.all([
    api("GET", "/api/human-pool"),
    skillDatalistHtml(),
    api("GET", "/api/users/names").catch(() => []),
    api("GET", "/api/org-units"),
    api("GET", "/api/job-levels"),
  ]);
  const isAdmin = ME.role === "admin";
  const isManager = isAdmin || ME.role === "manager";
  const canHr = _canHr();  // 부서·직급·상사는 관리자와 인사 관리자만(2026-12-11)
  const levelName = id => { const l = levels.find(x => x.id === id); return l ? l.name : ""; };
  const levelOptions = (kind, sel) => '<option value="">(없음)</option>' + levels.filter(l => l.kind === kind).map(l =>
    '<option value="' + l.id + '"' + (l.id === sel ? " selected" : "") + ">" + esc(l.name) + "</option>").join("");
  // 사용자 보고(2026-10-06, "사람 인력으로 등록되어 있지만 사용자 관리에
  // 등록되지 않은 경우 로그인도 안 돼 일을 할 수 없다") — 등록을 로그인
  // 계정과 무관하게 둬서 매칭·배정·승인이 경고 없이 통과되던 갭을
  // 메운다. 계정은 한 Human Pool 레코드에만 연결 가능하므로(백엔드가
  // 거부), 이미 다른 레코드에 연결된 계정은 "등록 가능한 계정" 목록에서
  // 제외한다.
  const linkedUserIds = new Set(people.filter(p => p.user_id !== null).map(p => p.user_id));
  const usersById = Object.fromEntries(userNames.map(u => [u.id, u]));
  const linkableOptionsHtml = (currentUserId) =>
    '<option value="">— 계정 선택 —</option>' +
    userNames
      .filter(u => u.id === currentUserId || !linkedUserIds.has(u.id))
      .map(u => '<option value="' + u.id + '"' + (u.id === currentUserId ? " selected" : "") +
        '>' + esc(u.username) + " (" + esc(u.role) + ")</option>")
      .join("");

  content.innerHTML =
    '<section class="card"><h2>사람 인력 등록</h2>' +
    '<form class="inline" id="hp-form">' +
    '<select id="hp-user-id" required>' + linkableOptionsHtml(null) + '</select>' +
    '<input id="hp-name" placeholder="이름(표시용, 계정 선택 시 자동 채움)" required>' +
    '<input id="hp-role" placeholder="역할" required>' +
    (canHr ? '<select id="hp-department" aria-label="부서">' + '<option value="">부서(선택)</option>' +
      units.map(u => '<option value="' + escAttr(u.path) + '">' + esc(u.path.split("/").join(" › ")) + "</option>").join("") + "</select>" : "") +  // 조직 관리에서 만든 부서(2026-12-11)
    skillPickerHtml("hp-skills-picker", "hp-skills") +
    skillDatalist +
    '<input id="hp-cost" type="number" step="0.01" placeholder="비용" value="0">' +
    // 사용자 요청(2026-10-27, "사람의 경우 ID는 향후 사번 적용 예정으로
    // 8자리~12자리 입력 및 표시 가능해야 함") — 아직 전사 사번 체계가
    // 없는 사람이 많아 선택 입력(비워도 등록 가능).
    '<input id="hp-employee-id"' + empIdInputAttrs(true) + ' class="u-px-160">' +
    '<button class="primary" type="submit">등록</button></form>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li><b>계정 선택</b>은 "사용자 관리"에서 먼저 만든 로그인 계정 중 아직 다른 사람 인력에 연결 안 된 것만 보여줍니다 — 계정 없이 등록하면 그 사람은 로그인할 수 없어 매칭·배정이 돼도 실제로 업무를 볼 수 없으니, 계정을 먼저 "사용자 관리"에서 만드세요.</li>' +
      '<li><b>사번</b>은 선택 입력입니다 — 비워두면 목록에 "#id"로 표시되고, 나중에 목록의 "사번 저장"으로 언제든 채울 수 있습니다(' + esc(empIdHint()) + ' 형식만 허용, 중복 불가 — 형식은 관리자가 "사용자 관리 → 조직 정책"에서 바꿀 수 있음).</li>' +
      '<li>스킬은 하나씩 입력 후 Enter 또는 "추가"로 칩에 담습니다(여러 개 등록 가능, 칩의 ×로 제거) — 목록에 없는 이름도 자유롭게 추가할 수 있습니다.</li>' +
      '<li><b>비용</b>은 인력 매칭 점수의 25%(또는 성과점수가 없으면 40%)를 차지합니다 — 낮을수록 유리합니다.</li>' +
      '<li>아직 성과 데이터가 없으니 초기엔 "가능" 상태여야 매칭 후보로 잡히고(가용성이 매칭 점수의 40~60%), 스킬은 할 일의 필요 스킬과 겹칠수록 유리합니다.</li>' +
      '</ul>'
    ) +
    '</section><section class="card"><h2>사람 인력 목록</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li><b>동의</b>는 성과 리뷰 사전 동의입니다 — 동의 없이는 성과점수를 절대 입력·노출하지 않고, 동의를 철회하면 기존 점수도 즉시 지워집니다.</li>' +
      '<li><b>오프보딩</b>하면 매칭 후보에서 빠집니다. 실수였거나 다시 맡기려면 목록의 <b>다시 쓰기</b>를 누르세요(가용성이 "가능"으로 돌아갑니다).</li>' +
      '<li><b>삭제</b>(관리자 전용)는 오프보딩과 별개로 레코드 자체를 완전히 지웁니다(되돌릴 수 없음) — 확정된 배정이 있으면 삭제가 막힙니다.</li>' +
      '<li><b>계정 연결</b>은 이 사람을 로그인 계정과 이어줍니다 — 연결해야만 그 사람이 "맡은 일" 탭에서 자기 업무를 볼 수 있습니다(연결 안 하면 구조적으로 절대 안 보입니다). 드롭다운엔 아직 다른 사람 인력에 연결 안 된 계정만 뜹니다.</li>' +
      '</ul>'
    ) +
    // 사용자 요청(2026-10-27, "사람의 경우 ID는 향후 사번 적용 예정으로
    // 8자리~12자리 입력 및 표시 가능해야 함") — "ID" 열을 사번으로
    // 바꾸고(미입력이면 Agent/Tool/Skill과 같은 "#id" 폴백), 기존
    // 레코드에도 "사번 저장" 인라인 입력을 둔다(점수입력과 같은 패턴).
    table(["사번", "이름", "역할", "부서·직급·상사", "스킬", "가용성", "비용", "동의", "성과점수", "연결된 계정", "동작"], people.map(p => {
      // 행마다 입력칸 4개가 늘어서 11열 표가 화면을 넘었다(2026-11-30, 사용성 Phase C) — 고치는 칸은 "편집 ▾" 안으로.
      // 칸 id·data-* 속성은 그대로라 저장 동작은 바뀌지 않는다.
      const editors = p.availability === "offboarded" ? "" :
        '<details class="hp-edit"><summary class="small">편집 ▾</summary><div class="hp-edit-body">' +
        (canHr ? '<label>부서 <select id="dept-' + p.id + '">' + _unitOptions(units, p.org_unit_id, "(없음)") + "</select></label>" +
          '<label>직급 <select id="grade-' + p.id + '">' + levelOptions("grade", p.grade_id) + "</select></label>" +
          '<label>직책 <select id="title-' + p.id + '">' + levelOptions("title", p.title_id) + "</select></label>" +
          '<label>상사 <span class="pair"><select id="boss-' + p.id + '"><option value="">부서장을 따름</option>' +
            userNames.filter(u => u.id !== p.user_id).map(u => '<option value="' + u.id + '"' + (u.id === p.boss_user_id ? " selected" : "") + ">" + esc(u.username) + "</option>").join("") +
          '</select><button class="small" data-set-dept="' + p.id + '">배치 저장</button></span></label>' : "") +
        '<label>사번 <span class="pair"><input' + empIdInputAttrs(false) + ' id="empid-' + p.id + '" value="' + escAttr(p.employee_id || "") + '" aria-label="사번">' +
          '<button class="small" data-set-employee-id="' + p.id + '">저장</button></span></label>' +
        (!isAdmin ? "" : '<label>성과점수(0~1) <span class="pair"><input type="number" step="0.01" min="0" max="1" placeholder="점수" id="score-' + p.id + '" aria-label="성과점수">' +
          '<button class="small" data-set-score="' + p.id + '">입력</button></span></label>') +
        '<label>연결된 계정 <span class="pair"><select id="linkuser-' + p.id + '" aria-label="연결할 계정">' + linkableOptionsHtml(p.user_id) + '</select>' +
          '<button class="small" data-link-user="' + p.id + '">연결</button></span></label></div></details>';
      // 오프보딩한 사람 다시 쓰기(2026-12-01) — 예전엔 되돌리는 버튼이 없어 "DB를 직접 고쳐야" 했다.
      const middleActions = p.availability === "offboarded" ? '<button class="small" data-reactivate-human="' + p.id + '">다시 쓰기</button>' :
        '<button class="small" data-toggle-consent="' + p.id + '" data-consent="' + (p.performance_consent ? "0" : "1") + '">' +
          (p.performance_consent ? "동의 철회" : "동의") + "</button>" + editors +
        (isManager ? '<button class="small danger" data-offboard="' + p.id + '">오프보딩</button>' : "");
      const deleteAction = isAdmin ? '<button class="small danger" data-delete-human="' + p.id + '">삭제</button>' : "";
      const linkedAccount = p.user_id === null ? "-" :
        (usersById[p.user_id] ? esc(usersById[p.user_id].username) : "#" + p.user_id);
      const boss = p.manager_id === null ? null : usersById[p.manager_id];
      const deptCell = esc(p.department ? p.department.split("/").join(" › ") : "-") +
        [[levelName(p.grade_id), levelName(p.title_id)].filter(Boolean).join(" · "), boss ? "상사 " + boss.username : ""].filter(Boolean)
          .map(t => '<div class="muted">' + esc(t) + "</div>").join("");
      return [esc(p.employee_id || ("#" + p.id)), esc(p.name), esc(p.role), deptCell, esc(p.skill_tags.join(", ")), esc(label(p.availability)), p.cost_estimate === null ? "-" : p.cost_estimate,
        p.performance_consent ? "동의함" : "미동의",
        p.performance_score === null ? "-" : p.performance_score,
        linkedAccount,
        '<div class="actions">' + middleActions + deleteAction + "</div>"];
    }), { empty: "등록된 사람이 없습니다 — 위 양식으로 한 명씩 추가하거나" + (ME.role === "admin" ? ", 아래 <b>인사 자료 가져오기</b>(CSV)로 한꺼번에 등록하세요." : " admin에게 인사 자료 가져오기를 부탁하세요.") }) + "</section>" + '<div id="rm-load-slot"></div><div id="hr-import-slot"></div>';
  if (isManager) _renderResourceLoad(content.querySelector("#rm-load-slot"));  // 매니저가 아닌 인사 관리자에게는 배치만
  _renderHrImport(content.querySelector("#hr-import-slot"));

  const skillPicker = initSkillPicker("hp-skills-picker", "hp-skills", []);
  document.getElementById("hp-user-id").addEventListener("change", (ev) => {
    const selected = userNames.find(u => String(u.id) === ev.target.value);
    const nameInput = document.getElementById("hp-name");
    if (selected && !nameInput.value.trim()) nameInput.value = selected.username;
  });
  document.getElementById("hp-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    skillPicker.flush();
    const userIdValue = document.getElementById("hp-user-id").value;
    if (!userIdValue) {
      showMsg("global-msg", '계정을 선택하세요 — 없으면 "사용자 관리"에서 먼저 만드세요.', "error");
      return;
    }
    const employeeIdValue = document.getElementById("hp-employee-id").value.trim();
    try {
      await api("POST", "/api/human-pool", Object.assign({
        name: document.getElementById("hp-name").value,
        role: document.getElementById("hp-role").value,
        skill_tags: document.getElementById("hp-skills").value.split(",").map(s => s.trim()).filter(Boolean),
        cost_estimate: Number(document.getElementById("hp-cost").value) || 0,
        user_id: Number(userIdValue),
      }, canHr && document.getElementById("hp-department").value ? { department: document.getElementById("hp-department").value } : {}, employeeIdValue ? { employee_id: employeeIdValue } : {}));
      showMsg("global-msg", "등록했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
  content.querySelectorAll("[data-toggle-consent]").forEach(btn => {
    btn.onclick = async () => {
      try {
        await api("POST", "/api/human-pool/" + btn.dataset.toggleConsent + "/consent", { consent: btn.dataset.consent === "1" });
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-score]").forEach(btn => {
    btn.onclick = async () => {
      const input = document.getElementById("score-" + btn.dataset.setScore);
      try {
        await api("POST", "/api/human-pool/" + btn.dataset.setScore + "/performance", { score: Number(input.value) });
        showMsg("global-msg", "점수를 입력했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-dept]").forEach(btn => {  // 부서·직급·직책·상사(2026-12-11)
    btn.onclick = async () => {
      const id = btn.dataset.setDept;
      const value = key => { const v = document.getElementById(key + "-" + id).value; return v ? Number(v) : null; };
      try {
        const res = await api("PUT", "/api/human-pool/" + id + "/placement", { org_unit_id: value("dept"), grade_id: value("grade"), title_id: value("title"), boss_user_id: value("boss") });
        showMsg("global-msg", _orderMsg(res, "배치를 저장했습니다(발령 기록에 남습니다)."), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-employee-id]").forEach(btn => {
    btn.onclick = async () => {
      const input = document.getElementById("empid-" + btn.dataset.setEmployeeId);
      const value = input.value.trim();
      if (!value) { showMsg("global-msg", "사번을 입력하세요.", "error"); return; }
      try {
        await api("PATCH", "/api/human-pool/" + btn.dataset.setEmployeeId, { employee_id: value });
        showMsg("global-msg", "사번을 저장했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-link-user]").forEach(btn => {
    btn.onclick = async () => {
      const select = document.getElementById("linkuser-" + btn.dataset.linkUser);
      const userId = Number(select.value);
      if (!Number.isInteger(userId) || userId < 1) {
        showMsg("global-msg", "연결할 계정을 선택하세요.", "error"); return;
      }
      try {
        await api("PATCH", "/api/human-pool/" + btn.dataset.linkUser, { user_id: userId });
        showMsg("global-msg", "계정을 연결했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-reactivate-human]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 사람을 다시 매칭 후보로 돌립니다(가용성 \"가능\"). 계속할까요?", { okText: "다시 쓰기" }))) return;
      try { await api("PATCH", "/api/human-pool/" + btn.dataset.reactivateHuman, { availability: "available" }); showMsg("global-msg", "다시 매칭 후보가 됐습니다.", "ok"); refresh(); }
      catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-offboard]").forEach(btn => {
    btn.onclick = async () => {
      // 인계 점검(2026-11-27, Phase C) — 남은 일이 있으면 먼저 알려 준다.
      let note = "";
      try {
        const h = await api("GET", "/api/human-pool/" + btn.dataset.offboard + "/handover");
        if (h.open_count) note = " 아직 남은 일이 " + h.open_count + "건 있습니다(진행 중 배정 " + h.work.length + " · 팀 " + h.teams.length +
          " · 대기 결재 " + h.approvals.length + " · 보고 대상 " + h.reports.length + " · 자동화 " + h.automations.length + "). 아래 '업무량·부재'의 \"인계 점검\"으로 먼저 넘기는 것을 권합니다.";
      } catch (_) { /* 점검 실패해도 오프보딩 확인은 띄운다 */ }
      if (!(await confirmModal("정말 오프보딩하시겠습니까?" + note))) return;
      try {
        await api("POST", "/api/human-pool/" + btn.dataset.offboard + "/offboard");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-delete-human]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 사람 인력 레코드를 완전히 지웁니다(되돌릴 수 없음). 계속할까요?"))) return;
      try {
        await api("DELETE", "/api/human-pool/" + btn.dataset.deleteHuman);
        showMsg("global-msg", "삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}

/* ---------- 용량·부하·부재(2026-11-27, Resource Management Phase A — `resource_capacity`) ---------- */
async function _renderResourceLoad(slot) {
  if (!slot) return;
  const [load, absences] = await Promise.all([api("GET", "/api/resource-load"), api("GET", "/api/resource-absences")]);
  const humans = load.resources.filter(r => r.type === "human");
  const agents = load.resources.filter(r => r.type === "agent");
  const today = new Date().toISOString().slice(0, 10);
  const bar = r => {
    const u = r.utilization || 0;
    const cls = u >= 1 ? "rm-over" : u >= 0.67 ? "rm-high" : "";
    // 막대는 꾸밈 — 같은 값을 옆의 "진행 중/업무 한도" 글자로 읽는다(색만으로 알리지 않게, WCAG 1.4.1)
    return '<span class="pm-share rm-bar ' + cls + '" aria-hidden="true"><span style="width:' + Math.min(100, Math.round(u * 100)) + '%"></span></span> ' +
      (r.active_tasks || 0) + "/" + r.capacity;
  };
  const hRows = humans.map(r => [
    esc(r.name || r.role), esc(r.role), bar(r) + (r.over_capacity ? ' <span class="gate-badge gate-warn">' + ((r.active_tasks || 0) > r.capacity ? "한도 초과" : "꽉 참") + "</span>" : ""),
    r.absent_until ? '<span class="gate-badge gate-warn">부재 ~' + esc(r.absent_until) + "</span>" : (r.absent_from ? esc(r.absent_from) + "부터 부재" : '<span class="muted">-</span>'),
    '<span class="pair"><input class="u-w-45" type="number" min="1" max="50" id="rm-cap-' + r.id + '" placeholder="' + load.default_capacity + '" value="' + (r.capacity !== load.default_capacity ? r.capacity : "") + '" aria-label="업무 한도(동시에 맡는 일 수)">' +
      '<button class="small" data-rm-cap="' + r.id + '">업무 한도 저장</button></span> ' +
      '<span class="pair"><input class="u-w-45" type="number" min="1" max="80" id="rm-wh-' + r.id + '" placeholder="40" aria-label="주당 시간">' +
      '<button class="small" data-rm-wh="' + r.id + '">주당 시간</button></span> ' +
      (ME.role === "admin" ? '<span class="pair"><input class="u-w-45" type="number" min="0" step="1" id="rm-rate-' + r.id + '" placeholder="$/h" aria-label="시간당 단가(USD)">' +
        '<button class="small" data-rm-rate="' + r.id + '">단가</button></span> ' : "") +
      '<button class="small" data-rm-handover="' + r.id + '">인계 점검</button> ' +
      '<button class="small" data-rm-skills="' + r.id + '" data-name="' + escAttr(r.name || r.role) + '">스킬 수준</button> ' +
      '<span class="pair"><input type="date" id="rm-from-' + r.id + '" value="' + today + '" aria-label="부재 시작"><input type="date" id="rm-to-' + r.id + '" value="' + today + '" aria-label="부재 끝">' +
      '<input class="u-w-6" id="rm-why-' + r.id + '" placeholder="사유" maxlength="200"><button class="small" data-rm-abs="' + r.id + '">부재 추가</button></span>',
  ]);
  const aRows = agents.map(r => [
    esc(r.name && r.name !== r.role ? r.name + " (" + r.role + ")" : r.role), String(r.active_tasks || 0),
    r.queue_wait_seconds ? "약 " + Math.max(1, Math.round(r.queue_wait_seconds / 60)) + "분" : '<span class="muted">-</span>',
    r.performance_score === null || r.performance_score === undefined ? '<span class="muted">근거 부족</span>'
      : r.performance_score.toFixed(2) + '<div class="muted pm-note">' + esc(r.performance_source || "") + "</div>",
  ]);
  const absRows = absences.map(a => [esc(a.human_name), esc(a.starts_on) + " ~ " + esc(a.ends_on), esc(a.reason || ""),
    '<button class="small danger" data-rm-del="' + a.id + '">지우기</button>']);
  slot.innerHTML = '<section class="card"><h2>업무량·부재</h2>' +
    '<p class="muted">업무 한도(건수) 기준입니다 — 매칭이 쓰는 값. 시간으로 본 활용도는 <a href="#tab-resourceplanning">자원 운용</a>에 있습니다.</p>' +
    helpBox('<ul class="muted help-list">' +
      "<li>사람마다 지금 맡은 일이 한도에 얼마나 찼는지 봅니다. <b>진행 중/업무 한도</b> = 확정 배정 중 아직 끝나지 않은 할 일 수 / 동시에 맡을 수 있는 할 일 수(비우면 기본 " + load.default_capacity + "). 매칭은 한도까지 남은 일이 많을수록 가용성 점수를 높게 주고, 꽉 찬 사람은 후보 뒤로 보내며 '업무 한도 초과'로 표시합니다.</li>" +
      "<li><b>부재</b>(휴가·출장·교육 등)를 적어 두면 그 기간에는 매칭에서 '불가'가 되고, 2주 안에 시작하는 부재는 후보 옆에 미리 알려 줍니다. 구성원은 \"맡은 일\"에서 자기 부재를 직접 적을 수 있습니다.</li>" +
      "<li>배정 요청은 막지 않습니다 — 업무 한도를 넘기거나 부재 중인 사람에게 요청하면 경고가 뜨고 활동 기록(<code>assignment_requested_with_warning</code>)에 남습니다.</li>" +
      "<li><b>에이전트</b>는 맡은 할 일 수와, 로컬 모델(Ollama)을 쓰면 지금 맡길 때 예상 대기가 매칭에 반영됩니다. 적합도는 관리자 입력이 없으면 목표 달성 평균과 사람이 그 에이전트 결과물을 승인한 비율로 자동 계산합니다(근거가 모자라면 비움).</li>" +
      "</ul>") +
    "<h3>사람</h3>" + '<div class="pm-wide">' + table(["이름", "역할", "진행 중/업무 한도", "부재", "설정"], hRows, { empty: "등록된 사람이 없습니다." }) + "</div>" +
    "<h3>예정된 부재</h3>" + table(["이름", "기간", "사유", ""], absRows, { empty: "예정된 부재가 없습니다." }) +
    '<details class="rm-agents"><summary><h3 style="display:inline">에이전트 ' + agents.length + "개</h3> " +
      '<span class="muted">맡은 할 일 ' + agents.reduce((a, r) => a + (r.active_tasks || 0), 0) + "건 · 자동 적합도 근거 있음 " +
      agents.filter(r => r.performance_score !== null && r.performance_score !== undefined).length + "개</span></summary>" +
      '<div class="pm-wide-sm">' + table(["에이전트", "맡은 할 일", "모델 대기", "적합도"], aRows, { empty: "온보딩된 에이전트가 없습니다." }) + "</div></details>" +
    '<p class="muted" id="rm-msg"></p><div id="rm-skills" data-closable="1"></div><div id="rm-handover"></div></section>';
  const msg = t => { slot.querySelector("#rm-msg").textContent = t; };
  slot.querySelectorAll("[data-rm-rate]").forEach(b => b.onclick = async () => {
    const raw = slot.querySelector("#rm-rate-" + b.dataset.rmRate).value.trim();
    try { await api("PUT", "/api/human-pool/" + b.dataset.rmRate + "/hourly-rate", { hourly_rate: raw === "" ? null : Number(raw) }); msg("시간당 단가를 저장했습니다(자원 운용의 비용·예산에 반영)."); }
    catch (e) { msg("저장하지 못했습니다: " + (e.message || e)); }
  });
  slot.querySelectorAll("[data-rm-skills]").forEach(b => b.onclick = () =>
    _renderSkillLevels(slot.querySelector("#rm-skills"), "human", Number(b.dataset.rmSkills), "스킬 수준 — " + b.dataset.name));
  slot.querySelectorAll("[data-rm-handover]").forEach(b => b.onclick = () => _renderHandover(slot.querySelector("#rm-handover"), Number(b.dataset.rmHandover)));
  slot.querySelectorAll("[data-rm-cap]").forEach(b => b.onclick = async () => {
    const raw = slot.querySelector("#rm-cap-" + b.dataset.rmCap).value.trim();
    try { await api("PUT", "/api/human-pool/" + b.dataset.rmCap + "/capacity", { max_concurrent_tasks: raw === "" ? null : Number(raw) }); _renderResourceLoad(slot); }
    catch (e) { msg("저장하지 못했습니다: " + (e.message || e)); }
  });
  slot.querySelectorAll("[data-rm-wh]").forEach(b => b.onclick = async () => {
    const raw = slot.querySelector("#rm-wh-" + b.dataset.rmWh).value.trim();
    try { await api("PUT", "/api/human-pool/" + b.dataset.rmWh + "/weekly-hours", { weekly_hours: raw === "" ? null : Number(raw) }); msg("주당 시간을 저장했습니다(자원 운용 화면의 활용도에 반영)."); }
    catch (e) { msg("저장하지 못했습니다: " + (e.message || e)); }
  });
  slot.querySelectorAll("[data-rm-abs]").forEach(b => b.onclick = async () => {
    const id = b.dataset.rmAbs;
    try {
      await api("POST", "/api/human-pool/" + id + "/absences", { starts_on: slot.querySelector("#rm-from-" + id).value,
        ends_on: slot.querySelector("#rm-to-" + id).value, reason: slot.querySelector("#rm-why-" + id).value });
      _renderResourceLoad(slot);
    } catch (e) { msg("부재를 추가하지 못했습니다: " + (e.message || e)); }
  });
  slot.querySelectorAll("[data-rm-del]").forEach(b => b.onclick = async () => {
    try { await api("DELETE", "/api/resource-absences/" + b.dataset.rmDel); _renderResourceLoad(slot); }
    catch (e) { msg("지우지 못했습니다: " + (e.message || e)); }
  });
}

/* ---------- 자원 운용(2026-11-27, Resource Management Phase B — 7번 활용도, 2번 기한·인원·수요) ---------- */
async function renderResourcePlanning(content) {
  const d = await api("GET", "/api/resource-planning");
  const u = d.utilization, s = u.summary;
  const pct = v => v === null || v === undefined ? "—" : Math.round(v * 100) + "%";
  const heat = c => {
    if (c.ratio === null) return '<td class="rp-cell muted">—</td>';
    const r = c.ratio;
    const cls = r > 1 ? "rp-over" : r >= u.thresholds.high ? "rp-high" : r >= u.thresholds.bench ? "rp-mid" : "rp-low";
    return '<td class="rp-cell ' + cls + '" title="배분 ' + c.allocated_hours + "시간 / 가용 " + c.capacity_hours + "시간 · 할 일 " + c.tasks + "건" +
      (c.absent_days ? " · 부재 " + c.absent_days + "일" : "") + '">' + Math.round(r * 100) + "%" +
      '<div class="rp-sub">' + c.allocated_hours + "/" + c.capacity_hours + "h" + (c.absent_days ? " · 부재" + c.absent_days : "") + "</div></td>";
  };
  const weekLabel = w => w.slice(5).replace("-", "/") + "주";
  const heatRows = u.people.map(p => "<tr><th scope=\"row\">" + esc(p.name) + '<div class="muted pm-note">' + esc(p.role) + " · 주 " + p.weekly_hours + "h</div></th>" +
    p.cells.map(heat).join("") +
    "<td>" + (p.overdue_tasks ? '<span class="gate-badge gate-warn">지연 ' + p.overdue_tasks + "</span> " : "") +
    (p.unscheduled_tasks ? '<span class="muted">기한·추정 없음 ' + p.unscheduled_tasks + "건</span>" : "") + "</td></tr>").join("");
  const dl = (list, overdue) => table(["할 일", "역할", "기한", "상태", "맡은 사람·에이전트", "예상"], list.map(t => [
    "#" + t.id, esc(t.role_name), esc(t.due_date) + ' <span class="gate-badge ' + (overdue ? "gate-warn" : "gate-info") + '">' +
      (overdue ? (-t.days_left) + "일 지남" : t.days_left === 0 ? "오늘" : t.days_left + "일 남음") + "</span>",
    statusBadge(t.status), t.assignees ? esc(t.assignees) : '<span class="gate-badge gate-warn">배정 없음</span>', t.estimate_hours ? t.estimate_hours + "h" : "-"]),
    { empty: overdue ? "기한이 지난 할 일이 없습니다." : "7일 안에 기한인 할 일이 없습니다." });
  content.innerHTML = '<section class="card"><h2>자원 운용</h2>' +
    helpBox('<ul class="muted help-list">' +
      "<li><b>활용도</b> = 앞으로 4주, 사람마다 주별로 배분된 시간 ÷ 그 주 가용 시간. 끝나지 않은 할 일의 <b>예상 시간</b>을 배정된 사람 수로 나눠 오늘부터 <b>기한</b>까지 평일에 고르게 놓습니다. 기한이 지난 일은 이번 주에 모읍니다. 가용 시간은 <b>주당 시간</b>(사람 인력 관리, 기본 40)에서 부재일만큼 뺍니다.</li>" +
      "<li>기한이나 예상 시간이 없는 할 일은 달력에 놓지 않고 <b>기한·추정 없음</b>으로 따로 셉니다 — 협업 워크스페이스에서 기한·예상 시간을 넣으면 반영됩니다.</li>" +
      "<li>색: 초록 30% 미만(여유) · 파랑 30~85% · 주황 85% 이상 · 빨강 100% 초과. 칸에 마우스를 올리면 시간·할 일 수가 보입니다.</li>" +
      "<li><b>역할별 수요</b>의 '최근 4주 시작'은 처음 배정 요청·파이프라인 실행이 4주 안인 할 일 수(할 일에는 만든 시각이 없어 시작 기준), '정기 실행 예정'은 앞으로 4주 정기 실행이 만들 할 일 수입니다.</li>" +
      "</ul>") +
    '<div class="pm-tiles">' +
      _rpTile("평균 활용도(4주)", pct(s.avg_utilization), "사람 " + s.people + "명") +
      _rpTile("가용 시간 초과", String(s.over_allocated_cells), "사람·주 칸 수(100% 초과)") +
      _rpTile("지연", String(d.deadlines.overdue.length), "기한 지난 할 일") +
      _rpTile("7일 안 기한", String(d.deadlines.due_soon.length), "임박한 할 일") +
      _rpTile("인원 부족", String(d.headcount_gaps.length), "필요 인원보다 배정이 적은 할 일") +
      _rpTile("여유 인력", String(s.bench.length), s.bench.length ? esc(s.bench.slice(0, 4).join(", ")) + (s.bench.length > 4 ? " 외" : "") : "앞으로 2주 30% 미만") +
    "</div>" +
    "<h3>사람별 활용도(앞으로 4주)</h3>" +
    '<div class="table-wrap rp-wrap"><table class="rp-heat"><thead><tr><th>사람</th>' + u.weeks.map(w => "<th>" + weekLabel(w) + "</th>").join("") +
      "<th>참고</th></tr></thead><tbody>" + (heatRows || '<tr><td colspan="6" class="muted">등록된 사람이 없습니다.</td></tr>') + "</tbody></table></div>" +
    "<h3>기한 지남</h3>" + '<div class="pm-wide-sm">' + dl(d.deadlines.overdue, true) + "</div>" +
    "<h3>7일 안 기한</h3>" + '<div class="pm-wide-sm">' + dl(d.deadlines.due_soon, false) + "</div>" +
    "<h3>인원 부족</h3>" + '<div class="pm-wide-sm">' + table(["할 일", "역할", "필요", "확정", "요청 중", "부족", "기한"], d.headcount_gaps.map(g => [
      "#" + g.id, esc(g.role_name), String(g.headcount || 1), String(g.assigned), String(g.requested), "<b>" + g.short + "</b>", g.due_date ? esc(g.due_date) : "-"]),
      { empty: "인원이 모자란 할 일이 없습니다." }) + "</div>" +
    "<h3>역할별 수요와 공급</h3>" + '<div class="pm-wide-sm">' + table(["역할", "열린 할 일", "배정 안 됨", "예상 시간 합", "최근 4주 시작(주당)", "정기 실행 예정(4주)", "외부 입력 예상(4주)", "가용 사람", "에이전트"], d.demand.map(r => [
      esc(r.role) + (r.no_supply ? ' <span class="gate-badge gate-warn">맡을 자원 없음</span>' : ""), String(r.open), r.unassigned ? "<b>" + r.unassigned + "</b>" : "0",
      r.open_hours ? r.open_hours + "h" : "-", r.recent_per_week ? r.recent_per_week.toFixed(1) : "0", String(r.scheduled_next), String(r.inbound_next || 0), String(r.people), String(r.agents)]),
      { empty: "열린 할 일이 없습니다." }) + "</div>" +
    '<div id="rp-cost-slot"></div>' +
    '<div id="rp-whatif-slot"></div>' +
    "</section>";
  _renderResourceCosts(content.querySelector("#rp-cost-slot"));
  _renderWhatIf(content.querySelector("#rp-whatif-slot"), d.demand.map(r => r.role).concat(u.people.map(p => p.role)));
}

/* ---------- 비용·예산(2026-11-27, Resource Management Phase C — 5번 시간 기반 비용) ---------- */
async function _renderResourceCosts(slot) {
  if (!slot) return;
  const c = await api("GET", "/api/resource-costs");
  const st = { over: '<span class="gate-badge gate-warn sys-error">초과</span>', warn: '<span class="gate-badge gate-warn">주의</span>', ok: '<span class="gate-badge gate-ok">여유</span>' };
  const money = v => "$" + (v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(2));
  slot.innerHTML = "<h3>비용·예산</h3>" +
    '<p class="muted">업무 요청마다 <b>인건비(기록)</b> = 할 일에 기록한 작업 시간 × 시간당 단가, <b>인건비(추정)</b> = 시간을 기록하지 않은 사람의 시간당 단가 × 그 사람 몫의 예상 시간(할 일 예상 시간 ÷ 배정 인원), <b>AI(실측)</b> = 그 할 일들로 쓴 실제 AI 사용 금액(모델 등록 단가). 예산을 넣으면 ' +
    Math.round(c.budget_warn * 100) + "% 이상 주의, 넘으면 초과로 표시합니다." +
    (c.people_missing_rate ? " 시간당 단가가 없는 사람 " + c.people_missing_rate + "명 — '사람 인력 관리'에서 admin이 넣으면 인건비에 들어갑니다." : "") + "</p>" +
    '<div class="pm-wide">' + table(["업무 요청", "할 일", "인건비(기록)", "인건비(추정)", "AI(실측)", "합계", "예산", "상태", "설정"], c.briefs.map(b => [
      "#" + b.brief_id + " " + esc(b.title), String(b.tasks),
      b.logged_hours ? money(b.labor_logged) + '<div class="muted pm-note">' + b.logged_hours + "시간</div>" : '<span class="muted">-</span>',
      money(b.labor_estimated) + (b.missing_rate || b.missing_estimate ? '<div class="muted pm-note">' + (b.missing_rate ? "단가 없음 " + b.missing_rate : "") +
        (b.missing_rate && b.missing_estimate ? " · " : "") + (b.missing_estimate ? "예상 시간 없음 " + b.missing_estimate : "") + "</div>" : ""),
      money(b.ai_cost) + (b.ai_partial ? '<div class="muted pm-note">단가 없는 모델 포함</div>' : ""),
      "<b>" + money(b.total) + "</b>", b.budget_usd ? money(b.budget_usd) + '<div class="muted pm-note">' + Math.round(b.ratio * 100) + "%</div>" : '<span class="muted">-</span>',
      b.status ? st[b.status] : "-",
      '<span class="pair"><input type="number" min="1" step="1" id="rp-bud-' + b.brief_id + '" placeholder="USD" class="u-w-55" aria-label="예산(USD)"><button class="small" data-rp-bud="' + b.brief_id + '">예산</button></span>',
    ]), { empty: "비용이 생긴 업무 요청이 없습니다." }) + "</div>" +
    (c.teams.length ? "<h4>팀별 비용</h4>" + table(["팀", "할 일", "인건비(기록)", "인건비(추정)", "AI(실측)"], c.teams.map(t => [esc(t.name), String(t.tasks), money(t.labor_logged || 0), money(t.labor_estimated), money(t.ai_cost)])) : "") +
    _costCategoriesLine(c.categories) +
    '<p class="muted" id="rp-cost-msg"></p>';
  slot.querySelectorAll("[data-go]").forEach(b => { b.onclick = () => selectTab(b.dataset.go); });
  slot.querySelectorAll("[data-rp-bud]").forEach(b => b.onclick = async () => {
    const raw = slot.querySelector("#rp-bud-" + b.dataset.rpBud).value.trim();
    try { await api("PUT", "/api/briefs/" + b.dataset.rpBud + "/budget", { budget_usd: raw === "" ? null : Number(raw) }); _renderResourceCosts(slot); }
    catch (e) { slot.querySelector("#rp-cost-msg").textContent = e.message || String(e); }
  });
}

// 비용 7범주(1.4, 2026-12-15, 백서 Ch10) — 측정 안 되는 범주는 0으로 보여주지 않고 "측정 안 함"을 그대로 보여준다.
// 다른 화면에서는 한 줄과 기준 화면 링크만(2026-12-18, 화면 중복 점검 — 같은 표가 자원 운용·분기 운영 리뷰 두 곳에 있었다)
function _costCategoriesLine(cats) {
  if (!cats) return "";
  const vals = Object.values(cats);
  const measured = vals.filter(c => c.amount !== null && c.amount !== undefined);
  const sum = measured.reduce((a, c) => a + c.amount, 0);
  return '<p class="muted">비용 7범주 — 측정한 ' + measured.length + "개 범주 합계 $" + (sum >= 100 ? Math.round(sum).toLocaleString() : sum.toFixed(2)) +
    (vals.length - measured.length ? " · 측정 안 함 " + (vals.length - measured.length) + "개" : "") +
    ' <button class="small" data-go="cost">범주별로 보기(현황 › 비용)</button></p>';
}

function _costCategoriesHtml(cats) {
  if (!cats) return "";
  const money = v => "$" + (v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(2));
  const order = ["consumption", "labor", "incident_recovery", "governance", "platform", "infrastructure", "compliance"];
  return "<h4>비용 7범주</h4>" + table(["범주", "금액", "비고"], order.map(k => {
    const c = cats[k];
    const note = k === "incident_recovery" ? c.retries + "건 재시도" + (c.unpriced ? " · 단가 없음 " + c.unpriced : "") :
      k === "governance" ? c.decisions + "건 결정 · " + c.hours + "시간" + (c.unrated ? " · 시급 없음 " + c.unrated + "건(제외)" : "") :
      k === "compliance" ? c.reason + "(활동 " + c.activity_count + "건)" :
      c.measured ? "" : c.reason;
    return [esc(c.label), c.amount === null ? '<span class="muted">측정 안 함</span>' : money(c.amount), esc(note || "")];
  }));
}

function _rpTile(label, value, sub) {
  return '<div class="pm-tile"><div class="pm-tile-label">' + esc(label) + '</div><div class="pm-tile-value">' + value +
    '</div><div class="pm-tile-sub muted">' + sub + "</div></div>";
}

/* ---------- 인계 점검(2026-11-27, Resource Management Phase C — 퇴사·장기 부재 전에) ---------- */
async function _renderHandover(box, humanId) {
  const h = await api("GET", "/api/human-pool/" + humanId + "/handover");
  const users = await api("GET", "/api/approval-delegations").then(d => d.candidates).catch(() => []);
  const workRows = h.work.map(w => [
    "#" + w.task_id, esc(w.role_name), statusBadge(w.status) + (w.due_date ? '<div class="muted pm-note">기한 ' + esc(w.due_date) + "</div>" : ""),
    w.suggestion ? esc(w.suggestion.name) + ' <span class="muted">(' + esc(label(w.suggestion.type)) + " · " + w.suggestion.score + ")</span>" +
      ((w.suggestion.notes || []).length ? '<div class="muted pm-note">' + w.suggestion.notes.map(esc).join(" · ") + "</div>" : "")
      : (w.status === "requested" ? '<span class="muted">요청 중 — 결재함에서 반려하면 끝납니다</span>' : '<span class="muted">맞는 후보 없음</span>'),
    w.suggestion ? '<button class="small" data-ho-replace="' + w.assignment_id + '" data-task="' + w.task_id + '" data-type="' + w.suggestion.type + '" data-id="' + w.suggestion.id + '">이 후보로 교체 요청</button>' : "",
  ]);
  box.innerHTML = '<div class="card ab-box"><div class="ab-head"><b>인계 점검 — ' + esc(h.human.name) + "</b> " +
    (h.open_count ? '<span class="gate-badge gate-warn">남은 일 ' + h.open_count + "건</span>" : '<span class="gate-badge gate-ok">남은 일 없음</span>') +
    ' <button class="small" id="ho-close">닫기</button></div>' +
    "<h4>맡고 있는 할 일</h4>" + table(["할 일", "역할", "상태", "대신 맡을 후보(매칭 1순위, 본인 제외)", ""], workRows, { empty: "끝나지 않은 배정이 없습니다." }) +
    '<p class="muted">교체 요청은 평소 배정처럼 결재를 거치고, 확정되면 원래 배정을 대신합니다.</p>' +
    "<h4>팀 소속</h4>" + (h.teams.length ? "<ul>" + h.teams.map(t => "<li>" + esc(t.name) + (t.role_label ? " — " + esc(t.role_label) : "") + "</li>").join("") + "</ul><p class=\"muted\">\"팀 관리\"에서 구성원을 바꾸세요.</p>" : '<p class="muted">없음</p>') +
    "<h4>이 사람이 결재권자인 대기 결재 " + h.approvals.length + "건</h4>" +
    (h.approvals.length && h.human.user_id ? '<div class="inline"><select id="ho-to"><option value="">admin·manager 누구나</option>' +
      users.filter(u => u.id !== h.human.user_id).map(u => '<option value="' + u.id + '">' + esc(u.username) + "</option>").join("") +
      '</select> <button class="small" id="ho-transfer">모두 넘기기</button></div>' : '<p class="muted">없음</p>') +
    "<h4>보고 대상(이 사람이 상사)</h4>" + (h.reports.length ? "<ul>" + h.reports.map(r => "<li>" + esc(r.name) + "</li>").join("") + "</ul><p class=\"muted\">새 상사는 \"조직 관리\"(부서장)나 \"사람 인력 관리\"에서 정하세요(결재 체인이 상사를 따릅니다).</p>" : '<p class="muted">없음</p>') +
    // 자동화 넘기기(2026-11-28) — 만든 사람이 꺼지거나 권한이 내려가면 자동화가 스스로 멈추고, 여기서 넘기면 다시 켜진다.
    "<h4>이 사람 이름으로 도는 자동화</h4>" + (h.automations.length ? "<ul>" + h.automations.map(a => "<li>" + esc(a.kind) + " — " + esc(a.name) +
      (a.paused ? ' <span class="gate-badge gate-warn" title="' + esc(a.note || "") + '">멈춤</span>' : "") + "</li>").join("") + "</ul>" +
      (h.human.user_id ? '<div class="inline"><select id="ho-auto-to" aria-label="넘겨받을 사람"><option value="">넘겨받을 admin·manager</option>' +
        users.filter(u => u.id !== h.human.user_id).map(u => '<option value="' + u.id + '">' + esc(u.username) + "</option>").join("") +
        '</select> <button class="small" id="ho-auto-transfer">자동화 넘기기</button></div>' : "") +
      '<p class="muted">만든 사람의 계정이 꺼지거나 admin·manager가 아니게 되면 자동화는 다음 실행 때 스스로 멈춥니다. 넘기면 새 사람 이름으로 돌고, 그 이유로 멈춘 것은 다시 켜집니다.</p>' : '<p class="muted">없음</p>') +
    '<p class="muted" id="ho-msg"></p></div>';
  box.querySelector("#ho-close").onclick = () => { box.innerHTML = ""; };
  box.querySelectorAll("[data-ho-replace]").forEach(b => b.onclick = async () => {
    try {
      const r = await api("POST", "/api/tasks/" + b.dataset.task + "/assignments", { resource_type: b.dataset.type,
        resource_id: Number(b.dataset.id), replaces_assignment_id: Number(b.dataset.hoReplace) });
      box.querySelector("#ho-msg").textContent = "교체 요청을 보냈습니다" + (r.status === "confirmed" ? "(바로 확정)" : " — 결재함에서 처리하세요") + ".";
      b.disabled = true;
    } catch (e) { box.querySelector("#ho-msg").textContent = e.message || String(e); }
  });
  const tr = box.querySelector("#ho-transfer");
  if (tr) tr.onclick = async () => {
    const to = box.querySelector("#ho-to").value;
    try {
      const r = await api("POST", "/api/users/" + h.human.user_id + "/transfer-approvals", { to_user_id: to ? Number(to) : null });
      box.querySelector("#ho-msg").textContent = "대기 결재 " + r.transferred + "건을 넘겼습니다.";
      _renderHandover(box, humanId);
    } catch (e) { box.querySelector("#ho-msg").textContent = e.message || String(e); }
  };
  const at = box.querySelector("#ho-auto-transfer");
  if (at) at.onclick = async () => {
    const to = box.querySelector("#ho-auto-to").value;
    if (!to) { box.querySelector("#ho-msg").textContent = "넘겨받을 사람을 고르세요."; return; }
    try {
      const r = await api("POST", "/api/users/" + h.human.user_id + "/transfer-automations", { to_user_id: Number(to) });
      box.querySelector("#ho-msg").textContent = "자동화 " + r.transferred + "개를 넘겼습니다.";
      _renderHandover(box, humanId);
    } catch (e) { box.querySelector("#ho-msg").textContent = e.message || String(e); }
  };
  box.scrollIntoView({ behavior: scrollMotion(), block: "nearest" });
}

/* ---------- 자원 분석(2026-11-27, Resource Management Phase D — 6·8·9·10번) ---------- */
// 업무 분배 사람별 몰림 막대(2026-12-29, 개선 우선순위 제안 — 시각화 표의 "자원 분석" 빈칸) — 지니 계수는 숫자라
// "얼마나 몰렸나"가 바로 안 들어왔다. 사람별 진행 건수를 그 역할 안에서 가장 많은 사람 기준으로 막대 길이로
// 보이고, 지연 있는 사람만 빨강으로 — 숫자 그대로(진행·긴급·지연)는 title 툴팁에 남긴다.
function _riDistributionBars(members) {
  const max = Math.max(1, ...members.map(m => m.active));
  return members.map(m =>
    '<div class="stat-row"><span>' + esc(m.name) + '</span>' +
    '<span style="flex:1;margin:0 0.5rem;background:#eee;border-radius:3px" title="진행 ' + m.active + " · 긴급 " + m.urgent + " · 지연 " + m.overdue + '">' +
    '<span style="display:block;height:0.8em;border-radius:3px;background:' + (m.overdue ? "#d94a4a" : m.urgent ? "#d69120" : "#4a90d9") +
    ';width:' + Math.round((m.active / max) * 100) + '%"></span></span><span>' + m.active + "·" + m.urgent + "·" + m.overdue + "</span></div>"
  ).join("");
}

async function renderResourceInsights(content) {
  const d = await api("GET", "/api/resource-insights");
  const pct = v => v === null || v === undefined ? "—" : Math.round(v * 100) + "%";
  const hrs = v => v === null || v === undefined ? "—" : (v < 1 ? Math.round(v * 60) + "분" : v.toFixed(1) + "h");
  const money = v => v === null || v === undefined ? "—" : "$" + (v >= 100 ? Math.round(v) : v.toFixed(2));
  const side = s => !s ? '<span class="muted">없음</span>' :
    "승인 " + pct(s.approval_rate) + " · 한 번에 " + pct(s.first_pass_rate) + '<div class="muted pm-note">결재 ' + s.decided + "건 · 첫 승인까지 " + hrs(s.hours_to_approval) + " · 할 일당 " + money(s.cost_per_task) + "</div>";
  const lv = { ok: "gate-ok", warn: "gate-warn", info: "gate-info", muted: "" };
  const hv = d.human_vs_ai;
  const skillSt = { none: '<span class="gate-badge gate-warn sys-error">공급 없음</span>', thin: '<span class="gate-badge gate-warn">얇음</span>', ok: '<span class="gate-badge gate-ok">충분</span>' };
  content.innerHTML = '<section class="card"><h2>자원 분석</h2>' +
    helpBox('<ul class="muted help-list">' +
      "<li><b>사람 vs AI</b>: 같은 역할을 사람에게 맡겼을 때와 에이전트에게 맡겼을 때, <b>사람이 결재한 결과물만</b>(자동 승인 제외) 비교합니다 — 승인율, 처음 결정된 결과물이 승인된 비율(한 번에), 배정 확정부터 첫 승인까지 시간, 할 일당 비용(사람은 추정 인건비, 에이전트는 실제 AI 금액). 양쪽 모두 결재 " + hv.min_decisions + "건 이상일 때만 추천합니다.</li>" +
      "<li><b>채워지지 않은 수요</b>: 최근 30일 매칭이 맞는 후보를 하나도 못 찾은 역할(같은 할 일은 하루 한 번만 셈).</li>" +
      "<li><b>스킬 수요·공급</b>: 끝나지 않은 할 일의 필요 스킬 ↔ 가용 사람·활성 에이전트가 가진 스킬. 공급 없음·얇음(1곳뿐인데 할 일 3건 이상)을 먼저.</li>" +
      "<li><b>팀</b>: 사람 구성원의 부하 합(끝나지 않은 할 일/업무 한도), 다른 팀과 겹치는 사람(3팀 이상이면 경고), 팀에 배정된 열린 할 일, 팀 실행 결과.</li>" +
      "<li><b>업무 분배</b>: 같은 역할의 사람 2명 이상일 때, 끝나지 않은 할 일이 고르게 나뉘는지(지니 계수 0 = 고름, 1에 가까울수록 한쪽에 몰림)와 긴급·높음 일의 집중. 막대 길이는 그 역할 안에서 가장 진행이 많은 사람 기준이고, 지연 있으면 빨강·긴급만 있으면 주황입니다. 성과 점수는 쓰지 않습니다.</li>" +
      "<li><b>사기·역량유지</b>: 분기마다 한 번, 번아웃 징후 유무와 무작위 점검 통과 여부를 적습니다(HR·매니저가 관찰해 기록 — 본인 응답이 아닙니다). 분기(90일)가 지나도록 체크가 없으면 연체로 표시합니다.</li>" +
      "</ul>") +
    "<h3>역할별 사람 vs AI</h3>" + '<div class="pm-wide">' + table(["역할", "사람", "에이전트", "추천"], hv.roles.map(r => [
      esc(r.role), side(r.human), side(r.agent),
      '<span class="gate-badge ' + (lv[r.recommendation.level] || "") + '">' + esc(r.recommendation.label) + '</span><div class="muted pm-note">' + esc(r.recommendation.why) + "</div>"]),
      { empty: "사람이 결재한 결과물이 아직 없습니다." }) + "</div>" +
    "<h3>채워지지 않은 수요(최근 30일)</h3>" + '<div class="pm-wide-sm">' + table(["역할", "매칭 실패", "할 일", "자주 요구된 스킬", "제안"], hv.unmet.map(u => [
      esc(u.role), String(u.misses), String(u.tasks), esc(u.skills.join(", ") || "-"), esc(u.suggestion)]),
      { empty: "매칭이 후보를 못 찾은 기록이 없습니다." }) + "</div>" +
    "<h3>스킬 수요·공급</h3>" + '<div class="pm-wide">' + table(["스킬", "상태", "열린 할 일", "예상 시간", "숙련 이상", "사람", "에이전트", "제안"], d.skills.map(s => [
      esc(s.skill), skillSt[s.status], String(s.open_tasks), s.hours ? s.hours + "h" : "-",
      s.supply ? s.skilled + "/" + s.supply : '<span class="muted">-</span>',
      s.people.length ? esc(s.people.join(", ")) : '<span class="muted">-</span>', s.agents.length ? esc(s.agents.join(", ")) : '<span class="muted">-</span>',
      s.suggestion ? esc(s.suggestion) : '<span class="muted">-</span>']), { empty: "열린 할 일에 필요 스킬이 적혀 있지 않습니다." }) + "</div>" +
    "<h3>팀</h3>" + '<div class="pm-wide">' + table(["팀", "구성", "구성원 부하", "팀 열린 할 일", "팀 실행", "겹침"], d.teams.map(t => [
      esc(t.name) + '<div class="muted pm-note">' + esc(t.member_names.join(", ")) + "</div>", "사람 " + t.humans + " · 에이전트 " + t.agents,
      t.member_capacity ? t.member_active_tasks + "/" + t.member_capacity + " (" + pct(t.utilization) + ")" : '<span class="muted">-</span>',
      String(t.open_team_tasks), t.crew_runs ? "완료 " + t.crew_completed + " · 실패 " + t.crew_failed + " / " + t.crew_runs : '<span class="muted">-</span>',
      t.overlaps.length ? (t.overlap_warning ? '<span class="gate-badge gate-warn">3팀 이상</span> ' : "") + esc(t.overlaps.map(o => o.name + "(" + o.teams + "팀)").join(", ")) : '<span class="muted">-</span>']),
      { empty: "활성 팀이 없습니다." }) + "</div>" +
    "<h3>업무 분배(같은 역할의 사람들)</h3>" + '<div class="pm-wide">' + table(["역할", "사람", "끝나지 않은 할 일", "지니", "최다 몫", "사람별(진행·긴급·지연)", "주의"], d.distribution.map(g => [
      esc(g.role), String(g.people), String(g.active_total), g.gini === null ? "—" : g.gini.toFixed(2), pct(g.top_share),
      _riDistributionBars(g.members),
      g.flags.length ? g.flags.map(f => '<div class="gate-badge gate-warn pm-signal">' + esc(f) + "</div>").join("") : '<span class="muted">-</span>']),
      { empty: "같은 역할의 사람이 2명 이상인 역할이 없습니다." }) + "</div>" +
    "<h3>사기·역량유지(분기 점검)</h3>" +
    // 목적 고지·팀 단위 집계(2026-12-17, 운영 표준 PPL-07) — 개인 결과는 본인과 점검한 사람만 본다.
    '<p class="muted">📌 ' + esc(d.morale.purpose || "") + "</p>" +
    '<div class="pm-wide">' + table(["팀", "구성원", "이번 분기 점검", "번아웃 징후", "무작위 점검 미달"], (d.morale.teams || []).map(t => [
      esc(t.name), String(t.members), String(t.checked),
      t.suppressed ? '<span class="muted">— (점검 ' + d.morale.min_group + "명 미만)</span>" : String(t.burnout_signs),
      t.suppressed ? '<span class="muted">—</span>' : String(t.failed_random_check)]), { empty: "사람이 속한 활성 팀이 없습니다." }) + "</div>" +
    '<details><summary>개인별 점검 현황(결과는 본인·점검자에게만 보임)</summary>' +
    '<div class="pm-wide">' + table(["이름", "최근 체크", "번아웃 징후", "무작위 점검"], d.morale.people.map(p => [
      esc(p.name), p.last_checked_at ? esc(fmtTime(p.last_checked_at)) + (p.overdue ? ' <span class="gate-badge gate-warn">연체</span>' : "") : '<span class="gate-badge gate-warn sys-error">체크 안 함</span>',
      p.restricted ? '<span class="muted">🔒 점검자만</span>' : p.burnout_signs === null ? "—" : p.burnout_signs ? '<span class="gate-badge gate-warn sys-error">있음</span>' : "없음",
      p.restricted ? '<span class="muted">🔒</span>' : p.random_check_passed === null ? "—" : p.random_check_passed ? "통과" : '<span class="gate-badge gate-warn">미달</span>']),
      { empty: "등록된 사람이 없습니다." }) + "</div></details>" +
    '<div class="u-wrap inline u-mt-05"><label>사람 <select id="mc-human"><option value="">(고르세요)</option>' +
      d.morale.people.map(p => '<option value="' + p.human_id + '">' + escAttr(p.name) + "</option>").join("") + "</select></label>" +
    '<label><input type="checkbox" id="mc-burnout"> 번아웃 징후 있음</label>' +
    '<label>무작위 점검 <select id="mc-passed"><option value="">안 함</option><option value="1">통과</option><option value="0">미달</option></select></label>' +
    '<input class="u-w-14" id="mc-note" placeholder="메모(선택)" maxlength="300">' +
    '<button class="small" id="mc-save">분기 체크 기록</button> <span class="muted" id="mc-msg"></span></div>' +
    "</section>";
}
document.addEventListener("click", async e => {
  if (!(e.target && e.target.id === "mc-save")) return;
  const human = document.getElementById("mc-human").value, msg = document.getElementById("mc-msg");
  if (!human) { msg.textContent = "사람을 고르세요."; return; }
  const passedRaw = document.getElementById("mc-passed").value;
  try {
    await api("POST", "/api/human-pool/" + human + "/morale-check", {
      burnout_signs: document.getElementById("mc-burnout").checked,
      random_check_passed: passedRaw === "" ? null : passedRaw === "1",
      note: document.getElementById("mc-note").value,
    });
    msg.textContent = "기록했습니다.";
    refresh();
  } catch (err) { msg.textContent = err.message || String(err); }
});

/* ---------- 만약에(2026-11-28 — Resource Management 11번, `resource_scenarios`) ---------- */
function _renderWhatIf(slot, roles) {
  if (!slot) return;
  const uniq = [...new Set(roles.filter(Boolean))];
  slot.innerHTML = "<h3>만약에</h3>" +
    '<p class="muted">사람을 더 두거나 모델 동시 처리를 늘리면 어떻게 되는지 지금 기록으로 계산합니다 — 그 역할의 앞으로 4주 활용도(배분 시간 합 ÷ 가용 시간 합)와 가용 시간을 넘는 주 수, 파이프라인 시작까지 대기. 새 사람이 넘친 일을 나눠 맡는다고 가정한 추정치입니다.</p>' +
    '<div class="u-wrap inline"><label>역할 <input id="wi-role" list="wi-roles" placeholder="예: 백엔드 개발자"></label><datalist id="wi-roles">' +
    uniq.map(r => '<option value="' + escAttr(r) + '">').join("") + "</datalist>" +
    '<label>사람 <input class="u-w-4" type="number" id="wi-count" min="1" max="100" value="1">명</label>' +
    '<label>주당 <input class="u-w-4" type="number" id="wi-hours" min="1" max="80" value="40">시간</label>' +
    '<label>모델 동시 처리 +<input class="u-w-4" type="number" id="wi-slots" min="0" max="16" value="0"></label>' +
    '<button class="small" id="wi-run">계산</button> <span class="muted" id="wi-msg"></span></div><div id="wi-result"></div>';
  const pct = v => v === null || v === undefined ? "—" : Math.round(v * 100) + "%";
  slot.querySelector("#wi-run").onclick = async () => {
    const role = slot.querySelector("#wi-role").value.trim();
    const slots = Number(slot.querySelector("#wi-slots").value || 0);
    const body = { add_people: role ? [{ role, count: Number(slot.querySelector("#wi-count").value), weekly_hours: Number(slot.querySelector("#wi-hours").value) }] : [],
      extra_model_slots: slots };
    if (!role && !slots) { slot.querySelector("#wi-msg").textContent = "역할(사람 추가) 또는 모델 동시 처리 중 하나는 정하세요."; return; }
    try {
      const r = await api("POST", "/api/resource-what-if", body);
      slot.querySelector("#wi-msg").textContent = "";
      let html = "";
      if (r.roles.length) {
        html += table(["역할", "사람", "4주 평균 활용도", "가용 시간 넘는 주", "가장 바쁜 주", "주별(전 → 후)"], r.roles.map(x => [
          esc(x.role) + (x.new_role ? ' <span class="muted">(지금 이 역할의 사람 없음)</span>' : ""),
          x.people_before + " → " + (x.people_before + x.added),
          pct(x.before.avg_utilization) + " → <b>" + pct(x.after.avg_utilization) + "</b>",
          x.before.weeks_over + " → <b>" + x.after.weeks_over + "</b>",
          pct(x.before.peak) + " → " + pct(x.after.peak),
          esc(x.before.weekly.map(pct).join(" · ")) + "<br>→ " + esc(x.after.weekly.map(pct).join(" · ")),
        ]));
      }
      if (r.queue.extra_slots) {
        const m = s => s === null || s === undefined ? "—" : Math.round(s / 60) + "분";
        html += "<p>파이프라인 시작까지 대기(앞에 " + r.queue.jobs_ahead + "건): " + m(r.queue.wait_before) + " → <b>" + m(r.queue.wait_after) + "</b>" +
          (r.queue.slots ? " (동시 처리 " + r.queue.slots + " → " + (r.queue.slots + r.queue.extra_slots) + ")" : "") + "</p>" +
          (r.queue.note ? '<p class="muted">' + esc(r.queue.note) + "</p>" : "");
      }
      slot.querySelector("#wi-result").innerHTML = html;
    } catch (e) { slot.querySelector("#wi-msg").textContent = e.message || String(e); }
  };
}

/* ---------- 인사 자료 가져오기(2026-11-28 — Resource Management 12번, admin) ---------- */
function _renderHrImport(slot) {
  if (!slot || ME.role !== "admin") return;
  slot.innerHTML = '<section class="card"><h2>인사 자료 가져오기</h2>' +
    '<p class="muted">인사 시스템에서 내보낸 <b>CSV</b>로 사람·부재를 한꺼번에 넣습니다. 먼저 <b>미리 보기</b>로 줄마다 만들기·고치기·건너뜀·오류를 확인하고, <b>적용</b>을 눌러야 저장됩니다. 사람은 사번으로 찾아 있으면 고치고 없으면 만듭니다(오프보딩된 사람은 건너뜀).</p>' +
    '<p class="muted">사람 열: <code>employee_id,name,role,skills,weekly_hours,hourly_rate,max_concurrent_tasks,availability,department,email</code>(스킬은 ;로 구분, department=부서·email=연결된 계정의 개인 알림 메일은 선택, 빈 칸은 그대로 둠) · 부재 열: <code>employee_id,starts_on,ends_on,reason</code>(날짜 YYYY-MM-DD)</p>' +
    '<p class="muted"><b>캘린더</b>: "연동 설정"에 등록한 캘린더에서 앞으로 N일 안의 휴가·연차·병가·부재 일정을 부재로 넣습니다. 제목에 들어 있는 이름(또는 주최자)으로 사람을 찾고, 여러 사람과 맞거나 못 찾으면 넣지 않습니다. 반차는 부재가 하루 단위라 건너뛰고, 이미 겹치는 부재가 있으면 건너뜁니다.</p>' +
    '<div class="u-wrap inline"><select id="hr-kind" aria-label="가져올 것"><option value="people">사람</option><option value="absences">부재</option><option value="calendar">캘린더</option></select>' +
    '<span id="hr-cal" hidden><select id="hr-feed" aria-label="캘린더"></select> 앞으로 <input class="u-w-4" type="number" id="hr-days" min="1" max="92" value="60" aria-label="일 수">일</span>' +
    '<input type="file" id="hr-file" aria-label="인사 자료 CSV 파일" accept=".csv,text/csv"> <button class="small" id="hr-preview">미리 보기</button> <button class="small primary" id="hr-apply" disabled>적용</button>' +
    ' <span class="muted" id="hr-msg"></span></div><textarea id="hr-text" rows="4" style="width:100%;box-sizing:border-box;margin-top:0.4rem" placeholder="또는 CSV 내용을 붙여 넣으세요"></textarea>' +
    '<div id="hr-result"></div></section>';
  const $ = id => slot.querySelector("#" + id);
  $("hr-file").onchange = () => {
    const f = $("hr-file").files[0];
    if (!f) return;
    const rd = new FileReader();
    rd.onload = () => { $("hr-text").value = String(rd.result || ""); $("hr-apply").disabled = true; };
    rd.readAsText(f, "utf-8");
  };
  // 캘린더에서 부재(2026-11-28) — 고르면 CSV 입력 대신 캘린더·기간
  $("hr-kind").onchange = async () => {
    const cal = $("hr-kind").value === "calendar";
    $("hr-cal").hidden = !cal; $("hr-file").hidden = cal; $("hr-text").hidden = cal; $("hr-apply").disabled = true;
    if (cal && !$("hr-feed").options.length) {
      const feeds = await api("GET", "/api/calendar-feeds").catch(() => []);
      const list = (Array.isArray(feeds) ? feeds : (feeds.items || [])).filter(f => f.is_active !== false);
      $("hr-feed").innerHTML = list.length ? list.map(f => '<option value="' + f.id + '">' + esc(f.name) + "</option>").join("")
        : '<option value="">등록된 캘린더 없음</option>';
    }
  };
  $("hr-feed").onchange = () => { $("hr-apply").disabled = true; };
  $("hr-days").oninput = () => { $("hr-apply").disabled = true; };
  const run = async (apply) => {
    try {
      const cal = $("hr-kind").value === "calendar";
      if (cal && !$("hr-feed").value) { $("hr-msg").textContent = "먼저 '연동 설정'에서 캘린더를 등록하세요."; return; }
      const r = cal
        ? await api("POST", "/api/human-pool/import-calendar", { feed_id: Number($("hr-feed").value), days: Number($("hr-days").value) || 60, apply })
        : await api("POST", "/api/human-pool/import", { kind: $("hr-kind").value, csv: $("hr-text").value, apply });
      const act = { create: "만들기", update: "고치기", skip: "건너뜀", error: "오류" };
      $("hr-result").innerHTML = '<p>' + (apply ? "적용했습니다 — " : "미리 보기 — ") + "만들기 " + r.created + " · 고치기 " + r.updated + " · 오류 " + r.errors + "</p>" +
        table(r.calendar ? ["일정", "사번", "처리", "내용"] : ["줄", "사번", "처리", "내용"], r.rows.map(x => [r.calendar ? esc(x.event || "") : String(x.line), esc(x.employee_id || ""),
          x.action === "error" ? '<span class="gate-badge gate-warn">오류</span>' : esc(act[x.action] || x.action), esc(x.detail || "")]));
      $("hr-apply").disabled = apply || !(r.created + r.updated);
      if (apply) $("hr-msg").textContent = "사람 목록은 새로 고치면 반영됩니다.";
    } catch (e) { $("hr-msg").textContent = e.message || String(e); }
  };
  $("hr-preview").onclick = () => run(false);
  $("hr-apply").onclick = () => run(true);
  $("hr-text").oninput = () => { $("hr-apply").disabled = true; };
}

