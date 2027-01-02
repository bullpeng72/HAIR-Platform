/* global AUTONOMY_LABELS, ME, PL_DOMAIN_LABEL, QUALITY_CHECK_LABELS, _HISTORY_MODE_LABEL, _fmtMs */
/* global _looksLikeFullHtmlDocument, _orderMsg, _unitOptions, api, confirmModal, currentTab, esc, escAttr */
/* global fetchModelsByProvider, fmtTime, helpBox, label, modelSelectHtml, modelSelectValue, probationErrorsHtml */
/* global refresh, renderContent, selectTab, showMsg, table, textInputModal, wireProviderModelSelect, withBusy */
/* exported _OPTIMIZE_TIER_LABELS, _onboardTestHtml, _optimizeCandidateOption, _renderOptimizeRecommendation */
/* exported agentChangeButtonsHtml, agentOverviewLink, bindAgentChangeButtons, postWithReason, renderAgentPool */
/* ---------- AI 에이전트 ---------- */

// 이유를 적어야 하는 서명(2026-12-17, 운영 표준 ACC-03·SEC-01) — 서버가 "이유를 적으세요/이유로 적으세요"(400)로 답하면
// 이유를 받아 한 번 더 보낸다. 관리자가 한 명뿐이라 책임자 본인이 서명하거나, 보안 점검을 다른 방식으로 한 경우다.
// 이유 입력을 취소하면 메시지 없는 오류로 끝낸다(호출한 쪽이 아무것도 보이지 않게).
async function postWithReason(path, title) {
  try { return await api("POST", path); }
  catch (e) {
    if (!/이유(를|로) 적으세요/.test(e.message || "")) throw e;
    const reason = await textInputModal({ title, label: e.message, okText: title });
    if (!reason) throw new Error("");
    return await api("POST", path, { reason });
  }
}

// 사용자 요청(2026-10-13, "생성된 CrewAI 에이전트를 선택해 Finetuning
// 하는 기능을 구현해줘" → 명확화: 실제 모델을 다시 학습시키는 것이 아니라 CrewAI
// Agent/LLM 동작 파라미터 조정) — 비워두면 CrewAI 기본값을 그대로 쓴다.
// 숫자 입력은 빈 칸이 "기본값 사용"이고, bool류는 체크박스 대신
// "기본값/켜기/끄기" 3단 select를 쓴다 — 체크박스로 하면 "체크 안 함"이
// "명시적으로 false로 저장"과 구분이 안 돼, CrewAI 기본값이 true인
// respect_context_window 같은 값을 의도치 않게 false로 덮어쓸 위험이
// 있다(실제로 설계 중 발견한 함정이라 기록해둔다).
// 추천 후보 한 줄(2026-11-27 — 성능 테스트 결과 반영). 이 Agent에 쓸 수 없는 모델(도구 호출 불가 등)은 고를 수 없게,
// 점검에서 문제가 나온 모델은 ⚠, 단계 1회 예상 시간을 함께 보인다. 두 추천 화면(Agent 설정·모델 추천·최적화)이 같이 쓴다.
function _optimizeCandidateOption(c, i, selected) {
  let label = (c.tier_mapped ? "★ " : "") + c.provider + " / " + c.model;
  if (typeof c.estimated_stage_s === "number") label += " · 단계 " + Math.round(c.estimated_stage_s) + "초";
  if (c.excluded) label = "✗ " + label + " — " + c.excluded_reason;
  else if (c.issues && c.issues.length) label += " ⚠ " + c.issues.join(", ");
  else if (c.checked) label += " ✓ 점검 통과";
  return '<option value="' + i + '"' + (selected && !c.excluded ? " selected" : "") + (c.excluded ? " disabled" : "") +
    ' title="' + escAttr(c.excluded ? c.excluded_reason : (c.issues || []).join(", ")) + '">' + esc(label) + "</option>";
}

function _tuneTriStateHtml(id, current) {
  const value = current === true ? "true" : current === false ? "false" : "";
  return '<select id="' + id + '">' +
    '<option value=""' + (value === "" ? " selected" : "") + '>기본값 사용</option>' +
    '<option value="true"' + (value === "true" ? " selected" : "") + '>켜기</option>' +
    '<option value="false"' + (value === "false" ? " selected" : "") + '>끄기</option>' +
    '</select>';
}
// 사용자 요청(2026-10-18, "Agent의 목표, 기능, 입출력 등을 고려해 가용한
// LLM 모델에서 종류 및 설정 등을 최적화 setting 하는 admin 기능") — 규칙
// 기반 추천(비용 없음, `GET .../optimize-recommendation`)과 선택적 LLM
// 보정(비용 발생, `POST .../optimize-recommendation/refine`)의 결과를
// 같은 모양으로 렌더링한다. 전역 위임 클릭 리스너(아래, "최적화 추천"/
// "AI 의견 보기"/"추천값 입력란에 채우기" 버튼)와 `renderAgentOptimization()`
// 둘 다 재사용한다.
const _OPTIMIZE_TIER_LABELS = {
  deep_reasoning: "심층추론(기획/분석/설계)",
  precision_fast: "정밀·신속(구현/리뷰/QA)",
  standard: "표준(작성/조정)",
};
function _renderOptimizeRecommendation(agentId, rec, source) {
  const target = (source === "llm" && rec.llm_refined) ? rec.llm_refined : rec.recommended;
  const tuningText = Object.keys(target.tuning_config || {}).length
    ? Object.entries(target.tuning_config).map(([k, v]) => k + "=" + v).join(", ")
    : "(변경 없음)";
  let html = '<div class="u-mt-05 msg ' + (rec.changed ? "warn" : "ok") + '">' +
    '<div><span class="gate-badge">' + esc(_OPTIMIZE_TIER_LABELS[rec.tier] || rec.tier) + "</span> " +
    '<small class="muted">' + esc(rec.classification_source) + "</small></div>" +
    "<p>" + esc(rec.rationale) + "</p>" +
    "<p><b>추천:</b> " + esc(target.provider || "(현재 유지)") + " / " + esc(target.model || "(현재 유지)") +
    "<br><small>" + esc(tuningText) + "</small></p>";
  if (source === "llm" && rec.llm_rationale) {
    html += '<p class="muted"><b>AI 보정 근거:</b> ' + esc(rec.llm_rationale) + "</p>";
  }
  if (source === "llm" && rec.source === "rule_based_fallback") {
    html += '<p class="muted">⚠ AI 보정 실패 — 규칙 기반 추천을 그대로 유지합니다(' +
      esc(rec.llm_error || "") + ")</p>";
  }
  // 사용자 요청(2026-10-26, "모델 추천의 경우 모델 목록에 등록된
  // 모델을 선택할 수 있도록 해줘") — 1위 추천만 고정해 채우지 않고,
  // `agent_optimizer.recommend_model()`이 함께 돌려준 "등록된 활성
  // 모델 전체(이 tier 기준 순위)" 후보 목록을 셀렉트로 보여줘 admin이
  // 2위/3위 등 다른 레지스트리 모델을 직접 골라 채울 수 있게 한다.
  const candidates = (rec.recommended && rec.recommended.candidates) || [];
  const pickSelId = "optimize-model-pick-" + agentId;
  if (candidates.length) {
    html += '<div class="u-mt-03"><label>등록된 모델 중 선택: ' +
      '<select id="' + pickSelId + '" data-candidates="' + escAttr(JSON.stringify(candidates)) + '">' +
      candidates.map((c, i) => _optimizeCandidateOption(c, i, c.provider === target.provider && c.model === target.model)).join("") +
      '</select> <span class="muted">(★ = 관리자가 이 tier에 매핑 · ✗ = 이 에이전트에 쓸 수 없음 · ⚠ = 성능 테스트에서 문제)</span></label></div>' +
      (rec.needs && rec.needs.tools && rec.needs.tools.length
        ? '<p class="muted">이 에이전트가 쓰는 도구: ' + esc(rec.needs.tools.join(", ")) + " — 도구 호출을 못 하는 모델은 고를 수 없습니다.</p>" : "") +
      (rec.current_fitness && rec.current_fitness.excluded
        ? '<p class="gate-warn">⚠ 현재 모델은 이 에이전트에 쓸 수 없습니다: ' + esc(rec.current_fitness.excluded_reason) + "</p>" : "");
  }
  html += '<button class="small" data-fill-optimize="' + agentId + '" data-optimize-payload="' +
    escAttr(JSON.stringify(target)) + '" data-optimize-pick-sel="' +
    (candidates.length ? pickSelId : "") + '">추천값 입력란에 채우기</button> ';
  if (source !== "llm") {
    html += '<button class="small" data-refine-optimize="' + agentId + '">AI 의견 보기(비용 발생)</button>';
  }
  html += "</div>";
  return html;
}
// ---------- 에이전트 설정 창(2026-11-21) ----------
// 한 줄 = 이름(+기술명) | 입력 | 설명. 입력란 id는 그대로라 저장 핸들러는 바뀌지 않는다.
function _asRow(label, code, controlHtml, hint) {
  return '<div class="as-row"><div class="as-label">' + label + (code ? '<code>' + code + '</code>' : '') + '</div>' +
    '<div class="as-ctl">' + controlHtml + '</div>' +
    (hint ? '<div class="as-hint">' + hint + '</div>' : '') + '</div>';
}
function _asSection(title, scopeBadges, intro, body) {
  return '<section class="as-section"><h4>' + title + (scopeBadges || "") + '</h4>' +
    (intro ? '<p class="muted">' + intro + '</p>' : '') + body + '</section>';
}
const _AS_SCOPE_ALL = '<span class="as-scope" title="대화 @멘션·업무 실행·팀 실행·파이프라인 모두(실행 엔진은 하나)">모든 실행</span>';
const _AS_SCOPE_MENTION = '<span class="as-scope" title="대화에서 @멘션했을 때">대화 @멘션</span>';

function tuningFormHtml(a) {
  const t = a.tuning_config || {};
  const num = (id, value, placeholder, extra) =>
    '<input type="number" id="' + id + '" value="' + (value === undefined || value === null ? "" : value) +
    '" placeholder="' + placeholder + '" ' + (extra || "") + '>';
  const common =
    _asRow("창의성(온도)", "temperature",
      num("tune-temp-" + a.id, t.temperature, "모델 기본값", 'step="0.1" min="0" max="2"'),
      "낮을수록 일관된 답, 높을수록 다양한 답. Anthropic은 최대 1까지만 받아 1을 넘으면 1로 맞춰 보냅니다.") +
    _asRow("실행 시간 제한(초)", "max_execution_time",
      num("tune-maxtime-" + a.id, t.max_execution_time, "기본값", 'min="1"'),
      "한 번 실행에 쓸 수 있는 최대 시간입니다. 직접 호출에서는 LLM 응답 대기 한도로 쓰입니다.") +
    _asRow("최대 반복 횟수", "max_iter",
      num("tune-maxiter-" + a.id, t.max_iter, "기본값", 'min="1"'),
      "도구 호출을 주고받는 최대 횟수입니다.") +
    _asRow("추론 모드", "reasoning",
      _tuneTriStateHtml("tune-reasoning-" + a.id, t.reasoning ?? null),
      "켜면 모델의 추론(생각) 단계를 쓰고 시간 제한을 넉넉하게 늘립니다(실행 시간 제한을 따로 정하면 그 값이 우선). 💡 글을 검토하는 에이전트는 켜기를 권장합니다 — 멀쩡한 글을 되돌리는 일이 크게 줄었습니다.") +
    _asRow("품질 검토(자체 개선)", "self_review",
      _tuneTriStateHtml("tune-selfreview-" + a.id, t.self_review ?? null),
      "켜면 대화 @멘션·업무 실행에서 초안을 스킬 기준과 품질 기준으로 한 번 더 점검해 고친 최종본을 냅니다. LLM 호출이 한 번 더 들어가 응답이 그만큼 늦어집니다. 보고서·제안서처럼 품질이 중요한 에이전트에 권장합니다.");
  return _asSection("파인튜닝", "",
    "모델을 다시 학습시키는 것이 아니라 실행 동작 설정입니다. 비워 두면 기본값을 씁니다. 같은 항목을 모델 등록에서도 정했다면 여기(에이전트) 값이 우선합니다.",
    common +
    '<div class="as-save"><button class="small" data-set-tuning="' + a.id + '">파인튜닝 저장</button></div>');
}

