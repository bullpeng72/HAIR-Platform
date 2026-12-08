/* global _reloadConversationMessagesInPlace, api, esc, escAttr, renderCollabWorkspace, selectTab, showMsg */
/* exported contentTypeForRun, deckActionsHtml, renderDeckDefaultsForm, wireDeckOptions */

/* 발표자료 생성 옵션(2026-12-08, 사용자 요청 "HTML 방식 발표자료 생성 시 테마 등 생성 옵션을 정하는 기능").
   - 워크스페이스 결과물 형식에 "발표자료(HTML)" — 고르면 옵션 상자가 펼쳐지고, 실행할 때 할 일에 옵션을 저장한 뒤 HTML로
     실행한다(`contentTypeForRun`). 같은 할 일의 팀·임시 팀·파이프라인 실행도 저장된 옵션을 쓴다.
   - 겉모양(테마·강조색·글자 크기·꼬리말·쪽 번호)은 플랫폼이 적용해 만든 뒤에도 "테마 바꾸기"로 바꾼다(AI 호출 없음).
   - 내용(청중·분량·문체·날짜·발표자)은 AI가 만들 때 따른다.
   선택지 이름표는 서버(`presentation_deck.option_catalog`) 한 곳에서 받는다. */

let _deckCatalogCache = null;
async function _deckCatalog() {
  if (!_deckCatalogCache) _deckCatalogCache = await api("GET", "/api/deck-options");
  return _deckCatalogCache;
}

function _deckSelectHtml(id, text, pairs, value) {
  return '<label>' + esc(text) + ' <select id="' + id + '">' +
    pairs.map(([v, l]) => '<option value="' + escAttr(v) + '"' + (v === value ? " selected" : "") + ">" + esc(l) + "</option>").join("") +
    "</select></label>";
}

function _deckFormHtml(prefix, cat, o, withContent) {
  const themes = cat.themes.map(([v, l]) =>
    '<label class="deck-theme-chip"><input type="radio" name="' + prefix + '-theme" value="' + escAttr(v) + '"' +
    (o.theme === v ? " checked" : "") + '><span class="deck-swatch" data-swatch="' + escAttr(v) + '" aria-hidden="true"></span>' +
    esc(l) + "</label>").join("");
  const look = '<fieldset class="deck-options-form"><legend>' +
    (withContent ? '겉모양 — 만든 뒤에도 "테마 바꾸기"로 바꿀 수 있습니다(AI 호출 없음)' : "겉모양") + "</legend>" +
    '<div class="deck-theme-row" role="radiogroup" aria-label="테마">' + themes + "</div>" +
    '<div class="inline">' + _deckSelectHtml(prefix + "-accent", "강조색", cat.accents, o.accent) + " " +
    _deckSelectHtml(prefix + "-font", "글꼴", cat.fonts, o.font || "auto") + " " +
    _deckSelectHtml(prefix + "-density", "글자 크기", cat.densities, o.density) + " " +
    '<label>꼬리말 <input type="text" id="' + prefix + '-footer" maxlength="' + cat.max_footer_chars + '" value="' +
    escAttr(o.footer || "") + '" placeholder="예: 사내 한정 · 전략기획팀"></label> ' +
    '<label><input type="checkbox" id="' + prefix + '-pages"' + (o.page_numbers ? " checked" : "") + "> 쪽 번호</label></div></fieldset>";
  if (!withContent) return look;
  return look + '<fieldset class="deck-options-form"><legend>내용 — AI가 만들 때 따릅니다</legend><div class="inline">' +
    _deckSelectHtml(prefix + "-audience", "청중·목적", cat.audiences, o.audience) + " " +
    _deckSelectHtml(prefix + "-length", "분량", cat.lengths, o.length) + " " +
    _deckSelectHtml(prefix + "-tone", "문체", cat.tones, o.tone) + " " +
    '<label>발표 날짜 <input type="text" id="' + prefix + '-date" maxlength="40" value="' + escAttr(o.date || "") + '" placeholder="예: 2026-12-15"></label> ' +
    '<label>발표자 <input type="text" id="' + prefix + '-presenter" maxlength="40" value="' + escAttr(o.presenter || "") + '" placeholder="예: 전략기획팀 홍길동"></label>' +
    '</div><p class="muted">날짜·발표자를 비워 두면 표지에 지어내지 않고 비워 둡니다.</p></fieldset>';
}

function _readDeckForm(root, prefix, withContent) {
  const val = id => { const el = root.querySelector("#" + prefix + "-" + id); return el ? el.value : undefined; };
  const theme = root.querySelector('input[name="' + prefix + '-theme"]:checked');
  const out = {
    theme: theme ? theme.value : "default", accent: val("accent"), font: val("font"), density: val("density"),
    footer: (val("footer") || "").trim(), page_numbers: !!(root.querySelector("#" + prefix + "-pages") || {}).checked,
  };
  if (withContent) {
    Object.assign(out, { audience: val("audience"), length: val("length"), tone: val("tone"),
      date: (val("date") || "").trim(), presenter: (val("presenter") || "").trim() });
  }
  return out;
}

