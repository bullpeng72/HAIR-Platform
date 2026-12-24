/* global _OPTIMIZE_TIER_LABELS, _optimizeCandidateOption, api, confirmModal, esc, escAttr, helpBox, refresh */
/* global sectionTabs, selectTab, showMsg, table */
/* exported renderAgentOptimization */
/* ---------- 모델 추천·최적화(일괄) ---------- */

// 분류(tier)별로 접어 보이기(2026-11-30, 사용성 Phase J) — 펼친 표는 분류 하나만큼 짧다. 체크박스는 접혀 있어도 그대로라
// "변경 필요만 선택"·"선택 적용"·"추천대로 모두 적용"이 모든 분류에 걸쳐 동작한다. 줄이 12개 이하면 펼쳐 둔다.
function _optTierGroups(rows, headers, rowFn) {
  const order = [];
  const by = {};
  rows.forEach(r => { if (!by[r.tier]) { by[r.tier] = []; order.push(r.tier); } by[r.tier].push(r); });
  const open = rows.length <= 12 || order.length === 1;
  return order.map(tier => {
    const list = by[tier];
    const changed = list.filter(r => r.changed).length;
    return '<details class="opt-tier"' + (open ? " open" : "") + '><summary><b>' + esc(_OPTIMIZE_TIER_LABELS[tier] || tier) + "</b> — " +
      list.length + "개" + (changed ? " 중 " + changed + "개 변경 필요" : ", 모두 추천과 같음") + "</summary>" + table(headers, list.map(rowFn)) + "</details>";
  }).join("");
}