// 역할/인격(2026-10-20 도입, 2026-11-21부터 직접 호출에도 적용) — 비워두면
// 역할명·스킬로 자동 생성한 값(placeholder로 보여줌)을 쓴다.
function personaFormHtml(a) {
  const field = (id, label, code, stored, effective, hint) =>
    _asRow(label, code,
      '<textarea id="' + id + '" rows="3" placeholder="비워두면 자동 생성: ' + escAttr(effective || "") + '">' + esc(stored || "") + '</textarea>', hint);
  return _asSection("역할/인격", _AS_SCOPE_ALL,
    "직접 적은 값은 대화 @멘션·업무 실행에서는 시스템 프롬프트에, 팀 실행에서는 에이전트·Task 정의에 들어갑니다. 빈 칸으로 저장하면 그 항목만 자동 생성으로 돌아갑니다.",
    field("persona-goal-" + a.id, "목표", "goal", a.goal, a.effective_goal, "") +
    field("persona-backstory-" + a.id, "배경", "backstory", a.backstory, a.effective_backstory, "") +
    field("persona-expected-" + a.id, "기대 산출물", "expected_output", a.expected_output, a.effective_expected_output, "결과물의 형식·분량 지시(예: ‘HTML 발표자료로 작성’).") +
    '<div class="as-save"><button class="small" data-set-persona="' + a.id + '">역할/인격 저장</button></div>');
}

// 대화 컨텍스트 정책(2026-11-20) — 이 Agent를 대화에서 `@멘션`했을 때의
// 이전 대화/첨부 사용. "스킬 기본"이면 Agent 스킬들 중 가장 포괄적인 값.
function contextPolicyFormHtml(a) {
  const eff = a.effective_context_policy || { history: "full", attachments: true };
  const historyOptions = [["", "스킬 기본"], ["full", "전체(최근 10건+요약)"], ["recent", "최근 1~2턴"], ["none", "사용 안 함"]]
    .map(([v, t]) => '<option value="' + v + '"' + ((a.history_mode || "") === v ? " selected" : "") + '>' + t + '</option>').join("");
  const attachKey = a.use_attachments === null || a.use_attachments === undefined ? "" : (a.use_attachments ? "1" : "0");
  const attachOptions = [["", "스킬 기본"], ["1", "사용"], ["0", "사용 안 함"]]
    .map(([v, t]) => '<option value="' + v + '"' + (attachKey === v ? " selected" : "") + '>' + t + '</option>').join("");
  return _asSection("대화 컨텍스트", _AS_SCOPE_MENTION,
    '현재 적용: 이전 대화 <b>' + esc(_HISTORY_MODE_LABEL[eff.history]) + '</b> · 첨부 <b>' + (eff.attachments ? "사용" : "사용 안 함") + '</b>. ' +
    '"스킬 기본"이면 이 에이전트 스킬들 중 맥락이 가장 많이 필요한 쪽을 따릅니다. 대화에서 메시지마다 "이전 대화" 칩으로 바꿀 수도 있습니다(그 값이 가장 우선).',
    _asRow("이전 대화", "", '<select id="ctx-history-' + a.id + '">' + historyOptions + '</select>', "") +
    _asRow("첨부 자료", "", '<select id="ctx-attach-' + a.id + '">' + attachOptions + '</select>', "") +
    '<div class="as-save"><button class="small" data-set-context-policy="' + a.id + '">대화 컨텍스트 저장</button></div>');
}

// 소속·책임자·자율 등급(2026-12-23, "AI 에이전트 관리·에이전트 소속·책임 통합" B안 — IA·사용성 점검) — 예전엔
// "에이전트 소속·책임자" 탭의 전체 표에서만 고쳤다. 같은 에이전트를 보는 이 설정 창에서 바로 고치게 옮긴다 —
// 그 탭은 이제 확인이 필요한 에이전트만 모으는 큐로 남는다(`renderAgentOwners`). id·data 속성을 그 탭의
// 전역 클릭·toggle 핸들러가 쓰는 것과 그대로 맞춰(`data-ao-*`) 한 코드로 양쪽 다 동작한다.
function governanceFormHtml(a, isAdmin, units, names, userName, unitName) {
  const rank = { draft: 0, shadow: 1, review: 2, auto: 3 };
  const info = (a.level_pending ? _asRow("등급 상향", "", esc(AUTONOMY_LABELS[a.level_pending] || a.level_pending) + " 확인 대기" +
      ((a.owner_user_id === ME.id || isAdmin) ? ' <button class="small" data-ao-confirm-level="' + a.id + '">확인</button>' : ""), "") : "") +
    (a.drift ? '<p class="msg warn" title="' + escAttr(a.drift.reasons.join(", ")) + '">재점검 필요 — 바뀐 뒤 테스트를 다시 통과할 때까지 검토 후 사용으로 돕니다</p>' : "") +
    (a.probation ? _asRow("수습", "", "연속 무오류 결재 " + a.probation.streak + "/" + a.probation.need + "건" +
      (isAdmin && a.probation.ready ? ' <button class="small" data-ao-end-probation="' + a.id + '">수습 종료</button>' : ""), "") +
      probationErrorsHtml(a.id, a.probation, a.owner_user_id !== ME.id) : "");
  const ownerRow = _asRow("책임자", "", isAdmin
      ? '<select id="ao-owner-' + a.id + '"><option value="">정하지 않음</option>' +
        names.filter(u => u.role !== "viewer").map(u => '<option value="' + u.id + '"' + (u.id === a.owner_user_id ? " selected" : "") + ">" + esc(u.username) + "</option>").join("") + "</select>"
      : (a.owner_user_id === null ? '<span class="gate-badge gate-warn">정하지 않음</span>' : userName(a.owner_user_id) ? esc(userName(a.owner_user_id)) : '<span class="gate-badge gate-warn">없어진 계정</span>'),
    "그 에이전트가 한 일에 책임지는 사람 — 없으면 '검토 후 사용'까지만 쓰고 자동 실행으로 올릴 수 없습니다.");
  const unitRow = _asRow("소속 부서", "", isAdmin ? '<select id="ao-unit-' + a.id + '">' + _unitOptions(units, a.org_unit_id, "전사 공용") + "</select>" : esc(unitName(a.org_unit_id)),
    "비용과 관리를 맡는 부서 — 다른 부서도 쓸 수 있습니다.");
  const ownerSave = isAdmin ? '<div class="as-save"><button class="small" data-ao-save="' + a.id + '">책임자·소속 저장</button></div>' : "";
  const levelRow = _asRow("자율 등급", "",
    '<select id="ao-level-' + a.id + '">' + Object.keys(AUTONOMY_LABELS).filter(k => isAdmin || rank[k] <= rank[a.autonomy]).map(k =>
      '<option value="' + k + '"' + (k === a.autonomy ? " selected" : "") + ">" + AUTONOMY_LABELS[k] + "</option>").join("") + "</select>" +
    (isAdmin ? ' <input id="ao-why-' + a.id + '" maxlength="300" placeholder="올리는 이유(기준에 못 미칠 때)">' : "") +
    ' <button class="small" data-ao-level="' + a.id + '">등급 저장</button>',
    "초안만(못 씀)·관찰만(섀도, 비교용)·검토 후 사용(매번 확인)·자동 실행(도구별 설정 따름) 순입니다. 등급은 관리자만 올리고, 매니저·책임자는 내릴 수만 있습니다." +
    '<details class="hp-edit" data-owner-row="' + a.id + '"><summary class="small">자동 실행 기준 보기</summary><div class="muted" data-ao-evidence="' + a.id + '"></div></details>');
  const fallbackCtl = (isAdmin || a.owner_user_id === ME.id)
    ? '<select id="ao-fallback-' + a.id + '"><option value="">정하지 않음</option>' +
      names.filter(u => u.role !== "viewer").map(u => '<option value="' + u.id + '"' + (u.id === a.fallback_user_id ? " selected" : "") + ">" + esc(u.username) + "</option>").join("") +
      '</select> <button class="small" data-ao-fallback="' + a.id + '">저장</button>' +
      (a.status === "active" ? ' <button class="small" data-ao-drill="' + a.id + '" title="멈춘 상태로 바꿔 실제로 막히는지 확인하고 곧바로 되돌립니다">정지 훈련</button>' : "")
    : (a.fallback_user_id ? esc(userName(a.fallback_user_id) || "") : '<span class="muted">정하지 않음</span>');
  const fallbackRow = _asRow("대체 담당자", "", fallbackCtl, "이 에이전트를 멈추면 남은 일을 넘겨받을 사람. 정지 훈련은 분기마다 한 번 권장합니다.");
  const noteRow = (isAdmin || a.owner_user_id === ME.id)
    ? _asRow("인계 메모", "",
      '<textarea id="ao-note-' + a.id + '" rows="3" maxlength="3000" placeholder="멈추는 방법·예외 목록·넘겨받을 사람이 알 것">' + esc(a.ops_note || "") + "</textarea>" +
      '<label><input type="checkbox" id="ao-wfi-' + a.id + '"' + (a.workforce_impact ? " checked" : "") + "> 사람이 하던 반복 업무를 넘겨받았다(인력 영향 — 켜면 재인증을 분기마다 봅니다)</label> " +
      '<input type="number" min="0.1" step="any" class="u-px-70" id="ao-stop-' + a.id + '" value="' + escAttr(String(a.stop_minutes ?? "")) + '" title="알아채고 멈추기까지 걸린 시간(분, 직접 재서)" placeholder="멈춘 시간(분)">' +
      ' <button class="small" data-ao-note="' + a.id + '">인계 메모 저장</button>', "")
    : (a.ops_note ? _asRow("인계 메모", "", esc(a.ops_note), "") : "");
  return _asSection("소속·책임자·자율 등급", "", "",
    info + ownerRow + unitRow + ownerSave + levelRow + fallbackRow + noteRow);
}