// 결과물 형식 select에 "발표자료(HTML)"를 넣고, 고르면 옵션 상자를 펼친다(처음 값 = 이 할 일에 저장한 옵션 → 회사 기본값).
function wireDeckOptions(selectId, taskId) {
  const sel = document.getElementById(selectId);
  if (!sel || sel.querySelector('option[value="deck"]')) return;
  const opt = document.createElement("option");
  opt.value = "deck";
  opt.textContent = "발표자료(HTML)";
  sel.appendChild(opt);
  const panel = document.createElement("div");
  panel.className = "deck-options";
  panel.id = selectId + "-deck";
  panel.hidden = true;
  sel.parentElement.appendChild(panel);
  let loaded = false;
  sel.addEventListener("change", async () => {
    panel.hidden = sel.value !== "deck";
    if (panel.hidden || loaded) return;
    try {
      const [cat, mine] = await Promise.all([_deckCatalog(), api("GET", "/api/tasks/" + taskId + "/deck-options")]);
      panel.innerHTML = _deckFormHtml(selectId + "-d", cat, mine.options, true) +
        (mine.saved ? '<p class="muted">이 할 일에 저장해 둔 옵션입니다.</p>' : "");
      loaded = true;
    } catch (e) {
      panel.innerHTML = '<p class="muted">' + esc(e.message) + "</p>";
    }
  });
}

// 실행 직전 — "발표자료"면 옵션을 할 일에 저장하고 서버에는 HTML로 보낸다. 다른 형식이면 그대로.
async function contentTypeForRun(selectId, taskId) {
  const sel = document.getElementById(selectId);
  if (!sel) return "text";
  if (sel.value !== "deck") return sel.value;
  const panel = document.getElementById(selectId + "-deck");
  if (panel && panel.querySelector(".deck-options-form")) {
    await api("PUT", "/api/tasks/" + taskId + "/deck-options", { options: _readDeckForm(panel, selectId + "-d", true) });
  } else {
    await api("PUT", "/api/tasks/" + taskId + "/deck-options", { options: {} });  // 상자를 열기 전에 눌렀으면 회사 기본값
  }
  return "html";
}

// ── 만든 발표자료: PowerPoint로 받기·테마 바꾸기(워크스페이스·최종 결과·갤러리·대화 어디서나) ──
// 2026-12-08 사용자 보고 "HTML 방식인데 PPT로 받기가 없음, 슬라이드 테마 등을 수정하는 기능이 보이지 않음" — 처음엔
// 워크스페이스 진행 이력 카드에만 있어 최종 결과 카드·갤러리·대화에서는 안 보였다. 버튼은 한 함수가 만들고, 누르는 것은
// 문서 전체에서 한 번 받는다(화면이 다시 그려져도 다시 배선할 필요 없음 — 대화 메시지 버튼과 같은 방식).
function _isDeckContent(content, contentType) {
  return contentType === "html" && /class\s*=\s*["'][^"']*\bhair-deck\b/.test(content || "");
}

function _currentLook(content) {
  const m = /<main\b[^>]*class\s*=\s*["'][^"']*\bhair-deck\b[^>]*>/i.exec(content || "");
  const tag = m ? m[0] : "";
  const attr = name => { const x = new RegExp("\\s" + name + "\\s*=\\s*[\"']([^\"']*)[\"']", "i").exec(tag); return x ? x[1] : null; };
  const footer = /--deck-footer:'([^']*)'/.exec(tag);
  return { theme: attr("data-theme") || "default", accent: attr("data-accent") || "auto", font: attr("data-font") || "auto",
    density: attr("data-density") || "normal",
    footer: footer ? footer[1] : "", page_numbers: attr("data-page-numbers") !== null };
}

/* o = { kind: "deliverable"|"message", id, conversationId, content, contentType, isDeck, look, canRetheme, withPptx, refresh }
   refresh: 바꾼 뒤 다시 그릴 곳 — "workspace:<할 일>:<영역 id>" · "conversation:<대화>" · "gallery" */
function deckActionsHtml(o) {
  const isDeck = o.isDeck !== undefined ? o.isDeck : _isDeckContent(o.content, o.contentType);
  if (!isDeck) return "";
  const target = o.kind + ":" + o.id + ":" + (o.conversationId || "");
  const look = o.look || (o.content ? _currentLook(o.content) : null);
  return (o.withPptx
    ? ' <button type="button" class="small" data-deck-pptx="' + escAttr(target) + '" title="슬라이드마다 한 장, 고른 테마 색·꼬리말·쪽 번호를 따라갑니다">PowerPoint로 받기</button>' : "") +
    (o.canRetheme
      ? ' <button type="button" class="small" data-deck-retheme="' + escAttr(target) + '" data-deck-refresh="' + escAttr(o.refresh || "") + '"' +
        (look ? ' data-deck-look="' + escAttr(JSON.stringify(look)) + '"' : "") + ' title="슬라이드 내용은 그대로, 겉모양만(AI 호출 없음)">테마 바꾸기</button>' : "");
}