// 변경이 필요한 Agent만 먼저(2026-11-30, 사용성 Phase F — 39개 Agent 표 전체가 늘 펼쳐져 화면 글자 11,000자·입력칸 40개였다)
let _optShowAll = false;
async function renderAgentOptimization(content) {
  content.innerHTML = '<section class="card"><h2>에이전트별 모델 일괄 적용</h2><p class="muted">불러오는 중…</p></section>';
  let recs, platformLlm;
  let registry, auxLlm, fbLlm;
  try {
    [recs, platformLlm, registry, auxLlm, fbLlm] = await Promise.all([
      api("GET", "/api/agent-pool-optimization/recommendations"),
      api("GET", "/api/platform-llm-config"),
      api("GET", "/api/model-registry"),
      api("GET", "/api/auxiliary-llm-config"),
      api("GET", "/api/fallback-llm-config"),
    ]);
  } catch (e) {
    content.innerHTML = "";
    showMsg("global-msg", e.message, "error");
    return;
  }
  // 사용자 요청(2026-11-02, "LLM 설정에 HAIR-Platform 공통/기본 동작을
  // 위한 LLM을 지정할 수 있게") — `embedding-config` 폼(지식 베이스
  // 탭)과 같은 모양: 명시적으로 설정해둔 값이 있으면 그걸, 없으면 지금
  // 실제로 쓰이는 자동판별 결과를 보여준다. 설정하면 agent_optimizer.
  // refine_with_llm()·대화 "기본 AI"/요약처럼 Agent별 설정이 따로
  // 없는 공통 동작에서 환경변수보다 먼저 적용된다(Agent 실행 자체의
  // provider/model 해석은 그대로 — 범위 밖).
  //
  // 사용자 요청(2026-11-02, "모델 목록에 등록된 모델에 한해
  // 선택할 수 있도록 개선") — 자유 텍스트 provider/모델명 입력을
  // "모델 목록" 탭에 등록+활성화된 모델 중에서 고르는 셀렉트로
  // 바꾼다(백엔드 `llm.set_platform_default_llm()`도 같은 조건으로
  // 다시 검증한다 — 여기 목록에 없는 값은 선택 자체가 안 되지만,
  // API를 직접 호출해도 막힌다).
  const activeModels = registry.filter(m => m.is_active);
  const platformLlmFormHtml = activeModels.length
    ? '<form class="inline" id="platform-llm-config-form">' +
      '<select id="plc-model" required>' +
      activeModels.map(m => {
        const value = m.provider + "|" + m.name;
        const selected = (m.provider === platformLlm.provider && m.name === platformLlm.model) ? " selected" : "";
        return '<option value="' + escAttr(value) + '"' + selected + '>' + esc(m.provider) + " / " + esc(m.name) + '</option>';
      }).join("") +
      '</select>' +
      '<button type="submit" class="small primary">저장</button>' +
      '</form>'
    : '<p class="msg error">등록·활성화된 모델이 없습니다 — "모델 등록" 화면에서 먼저 모델을 등록하세요.</p>';
  const platformLlmHtml =
    '<section class="card" data-section-group="platform"><h2>플랫폼 공통 기본 LLM</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>에이전트별 설정이 없는 공통 동작(모델 추천·최적화 보정, 대화창 "기본 AI"/요약 등)이 쓰는 기본값입니다 — 설정하면 환경변수보다 먼저 적용됩니다. 각 에이전트 자체의 모델 설정과는 별개입니다.</li>' +
      '<li>"모델 등록" 화면에 등록되고 활성화된 모델만 고를 수 있습니다.</li>' +
      '</ul>'
    ) +
    (platformLlm.provider
      ? '<p>' + (platformLlm.is_explicit ? '<b>설정됨</b>' : '<span class="muted">자동판별 중(아직 명시적으로 설정 안 함)</span>') +
        ' — provider: <b>' + esc(platformLlm.provider) + '</b>, 모델: <b>' + esc(platformLlm.model) + '</b></p>'
      : '<p class="msg error">아직 정해진 기본 모델이 없습니다(API 키 환경변수도 없음) — 아래에서 모델을 골라 저장하세요.</p>') +
    platformLlmFormHtml +
    "</section>";

  // 보조 작업 모델(2026-11-24, P0-2 응답 속도) — 언어 교정·수치 문장 교정만 따로 보낼 작은 모델.
  const auxConfigured = auxLlm.provider && auxLlm.model;
  const auxLlmHtml =
    '<section class="card" data-section-group="platform"><h2>보조 작업 모델</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>결과물의 한자·외국 문자 교정과 근거 없는 수치 문장 교정처럼 <b>짧고 기계적인 보조 호출</b>만 이 모델로 보냅니다. 결과물 작성 자체는 각 에이전트의 모델을 그대로 씁니다.</li>' +
      '<li>로컬 대형 모델 하나를 모든 작업이 순서대로 기다리면 짧은 교정도 앞 작업이 끝날 때까지 밀립니다. <b>대기가 실제로 줄어드는 경우는 보조 모델이 본 작업 모델과 동시에 돌 수 있을 때뿐</b>입니다 — 클라우드 모델(예: OpenAI의 소형 모델)이거나, 메모리가 두 로컬 모델을 함께 올릴 만큼 넉넉할 때.</li>' +
      '<li>⚠️ 메모리가 부족한 PC에서 로컬 모델 두 개를 쓰면 Ollama가 모델을 번갈아 내렸다 올리며 하나씩 처리해 오히려 느려질 수 있습니다(실측: 32GB Mac에서 35B 본 모델 + 7.8B 보조 모델 → 교정 대기 시간 변화 없음).</li>' +
      '<li>비워 두면 예전처럼 본 작업과 같은 모델을 씁니다. "모델 등록"에 등록·활성화된 모델만 고를 수 있습니다.</li>' +
      '</ul>'
    ) +
    '<p>' + (auxConfigured
      ? '<b>설정됨</b> — ' + esc(auxLlm.provider) + ' / <b>' + esc(auxLlm.model) + '</b>' +
        (auxLlm.in_use ? '' : ' <span class="msg error">모델 등록에서 비활성화돼 지금은 쓰이지 않습니다</span>')
      : '<span class="muted">설정 안 함 — 보조 호출도 본 작업 모델을 씁니다</span>') + '</p>' +
    (activeModels.length
      ? '<form class="inline" id="aux-llm-config-form">' +
        '<select id="aux-model"><option value="">(사용 안 함 — 본 작업 모델 사용)</option>' +
        activeModels.map(m => {
          const value = m.provider + "|" + m.name;
          const selected = (m.provider === auxLlm.provider && m.name === auxLlm.model) ? " selected" : "";
          return '<option value="' + escAttr(value) + '"' + selected + '>' + esc(m.provider) + " / " + esc(m.name) + '</option>';
        }).join("") +
        '</select>' +
        '<button type="submit" class="small primary">저장</button>' +
        '</form>'
      : '') +
    "</section>";

  // 백업 모델(2026-11-29, AI Agent 관점 Phase C) — 접속 실패·서버 오류 때 한 번 다시 부를 모델.
  const fbConfigured = fbLlm.provider && fbLlm.model;
  const fbLlmHtml =
    '<section class="card" data-section-group="platform"><h2>백업 모델</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>모델 호출이 <b>접속 실패·시간 초과·서버 오류·과부하·요청 한도</b>로 실패하면 이 모델로 <b>한 번</b> 다시 부릅니다. 결과물 품질이 낮아 생기는 재시도에는 쓰지 않습니다.</li>' +
      '<li>도구를 쓰는 작업은 <b>도구가 하나도 실행되기 전에</b> 실패했을 때만 다시 부릅니다 — 메일 보내기 같은 쓰기 도구가 두 번 실행되지 않게.</li>' +
      '<li>본 작업 모델과 <b>다른 곳에서 도는 모델</b>을 고르세요(예: 로컬 Ollama가 본 모델이면 클라우드 모델). 같은 Ollama 서버의 다른 모델은 서버가 꺼졌을 때 함께 실패합니다.</li>' +
      '<li>백업 모델로 다시 부른 호출은 파이프라인 카드의 <b>실행 추적</b>에 원래 모델·실패 이유와 함께 표시됩니다. 비워 두면 예전처럼 실패를 그대로 알립니다.</li>' +
      '</ul>'
    ) +
    '<p>' + (fbConfigured
      ? '<b>설정됨</b> — ' + esc(fbLlm.provider) + ' / <b>' + esc(fbLlm.model) + '</b>' +
        (fbLlm.in_use ? '' : ' <span class="msg error">모델 등록에서 비활성화돼 지금은 쓰이지 않습니다</span>')
      : '<span class="muted">설정 안 함 — 모델 호출이 실패하면 그대로 실패로 알립니다</span>') + '</p>' +
    (activeModels.length
      ? '<form class="inline" id="fb-llm-config-form">' +
        '<select id="fb-model"><option value="">(사용 안 함)</option>' +
        activeModels.map(m => {
          const value = m.provider + "|" + m.name;
          const selected = (m.provider === fbLlm.provider && m.name === fbLlm.model) ? " selected" : "";
          return '<option value="' + escAttr(value) + '"' + selected + '>' + esc(m.provider) + " / " + esc(m.name) + '</option>';
        }).join("") +
        '</select>' +
        '<button type="submit" class="small primary">저장</button>' +
        '</form>'
      : '') +
    "</section>";

  const changedCount = recs.filter(r => r.changed).length;
  const shown = (_optShowAll || !changedCount) ? recs : recs.filter(r => r.changed);
  // 모델 설정이 있는 곳 한눈에(2026-12-18, 화면 중복 점검) — 기본·보조·백업은 아래, 임베딩·채점 모델은 다른 화면에 있어 찾기 어려웠다.
  const mapHtml = '<section class="card" data-section-group="platform"><h2>모델 설정이 있는 곳</h2>' +
    '<div class="table-wrap"><table class="kv"><tbody>' +
    "<tr><th>플랫폼 기본(대화·에이전트 공통)</th><td>" + (platformLlm.provider ? esc(platformLlm.provider) + " / " + esc(platformLlm.model) : '<span class="muted">없음</span>') + ' <span class="muted">— 아래</span></td></tr>' +
    "<tr><th>보조 작업</th><td>" + (auxLlm.provider && auxLlm.model ? esc(auxLlm.provider) + " / " + esc(auxLlm.model) : '<span class="muted">기본 모델을 씀</span>') + ' <span class="muted">— 아래</span></td></tr>' +
    "<tr><th>백업</th><td>" + (fbLlm.provider && fbLlm.model ? esc(fbLlm.provider) + " / " + esc(fbLlm.model) : '<span class="muted">없음</span>') + ' <span class="muted">— 아래</span></td></tr>' +
    '<tr><th>임베딩(지식 검색)</th><td id="opt-map-embed">…</td></tr>' +
    '<tr><th>LLM 채점</th><td id="opt-map-judge">…</td></tr>' +
    '<tr><th>에이전트별·대화방별</th><td><span class="muted">에이전트는 ⚙ 설정 › 기본, 대화방은 대화 화면의 모델 설정. 비우면 플랫폼 기본을 씁니다.</span></td></tr>' +
    "</tbody></table></div></section>";
  content.innerHTML = mapHtml + platformLlmHtml + auxLlmHtml + fbLlmHtml + '<section class="card" data-section-group="agents"><h2>에이전트별 모델 일괄 적용</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>모델 순위: ① 이 에이전트에 <b>쓸 수 없는 모델은 제외</b>(✗ — 에이전트가 도구를 쓰는데 성능 테스트에서 도구 호출을 못 한 모델) → ② 관리자가 "모델 등록"에서 그 tier에 매핑한 모델(★) → ③ 성능 테스트 점검에서 문제가 적은 모델(⚠ 수치 변형·한국어 혼입·추론 끔 무시) → ④ 성능 테스트가 그 tier를 추천한 모델 → ⑤ 모델 이름 추정. 성능 테스트(전체 점검)를 하지 않은 모델은 능력을 판단하지 않습니다.</li>' +
    '<li>이 화면은 <b>일괄 적용</b> 화면입니다 — 체크한 에이전트는 "선택 적용"을 누르면 미리보기 없이 바로 모델/파인튜닝 설정이 저장됩니다. 하나씩 검토하려면 "AI 에이전트 관리" 화면의 "⚡ 최적화 추천" 버튼을 쓰세요(그쪽은 입력란에 채우기만 하고 저장은 admin이 직접 합니다).</li>' +
    // 사용자 요청(2026-10-26, "llm 설정 최적화에는 에이전트를 추천
    // 설정된 에이전트도 재선택하고 다시 추천 모델을 적용할 수 있도록
    // UI/기능 개선") — 이전엔 `r.changed`(1위 추천이 이미 현재 설정과
    // 같음)인 Agent는 체크박스/모델 선택 자체가 없어서, "이미 적용함"
    // 또는 "이미 최적"인 Agent를 다시 선택해 다른 등록 모델로 바꾸거나
    // 재적용할 방법이 없었다. 체크박스·모델 선택은 이제 전체 Agent에
    // 항상 뜬다 — "변경 필요"는 그냥 참고 표시일 뿐, 체크 자체를
    // 막지 않는다.
    '<li>표는 처음엔 <b>추천과 다른 에이전트만</b> 보입니다. 이미 추천과 같거나 한 번 적용한 에이전트도 <b>모든 에이전트 보기</b>를 누르면 나오고, 체크한 뒤 "추천 모델" 칸에서 다른 등록 모델을 골라 다시 적용할 수 있습니다.</li>' +
    '<li>플랫폼 공통 기본·보조 작업·백업 모델은 화면 위 <b>공통 모델 설정</b> 탭에 있습니다.</li>' +
    "</ul>"
    ) +
    // 한 줄 요약 + 한 번에 적용(2026-11-30, 사용성 Phase J — 새로 설치하면 39개 모두 "변경 필요"라 표가 2,800px였다)
    (changedCount ? '<p class="opt-summary"><b>' + recs.length + "개 중 " + changedCount + '개</b>가 추천 모델과 다릅니다. ' +
      '<button id="apply-all-changed-optimize" class="small primary">추천대로 모두 적용(' + changedCount + ')</button> ' +
      '<span class="muted">하나씩 고르려면 아래 분류를 펼치세요.</span></p>' : "") +
    '<button id="select-changed-optimize" class="small">변경 필요만 선택</button> ' +
    '<button id="apply-selected-optimize" class="small">선택 적용</button> ' +
    '<span class="muted">변경 필요 ' + changedCount + "/" + recs.length + "건</span> " +
    (changedCount && changedCount < recs.length
      ? '<button id="optimize-show-all" class="small" aria-pressed="' + _optShowAll + '">' + (_optShowAll ? "변경 필요만 보기" : "모든 에이전트 보기(" + recs.length + ")") + "</button>"
      : "") +
    (!changedCount ? '<p class="muted">모든 에이전트가 이미 추천 모델을 쓰고 있습니다 — 다른 모델로 바꾸려면 아래에서 골라 적용하세요.</p>' : "") +
    _optTierGroups(shown, ["적용", "역할", "분류", "현재 모델(회사 / 모델)", "추천 모델", "바뀌는 세부 설정", "근거"], r => {
      // 사용자 요청(2026-10-26, "모델 추천의 경우 모델 목록에
      // 등록된 모델을 선택할 수 있도록 해줘") — 일괄 적용 화면에서도
      // 1위 추천 고정이 아니라, 레지스트리 활성 모델 후보 중 다른 걸
      // 골라 적용할 수 있게 셀렉트로 보여준다(`r.changed` 여부와
      // 무관하게 항상 — 바로 위 help-list 항목 참고).
      const candidates = r.recommended.candidates || [];
      const modelCell = candidates.length
        ? '<select class="optimize-model-pick" aria-label="' + escAttr(r.role_name + " — 추천 모델") + '" data-agent-id="' + r.agent_id +
          '" data-candidates="' + escAttr(JSON.stringify(candidates)) + '">' +
          candidates.map((c, i) => _optimizeCandidateOption(c, i, c.provider === r.recommended.provider && c.model === r.recommended.model)).join("") +
          '</select>'
        : esc(r.recommended.provider || "(기본값)") + " / " + esc(r.recommended.model || "(기본값)");
      return [
        '<input type="checkbox" class="optimize-apply-check" aria-label="' + escAttr(r.role_name + " — 추천 적용") + '" data-agent-id="' + r.agent_id +
          '" data-changed="' + (r.changed ? "1" : "0") + '" data-payload="' + escAttr(JSON.stringify({
            provider: r.recommended.provider,
            model: r.recommended.model,
            tuning_config: r.recommended.tuning_config,
          })) + '">',
        esc(r.role_name),
        esc(_OPTIMIZE_TIER_LABELS[r.tier] || r.tier),
        esc(r.current.provider || "(기본값)") + " / " + esc(r.current.model || "(기본값)") +
          // 현재 모델을 이 Agent에 쓸 수 없으면(도구 호출 불가 등, 2026-11-27) 바로 보이게
          (r.current_fitness && r.current_fitness.excluded
            ? '<br><span class="gate-badge gate-warn" title="' + escAttr(r.current_fitness.excluded_reason) + '">✗ 쓸 수 없음</span>'
            : (r.current_fitness && r.current_fitness.issues && r.current_fitness.issues.length
              ? '<br><span class="gate-badge gate-warn">⚠ ' + esc(r.current_fitness.issues.join(", ")) + "</span>" : "")),
        modelCell,
        Object.keys(r.tuning_diff).length ? esc(Object.keys(r.tuning_diff).join(", ")) : "(없음)",
        // 근거는 두 줄까지만, 전체는 마우스를 올리면(2026-11-27, 사용성 평가 5번 — 39행마다 긴 회색 글이 화면의 73%였다).
        '<div class="muted clamp-2" title="' + escAttr(r.rationale) + '">' + esc(r.rationale) + "</div>",
      ];
    }) +
    "</section>";

  const platformLlmForm = document.getElementById("platform-llm-config-form");
  if (platformLlmForm) platformLlmForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const [provider, model] = document.getElementById("plc-model").value.split("|");
    try {
      await api("PUT", "/api/platform-llm-config", { provider, model });
      showMsg("global-msg", "플랫폼 공통 기본 LLM을 저장했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  const auxLlmForm = document.getElementById("aux-llm-config-form");
  if (auxLlmForm) auxLlmForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const picked = document.getElementById("aux-model").value;
    const [provider, model] = picked ? picked.split("|") : [null, null];
    try {
      await api("PUT", "/api/auxiliary-llm-config", { provider, model });
      showMsg("global-msg", picked ? "보조 작업 모델을 저장했습니다." : "보조 작업 모델을 해제했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  const fbLlmForm = document.getElementById("fb-llm-config-form");
  if (fbLlmForm) fbLlmForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const picked = document.getElementById("fb-model").value;
    const [provider, model] = picked ? picked.split("|") : [null, null];
    try {
      await api("PUT", "/api/fallback-llm-config", { provider, model });
      showMsg("global-msg", picked ? "백업 모델을 저장했습니다." : "백업 모델을 해제했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  const showAll = document.getElementById("optimize-show-all");
  if (showAll) showAll.onclick = () => { _optShowAll = !_optShowAll; refresh(); };
  api("GET", "/api/embedding-config").then(e => {
    const td = document.getElementById("opt-map-embed");
    if (td) td.innerHTML = esc(e.provider || "-") + " / " + esc(e.model || "-") + (e.is_explicit ? "" : ' <span class="muted">(자동 판별)</span>') +
      ' <button class="small" data-go="embeddingconfig">임베딩·RAG 설정에서 바꾸기</button>';
    if (td) td.querySelector("[data-go]").onclick = () => selectTab("embeddingconfig");
  }).catch(() => {});
  api("GET", "/api/admin/evaluation-config").then(c => {
    const j = (c.config || {}).judge || {}, td = document.getElementById("opt-map-judge");
    if (td) td.innerHTML = (j.enabled === false ? "끔" : (j.provider && j.model ? esc(j.provider) + " / " + esc(j.model) : "플랫폼 기본 모델") + " · 표본 " + Math.round((j.sample_rate || 0) * 100) + "%") +
      ' <button class="small" data-go="evalconfig">평가 기준에서 바꾸기</button>';
    if (td) td.querySelector("[data-go]").onclick = () => selectTab("evalconfig");
  }).catch(() => {});
  // 구역 탭 — 에이전트별 추천 / 공통 모델 설정(플랫폼 기본·보조·백업)
  sectionTabs(content, "agentoptimize", [
    { key: "agents", label: "에이전트별 배정", heads: [] },
    { key: "platform", label: "공통 모델 설정(기본·보조·백업)", heads: [] },
  ]);

  const applyAll = document.getElementById("apply-all-changed-optimize");
  if (applyAll) applyAll.onclick = () => {
    content.querySelectorAll(".optimize-apply-check").forEach(chk => { chk.checked = chk.dataset.changed === "1"; });
    document.getElementById("apply-selected-optimize").click();  // 같은 확인 창·같은 적용 경로
  };

  document.getElementById("select-changed-optimize").onclick = () => {
    Array.from(content.querySelectorAll(".optimize-apply-check")).forEach(chk => {
      chk.checked = chk.dataset.changed === "1";
    });
  };

  document.getElementById("apply-selected-optimize").onclick = async () => {
    const checks = Array.from(content.querySelectorAll(".optimize-apply-check:checked"));
    if (!checks.length) { showMsg("global-msg", "적용할 에이전트를 선택하세요.", "error"); return; }
    if (!(await confirmModal(checks.length + "개 에이전트에 추천 설정을 적용합니다. 계속할까요?"))) return;
    let ok = 0, fail = 0;
    for (const chk of checks) {
      const id = chk.dataset.agentId;
      const payload = JSON.parse(chk.dataset.payload);
      const pickSel = content.querySelector('.optimize-model-pick[data-agent-id="' + id + '"]');
      if (pickSel) {
        const cands = JSON.parse(pickSel.dataset.candidates || "[]");
        const chosen = cands[Number(pickSel.value)];
        if (chosen) {
          payload.provider = chosen.provider;
          payload.model = chosen.model;
        }
      }
      try {
        if (payload.provider) {
          await api("PATCH", "/api/agent-pool/" + id + "/model", { provider: payload.provider, model: payload.model });
        }
        await api("PATCH", "/api/agent-pool/" + id + "/tuning", Object.assign({
          max_iter: null, max_execution_time: null, temperature: null, reasoning: null,
        }, payload.tuning_config || {}));
        ok++;
      } catch (e) { fail++; }
    }
    showMsg("global-msg", ok + "개 적용 완료" + (fail ? ", " + fail + "개 실패" : "") + ".", fail ? "error" : "ok");
    // renderAgentOptimization(content)를 직접 부르면 selectTab()이 넣어 둔 화면 위 탭(모델 배정·임베딩·RAG 설정)이
    // 지워진다(2026-12-24 회귀) — refresh()로 selectTab()을 다시 거쳐야 그 탭이 되살아난다.
    refresh();
  };
}