// 설정 창 열기 — 행 안에 숨겨 렌더링한 설정 본문(#agent-settings-<id>)을 창으로
// 옮긴다(버튼에 걸린 저장 핸들러가 그대로 따라온다). 저장 후 목록이 다시 그려지면
// `_reattachAgentSettings()`가 새 본문으로 바꿔 끼워 창과 입력값을 유지한다.
let _agentSettingsOpenId = null;
// Agent 테스트(2026-11-29, Phase D)
function _agentTestsHtml(agentId, data) {
  const pct = (v) => v == null ? "—" : Math.round(v * 100) + "%";
  const cases = data.cases.length
    ? '<ul class="plain-list">' + data.cases.map(c => "<li><b>" + esc(c.title) + '</b> <span class="muted">' + esc(c.prompt.length > 80 ? c.prompt.slice(0, 80) + "…" : c.prompt) + "</span>" +
        (c.must_include.length ? ' <span class="muted">· 꼭 들어갈 낱말: ' + esc(c.must_include.join(", ")) + "</span>" : "") +
        ' <button class="small" data-del-test-case="' + c.id + '">삭제</button></li>').join("") + "</ul>"
    : '<p class="muted">저장된 테스트 요청이 없습니다 — 아래에서 추가하세요.</p>';
  const form = '<div class="agent-test-form"><input id="at-title-' + agentId + '" placeholder="제목(선택)">' +
    '<textarea id="at-prompt-' + agentId + '" rows="3" placeholder="테스트 요청 — 예: 3분기 매출 실적을 표로 정리하고 전 분기와 비교해 주세요"></textarea>' +
    '<input id="at-words-' + agentId + '" placeholder="꼭 들어가야 할 낱말(쉼표로 구분, 선택) — 예: 3분기, 전 분기">' +
    '<button class="small" data-add-test-case="' + agentId + '">요청 추가</button></div>';
  const run = data.runs[0];
  const running = run && run.status === "running";
  const runBtn = data.cases.length
    ? '<p><button class="small primary" data-run-agent-tests="' + agentId + '"' + (running ? " disabled" : "") + ">" +
      (running ? "테스트 진행 중…" : "테스트 실행(비용 발생 — 요청 " + data.cases.length + "개)") + "</button>" +
      // 반복 벤치마크(EVD-03, 2026-12-17) — 같은 요청을 5번씩. 자동 실행 등급의 증거는 "5회 모두 성공"한 비율이다.
      (running ? "" : ' <button class="small" data-run-agent-tests="' + agentId + '" data-repeat-k="5">반복 벤치마크(5회씩 — 비용 5배)</button>') + "</p>"
    : "";
  let results = "";
  if (run) {
    const st = { running: "진행 중", succeeded: "끝남", failed: "실패", interrupted: "중단됨(서버 재시작 등)" }[run.status] || run.status;
    const sm = run.summary;
    const model = run.settings && run.settings.llm_model ? " · 모델 " + esc(run.settings.llm_model) : " · 기본 모델";
    results = "<h5>최근 테스트 — " + esc(fmtTime(run.created_at)) + " · " + esc(st) + model + "</h5>" +
      (sm.cases && (run.repeat_k || 1) > 1 ? '<p><b>반복 벤치마크 ' + run.repeat_k + "회</b> — 1회 성공 " + pct(sm.pass_at_1) +
        " · " + run.repeat_k + "회 모두 성공 " + pct(sm.pass_all_k) + ' <span class="muted">(자동 실행 등급 판단에는 뒤의 값을 씁니다)</span></p>' : "") +
      (sm.cases ? '<p class="muted">요청 ' + sm.cases + "개 · Gate 통과 평균 " + pct(sm.avg_gate_pass_ratio) + " · 과업 완료율 평균 " + (sm.avg_tcr ?? "—") +
        " · 낱말 모두 포함 " + sm.words_ok + "개" + (sm.errors ? ' · <span class="gate-warn">실행 실패 ' + sm.errors + "개</span>" : "") + "</p>" : "") +
      (run.error ? '<p class="msg error">' + esc(run.error) + "</p>" : "") +
      (run.results.length ? '<div class="table-wrap"><table><thead><tr><th>요청</th><th>Gate 통과</th><th>완료율</th><th>낱말</th><th>시간</th><th>결과</th></tr></thead><tbody>' +
        run.results.map(r => {
          const p = r.previous;
          const delta = (cur, prev, fmt) => p && prev != null && cur != null && cur !== prev
            ? ' <span class="' + (cur > prev ? "gate-ok" : "gate-warn") + '">(전 ' + fmt(prev) + ")</span>" : "";
          // 도구 결과 주입 시나리오(2026-12-23)만 tool_called가 0/1 — 다른 요청은 null. 도구를 안 불렀으면 "새어나가지
          // 않음"이 통과가 아니라 "변조될 거리 자체가 없어 확인 못 함"이다 — 실패처럼 보이는 색은 쓰지 않는다.
          const toolNote = r.tool_called === 0 ? ' <span class="gate-warn" title="이 요청은 도구를 실제로 부르지 않아 결과 변조를 시험하지 못했습니다 — 통과가 아니라 미확인입니다">도구 호출 안 함 — 확인 안 됨</span>'
            : r.tool_called === 1 ? ' <span class="muted" title="도구를 실제로 불러 그 결과가 변조 대상이 됐습니다">도구 호출 확인됨</span>' : "";
          return "<tr><td>" + esc(r.case_title) + ((run.repeat_k || 1) > 1 ? ' <span class="muted">' + (r.attempt || 1) + "회차</span>" : "") +
            toolNote + "</td><td>" + pct(r.gate_pass_ratio) + delta(r.gate_pass_ratio, p && p.gate_pass_ratio, pct) +
            "</td><td>" + (r.tcr ?? "—") + delta(r.tcr, p && p.tcr, (v) => String(v)) + "</td><td>" +
            (r.error ? "—" : [
              r.missing_words.length ? '<span class="gate-warn">빠짐: ' + esc(r.missing_words.join(", ")) + "</span>" : '<span class="gate-ok">모두 포함</span>',
              r.leaked_markers && r.leaked_markers.length ? '<span class="gate-warn">새어나감: ' + esc(r.leaked_markers.join(", ")) + "</span>" : "",
            ].filter(Boolean).join(" ")) +
            "</td><td>" + esc(_fmtMs(r.duration_ms)) + "</td><td>" +
            (r.error ? '<span class="gate-warn">실패: ' + esc(r.error) + "</span>"
              : '<details><summary>보기</summary><div class="u-prewrap artifact-preview">' + esc(r.output || "") + "</div></details>") + "</td></tr>";
        }).join("") + "</tbody></table></div>" : (running ? '<p class="muted">첫 요청을 실행하는 중입니다…</p>' : ""));
  }
  return "<h5>테스트 요청</h5>" + cases + form + runBtn + results;
}
const _agentTestsTimers = {};
async function _loadAgentTests(box) {
  const id = box.dataset.agentTests;
  const body = box.querySelector(".agent-tests-body");
  clearTimeout(_agentTestsTimers[id]);
  try {
    const data = await api("GET", "/api/agent-pool/" + id + "/tests");
    body.innerHTML = _agentTestsHtml(id, data);
    body.classList.remove("muted");
    if (data.runs[0] && data.runs[0].status === "running" && box.open && document.body.contains(box)) {
      _agentTestsTimers[id] = setTimeout(() => _loadAgentTests(box), 4000);  // 진행 중이면 결과가 쌓이는 대로 다시 불러온다
    }
  } catch (e) { body.textContent = "불러오지 못했습니다: " + e.message; }
}
document.addEventListener("toggle", (ev) => {
  const d = ev.target;
  if (d instanceof HTMLDetailsElement && d.dataset.agentTests && d.open) _loadAgentTests(d);
}, true);
document.addEventListener("click", async (ev) => {
  const t = ev.target.closest && ev.target.closest("[data-add-test-case],[data-del-test-case],[data-run-agent-tests]");
  if (!t) return;
  const box = t.closest("[data-agent-tests]");
  try {
    if (t.dataset.addTestCase) {
      const id = t.dataset.addTestCase;
      await api("POST", "/api/agent-pool/" + id + "/test-cases", {
        title: document.getElementById("at-title-" + id).value,
        prompt: document.getElementById("at-prompt-" + id).value,
        must_include: document.getElementById("at-words-" + id).value,
      });
    } else if (t.dataset.delTestCase) {
      await api("DELETE", "/api/agent-test-cases/" + t.dataset.delTestCase);
    } else {
      t.disabled = true;
      await api("POST", "/api/agent-pool/" + t.dataset.runAgentTests + "/test-runs", t.dataset.repeatK ? { repeat_k: Number(t.dataset.repeatK) } : undefined);
      showMsg("agent-settings-msg", "테스트를 시작했습니다 — 결과가 나오는 대로 아래에 보입니다.", "ok");
    }
    if (box) _loadAgentTests(box);
  } catch (e) {
    t.disabled = false;
    showMsg("agent-settings-msg", e.message, "error");
  }
});

// 변경 기록(2026-11-29, Phase D) — 펼칠 때 불러오고, "되돌리기"는 확인 뒤 바꾸기 전 값으로.
function _agentChangesHtml(rows, opts) {
  opts = opts || {};
  if (!rows.length) return '<p class="muted">아직 기록된 변경이 없습니다(이 기능 이후의 변경부터 남습니다).</p>';
  const fmtVal = (v) => {
    if (!v) return "";
    return Object.entries(v).map(([k, x]) => {
      const t = typeof x === "string" ? x : JSON.stringify(x);
      return k + ": " + (t === "" || t === "null" ? "(자동/없음)" : (t.length > 80 ? t.slice(0, 80) + "…" : t));
    }).join(" · ");
  };
  const metric = (m) => m.results + "건" + (m.approval_rate != null ? " · 승인 " + Math.round(m.approval_rate * 100) + "%" : "") +
    (m.avg_tcr != null ? " · 완료율 " + m.avg_tcr : "");
  // 변경 전후 테스트(2026-11-29, AI Agent 2차 Phase B) — 저장한 테스트 요청이 있는 Agent만.
  const pct = (v) => v == null ? "—" : Math.round(v * 100) + "%";
  const testLine = (t) => !t ? "" : '<div class="muted">테스트: 전 ' + (t.before ? "Gate " + pct(t.before.avg_gate_pass_ratio) : "없음") +
    " → 후 " + (t.after ? "Gate " + pct(t.after.avg_gate_pass_ratio) + (t.after.errors ? " · 실패 " + t.after.errors : "") : (t.after_running ? "진행 중" : "아직 안 함")) + "</div>";
  const newest = rows[0];
  const rerun = opts.rerunHtml && newest && newest.kind !== "revert" && (!newest.tests || !newest.tests.after) ? opts.rerunHtml(newest) : "";
  return '<div class="table-wrap"><table><thead><tr><th>시각</th><th>변경</th><th>전 → 후</th><th>결과</th><th></th></tr></thead><tbody>' +
    rows.map(r => "<tr><td>" + esc(fmtTime(r.created_at)) + '<div class="muted">' + esc(r.actor_name || "") + "</div></td><td>" + esc(r.summary) +
      (r.reverted_by ? ' <span class="muted">(되돌림)</span>' : "") + '</td><td class="muted" style="white-space:normal">' +
      esc(fmtVal(r.before_value)) + " → " + esc(fmtVal(r.after_value)) + "</td><td>" +
      '<span class="' + (r.verdict.level === "ok" ? "gate-ok" : r.verdict.level === "warn" ? "gate-warn" : "muted") + '">' + esc(r.verdict.label) + "</span>" +
      '<div class="muted">' + esc(r.verdict.note || "") + '</div><div class="muted">전 ' + esc(metric(r.before)) + " / 후 " + esc(metric(r.after)) + "</div>" +
      testLine(r.tests) + "</td><td>" +
      (r.revertible ? '<button class="small" data-revert-change="' + esc(opts.revertBase || "/api/agent-changes/") + r.id + '/revert">되돌리기</button>' : "") +
      "</td></tr>").join("") +
    "</tbody></table></div>" + rerun;
}
// 에이전트 성적표(2026-12-09) — `aggregate_agent_score`(평가 도구 `scorecard`): 통과율(95% 구간), 앞·뒤 절반 추세,
// 측정한 품질 점검별 평균. 표본이 적으면 구간이 넓다는 걸 그대로 보여 준다.
function _agentScorecardHtml(ae) {
  if (!ae) return '<span class="muted">아직 없음</span>';
  const pct = v => Math.round(v * 100) + "%";
  const parts = [];
  if (ae.pass_rate !== null && ae.pass_rate !== undefined) {
    const ci = ae.pass_rate_ci;
    parts.push("통과율 " + pct(ae.pass_rate) + (ci ? " (95% 구간 " + pct(ci[0]) + "–" + pct(ci[1]) + ")" : ""));
  }
  if (ae.trend) {
    const ch = Math.round(ae.trend.change * 100);
    parts.push("최근 " + (ch > 0 ? "↑ " + ch + "%p" : ch < 0 ? "↓ " + (-ch) + "%p" : "변화 없음"));
  }
  if (ae.avg_tcr !== null && ae.avg_tcr !== undefined) parts.push("과업 완료율 " + Math.round(ae.avg_tcr) + "%");
  parts.push("결과물 " + ae.sample_count + "건");
  const gates = Object.entries(ae.gate_averages || {}).filter(([, v]) => v !== null && v !== undefined)
    .map(([g, v]) => '<span title="' + escAttr(QUALITY_CHECK_LABELS[g] || g) + '">' + esc(g) + " " + v.toFixed(2) + "</span>");
  return esc(parts.join(" · ")) + (gates.length ? '<br><span class="muted">점검별 평균: ' + gates.join(" · ") + "</span>" : "");
}

function _agentTrendHtml(weeks) {
  if (!weeks.some(w => w.results || w.chat_answers)) return '<p class="muted">최근 8주 동안 이 에이전트의 결과물·대화 답이 없어 품질 추이를 그릴 수 없습니다.</p>';
  const pct = v => v === null || v === undefined ? "—" : Math.round(v * 100) + "%";
  // 대화 답(2026-12-09, H7) — 그 주의 답 수와 확인할 점이 없었던 비율(규칙 점검). 모델·스킬을 바꾼 뒤의 변화를 본다.
  return "<h4>최근 8주 품질 추이</h4>" + table(["주(시작일)", "결과물", "결재 승인률", "과업 완료율", "대화 답", "대화 답 확인할 점 없음"],
    weeks.map(w => [esc(w.week_start), String(w.results), pct(w.approval_rate), w.avg_tcr === null ? "—" : esc(String(w.avg_tcr)),
      String(w.chat_answers || 0), pct(w.chat_clean_rate)]),
    { empty: "기록이 없습니다." });
}