function _deckRefresh(spec) {
  const [where, a, b] = String(spec || "").split(":");
  if (where === "workspace" && typeof renderCollabWorkspace === "function") return renderCollabWorkspace(Number(a), b || "mywork-detail");
  if (where === "conversation" && typeof _reloadConversationMessagesInPlace === "function") return _reloadConversationMessagesInPlace(Number(a));
  if (where === "gallery" && typeof selectTab === "function") return selectTab("gallery");
  return null;
}

function _openRestyleDialog(target, look, refresh) {
  const [kind, id, convId] = target.split(":");
  const url = kind === "message"
    ? "/api/conversations/" + convId + "/messages/" + id + "/restyle"
    : "/api/deliverables/" + id + "/restyle";
  return _deckCatalog().then(cat => new Promise(resolve => {
    const opener = document.activeElement;
    const overlay = document.createElement("div");
    overlay.className = "confirm-modal-overlay";
    overlay.innerHTML = '<div class="confirm-modal-box deck-restyle-box" role="dialog" aria-modal="true" aria-labelledby="deck-restyle-title">' +
      '<h3 id="deck-restyle-title" class="u-mt-0">테마 바꾸기</h3>' +
      '<p class="muted">슬라이드 내용은 그대로 두고 겉모양만 바꿉니다(AI를 부르지 않음). 바꾸기 전 모습은 이력에 남습니다.</p>' +
      _deckFormHtml("deck-restyle", cat, look || cat.defaults, false) +
      '<div class="confirm-modal-actions"><button type="button" class="small" data-restyle-cancel>취소</button>' +
      '<button type="button" class="small primary" data-restyle-ok>적용</button></div></div>';
    document.body.appendChild(overlay);
    const close = (result) => {
      overlay.remove();
      document.removeEventListener("keydown", onKey);
      if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus();
      resolve(result);
    };
    const onKey = ev => { if (ev.key === "Escape") close(null); };
    document.addEventListener("keydown", onKey);
    overlay.onclick = ev => { if (ev.target === overlay) close(null); };
    overlay.querySelector("[data-restyle-cancel]").onclick = () => close(null);
    overlay.querySelector("[data-restyle-ok]").onclick = async () => {
      const btn = overlay.querySelector("[data-restyle-ok]");
      btn.disabled = true;
      try {
        const updated = await api("POST", url, _readDeckForm(overlay, "deck-restyle", false));
        close(updated);
        showMsg("global-msg", "테마를 바꿨습니다.", "ok");
        _deckRefresh(refresh);
      } catch (e) {
        btn.disabled = false;
        showMsg("global-msg", e.message, "error");
      }
    };
    const first = overlay.querySelector('input[name="deck-restyle-theme"]:checked') || overlay.querySelector("input, select");
    if (first) first.focus();
  }));
}

document.addEventListener("click", ev => {
  const pptx = ev.target.closest && ev.target.closest("[data-deck-pptx]");
  if (pptx) {
    const [kind, id, convId] = pptx.dataset.deckPptx.split(":");
    // 첨부 파일 응답이라 화면은 그대로 남는다(대화 답변 Word로 받기와 같은 방식)
    window.location.href = kind === "message"
      ? "/api/conversations/" + convId + "/messages/" + id + "/export.pptx"
      : "/api/deliverables/" + id + "/export.pptx";
    return;
  }
  const retheme = ev.target.closest && ev.target.closest("[data-deck-retheme]");
  if (retheme) {
    let look = null;
    try { look = retheme.dataset.deckLook ? JSON.parse(retheme.dataset.deckLook) : null; } catch (_) { look = null; }
    _openRestyleDialog(retheme.dataset.deckRetheme, look, retheme.dataset.deckRefresh);
  }
});

// ── 회사 기본값(admin, 조직 정책) ──
async function renderDeckDefaultsForm(container) {
  if (!container) return;
  const cat = await _deckCatalog();
  container.innerHTML = '<form id="deck-defaults-form">' + _deckFormHtml("deck-def", cat, cat.org_defaults, true) +
    '<p><button class="primary small" type="submit">저장</button> <button class="small" type="button" id="deck-def-reset">기본값으로</button></p></form>';
  const save = async (options) => {
    try {
      const res = await api("PUT", "/api/org-policy/deck-defaults", { options });
      _deckCatalogCache = null;
      showMsg("global-msg", "발표자료 기본값을 저장했습니다.", "ok");
      return res;
    } catch (e) { showMsg("global-msg", e.message, "error"); return null; }
  };
  container.querySelector("#deck-defaults-form").addEventListener("submit", async ev => {
    ev.preventDefault();
    await save(_readDeckForm(container, "deck-def", true));
  });
  container.querySelector("#deck-def-reset").onclick = async () => {
    if (await save(null)) renderDeckDefaultsForm(container);
  };
}
