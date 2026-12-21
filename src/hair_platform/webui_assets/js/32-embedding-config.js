/* global api, esc, escAttr, helpBox, qs, refresh, showMsg */
/* exported renderEmbeddingConfig */
/* ---------- 임베딩 모델·RAG 검색 설정 ----------
   사용자 요청(2026-12-21, "모든 모델 설정을 한곳에서") — 원래 "지식 베이스" 탭 안에 있었으나(2026-10-26에
   VectorDB/GraphDB 관리와 함께 그리로 옮겨졌었음), 등록된 모델(모델 목록)·공통 모델(모델 추천·최적화)과
   떨어져 있어 "모델 설정이 여기저기 흩어져 있다"는 지적을 받았다. 코드는 그대로, "모델 설정"
   묶음(SUB_TABS, 01-knowledge-submissions.js)의 세 번째 탭으로 옮겼다 — 지식 베이스 탭에는 요약 한 줄 +
   바로가기만 남긴다(17-knowledge-base.js의 renderKnowledgeBase 참고). */

async function renderEmbeddingConfig(content) {
  const [embeddingConfig, ragSearchConfig] = await Promise.all([
    api("GET", "/api/embedding-config"),
    api("GET", "/api/rag-search-config"),
  ]);

  content.innerHTML =
    '<section class="card"><h2>임베딩 모델 설정(VectorDB 검색용)</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li>"내부지식검색" 스킬을 가진 에이전트가 과거 산출물을 검색할 때 쓰는 임베딩 provider/모델입니다 — 채팅용 모델과는 별개입니다.</li>' +
      '<li>서로 다른 모델로 만든 벡터는 비교하지 않으므로(의미 공간이 다름) 시스템 전체에 하나만 설정합니다. 바꾸면 그 이전에 다른 모델로 색인된 과거 산출물은 더 이상 검색되지 않습니다(다시 색인해야 함).</li>' +
      '<li>설정한 적이 없으면 자동판별(OPENAI_API_KEY가 있으면 openai, 없으면 로컬 ollama) 결과를 보여줍니다 — 아래 폼으로 저장하면 그걸 명시적으로 고정합니다.</li>' +
      '<li>provider를 고르면 그 provider가 실제로 보유한 임베딩 모델 목록을 자동으로 불러와 "모델 선택" 드롭다운에 채워줍니다(Ollama는 로컬 서버, OpenAI는 API 키로 조회 — 과금 없는 카탈로그 조회입니다). 드롭다운에서 고르면 아래 모델명 칸에 그대로 채워집니다 — 목록에 없는 이름이 필요하면 그 칸에 직접 입력해도 됩니다.</li>' +
      '</ul>'
    ) +
    '<p>' + (embeddingConfig.is_explicit ? '<b>설정됨</b>' : '<span class="muted">자동판별 중(아직 명시적으로 설정 안 함)</span>') +
    ' — provider: <b>' + esc(embeddingConfig.provider) + '</b>, 모델: <b>' + esc(embeddingConfig.model) + '</b></p>' +
    (/^bge-m3(:|$)/.test(embeddingConfig.model) ? "" :
      '<p>💡 <b>한국어 자료에는 bge-m3를 권장합니다</b>(로컬·무료). 서버 PC에서 <code>ollama pull bge-m3</code>로 받은 뒤, 아래에서 Ollama와 <b>bge-m3:latest</b>를 골라 저장하세요. ' +
      '<span class="muted">모델을 바꾸면 그전에 등록한 자료는 다시 등록해야 검색됩니다.</span></p>') +
    '<form class="inline" id="embedding-config-form">' +
    '<select id="ec-provider" aria-label="임베딩 제공자">' +
    '<option value="openai"' + (embeddingConfig.provider === "openai" ? " selected" : "") + '>OpenAI</option>' +
    '<option value="ollama"' + (embeddingConfig.provider === "ollama" ? " selected" : "") + '>Ollama(로컬)</option>' +
    '</select>' +
    '<select id="ec-model-pick" class="u-minw-220"><option value="">모델 목록 불러오는 중…</option></select>' +
    '<input id="ec-model" placeholder="모델명(예: bge-m3:latest)" value="' + escAttr(embeddingConfig.model) + '" style="flex:1;min-width:220px" required>' +
    '<button type="submit" class="small primary">저장</button>' +
    '<span id="ec-fetch-status" class="muted"></span>' +
    '</form>' +
    "</section>" +
    '<section class="card"><h2>지식 검색 설정</h2>' +
    helpBox(
      '<ul class="muted help-list">' +
      '<li><b>검색 결과 수</b>(기술 이름 top_k): 검색 1회당 가져올 결과 개수(기본 5개).</li>' +
      '<li><b>관련성 하한</b>(기술 이름 min_score): 0.0~1.0의 코사인 유사도 — 이보다 낮은 결과는 무관한 것으로 보고 제외합니다(기본 0.2). 너무 높이면 관련 있는 결과도 걸러질 수 있습니다.</li>' +
      '<li>대화·단일 에이전트 실행에서 "내부지식검색" 결과를 요청 앞에 자동으로 넣을 때는 한 단계를 더 거칩니다 — 코사인이 아주 높거나(0.9 이상) 요청과 단어가 실제로 겹치는 결과만 넣습니다(임베딩 모델에 따라 무관한 자료도 코사인이 높게 나와, 요청과 상관없는 지식이 매번 끼어드는 것을 막기 위함). 걸러져 남는 게 없으면 "관련 자료를 찾지 못했다"고 알립니다.</li>' +
      '</ul>'
    ) +
    '<p>' + (ragSearchConfig.is_explicit ? '<b>설정됨</b>' : '<span class="muted">기본값 사용 중(아직 명시적으로 설정 안 함)</span>') +
    ' — 검색 결과 수 <b>' + esc(ragSearchConfig.top_k) + '</b>개, 관련성 하한 <b>' + esc(ragSearchConfig.min_score) + '</b></p>' +
    '<form class="inline" id="rag-search-config-form">' +
    '<input id="rsc-top-k" type="number" min="1" step="1" placeholder="검색 결과 수" aria-label="검색 결과 수" value="' + escAttr(ragSearchConfig.top_k) + '" style="width:100px" required>' +
    '<input id="rsc-min-score" type="number" min="0" max="1" step="0.05" placeholder="관련성 하한(0~1)" aria-label="관련성 하한(0~1)" value="' + escAttr(ragSearchConfig.min_score) + '" class="u-px-120" required>' +
    '<button type="submit" class="small primary">저장</button>' +
    '</form>' +
    "</section>";

  document.getElementById("embedding-config-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("PUT", "/api/embedding-config", {
        provider: document.getElementById("ec-provider").value,
        model: document.getElementById("ec-model").value,
      });
      showMsg("global-msg", "임베딩 모델 설정을 저장했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });

  // provider를 고르는 순간(초기 렌더 포함) 그 provider가 실제로 보유한 모델을 조회해 "모델 선택"에 채운다.
  // 고르면 그 값을 실제 저장 대상인 #ec-model 입력란에 채워 넣고, 그 입력란은 계속 자유 텍스트로 고칠 수 있게
  // 둔다(조회 실패해도 수동 입력으로 저장 가능).
  async function _refreshEmbeddingModelCandidates() {
    const provider = document.getElementById("ec-provider").value;
    const statusEl = document.getElementById("ec-fetch-status");
    const pickEl = document.getElementById("ec-model-pick");
    const currentModel = document.getElementById("ec-model").value;
    pickEl.innerHTML = '<option value="">불러오는 중…</option>';
    statusEl.textContent = "";
    try {
      const resp = await api("GET", qs("/api/embedding-config/fetch", { provider }));
      if (!resp.models.length) {
        pickEl.innerHTML = '<option value="">(불러올 모델 없음 — 아래에 직접 입력)</option>';
        statusEl.textContent = "";
        return;
      }
      pickEl.innerHTML = '<option value="">모델 선택…(' + resp.models.length + '개)</option>' +
        resp.models.map(name =>
          '<option value="' + escAttr(name) + '"' + (name === currentModel ? " selected" : "") + '>' + esc(name) + '</option>'
        ).join("");
      statusEl.textContent = "";
    } catch (e) {
      pickEl.innerHTML = '<option value="">(목록을 못 불러옴 — 아래에 직접 입력)</option>';
      statusEl.textContent = e.message;
    }
  }
  document.getElementById("ec-provider").addEventListener("change", _refreshEmbeddingModelCandidates);
  document.getElementById("ec-model-pick").addEventListener("change", (ev) => {
    if (ev.target.value) document.getElementById("ec-model").value = ev.target.value;
  });
  _refreshEmbeddingModelCandidates();

  document.getElementById("rag-search-config-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("PUT", "/api/rag-search-config", {
        top_k: Number(document.getElementById("rsc-top-k").value),
        min_score: Number(document.getElementById("rsc-min-score").value),
      });
      showMsg("global-msg", "RAG 검색 설정을 저장했습니다.", "ok");
      refresh();
    } catch (e) { showMsg("global-msg", e.message, "error"); }
  });
}