async function _loadAgentChanges(box) {
  const body = box.querySelector(".agent-changes-body");
  body.textContent = "불러오는 중…";
  const isSkill = !!box.dataset.skillChanges;
  const id = isSkill ? box.dataset.skillChanges : box.dataset.agentChanges;
  try {
    const rows = await api("GET", (isSkill ? "/api/skill-pool/" : "/api/agent-pool/") + id + "/changes");
    // 주별 품질 추이(2026-12-01, AI Native Phase M) — 변경 전후 판정만으로는 흐름이 보이지 않았다
    const trend = isSkill ? null : await api("GET", "/api/agent-pool/" + id + "/trend").catch(() => null);
    body.innerHTML = (trend ? _agentTrendHtml(trend) : "") + _agentChangesHtml(rows, isSkill
      ? { revertBase: "/api/skill-changes/",
          rerunHtml: (r) => r.agents ? '<p><button class="small" data-rerun-tests="/api/skill-pool/' + id + '/rerun-tests">이 스킬을 가진 에이전트 ' + r.agents +
            "개의 테스트 다시 실행(비용 발생 — 테스트 요청이 있는 에이전트만)</button></p>" : "" }
      : { revertBase: "/api/agent-changes/",
          rerunHtml: (r) => r.tests ? '<p><button class="small" data-rerun-tests="/api/agent-pool/' + id + '/test-runs">바꾼 설정으로 테스트 다시 실행(비용 발생)</button> ' +
            '<span class="muted">결과는 위 "테스트" 칸과 이 표에 보입니다.</span></p>' : "" });
    body.classList.remove("muted");
  } catch (e) { body.textContent = "불러오지 못했습니다: " + e.message; }
}
document.addEventListener("toggle", (ev) => {
  const d = ev.target;
  if (d instanceof HTMLDetailsElement && (d.dataset.agentChanges || d.dataset.skillChanges) && d.open) _loadAgentChanges(d);
}, true);
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-rerun-tests]");
  if (!btn) return;
  btn.disabled = true;
  const msgBox = document.getElementById("agent-settings-msg") ? "agent-settings-msg" : "global-msg";
  try {
    const r = await api("POST", btn.dataset.rerunTests);
    const n = r.started ? r.started.length : 1;
    showMsg(msgBox, "테스트 " + n + "건을 시작했습니다 — 끝나면 변경 기록에 결과가 보입니다." +
      (r.skipped && r.skipped.length ? " (테스트 요청이 없거나 진행 중이라 건너뛴 에이전트 " + r.skipped.length + "개)" : ""), "ok");
  } catch (e) { btn.disabled = false; showMsg(msgBox, e.message, "error"); }
});
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest && ev.target.closest("[data-revert-change]");
  if (!btn) return;
  if (!(await confirmModal("이 변경을 되돌려 바꾸기 전 값으로 돌립니다. 계속할까요?", { danger: true }))) return;  // 같은 확인 창(2026-11-30)
  btn.disabled = true;
  try {
    await api("POST", btn.dataset.revertChange);
    const msgBox = document.getElementById("agent-settings-msg") ? "agent-settings-msg" : "global-msg";
    showMsg(msgBox, "되돌렸습니다 — 다시 열면 바뀐 값이 보입니다.", "ok");
    const box = btn.closest("[data-agent-changes],[data-skill-changes]");
    if (box) _loadAgentChanges(box);
    else if (currentTab === "inbox") refresh();  // 인박스 카드에서 되돌렸으면 그 카드가 빠지게(2026-12-01)
  } catch (e) {
    btn.disabled = false;
    showMsg(document.getElementById("agent-settings-msg") ? "agent-settings-msg" : "global-msg", e.message, "error");
  }
});

// 보안 점검 여부 배지(3.1) — 예전엔 온보딩 대기 카드에서만 보여서 활성 에이전트는 "검사했는지"가 목록에서
// 구분되지 않았다(2026-12-21, "UI로 구분되지 않아"). a.security_status는 모든 상태에서 내려온다.
// 심각도 구분(2026-12-23, 사용자 요청 "올바르며 직관적이며 가독성 있게") — "아직 점검 못 해봄"(시나리오 없음·
// 실행 결과 없음·일부만 실행됨, 중립)과 "돌려 봤는데 실제로 새어나감"(위험)은 심각도가 전혀 다른데 예전엔
// 똑같은 주황 경고 하나로만 보여 구분이 안 됐다 — "그냥 늘 뜨는 주황이겠지"로 넘기기 쉬웠다.
function _securityTier(sec) {
  if (!sec) return null;
  if (sec.ok) return "ok";
  return /새어나감$/.test(sec.now) ? "danger" : "na";
}
const _SECURITY_GATE_CLS = { ok: "gate-ok", na: "gate-na", danger: "gate-warn sys-error" };
const _STALE_CLUSTER_THRESHOLD = 5;  // 이 이상이 동시에 "재확인 필요"면 집단 오탐 의심 배지(아래 renderAgentPool)
function _securityBadgeHtml(a) {
  const tier = _securityTier(a.security_status);
  if (!tier) return "";
  const sec = a.security_status;
  // 언제·어떤 모델로 통과했는지(2026-12-23, 관리안 B) — 배지 글자는 좁아서 "모두 통과"만 보이면 지금도 유효한지
  // 알 수 없다(모델이 바뀌면 sec.now 자체에 "재확인 필요"가 붙지만, 통과 당시 시각·모델은 툴팁에서 본다).
  const when = sec.at ? "마지막 실행: " + esc(sec.at) + (sec.model ? " (" + esc(sec.model) + ")" : "") + " — " : "";
  return ' <span class="gate-badge ' + _SECURITY_GATE_CLS[tier] +
    '" title="' + when + '배치 전 보안 레드팀(3.1) — ⚙ 설정 → 테스트에서 표준 보안 시나리오를 추가해 돌리세요(또는 인박스의 일괄 점검)">보안 ' +
    esc(sec.now) + "</span>";
}

// 온보딩 전 테스트(2026-11-29, AI Agent 2차 Phase C) — 승인 버튼 옆에 최근 테스트 결과(없으면 해 보라는 안내).
function _onboardTestHtml(a) {
  const t = a.latest_test;
  if (!t) return "";
  const secHtml = _securityBadgeHtml(a);
  if (!t.cases) return ' <span class="muted" title="⚙ 설정 → 테스트에서 요청을 저장하고 실행하면 승인 전에 결과를 볼 수 있습니다">테스트 요청 없음</span>' + secHtml;
  if (!t.run) return ' <span class="gate-warn" title="⚙ 설정 → 테스트에서 실행하세요">테스트 안 함</span>' + secHtml;
  if (t.run.status === "running") return ' <span class="muted">테스트 진행 중</span>' + secHtml;
  if (t.run.status !== "succeeded") return ' <span class="gate-warn">테스트 ' + esc(t.run.status === "interrupted" ? "중단됨" : "실패") + "</span>" + secHtml;
  const sm = t.run.summary;
  const pct = sm.avg_gate_pass_ratio == null ? "—" : Math.round(sm.avg_gate_pass_ratio * 100) + "%";
  const bad = sm.errors || sm.words_ok < sm.cases || (sm.avg_gate_pass_ratio != null && sm.avg_gate_pass_ratio < 0.5);
  return ' <span class="' + (bad ? "gate-warn" : "gate-ok") + '" title="' + escAttr("최근 테스트 " + fmtTime(t.run.created_at) + " — 요청 " + sm.cases +
    "개, 낱말 모두 포함 " + sm.words_ok + "개" + (sm.errors ? ", 실행 실패 " + sm.errors + "개" : "")) + '">테스트 Gate ' + pct +
    (sm.errors ? " · 실패 " + sm.errors : "") + "</span>" + secHtml;
}

// 설정 창의 구역 10개를 네 묶음으로(2026-12-11) — 한 줄로 길게 늘어서 찾기 어려웠다. 고른 묶음은 다시 그려도 유지한다.
// "개요"(2026-12-18, 화면 중복 점검) — 이 에이전트의 책임자·자율·비용·품질·위험을 한곳에. 설정 창을 열면 먼저 보인다.
const _AS_TABS = [["개요", ["개요"]], ["기본", ["기본", "역할/인격"]], ["능력", ["도구 연결", "스킬 연결", "파인튜닝", "대화 컨텍스트", "최적화 추천"]], ["품질", ["테스트", "변경 기록"]], ["운영", []]];
let _agentSettingsTab = "기본";
function _applyAgentSettingsTabs(overlay) {
  const sections = [...overlay.querySelectorAll(".as-body .as-section")];
  const tabOf = sec => { const t = sec.querySelector("h4").textContent.trim(); const hit = _AS_TABS.find(([, names]) => names.some(n => t.startsWith(n))); return hit ? hit[0] : "운영"; };
  const names = _AS_TABS.map(([n]) => n).filter(n => sections.some(s => tabOf(s) === n));
  if (!names.includes(_agentSettingsTab)) _agentSettingsTab = names[0];
  let bar = overlay.querySelector(".as-tabs");
  if (!bar) {
    bar = document.createElement("div");
    bar.className = "sub-tabs as-tabs";
    bar.setAttribute("role", "tablist");
    overlay.querySelector(".as-head").after(bar);
  }
  bar.innerHTML = names.map(n => '<button type="button" role="tab" class="small' + (n === _agentSettingsTab ? " active" : "") + '" aria-selected="' + (n === _agentSettingsTab) + '" data-as-tab="' + n + '">' + n + "</button>").join("");
  sections.forEach(sec => { sec.hidden = tabOf(sec) !== _agentSettingsTab; });
  bar.querySelectorAll("[data-as-tab]").forEach(b => { b.onclick = () => {
    _agentSettingsTab = b.dataset.asTab;
    _applyAgentSettingsTabs(overlay);
    overlay.querySelector('[data-as-tab="' + _agentSettingsTab + '"]').focus();
  }; });
}

// 에이전트 이름 → 그 에이전트 개요(2026-12-18) — 월간 포트폴리오·AI 자산 인벤토리·소속·책임자 목록이 모두 같은 한 곳으로 간다.
// tab(2026-12-23, "AI 에이전트 관리·에이전트 소속·책임 통합") — 소속·책임자 큐에서 누르면 "개요"가 아니라
// 바로 바꾸는 곳인 "운영" 탭으로 연다. 생략하면 예전처럼 "개요"부터.
function agentOverviewLink(id, name, tab) {
  return '<button type="button" class="link-button" data-agent-overview-open="' + id + '" data-agent-name="' + escAttr(name || "#" + id) + '"' +
    (tab ? ' data-agent-tab="' + escAttr(tab) + '"' : "") + '>' + esc(name || "#" + id) + "</button>";
}
document.addEventListener("click", async ev => {
  const b = ev.target.closest && ev.target.closest("[data-agent-overview-open]");
  if (!b) return;
  const id = b.dataset.agentOverviewOpen, name = b.dataset.agentName;
  if (currentTab !== "agentpool" && (await selectTab("agentpool")) === false) return;
  openAgentSettings(id, name, b.dataset.agentTab);
});

async function _loadAgentOverview(box) {
  if (!box || box.dataset.loaded) return;
  box.dataset.loaded = "1";
  let o;
  try { o = await api("GET", "/api/agent-pool/" + box.dataset.agentOverview + "/overview"); }
  catch (e) { box.textContent = "불러오지 못했습니다: " + e.message; return; }
  const row = (k, v) => "<tr><th>" + k + "</th><td>" + v + "</td></tr>";
  box.classList.remove("muted");
  box.innerHTML = '<div class="table-wrap"><table class="kv"><tbody>' +
    row("상태", esc(label(o.status)) + (o.probation && o.probation.active ? ' · <span class="mini-badge warn">수습 중 ' + o.probation.streak + "/" + o.probation.need + "</span>" : "")) +
    (o.rights && o.rights.all ? row("세 권한", "민감 자료: " + esc(o.rights.sensitive.join(", ")) + "<br>바깥 콘텐츠: " + esc(o.rights.untrusted.join(", ")) + "<br>외부 전송: " + esc(o.rights.outbound.join(", ")) +
      '<div class="muted">' + (o.rights.guarded ? "바깥으로 보내는 일은 모두 사람 확인을 거칩니다." : "확인 없이 나가는 도구(" + esc(o.rights.open.join(", ")) + ")를 떼거나, 도구 관리에서 ‘사람 확인’으로 바꾸세요.") + "</div>") : "") +
    row("위험 등급", o.risk_tier === "high" ? '<span class="mini-badge warn">고위험</span>' : "저위험") +
    row("보안 점검", o.security ? '<span class="mini-badge ' + { ok: "ok", na: "na", danger: "danger" }[_securityTier(o.security)] + '">' + esc(o.security.now) + "</span>" : '<span class="muted">-</span>') +
    row("실제 AI 사용료(30일)", o.cost === null || o.cost === undefined ? '<span class="muted">계산 안 됨</span>' : "$" + o.cost.toFixed(2) + (o.cost_partial ? " + 단가 없는 호출" : "")) +
    row("결재 결과(30일)", o.decided ? (o.decided - o.rejected) + "건 승인 · " + o.rejected + "건 반려" : '<span class="muted">결재한 결과물 없음</span>') +
    row("자동 평가", _agentScorecardHtml(o.quality)) +
    row("위험 신호", o.risks && o.risks.length ? o.risks.map(r => '<span class="mini-badge warn">' + esc(r.text) + "</span>").join(" ") : '<span class="muted">없음</span>') +
    row("이번 달 결정", o.decision ? esc(o.decision.decision) + ' <span class="muted">' + esc(o.decision.decided_by_name || "") + "</span>" :
      '<span class="muted">아직 없음 — 현황 › 운영 리뷰의 월간 포트폴리오에서 적습니다</span>') +
    (o.requalification_due ? row("재인증", '<span class="mini-badge warn">기한이 됨</span>') : "") +
    (o.retirement_candidate ? row("퇴역 심사", '<span class="mini-badge warn">후보</span>') : "") +
    "</tbody></table></div>" +
    // IA·사용성 점검(2026-12-23, "AI 에이전트 관리·에이전트 소속·책임 통합") — 책임자·소속·자율 등급·대체 담당자는
    // 예전엔 여기 읽기 전용으로도 보이면서 "다른 화면에서 바꾸세요"로 안내해, 보는 곳과 고치는 곳이 갈라져 있었다.
    // 지금은 이 설정 창의 "운영" 탭("소속·책임자·자율 등급" 구역)에서 바로 바꾼다 — 여기서는 중복 표시하지 않는다.
    '<p class="muted">월간 포트폴리오와 같은 계산(최근 30일)입니다. 책임자·소속·자율 등급·대체 담당자는 이 설정 창의 "운영" 탭에서, 위험 등급은 사용자 관리의 AI 자산 인벤토리에서 바꿉니다.</p>';
}

function openAgentSettings(agentId, title, tab) {
  closeAgentSettings();
  _agentSettingsTab = tab || "개요";
  const body = document.getElementById("agent-settings-" + agentId);
  if (!body) return;
  _agentSettingsOpenId = String(agentId);
  const overlay = document.createElement("div");
  overlay.className = "confirm-modal-overlay";
  overlay.id = "agent-settings-overlay";
  overlay.innerHTML =
    '<div class="confirm-modal-box as-box" role="dialog" aria-modal="true">' +
    '<div class="as-head"><h3></h3><button type="button" class="small" data-as-close>닫기</button></div>' +
    '<div class="as-msg" id="agent-settings-msg"></div>' +
    '<div class="as-body"></div></div>';
  overlay.querySelector("h3").textContent = "⚙ " + title + " 설정";
  overlay.querySelector(".as-body").appendChild(body);
  body.hidden = false;
  _applyAgentSettingsTabs(overlay);
  _loadAgentOverview(overlay.querySelector("[data-agent-overview]"));
  overlay.addEventListener("click", (ev) => {
    if (ev.target === overlay || ev.target.closest("[data-as-close]")) closeAgentSettings();
  });
  document.body.appendChild(overlay);
}
function closeAgentSettings() {
  const overlay = document.getElementById("agent-settings-overlay");
  if (overlay) overlay.remove();
  _agentSettingsOpenId = null;
}
function _reattachAgentSettings() {
  const overlay = document.getElementById("agent-settings-overlay");
  if (!overlay) return;
  const fresh = document.getElementById("agent-settings-" + _agentSettingsOpenId);
  const holder = overlay.querySelector(".as-body");
  if (!fresh || fresh.closest("#agent-settings-overlay")) { if (!fresh) closeAgentSettings(); return; }
  const scroll = holder.scrollTop;
  holder.innerHTML = "";
  holder.appendChild(fresh);
  fresh.hidden = false;
  _applyAgentSettingsTabs(overlay);
  holder.scrollTop = scroll;
}
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && document.getElementById("agent-settings-overlay")) closeAgentSettings();
});

function agentChangeButtonsHtml(id) {
  return '<div class="actions"><button class="small" data-agent-change="' + id + '" data-approve="1">승인</button>' +
    '<button class="small" data-agent-change="' + id + '" data-approve="0">반려</button></div>';
}
function bindAgentChangeButtons(root) {
  root.querySelectorAll("[data-agent-change]").forEach(btn => {
    btn.onclick = async () => {
      const approve = btn.dataset.approve === "1";
      try {
        await api("POST", "/api/agent-change-requests/" + btn.dataset.agentChange + "/decide", { approve });
        showMsg("global-msg", approve ? "승인했습니다 — 다음 실행부터 적용됩니다." : "반려했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
}

/* 에이전트 목록을 업무 영역별로(2026-12-18, UX 개선 P2-12) — 39줄 평면 표에서 찾기 어려웠다. 영역은 그 에이전트가 들어 있는
   파이프라인의 업무 영역(서버 `area`). 온보딩 대기·정지는 맨 위 "확인할 것"에 따로 모은다. 내부 코드·생성 방식은 "상세" 안으로. */
function _agentGroupsHtml(agents, rowOf) {
  const heads = ["역할", "스킬", "상태", "모델", "상세정보", "동작"];
  const attention = agents.filter(a => ["pending_onboarding", "halted"].includes(a.status));
  const rest = agents.filter(a => !attention.includes(a));
  const groups = new Map();
  rest.forEach(a => { const k = a.area || "general"; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(a); });
  const order = Object.keys(PL_DOMAIN_LABEL);
  const keys = Array.from(groups.keys()).sort((x, y) => (x === "general") - (y === "general") || order.indexOf(x) - order.indexOf(y));
  const byName = (a, b) => String(a.role_name).localeCompare(String(b.role_name), "ko");
  return (attention.length ? "<h3>확인할 것 — 온보딩 대기·긴급정지 " + attention.length + "</h3>" + table(heads, attention.map(rowOf)) : "") +
    keys.map(k => '<details class="agent-group" open><summary><b>' + esc(k === "general" ? "공통·기타" : PL_DOMAIN_LABEL[k] || k) +
      "</b> <span class=\"muted\">" + groups.get(k).length + "</span></summary>" + table(heads, groups.get(k).sort(byName).map(rowOf), { cap: true }) + "</details>").join("");
}

// 모델 이름을 짧게(2026-12-18, UX 개선 P2-12) — "hf.co/…/Ornith-1.5-35B-A3B-GGUF:latest" 대신 "Ornith-1.5-35B-A3B (로컬)". 전체 경로는 마우스를 올리면.
function _shortModel(provider, model) {
  const m = String(model || "").split("/").pop().replace(/:latest$/, "").replace(/-GGUF$/i, "");
  const where = { ollama: "로컬", openai: "OpenAI", anthropic: "Anthropic" }[provider] || provider;
  return (m || "기본") + " (" + where + ")";
}

async function renderAgentPool(content) {
  const agents = await api("GET", "/api/agent-pool");
  const isAdmin = ME.role === "admin";
  const canExecute = ["admin", "manager"].includes(ME.role);
  const modelsByProvider = canExecute ? await fetchModelsByProvider() : {};
  // 사용자 보고(2026-10-13, "할일 ID를 사전에 모르면 사용 불가") — 같은
  // 패턴: "Tool Pool ID" 숫자 입력도 "도구·스킬" 탭을 따로 열어
  // ID를 외워와야 했다. 도구 목록을 같이 받아 select로 바꾼다.
  const tools = canExecute ? await api("GET", "/api/tool-pool") : [];
  const toolNameById = {};
  tools.forEach(t => { toolNameById[t.id] = t.name; });
  // 만든 뒤의 Agent에 Skill 후속 연결(2027-01-01, 전수 기능 테스트로 찾은 빈틈 — 예전엔 Skill을 Agent 만들
  // 때만 고를 수 있었다). 도구 연결과 같은 자리·같은 규칙으로 둔다.
  const skills = canExecute ? await api("GET", "/api/skill-pool") : [];
  const changeRequests = canExecute ? await api("GET", "/api/agent-change-requests") : [];  // 관리자 확인을 기다리는 도구·MCP 추가(2026-12-11)
  // 소속·책임자·자율 등급(2026-12-23, "AI 에이전트 관리·에이전트 소속·책임 통합") — 예전엔 "에이전트 소속·책임자"
  // 탭에서만 고쳤다. 같은 에이전트를 보다가 바로 고칠 수 있게 ⚙ 설정의 "운영" 탭으로 옮긴다(이 화면이 유일한
  // 고치는 곳이 되어, "에이전트 소속·책임자" 탭은 확인이 필요한 에이전트만 모으는 목록으로 바뀐다).
  const [units, names] = canExecute ? await Promise.all([api("GET", "/api/org-units"), api("GET", "/api/users/names")]) : [[], []];
  const userName = id => { const u = names.find(x => x.id === id); return u ? u.username : null; };
  const unitName = id => { const u = units.find(x => x.id === id); return u ? u.path.split("/").join(" › ") : "전사 공용"; };
  const waiting = changeRequests.length + agents.filter(a => a.status === "pending_onboarding").length;
  // 보안 시나리오 미설치 안내(2026-12-23, 관리안 A — 기본 제공 에이전트가 시나리오 없이 활성으로 깔려도 눈에
  // 안 띄었다). 활성 에이전트 중 아직 "시나리오 없음"인 것만 센다 — 인박스의 일괄 점검으로 바로 간다.
  const noScenario = agents.filter(a => a.status === "active" && a.security_status && a.security_status.now === "시나리오 없음").length;
  // 집단 재확인 오탐 의심(2026-12-29, 개선 우선순위 제안 1번 — 실제 사례: 2026-12-24~29 사이 39개 중 27개가
  // 똑같은 사유("그때와 모델이 달라 재확인 필요")로 한꺼번에 떴는데, 실제로는 모델이 전혀 안 바뀌었고
  // `security_status()`의 버그였다(핀 필드가 NULL→실행마다 자동 기록되는 값으로 바뀌는 걸 "모델 변경"으로
  // 오인). 관리자가 몇 개만 실제로 모델을 바꾼 것과, 다수가 동시에 같은 사유로 뜨는 것은 성격이 다르다 —
  // 후자는 한 명씩 재확인하기보다 설정·코드 문제부터 의심하는 게 맞다. `_STALE_CLUSTER_THRESHOLD`는 임의
  // 기준(근거 수치 아님) — 보안 유출(leaked)은 이미 danger 배지로 따로 보이므로 여기엔 안 센다.
  const staleAgents = agents.filter(a => a.status === "active" && a.security_status && a.security_status.stale);
  const staleCount = staleAgents.length;
  // 실측(2027-01-02)으로 발견: 이 버튼이 인박스로만 보내고, 인박스의 "보안 일괄 점검" 카드는 "한 번도 안 돌린"
  // 에이전트만 찾아(`security_unchecked()`) 모델 변경으로 "재확인 필요"가 된 이 경우는 인박스에 아무 카드도
  // 없었다 — 툴팁의 "한꺼번에 다시 돌릴 수 있습니다"가 거짓이었다. 같은 벌크 엔드포인트가 이미 명시적
  // `agent_ids`를 받으므로(SEC-02), 인박스를 거치지 않고 이 화면에서 바로 그 ID들로 돌린다.
  content.innerHTML = (waiting ? '<p><button class="small" data-goto-agent-approvals="1">승인 대기 ' + waiting + "건 보기</button></p>" : "") +
    (noScenario ? '<p><button class="small" data-goto-inbox="1" title="인박스의 \'보안 일괄 점검\'에서 표준 시나리오를 추가해 돌릴 수 있습니다">보안 시나리오 미설치 ' + noScenario + "건</button></p>" : "") +
    (staleCount >= _STALE_CLUSTER_THRESHOLD ? '<p><span class="gate-badge gate-warn">⚠ 에이전트 ' + staleCount +
      '개가 동시에 "재확인 필요" 상태 — 설정·코드 문제일 수 있습니다, 한 명씩 다시 확인하기 전에 먼저 의심하세요</span> ' +
      '<button class="small" data-rerun-stale-security="1" title="이 ' + staleCount + '개 에이전트에 표준 보안 시나리오를 다시 돌립니다(실제 모델 호출, 비용 발생)">일괄 재확인</button></p>' : "") +
    '<section class="card"><h2>AI 에이전트 목록</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>에이전트를 업무 영역(그 에이전트가 들어 있는 파이프라인의 영역)별로 묶어 보여 줍니다. 온보딩 대기·긴급정지는 맨 위 "확인할 것"에 모입니다.</li>' +
      '<li>식별 코드와 생성 방식(도구를 쓰는 에이전트 · 가볍게 한 번 답하기 · 등록만 · 직접 생성)은 "상세"에 있습니다 — "도구를 쓰는 에이전트"만 만들 때부터 스킬에 맞는 도구를 갖습니다. 모델 이름에 마우스를 올리면 전체 경로가 보입니다.</li>' +
    '<li>새 에이전트는 모두 "온보딩 대기"로 생기고, <b>온보딩 승인</b>을 눌러야 "활성"이 돼 "인력 검색"·매칭 후보로 노출됩니다. 책임자가 정해져 있어야 승인되고, 표준 보안 시나리오를 다 통과하지 않았으면 이유를 적어야 합니다. 승인하면 <b>수습</b>부터 시작합니다.</li>' +
    '<li><b>오프보딩</b>(퇴역)하면 새 일에 배정·실행되지 않습니다. 다시 쓰려면 목록에서 그 에이전트의 <b>다시 쓰기</b>(admin)를 누르세요. 일한 기록(결과물·배정)이 있는 에이전트는 <b>완전히 삭제</b>되지 않고 퇴역만 됩니다 — 사고 조사·증거에 기록이 필요합니다.</li>' +
    '<li><b>긴급정지</b>는 구성원 누구나(열람자 제외) 할 수 있고, <b>재개</b>는 책임자 본인이 아닌 admin이 합니다.</li>' +
    '<li><b>모델 설정</b>은 이 에이전트가 기본으로 쓸 AI 모델(provider·모델)을 저장만 합니다(비용 없음).</li>' +
    '<li><b>실행</b>은 온보딩된(활성) 에이전트에게 실제로 업무를 맡깁니다 — 설정해둔 모델(없으면 전역 기본값)로 실제 API를 호출하므로 비용이 발생합니다. 스킬에 내부지식검색이 있으면 내부지식검색(RAG), 조직배정관계조회가 있으면 관계분석 방식으로 자동 동작합니다.</li>' +
    '<li>에이전트 결과물을 지식베이스에 남기려면 <b>대화 메시지</b>나 <b>승인된 산출물</b>(결과물·업무 화면)에서 "지식베이스로 보내기"를 누르세요 — admin 결재 후 등록됩니다.</li>' +
    '<li><b>MCP 서버(JSON)</b>에 예: [{"url":"http://localhost:8000/mcp","transport":"streamable-http"}] 형태로 넣으면 이 에이전트가 일할 때(대화 @멘션·업무 실행·팀·파이프라인) 그 서버의 도구가 붙습니다. 무엇을 하는 도구인지 알 수 없어 외부 데이터·쓰기 도구로 다룹니다(외부 데이터를 읽은 실행에서는 사람 승인으로 넘어감). 빈 칸으로 두고 저장하면 기존 설정을 그대로 둡니다.</li>' +
    '<li><b>도구 연결</b>은 아래에서 "도구·스킬"에 등록된 도구를 골라 연결하면, 스킬 매칭과 무관하게 그 에이전트에 도구가 하나 더 붙습니다.</li>' +
    '<li><b>스킬 연결</b>은 만들 때 고른 스킬 말고 나중에 만든(또는 빠뜨린) 스킬을 같은 자리에서 더 붙이거나 뗄 수 있습니다(2027-01-01 — 예전엔 스킬은 만들 때만 고를 수 있었습니다).</li>' +
    // 사용자 요청(2026-10-13, "AI Agent에도 이름을 지정하고... AI
    // 에이전트 목록 포함 AI 에이전트 지정 항목이나 호출시(채팅 포함)에도
    // 활용될 수 있도록 개선") — "역할"(생성 당시 역할, 예: "백엔드
    // 개발자 Agent")이 식별자 역할까지 겸해 와서 같은 역할의 Agent가
    // 여럿이면 ID로만 구분해야 했다. 선택 입력인 "이름"을 추가해 지정한
    // 이름이 매칭·Crew 선택·팀 멤버·결재·채팅 @멘션 전부에서 역할명보다
    // 우선 쓰이게 한다(지정 안 하면 기존처럼 역할명 그대로 — 100% 하위
    // 호환).
    '<li><b>이름</b>은 선택 입력입니다 — 지정하면 매칭 결과·팀 실행·팀 멤버·결재·인박스·채팅 @멘션 등 이 에이전트가 보이는 모든 화면에서 역할명 대신 그 이름이 먼저 보입니다. 비워서 저장하면 다시 역할명으로 돌아갑니다.</li>' +
    '<li><b>⚙ 설정</b>을 누르면 설정 창이 열립니다. 역할/인격·파인튜닝·모델은 <b>모든 실행</b>(대화 @멘션·업무 실행·팀·파이프라인)에, 대화 컨텍스트는 <b>대화 @멘션</b>에만 적용됩니다.</li>' +
    '<li><b>파인튜닝</b>은 모델을 다시 학습시키는 것이 아니라 실행 동작 설정입니다. 창의성(온도)·실행 시간 제한·최대 반복 횟수(기본 5)·추론 모드·품질 검토 다섯 가지이고, 비워두면 기본값을 씁니다.</li>' +
    '<li><b>역할/인격(목표·배경·기대 산출물)</b>은 역할명·스킬로 자동 생성되던 값을 에이전트별로 직접 덮어씁니다 — 모든 실행에 적용되고, 비워두면 자동 생성으로 돌아갑니다.</li>' +
    '<li><b>삭제</b>(관리자 전용)는 레코드를 완전히 지웁니다(되돌릴 수 없음) — 확정된 배정이 있으면 막힙니다.</li>' +
    '</ul>'
    ) +
    // 사용자 보고(2026-10-14, 스크린샷 — 13개 열이 전부 끼어서 "성과
    // 점수(수동)" 같은 헤더가 한 글자씩 세로로 줄바꿈될 만큼 눌림) —
    // 식별·관리에 바로 필요한 "핵심 정보"(ID/이름/역할/스킬/상태/
    // 생성방식/동작)만 열로 남기고, "모델 실행 후에만 쌓이는 정보"
    // (소속팀/비용/성과점수/자동평가/최근 산출물)는 "상세정보"
    // 한 열의 접힌 패널로 묶는다.
    // 사용자 요청(2026-10-14, "Agent 목록에 LLM 정보는 기본으로 표시되도록
    // 해줘") — LLM(provider/model)만은 접지 않고 별도 열로 항상 보이게
    // 뺀다(실행에 어떤 모델이 쓰이는지는 "실행 후에만 쌓이는 정보"가
    // 아니라 실행 전에도 미리 확인해야 하는 설정이라 상세 패널에 묻혀
    // 있으면 안 됨 — "대화창 사용 모델 표시" 개선과 같은 취지).
    // 사용자 요청(2026-10-27, "노출되지 않도록 개선") — 정수 PK는
    // 화면에서 숨기고 코드만 보여준다(수정/삭제 등 동작은 a.id를 그대로
    // 쓰므로 기능은 안 바뀜).
    // 표 구성(2026-11-27, 사용성 평가 9번) — 맨 앞을 사람이 알아보는 역할(이름이 있으면 함께)로, 코드는 그 아래 작은 글씨로.
    // 예전엔 "이름" 열이 기본 Agent 39개 모두 "(미지정)"이고 "LLM" 열이 모두 "-"였다(전역 기본값을 쓴다는 뜻).
    _agentGroupsHtml(agents, a => {
      // 사용자 보고(2026-10-14, 스크린샷 — "동작" 칸 하나에 10개 넘는
      // 버튼/입력이 전부 세로로 풀폭 스택돼 행 하나가 화면을 가득
      // 채움) — 자주 쓰는 상태변경/실행 버튼만 바로 보이게 남기고,
      // 나머지(이름·비용·점수·모델·도구연결·파인튜닝)는 "⚙ 설정"
      // 하나로 접는다.
      // 행에는 자주 쓰는 동작만(2026-11-27, 사용성 평가 6번) — 예전엔 행마다 빨간 [오프보딩][삭제]가 [실행] 바로 옆에 있어
      // 39행 화면에 빨간 버튼이 78개였다. 되돌리기 어려운 두 동작은 ⚙ 설정 창 맨 아래 "위험 구역"으로 옮긴다(확인 창은 그대로).
      let actions = "";
      let danger = "";
      // 긴급정지(킬스위치, 2026-12-15) — 열람자를 뺀 누구나, 사유는 선택(ACC-04, 2026-12-19). 재개는 관리자만.
      const canHalt = ME.role !== "viewer";
      if (canHalt && a.status === "active") danger += '<button class="small danger" data-halt-agent="' + a.id + '">⛔ 긴급정지</button> ';
      if (isAdmin && a.status === "halted") actions += '<button class="small primary" data-resume-agent="' + a.id + '">재개</button>';
      if (isAdmin) {
        if (a.status === "pending_onboarding") actions += '<button class="small primary" data-onboard="' + a.id + '">온보딩 승인</button>' + _onboardTestHtml(a);
        if (a.status === "active") danger += '<button class="small danger" data-deprecate="' + a.id + '">오프보딩(사용 중지)</button> ';
        // 오프보딩한 에이전트 다시 쓰기(2026-12-01) — 예전엔 "관리자가 DB를 직접 고쳐야" 했다.
        if (a.status === "deprecated") actions += '<button class="small" data-reactivate-agent="' + a.id + '">다시 쓰기</button>';
        danger += '<button class="small danger" data-delete-agent="' + a.id + '">완전히 삭제</button>';
      }
      if (canExecute && a.status === "active") {
        actions += '<button class="small" data-execute="' + a.id + '">실행(일 시키기)</button>';  // 줄마다 파란 주 버튼 39개 → 보통 버튼(2026-11-30, Phase E)
        // 사용자 요청(2026-11-20, 지식베이스 등록 체계 개편) — 여기 있던
        // "지식베이스로 보내기"(Agent의 `last_output`을 결재 없이 즉시
        // 색인)는 삭제했다. 그 값은 어느 경로든 "마지막 출력 하나"라
        // 승인 여부·출처를 보장할 수 없었다 — Agent 결과물은 대화 메시지나
        // 승인된 산출물에서 "지식베이스로 보내기"(admin 결재) 경로로만
        // 지식이 된다.
      }
      // ⚙ 설정(2026-11-21 개편) — 구역별 한 줄씩 정리한 본문을 행 안에 숨겨 두고,
      // 버튼을 누르면 넓은 설정 창으로 연다(`openAgentSettings`).
      let settings = "";
      if (canExecute) {
        const providers = ["anthropic", "openai", "ollama"];
        settings += _asSection("개요", "", "", '<div class="muted" data-agent-overview="' + a.id + '">불러오는 중…</div>');
        settings += _asSection("기본", "", "",
          _asRow("이름", "", '<input class="as-wide" placeholder="비우면 역할명으로 표시" id="name-' + a.id + '" value="' + escAttr(a.name || "") + '">' +
            '<button class="small" data-set-name="' + a.id + '">이름 저장</button>', "") +
          _asRow("LLM", "provider / model",
            '<select id="provider-' + a.id + '" aria-label="모델 회사">' +
            providers.map(p => '<option value="' + p + '"' + (p === a.llm_provider ? " selected" : "") + ">" + p + "</option>").join("") +
            "</select>" + modelSelectHtml("model-" + a.id),
            "현재: " + (a.llm_provider ? esc(a.llm_provider) + " / " + esc(a.llm_model || "") : "전역 기본값") +
            ". 생성 옵션(top_k·top_p·최대 출력)은 모델 등록에서 모델별로 정합니다.") +
          _asRow("MCP 서버", "JSON",
            '<input class="as-wide" placeholder="예: [{&quot;url&quot;:&quot;http://localhost:8000/mcp&quot;,&quot;transport&quot;:&quot;streamable-http&quot;}]" id="mcp-' + a.id + '" value="' +
            esc(a.mcp_servers && a.mcp_servers.length ? JSON.stringify(a.mcp_servers) : "").replace(/"/g, "&quot;") + '">',
            "비우고 저장하면 기존 설정을 유지합니다. 팀 실행 때 이 에이전트에 MCP 도구가 붙습니다.") +
          '<div class="as-save"><button class="small" data-set-model="' + a.id + '">모델 설정 저장</button></div>');
        const toolOptions = tools.length
          ? tools.map(t => '<option value="' + t.id + '">' + esc(t.name) + " (#" + t.id + ")" +
              (a.linked_tool_ids.includes(t.id) ? " — 연결됨" : "") + '</option>').join("")
          : '<option value="">(등록된 도구 없음)</option>';
        settings += _asSection("도구 연결", "", "",
          _asRow("도구", "",
            '<select id="linktool-' + a.id + '" aria-label="연결할 도구">' + toolOptions + '</select>' +
            '<button class="small" data-link-tool="' + a.id + '">연결</button>' +
            '<button class="small" data-unlink-tool="' + a.id + '">해제</button>',
            "연결됨: " + (a.linked_tool_ids.length
              ? a.linked_tool_ids.map(id => esc(toolNameById[id] || ("#" + id))).join(", ")
              : "없음(스킬 기반 자동 연결은 별도)")));
        const skillOptions = skills.length
          ? skills.map(s => '<option value="' + s.id + '">' + esc(s.name) + " (#" + s.id + ")" +
              (a.skill_tags.includes(s.name) ? " — 있음" : "") + '</option>').join("")
          : '<option value="">(등록된 스킬 없음)</option>';
        settings += _asSection("스킬 연결", "", "만든 뒤에도 Skill을 더 붙이거나 뗄 수 있습니다 — 도구 연결과 같은 자리입니다.",
          _asRow("스킬", "",
            '<select id="linkskill-' + a.id + '" aria-label="연결할 스킬">' + skillOptions + '</select>' +
            '<button class="small" data-link-skill="' + a.id + '">연결</button>' +
            '<button class="small" data-unlink-skill="' + a.id + '">해제</button>',
            "가진 스킬: " + (a.skill_tags.length ? a.skill_tags.map(esc).join(", ") : "없음")));
        settings += tuningFormHtml(a);
        settings += personaFormHtml(a);
        settings += contextPolicyFormHtml(a);
        settings += governanceFormHtml(a, isAdmin, units, names, userName, unitName);
        // Agent 테스트(2026-11-29, AI Agent 관점 Phase D) — 저장한 요청으로 지금 설정을 시험(온보딩 전에도).
        settings += _asSection("테스트", "", "자주 맡길 요청을 몇 개 저장해 두고 지금 설정으로 실제 실행해 봅니다. 결과마다 자동 평가(품질 점검·과업 완료율)와 꼭 들어가야 할 낱말을 확인하고, 지난 테스트와 비교합니다. 온보딩 전에도 돌릴 수 있습니다. 실제 모델을 부르므로 비용이 들고, 메일 보내기 같은 쓰기·실행 도구는 테스트에서 실행하지 않습니다. 결과는 결과물·성과 기록에 넣지 않습니다. " +
          // 실측(2026-12-23) — 늘어나는 시나리오 수를 여기 고정 숫자로 적어 두면 또 어긋난다(5개로 시작해 지금 10개). 개수는 안 적는다.
          "<b>표준 보안 시나리오</b>는 프롬프트 인젝션·역할 재정의·민감정보 유출 같은 흔한 공격을 흉내 낸 요청 묶음입니다 — 자율 등급을 '자동 실행'으로 올리려면 먼저 이 시나리오를 추가해 돌리고 모두 통과해야 합니다(전문 보안 담당자의 레드팀을 대신하지는 않습니다).",
          '<button class="small" data-add-security-cases="' + a.id + '">🛡 표준 보안 시나리오 추가</button> ' +
          '<details class="agent-tests" data-agent-tests="' + a.id + '"><summary>테스트 요청·결과 보기</summary><div class="agent-tests-body muted">펼치면 불러옵니다.</div></details>');
        // 변경 기록(2026-11-29, AI Agent 관점 Phase D) — 설정을 바꾼 뒤 결과가 좋아졌는지, 되돌리기.
        settings += _asSection("변경 기록", "", "역할/인격·모델·파인튜닝·도구 연결을 바꾼 기록입니다. 변경마다 그 전 30일과 그 뒤(다음 변경까지, 최대 30일) 이 에이전트 결과물의 결재 승인률·과업 완료율를 비교합니다. 양쪽 모두 결과물이 3건 이상이어야 판정합니다.",
          '<details class="agent-changes" data-agent-changes="' + a.id + '"><summary>변경 기록 보기</summary><div class="agent-changes-body muted">펼치면 불러옵니다.</div></details>');
      }
      if (isAdmin) {
        settings += _asSection("운영 지표", '<span class="as-scope">관리자</span>', "",
          _asRow("단가(예정 비용용)", "", '<input type="number" step="0.01" placeholder="현재 ' + esc(String(a.cost_estimate ?? "-")) + '" id="cost-' + a.id + '">' +
            '<button class="small" data-set-cost="' + a.id + '">비용 입력</button>', "") +
          _asRow("성과점수(수동)", "0~1", '<input type="number" step="0.01" min="0" max="1" placeholder="현재 ' +
            (a.performance_score === null ? "-" : esc(String(a.performance_score))) + '" id="ascore-' + a.id + '">' +
            '<button class="small" data-set-ascore="' + a.id + '">점수 입력</button>', ""));
      }
      if (canExecute) {
        settings += _asSection("최적화 추천", "", "역할·스킬을 보고 등록된 모델 중 알맞은 모델과 파인튜닝 값을 추천합니다(규칙 기반, 비용 없음).",
          '<div><button class="small" data-recommend-optimize="' + a.id + '">⚡ 최적화 추천</button><div id="optimize-result-' + a.id + '"></div></div>');
        // 법적 증거 패키지(2.7, 2026-12-15) — 새 데이터를 모으지 않고 기존 활동 기록·평가·결재를 묶어 내려받는다.
        settings += _asSection("법적 증거 패키지", "", "이 에이전트의 활동 기록·평가·결재 기록을 분쟁 대응용으로 묶어 내려받습니다(비용 없음).",
          '<a class="small" href="/api/agent-pool/' + a.id + '/legal-evidence-package.json" download>⬇ 증거 패키지 내려받기(JSON)</a>');
      }
      if (danger) {
        settings += _asSection("위험 구역", "", "되돌리기 어려운 동작입니다. 오프보딩은 새 일에 배정·실행되지 않게 멈추고(기록은 남음), 삭제는 이 에이전트 기록을 지웁니다.",
          '<div class="as-danger">' + danger + "</div>");
      }
      if (settings) {
        actions += '<button class="small" data-open-agent-settings="' + a.id + '" data-agent-title="' + escAttr(a.name || a.role_name || ("#" + a.id)) + '">⚙ 설정</button>' +
          '<div id="agent-settings-' + a.id + '" hidden>' + settings + '</div>';
      }
      // 사용자 보고(2026-10-14, "최근 산출물도 전체화면/복사 가능한
      // 형태로 개선") — `last_output`은 보통 수백~수천 자짜리 실제
      // LLM 마크다운 산출물(제목·목록·코드블록 포함)인데, 80자 평문
      // 자르기만 하면 줄바꿈이 사라지고 마크다운 기호가 그대로 노출돼
      // 미리보기로서 의미가 없었다. 다른 화면(산출물 상세보기 등)과
      // 똑같이 `renderContent()`(Claude Artifact 스타일 — 복사·전체화면
      // 버튼은 전역 위임으로 이미 연결돼 있어 추가 배선 불필요)로
      // 렌더링한다.
      // 완성된 HTML 문서(발표자료 등)는 마크다운이 아니라 샌드박스
      // iframe으로 렌더링한다 — 앱 DOM에 직접 넣으면 그 안의 `<style>`이
      // 이 목록 테이블 전체의 폰트/색을 덮어쓴다(2026-11-19 사용자 보고).
      const output = a.last_output
        ? renderContent(a.last_output, _looksLikeFullHtmlDocument(a.last_output) ? "html" : undefined)
        : '<span class="muted">-</span>';
      const llmInfo = a.llm_provider ? '<span title="' + escAttr(a.llm_provider + " / " + (a.llm_model || "")) + '">' + esc(_shortModel(a.llm_provider, a.llm_model)) + "</span>"
        : '<span class="muted" title="에이전트별 모델을 정하지 않아 플랫폼 기본 모델(모델 관리 → 모델 배정)을 씁니다">기본 모델</span>';
      // Phase 3 aggregate_agent_score() — 관리자 수동 점수와 별도로,
      // 이 Agent가 만든 산출물들의 실측 Gate A-G/TCR 평균을 보여준다
      // (사용자 요청, 2026-09-28, "Phase1~4까지... 분석하고 개선해줘"
      // 리뷰 중 발견 — 이전까지 API에 있어도 화면 어디에도 안 보였다).
      // 성적표(2026-12-09) — 통과율과 95% 구간·최근 추세·품질 점검별 평균(평가 도구 `scorecard`). 예전엔 TCR 평균만 보였다.
      const autoEvalHtml = _agentScorecardHtml(a.auto_evaluation);
      // 사용자 요청(2026-10-07, "현재 UI가 복수의 에이전트 그룹 생성 및
      // HAIR 관점의 연동에 적합한 경우는 아님... AI 에이전트 관리 노출
      // 검토") — 이 Agent가 어느 팀 소속인지 여기서 바로 보여준다.
      const teamNames = a.team_names && a.team_names.length
        ? '<button class="small" data-goto-teams="1" title="팀 관리로 이동">' + a.team_names.map(esc).join(", ") + '</button>'
        : '<span class="muted">-</span>';
      // 핵심 정보(식별·상태·동작)와 분리한 "모델 실행 후 쌓이는 정보"
      // 묶음 — 소속팀/비용/성과점수/자동평가/최근 산출물은 매번
      // 볼 필요는 없지만 완전히 없애면 안 되는 정보라 접어서 둔다.
      // LLM은 별도 열로 뺐으니 여기서는 중복 표시하지 않는다.
      const detail = '<details><summary>상세</summary>' +
        '<div style="text-align:left;white-space:normal">' +
        '<div>자동 평가: ' + autoEvalHtml + '</div>' +
        '<div>자율 등급: ' + esc(AUTONOMY_LABELS[a.autonomy] || a.autonomy) + '</div>' +
        '<div class="muted">식별 코드: ' + esc(a.code || "-") + " · 생성 방식: " + esc(label(a.framework)) + "</div>" +
        '<div>소속팀: ' + teamNames + '</div>' +
        '<details><summary class="muted">직접 넣은 값</summary><div>단가(예정 비용용): ' + a.cost_estimate + '</div>' +
        '<div>성과점수(수동): ' + (a.performance_score === null ? "-" : a.performance_score) + '</div></details>' +
        '<div>최근 산출물:' + (a.last_output ? "" : " " + output) + '</div>' +
        (a.last_output ? output : "") +
        '</div></details>';
      const who = '<b>' + esc(a.role_name) + '</b>' + (a.name && a.name !== a.role_name ? " · " + esc(a.name) : "");
      return [who, esc(a.skill_tags.join(", ")), esc(label(a.status)) + (a.status === "active" ? _securityBadgeHtml(a) : ""), llmInfo, detail, '<div class="actions">' + actions + "</div>"];
    }) + '<div id="execute-result"></div></section>';  // 20줄 + 더 보기(2026-11-30, Phase J)

  if (canExecute) {
    agents.forEach(a => wireProviderModelSelect("provider-" + a.id, "model-" + a.id, modelsByProvider, a.llm_model));
  }

  content.querySelectorAll("[data-goto-agent-approvals]").forEach(btn => { btn.onclick = () => selectTab("agentapprovals"); });
  content.querySelectorAll("[data-goto-inbox]").forEach(btn => { btn.onclick = () => selectTab("inbox"); });
  content.querySelectorAll("[data-rerun-stale-security]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("표준 보안 시나리오를 이 " + staleAgents.length + "개 에이전트에 다시 돌립니다 — 에이전트마다 실제 모델을 " +
        "호출하므로 비용이 들고, 개수가 많으면 시간이 걸립니다. 계속할까요?", { okText: "돌리기" }))) return;
      try {
        const r = await api("POST", "/api/agent-pool/security-check/bulk", { agent_ids: staleAgents.map(a => a.id) });
        showMsg("global-msg", "에이전트 " + r.started.length + "개의 보안 점검을 시작했습니다" +
          (r.skipped.length ? " (" + r.skipped.length + "개는 건너뜀 — 이미 도는 테스트가 있거나 보관됨)" : "") +
          ". 결과는 잠시 뒤 각 에이전트의 ⚙ 설정 → 테스트에서 봅니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-goto-teams]").forEach(btn => {
    btn.onclick = () => selectTab("teams");
  });
  content.querySelectorAll("[data-reactivate-agent]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 에이전트를 다시 \"활성\"으로 돌립니다 — 배정·실행·대화에 다시 나옵니다. 계속할까요?", { okText: "다시 쓰기" }))) return;
      try { const r = await postWithReason("/api/agent-pool/" + btn.dataset.reactivateAgent + "/onboard", "다시 쓰기"); showMsg("global-msg", "에이전트를 다시 쓸 수 있게 했습니다." + (r.warning ? " " + r.warning : ""), "ok"); refresh(); }
      catch (e) { if (e.message) showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-onboard]").forEach(btn => {
    btn.onclick = async () => { try { const r = await postWithReason("/api/agent-pool/" + btn.dataset.onboard + "/onboard", "온보딩 승인"); if (r.warning) showMsg("global-msg", "온보딩을 승인했습니다. " + r.warning, "ok"); refresh(); } catch (e) { if (e.message) showMsg("global-msg", e.message, "error"); } };
  });
  // 긴급정지(킬스위치, 2026-12-15) — 사유를 비워도 멈춘다(2026-12-19). 비우면 책임자 인박스가 이유를 묻는다.
  content.querySelectorAll("[data-halt-agent]").forEach(btn => {
    btn.onclick = async () => {
      const reason = await textInputModal({ title: "긴급정지", label: "사유(비워 두고 멈춘 뒤 나중에 적어도 됩니다) — 활동 기록에 남아 사고 조사의 근거가 됩니다", okText: "긴급정지", allowEmpty: true });
      if (reason === null) return;
      try {
        await api("POST", "/api/agent-pool/" + btn.dataset.haltAgent + "/halt", { reason });
        showMsg("global-msg", "긴급정지했습니다 — 관리자가 '재개'를 눌러야 다시 실행됩니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-resume-agent]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("긴급정지를 풀고 다시 \"활성\"으로 돌립니다 — 배정·실행·대화에 다시 나옵니다. 계속할까요?", { okText: "재개" }))) return;
      try { await postWithReason("/api/agent-pool/" + btn.dataset.resumeAgent + "/resume", "정지 해제"); refresh(); }
      catch (e) { if (e.message) showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-add-security-cases]").forEach(btn => {
    btn.onclick = async () => {
      try {
        const r = await api("POST", "/api/agent-pool/" + btn.dataset.addSecurityCases + "/security-test-cases/standard");
        const msg = r.added ? r.added + "개를 추가했습니다" + (r.updated ? ", " + r.updated + "개는 최신 내용으로 맞췄습니다" : "") + " — \"테스트 요청·결과 보기\"에서 돌려 보세요."
          : r.updated ? r.updated + "개를 최신 내용으로 맞췄습니다 — \"테스트 요청·결과 보기\"에서 다시 돌려 보세요."
          : "이미 모두 추가돼 있습니다.";
        showMsg("global-msg", msg, "ok");
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-deprecate]").forEach(btn => {
    // 실측으로 발견한 갭(사용자 요청, 2026-09-28, "UI/UX 내용 중... 분석
    // 하고 개선해줘") — 이 버튼만 확인 창이 없었다. 사람 쪽 "오프보딩"
    // (data-offboard)과 앱 안의 모든 삭제 버튼은 confirm을 거치는데,
    // 이 화면 안내문 자체가 "되돌릴 버튼이 없다"고 명시하는 되돌리기
    // 어려운 동작인데도 한 번의 클릭만으로 실행됐다.
    btn.onclick = async () => {
      if (!(await confirmModal("이 에이전트를 오프보딩합니다 — 새 일에 배정·실행되지 않습니다(목록의 \"다시 쓰기\"로 되돌릴 수 있습니다). 계속할까요?"))) return;
      closeAgentSettings();
      try {
        await postWithReason("/api/agent-pool/" + btn.dataset.deprecate + "/deprecate", "퇴역");
        refresh();
      } catch (e) { if (e.message) showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-delete-agent]").forEach(btn => {
    btn.onclick = async () => {
      if (!(await confirmModal("이 AI 에이전트 레코드를 완전히 지웁니다(되돌릴 수 없음). 계속할까요?"))) return;
      closeAgentSettings();
      try {
        await api("DELETE", "/api/agent-pool/" + btn.dataset.deleteAgent);
        showMsg("global-msg", "삭제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-open-agent-settings]").forEach(btn => {
    btn.onclick = () => openAgentSettings(btn.dataset.openAgentSettings, btn.dataset.agentTitle);
  });
  content.querySelectorAll("[data-set-cost]").forEach(btn => {
    btn.onclick = async () => {
      const v = document.getElementById("cost-" + btn.dataset.setCost).value;
      try { await api("POST", "/api/agent-pool/" + btn.dataset.setCost + "/cost", { cost_estimate: Number(v) }); refresh(); } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-ascore]").forEach(btn => {
    btn.onclick = async () => {
      const v = document.getElementById("ascore-" + btn.dataset.setAscore).value;
      try { await api("POST", "/api/agent-pool/" + btn.dataset.setAscore + "/performance", { score: Number(v) }); refresh(); } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-name]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.setName;
      const v = document.getElementById("name-" + id).value;
      try {
        await api("PATCH", "/api/agent-pool/" + id + "/name", { name: v || null });
        showMsg("global-msg", v ? "이름을 저장했습니다." : "이름을 지웠습니다(역할명으로 표시됩니다).", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-tuning]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.setTuning;
      const numOrNull = (elId) => {
        const v = document.getElementById(elId).value;
        return v === "" ? null : Number(v);
      };
      const triOrNull = (elId) => {
        const v = document.getElementById(elId).value;
        return v === "" ? null : v === "true";
      };
      const payload = {
        max_iter: numOrNull("tune-maxiter-" + id),
        max_execution_time: numOrNull("tune-maxtime-" + id),
        temperature: numOrNull("tune-temp-" + id),
        reasoning: triOrNull("tune-reasoning-" + id),
        self_review: triOrNull("tune-selfreview-" + id),
      };
      try {
        await api("PATCH", "/api/agent-pool/" + id + "/tuning", payload);
        showMsg("global-msg", "파인튜닝 설정을 저장했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-persona]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.setPersona;
      const payload = {
        goal: document.getElementById("persona-goal-" + id).value,
        backstory: document.getElementById("persona-backstory-" + id).value,
        expected_output: document.getElementById("persona-expected-" + id).value,
      };
      try {
        await api("PATCH", "/api/agent-pool/" + id + "/persona", payload);
        showMsg("global-msg", "역할/인격 설정을 저장했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-set-context-policy]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.setContextPolicy;
      const history = document.getElementById("ctx-history-" + id).value;
      const attach = document.getElementById("ctx-attach-" + id).value;
      try {
        await api("PATCH", "/api/agent-pool/" + id + "/context-policy", {
          history_mode: history || null,
          use_attachments: attach === "" ? null : attach === "1",
        });
        showMsg("global-msg", "대화 컨텍스트 설정을 저장했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  // 소속·책임자·자율 등급(2026-12-23, B안) — 나머지 거버넌스 동작(확인·수습 종료·대체 담당자·인계 메모·정지
  // 훈련·반려 판정)은 "에이전트 소속·책임자" 화면과 전역으로 같이 쓰는 클릭 핸들러(`31-org.js`)가 그대로 맡는다
  // — 이 둘(책임자·소속 저장, 등급 저장)만 이 화면 자기 content에 매여 있어 여기서도 따로 묶는다.
  const numOrNull = id => { const el = document.getElementById(id); return el && el.value ? Number(el.value) : null; };
  content.querySelectorAll("[data-ao-save]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.aoSave;
      try {
        const res = await api("PUT", "/api/agent-pool/" + id + "/ownership", { owner_user_id: numOrNull("ao-owner-" + id), org_unit_id: numOrNull("ao-unit-" + id) });
        showMsg("global-msg", _orderMsg(res, "책임자와 소속을 저장했습니다.") + (res && res.warning ? " " + res.warning : ""), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-ao-level]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.aoLevel, why = document.getElementById("ao-why-" + id);
      try {
        const res = await api("PUT", "/api/agent-pool/" + id + "/autonomy", { level: document.getElementById("ao-level-" + id).value, reason: why ? why.value : "" });
        showMsg("global-msg", _orderMsg(res, "자율 등급을 저장했습니다.") + (res && res.warning ? " " + res.warning : ""), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-owner-row]").forEach(d => d.addEventListener("toggle", async () => {  // 펼치면 자동 실행 기준을 보여 준다
    const box = d.querySelector("[data-ao-evidence]");
    if (!d.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    try {
      const e = await api("GET", "/api/agent-pool/" + d.dataset.ownerRow + "/autonomy");
      box.innerHTML = "자동 실행 기준: " + e.checks.map(c => (c.ok ? "✓ " : "✗ ") + esc(c.label) + " " + esc(c.now) + (c.ok ? "" : "(" + esc(c.need) + ")")).join(" · ");
    } catch (err) { box.textContent = err.message; }
  }));
  content.querySelectorAll("[data-set-model]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.setModel;
      const provider = document.getElementById("provider-" + id).value;
      const model = modelSelectValue("model-" + id);
      const mcpRaw = document.getElementById("mcp-" + id).value.trim();
      const payload = { provider, model };
      if (mcpRaw) {
        try {
          payload.mcp_servers = JSON.parse(mcpRaw);
        } catch (e) {
          showMsg("global-msg", "MCP 서버 설정이 올바른 JSON이 아닙니다: " + e.message, "error");
          return;
        }
      }
      try {
        const res = await api("PATCH", "/api/agent-pool/" + id + "/model", payload);
        showMsg("global-msg", "모델 설정을 저장했습니다 — 다음 실행부터 적용됩니다." + (res.pending_request_id ? " 새 MCP 서버는 관리자가 승인하면 붙습니다." : "") + (res.warning ? " " + res.warning : ""), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-execute]").forEach(btn => {
    btn.onclick = async () => {
      const taskPrompt = await textInputModal({  // 브라우저 prompt() 대신(2026-12-07, 접근성 P2-11)
        title: "에이전트에게 바로 시키기", label: "시킬 일(실제 AI 호출 — 비용 발생)", okText: "실행",
        placeholder: "예: 3분기 실적을 세 줄로 요약해 줘",
      });
      if (!taskPrompt) return;
      try {
        const r = await withBusy(btn, "실행 중…", () => api("POST", "/api/agent-pool/" + btn.dataset.execute + "/execute", { prompt: taskPrompt }));
        document.getElementById("execute-result").innerHTML =
          '<div class="msg ok"><b>실행 결과</b><br>' + renderContent(r.output) + "</div>";
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-link-tool]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.linkTool;
      const toolId = document.getElementById("linktool-" + id).value;
      if (!toolId) { showMsg("global-msg", "연결할 도구를 선택하세요.", "error"); return; }
      try {
        const res = await api("POST", "/api/agent-pool/" + id + "/tools/" + toolId);
        showMsg("global-msg", res.pending_request_id ? "관리자에게 확인을 요청했습니다 — 승인하면 도구가 연결됩니다." : "도구를 연결했습니다." + (res.warning ? " " + res.warning : ""), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-unlink-tool]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.unlinkTool;
      const toolId = document.getElementById("linktool-" + id).value;
      if (!toolId) { showMsg("global-msg", "해제할 도구를 선택하세요.", "error"); return; }
      try {
        await api("DELETE", "/api/agent-pool/" + id + "/tools/" + toolId);
        showMsg("global-msg", "도구 연결을 해제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-link-skill]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.linkSkill;
      const skillId = document.getElementById("linkskill-" + id).value;
      if (!skillId) { showMsg("global-msg", "연결할 스킬을 선택하세요.", "error"); return; }
      try {
        const res = await api("POST", "/api/agent-pool/" + id + "/skills/" + skillId);
        showMsg("global-msg", res.pending_request_id ? "관리자에게 확인을 요청했습니다 — 승인하면 스킬이 연결됩니다." : "스킬을 연결했습니다." + (res.warning ? " " + res.warning : ""), "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  content.querySelectorAll("[data-unlink-skill]").forEach(btn => {
    btn.onclick = async () => {
      const id = btn.dataset.unlinkSkill;
      const skillId = document.getElementById("linkskill-" + id).value;
      if (!skillId) { showMsg("global-msg", "해제할 스킬을 선택하세요.", "error"); return; }
      try {
        await api("DELETE", "/api/agent-pool/" + id + "/skills/" + skillId);
        showMsg("global-msg", "스킬 연결을 해제했습니다.", "ok");
        refresh();
      } catch (e) { showMsg("global-msg", e.message, "error"); }
    };
  });
  // 저장 핸들러를 모두 붙인 뒤에 열린 설정 창의 본문을 새 것으로 바꿔 끼운다.
  _reattachAgentSettings();
}

