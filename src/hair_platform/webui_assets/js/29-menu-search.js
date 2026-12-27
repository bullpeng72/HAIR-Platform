/* global MANUAL_MARKDOWN, ME, TABS, _manualReveal, _openConversationFromNotification, api, currentTab, esc */
/* global openTaskWorkspace, openWorkPanel, renderTaskList, restoreFocusAfterDialog, selectTab */
/* exported MENU_HINTS, rememberRecentTab */
/* ---------- 메뉴 찾기·이 화면 도움말(2026-11-26, P2-12 — "화면 수가 많고 배우기 어려움") ----------
   탭이 31개라 "그 기능이 어느 메뉴에 있는지"를 이용 가이드에서 찾아야 했다. 사용자 결정: 기존 메뉴 배치는 그대로 두고
   (1) 메뉴 찾기 — Ctrl+K(⌘K)나 상단 "🔍 메뉴 찾기"로 이름·하는 일·낱말로 화면과 이용 가이드 절을 찾아 바로 이동,
   (2) 이 화면 도움말 — 상단 "❓ 도움말"이 지금 화면에 맞는 이용 가이드 절을 연다.
   화면별 낱말·설명·도움말 위치는 아래 MENU_HINTS 한 곳에 둔다(도움말 위치가 가이드에 실제로 있는지는
   test_phase137이 확인한다 — 가이드 제목을 바꾸면 여기도 고친다). */

// help: "#id"(가이드 큰 절의 id) 또는 "### 제목"에 들어 있는 글(앞부분 일치로 찾는다).
const MENU_HINTS = {
  conversations: { help: "#chat", desc: "사람·에이전트·팀과 대화하고 @멘션으로 일을 맡긴다", words: "채팅 멘션 질문 기본 AI 첨부 모델 설정 업무 요청으로 전환" },
  home: { help: "0단계 — 어디서 시작할지 모르겠다면", desc: "지금 내가 할 일(결재·사람 작업을 바로)과 AI에게 일 맡기기 추천", words: "시작 추천 마법사 맡기기 관리 점검 지금 내가 할 일 오늘 내 일 원하는 결과 첫날 점검표 결정하기 결과 적기" },
  inbox: { help: "알림·비용·결재", desc: "지금 내가 할 일·기다리는 중·알림 — 결재는 이 자리에서 결정", words: "알림 결과 확인 고쳐 주세요 새 업무 요청 실패 완료 낮은 점수 데스크톱 알림 멘션 결재 카드 내 차례 배지" },
  mywork: { help: "5단계 — 협업 워크스페이스에서 실행", desc: "내 할 일을 열어 에이전트·팀·파이프라인을 실행하고 결과물을 다룬다", words: "내 업무 맡은 일 제출하고 검토 요청 더 보기 할 일 실행 워크스페이스 파이프라인 실행 결과물 이어서 실행 처리하기 직접 작성 임시 팀 여러 에이전트 등록된 팀 언제 지금 한 줄 상태 막힘 발표자료 프레젠테이션 테마 슬라이드 꼬리말 쪽 번호 되돌리기 단계 골라 다시 진행 읽기 전용" },
  board: { help: "진행 한눈에 보기", desc: "할 일을 상태별 칸으로 본다", words: "칸반 상태 진행 현황" },
  gallery: { help: "7단계 — 결과물 활용", desc: "여러 할 일의 결과물을 모아 본다", words: "갤러리 결과물 산출물 미리보기 다운로드 내보내기 Word Excel PowerPoint 발표자료 테마 바꾸기" },
  briefs: { help: "2단계 — 담당 정하기", desc: "맡긴 일의 진행을 보고, 누구에게 맡길지 정한다", words: "브리프 내 요청 맡긴 일 업무 요청 담당 정하기 할 일 나누기 분해 배정 확인했습니다 고쳐 주세요 완료 진행 보기" },
  approvals: { help: "4단계 — 결재 처리", desc: "결재 판단 카드로 승인·반려(위험 낮음은 한꺼번에)", words: "승인 반려 결재 대기 판단 카드 반려 사유 한꺼번에 일괄 승인 위험 낮음 조건부 승인 결재 도우미 위험도 추천 이전 판 비교 위임 대결 대리 휴가 에스컬레이션 직접 고치기 되돌아갈 단계 앞 단계로" },
  performance: { help: "현황 화면", desc: "사람·에이전트 성과와 품질 점검 추이(현황 → 사람·자원)", words: "성과 점수 리뷰 평가 사람·자원" },
  search: { help: "3단계 — 사람·에이전트·팀·파이프라인 붙이기", desc: "스킬·역할로 사람과 에이전트를 찾는다", words: "인력 찾기 스킬 검색 Agent 목록" },
  orgchart: { help: "현황 화면", desc: "부서마다 누가 있고 어떤 AI 에이전트가 있는지", words: "조직도 조직 부서 부서장 팀 구성 매니저 내 상사 직급" },
  assignmentmap: { help: "현황 화면", desc: "지금 누가 어떤 일을 맡고 있는지(확정된 배정)", words: "업무 배정 현황 맡은 일 배정 확정" },
  manual: { help: "#toc", desc: "이용 가이드 전체", words: "도움말 사용법 설명서 매뉴얼 가이드" },
  integrations: { help: "사람이 누르지 않아도 돌게 하기", desc: "API 키·정기 실행·이벤트 트리거·외부 입력 트리거·외부 알림·결재 후 실행 동작·저장소·사내 DB·메일·캘린더 연결", words: "API 키 정기 실행 스케줄 트리거 웹훅 Slack Teams 메일 알림 SMTP 저장소 Git 사내 DB 메일 수신함 캘린더 연동 외부 입력 인바운드 메일 도착 티켓 일정 실행 동작 메일 보내기 회신 승인하고 실행" },
  dashboard: { help: "현황 화면", desc: "팀 현황 모니터링(현황 → 일 흐름)", words: "현황 모니터링 진행률 일 흐름" },
  controltower: { help: "현황 화면", desc: "지금 동작 중인 작업·토큰 소모량·부서별 AI 활용·드리프트·보안 신호를 한 화면에(현황 → 관제)",
    words: "관제 모니터링 통합 대시보드 실시간 토큰 소모량 부서별 활용 운영 품질 드리프트 보안 이슈 리스크 작업 현황" },
  opsreview: { help: "운영 리뷰", desc: "경영 화면(단계 전환 지표·6개 축·감독 부하·월간 포트폴리오)과 분기 운영 리뷰", words: "경영 분기 리뷰 포트폴리오 재인증 퇴역 감독 부하 운영 점검" },
  goals: { help: "목표별 성과", desc: "회사 목표마다 이은 업무 요청·파이프라인의 아낀 시간·비용·순가치", words: "목표 OKR 성과 가치 ROI 전략 경영 KPI" },
  aiadoption: { help: "AI 활용 현황", desc: "부서별로 얼마나 AI와 일하는지·아직 시작 안 한 부서·AI가 맡은 작업량·AI 비용", words: "채택 도입 활용률 부서 전사 경영 현황 확산 가치 절감 ROI 대시보드 사용률 활동 AI 가치" },
  processmetrics: { help: "프로세스 성과", desc: "파이프라인별 완료까지 걸린 시간·한 번에 완료·자동 처리율·병목 단계", words: "일 흐름 리드타임 소요 시간 병목 재작업 자동화 효과 절감 기준 시간 KPI 성과 측정 흐름 배운 점 개선 제안 학습 반려 사유 변경 기록 되돌리기 전후 비교 비교 실행 A/B 테스트 나눠 돌리기 변경안 채택 업무 안내서 가이드" },
  cost: { help: "AI 사용 한도", desc: "AI 사용량과 비용, 사용 한도(현황 → AI 가치)", words: "비용 토큰 사용량 예산 한도 단가 AI 가치" },
  fairness: { help: "현황 화면", desc: "배정이 한쪽으로 쏠리지 않았는지(현황 → 사람·자원)", words: "공정성 쏠림 배정 분포 사람·자원" },
  audit: { help: "현황 화면", desc: "누가 무엇을 했는지 기록(조회·변경·실행)", words: "감사 로그 기록 이력 조회 기록" },
  match: { help: "3단계 — 사람·에이전트·팀·파이프라인 붙이기", desc: "아직 담당이 없는 업무에 사람·에이전트·파이프라인·팀을 배정", words: "담당 정하기 맡기기 배정 매칭 추천 리소스 담당 없는 업무" },
  jobs: { help: "단일 에이전트 만들기", desc: "새 AI 에이전트를 만들고 온보딩 승인을 받는다", words: "Agent 생성 만들기 역할 온보딩" },
  agentpool: { help: "AI 에이전트 관리", desc: "AI 에이전트의 스킬·도구·모델·파인튜닝 관리", words: "Agent 관리 스킬 도구 모델 파인튜닝 추론 모드 최적화 추천 비활성" },
  agentapprovals: { help: "에이전트 승인 대기", desc: "새 에이전트의 온보딩과 도구·MCP 추가 요청을 승인한다", words: "온보딩 승인 대기 변경 확인 도구 MCP 요청" },
  agentowners: { help: "에이전트의 책임자와 자율 등급", desc: "에이전트마다 책임자·소속 부서·자율 등급을 정한다", words: "책임자 소속 부서 자율 등급 초안만 검토 후 사용 자동 실행 담당" },
  agentoptimize: { help: "기본 모델·보조 작업 모델·백업 모델", desc: "등록된 모델을 에이전트별·플랫폼 공통 쓰임새에 배정한다", words: "LLM 설정 모델 배정 일괄 변경 공통 기본 보조 작업 모델 백업 모델 장애 대비 임베딩" },
  resourceinsights: { help: "자원 분석", desc: "역할별 사람 vs AI 비교·채워지지 않은 수요·스킬 수요와 공급·팀 부하와 겹침·업무 분배 공정성", words: "사람 AI 비교 에이전트 우선 스킬 갭 부족 공급 채용 교육 팀 겹침 분배 공정성 지니 집중 매칭 실패" },
  resourceplanning: { help: "자원 운용", desc: "사람별 앞으로 4주 활용도·기한 지남·임박·인원 부족·역할별 수요와 공급", words: "사람·자원 활용도 가동률 업무량 일정 기한 마감 지연 인원 부족 수요 공급 여유 인력 벤치 히트맵 계획" },
  orgunits: { help: "조직과 직급", desc: "부서 만들기·통합, 부서장(상사) 정하기", words: "조직 부서 부서장 상사 결재선 조직 개편 통합 폐지 인사" },
  personnelorders: { help: "인사 발령", desc: "부서 이동·승진·휴직·퇴사 발령을 내고 기록을 본다", words: "인사 발령 부서 이동 전보 승진 겸직 휴직 퇴사 퇴직 부서장 예약 정정" },
  joblevels: { help: "조직과 직급", desc: "직급(사원·대리…)과 직책(팀장…) 정하기", words: "직급 직책 승진 사원 대리 과장 팀장 본부장 인사" },
  humanpool: { help: "사람 인력 관리", desc: "사람 등록·부서·직급·상사와 스킬·업무량·부재 관리", words: "사람 직원 인력 등록 스킬 업무 한도 용량 부하 부재 휴가 출장 가용 업무량 과부하" },
  poolregistry: { help: "Skill 관리", desc: "도구·스킬 등록과 지침 관리, MCP 도구", words: "도구 스킬 MCP 지침 등록 Tool Skill" },
  teams: { help: "방법 A — 팀(Team) 등록", desc: "사람·에이전트로 팀을 만들고 매니저·실행 방식을 정한다", words: "팀 구성 매니저 위임 초기화 시 보호" },
  pipelines: { help: "새 파이프라인 만들기", desc: "단계별 파이프라인 템플릿을 만들고 고친다", words: "파이프라인 단계 템플릿 Gate 판정 되돌림 승인 단계 초안 업무 설명 자동 설계 AI 설계" },
  modelregistry: { help: "모델 등록", desc: "모델 등록·단가·성능 테스트·실제 사용량", words: "모델 등록 배정 Ollama 단가 성능 테스트 사용량" },
  embeddingconfig: { help: "임베딩·RAG 설정", desc: "지식 검색에 쓰는 임베딩 모델과 RAG 검색 결과 수·관련성 하한을 정한다", words: "임베딩 벡터 RAG 검색 top_k min_score 관련성 하한 bge-m3 지식 검색" },
  knowledgebase: { help: "지식 베이스 운영", desc: "지식 베이스 자료 등록·검색·공개 범위", words: "지식 문서 RAG 벡터 검색 공개 범위 업로드 온톨로지 지식 그래프 개념 관계 지표 분포 통계 티어 반복률 인용 정확도" },
  crew: { help: "방법 B — 임시 팀 실행", desc: "등록 없이 에이전트를 즉석으로 묶어 실행", words: "Crew 즉석 협업 조합" },
  admin: { help: "사용자·보안 관리", desc: "사용자 계정·유형·조직 정책(AI에게 맡길 때 결재 포함)·기본 구성 점검", words: "AI 배정 결재 사용자 계정 권한 역할 비밀번호 조직 정책 사번 결과물 언어 기본 구성 점검 AI 배정 결재 결과물 결재 한 번 발표자료 기본값 테마" },
  systemstatus: { help: "시스템 상태", desc: "서버·DB·디스크·작업 큐·AI 모델 연결 상태와 사용 경험 지표를 한 화면에", words: "시스템 상태 서버 DB 디스크 용량 작업 큐 Ollama 연결 헬스 health 장애 점검 사용 경험 지표 화면 사용 재작업률 결재 대기 첫 결과" },
  evalconfig: { help: "평가 기준 설정", desc: "Gate별 통과 기준·응답 시간 SLA·평가 프로필·LLM 채점·사람 판정과 비교", words: "평가 기준 Gate 통과 기준 SLA 임계 프로필 LLM 채점 judge 보정 결재 비교" },
};

const _CHOSUNG = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ";
function _chosung(text) {
  let out = "";
  for (const ch of text) {
    const c = ch.charCodeAt(0) - 0xAC00;
    out += c >= 0 && c < 11172 ? _CHOSUNG[Math.floor(c / 588)] : ch;
  }
  return out;
}
function _norm(s) { return String(s || "").toLowerCase().replace(/\s+/g, ""); }

function _visibleTabs() {
  if (!ME) return [];
  return TABS.filter(t => t.roles.includes(ME.role));
}

// 이용 가이드의 절 제목(## id·###)도 찾기 대상 — "삭제가 안 될 때", "환경변수"처럼 문제 이름으로 찾을 수 있게.
function _guideEntries() {
  const out = [];
  for (const line of MANUAL_MARKDOWN.split("\n")) {
    const h2 = line.match(/^<h2 id="([^"]+)">(.+)<\/h2>/);
    if (h2 && h2[1] !== "toc") out.push({ kind: "guide", title: h2[2], target: "#" + h2[1] });
    const h3 = line.match(/^### (.+)/);
    if (h3) out.push({ kind: "guide", title: h3[1].replace(/`/g, ""), target: h3[1] });
  }
  return out;
}

// 최근 본 화면(2026-11-30, 사용성 Phase H — admin 화면이 35개라 자주 가는 곳을 매번 메뉴에서 찾았다). 사람마다·이 브라우저에만
// 남는 편의 기능이라 서버에 두지 않는다(저장소를 못 쓰는 창에서는 이번 접속 동안만).
const _RECENT_MAX = 5;
let _recentTabsMem = [];
function _recentKey() { return "hair_recent_tabs_" + (ME ? ME.id : "anon"); }
function recentTabs() {
  let list = _recentTabsMem;
  try { const raw = localStorage.getItem(_recentKey()); if (raw) list = JSON.parse(raw); } catch (e) { /* 저장소를 못 쓰면 메모리 */ }
  const visible = new Set(_visibleTabs().map(t => t.id));
  return (Array.isArray(list) ? list : []).filter(id => visible.has(id)).slice(0, _RECENT_MAX);
}
function rememberRecentTab(id) {
  if (!id || id === "manual") return;
  const list = [id].concat(recentTabs().filter(x => x !== id)).slice(0, _RECENT_MAX);
  _recentTabsMem = list;
  try { localStorage.setItem(_recentKey(), JSON.stringify(list)); } catch (e) { /* 메모리에만 */ }
}

function _menuSearchResults(query) {
  const q = _norm(query);
  const qc = /^[ㄱ-ㅎ]+$/.test(q) ? q : null;  // 초성만 입력
  const scored = [];
  for (const t of _visibleTabs()) {
    const h = MENU_HINTS[t.id] || {};
    const label = _norm(t.label);
    let score = 0;
    if (!q) score = 1;
    else if (label.startsWith(q)) score = 100;
    else if (label.includes(q)) score = 80;
    else if (qc && _chosung(label).includes(qc)) score = 70;
    else if (_norm(h.words).includes(q)) score = 50;
    else if (_norm(h.desc).includes(q)) score = 40;
    if (score) scored.push({ score, kind: "tab", id: t.id, title: t.label, desc: h.desc || "" });
  }
  if (!q) {  // 빈 칸이면 최근 본 화면이 맨 위(지금 화면은 빼고)
    recentTabs().filter(id => id !== currentTab).forEach((id, i) => {
      const hit = scored.find(x => x.kind === "tab" && x.id === id);
      if (hit) { hit.score = 200 - i; hit.recent = true; }
    });
  }
  // 진행 중인 작업(2026-12-06) — 화면이 아니라 머리글 "⏳ 작업" 창이라 메뉴에 없어, 이름으로 찾아 열 수 있게 한다.
  if (q && ["작업", "진행", "대기", "큐", "queue", "ollama", "올라마", "중단", "모델호출", "ㅈㅇ"].some(w => _norm(w).includes(q) || q.includes(_norm(w)))) {
    scored.push({ score: 90, kind: "work", kindLabel: "작업", title: "진행 중인 작업", desc: "작업 큐·AI 모델 호출(Ollama 등)의 생성 중·대기 차례를 보고 중단" });
  }
  if (q) {
    for (const g of _guideEntries()) {
      const title = _norm(g.title);
      let score = 0;
      if (title.includes(q)) score = 30;
      else if (qc && _chosung(title).includes(qc)) score = 20;
      if (score) scored.push({ score, kind: "guide", target: g.target, title: g.title, desc: "이용 가이드" });
    }
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, 12);
}

// 이용 가이드를 열고 해당 절로 스크롤한다. target: "#id" 또는 "### 제목"의 앞부분 글.
async function openManualAt(target) {
  await selectTab("manual");
  const root = document.querySelector("#content .manual-content");
  if (!root || !target) return;
  let el = null;
  if (target.startsWith("#")) el = root.querySelector(target);
  else {
    const want = _norm(target.replace(/`/g, ""));
    el = [...root.querySelectorAll("h2, h3")].find(h => _norm(h.textContent).startsWith(want)) ||
      [...root.querySelectorAll("h2, h3")].find(h => _norm(h.textContent).includes(want));
  }
  if (!el) return;
  _manualReveal(el);  // 절 하나씩 보기에서도 그 절을 열고 간다(2026-11-27)
}

function openHelpForCurrentScreen() {
  const h = MENU_HINTS[currentTab];
  openManualAt(h && h.help ? h.help : "#menu");
}

// 내용으로 찾기(2026-11-30) — 두 글자 이상이면 대화·업무 요청·결과물에서도 찾는다(/api/find — 각 목록과 같은 권한).
// 글자를 칠 때마다 부르지 않고 잠깐 멈췄을 때 한 번(250ms), 같은 글자는 다시 부르지 않는다.
let _findCache = { q: "", data: null };
let _findTimer = null;
const _FIND_KINDS = { conversations: ["conv", "대화"], briefs: ["brief", "업무 요청"], deliverables: ["deliv", "결과물"] };
function _contentResults(query) {
  const q = (query || "").trim();
  if (q.length < 2 || _findCache.q !== q || !_findCache.data) return [];
  const out = [];
  for (const [key, [kind, label]] of Object.entries(_FIND_KINDS)) {
    (_findCache.data[key] || []).forEach(x => out.push({ kind, kindLabel: label, id: x.id, taskId: x.task_id, title: x.title, desc: x.snippet }));
  }
  return out;
}
function _scheduleFind(query) {
  const q = (query || "").trim();
  clearTimeout(_findTimer);
  if (q.length < 2 || _findCache.q === q) return;
  _findTimer = setTimeout(async () => {
    try {
      const data = await api("GET", "/api/find?q=" + encodeURIComponent(q));
      _findCache = { q, data };
      const input = document.getElementById("menu-search-input");
      if (input && input.value.trim() === q) _renderMenuSearch();
    } catch (e) { /* 찾기 실패는 화면 찾기에 영향 없음 */ }
  }, 250);
}

let _menuSearchIndex = 0;
function _renderMenuSearch() {
  const box = document.getElementById("menu-search-results");
  const input = document.getElementById("menu-search-input");
  if (!box || !input) return;
  const results = _menuSearchResults(input.value).concat(_contentResults(input.value));
  _scheduleFind(input.value);
  if (_menuSearchIndex >= results.length) _menuSearchIndex = Math.max(0, results.length - 1);
  box.innerHTML = results.length
    ? results.map((r, i) =>
      '<li class="' + (i === _menuSearchIndex ? "active" : "") + '" data-i="' + i + '" id="menu-search-opt-' + i + '" role="option" aria-selected="' + (i === _menuSearchIndex) + '">' +
      '<span class="menu-search-kind' + (r.recent ? " recent" : r.kindLabel ? " content" : "") + '">' + (r.recent ? "최근" : r.kindLabel || (r.kind === "tab" ? "화면" : "가이드")) + "</span>" +
      "<b>" + esc(r.title) + "</b>" + (r.desc ? ' <span class="muted">' + esc(r.desc) + "</span>" : "") + "</li>"
    ).join("")
    : '<li class="muted" role="option" aria-disabled="true">찾는 화면이 없습니다 — 다른 낱말(예: 비용, API 키, 결재, 환경변수)로 찾아보세요.' +
      (input.value.trim().length >= 2 ? " 대화·업무 요청·결과물의 내용도 함께 찾습니다." : "") + "</li>";
  box._results = results;
  // 화면 읽기 프로그램에 지금 고른 결과를 알린다(2026-11-30, 접근성 — 콤보박스 패턴: 초점은 입력칸, 고른 항목은 aria-activedescendant)
  input.setAttribute("aria-expanded", String(results.length > 0));
  if (results.length) input.setAttribute("aria-activedescendant", "menu-search-opt-" + _menuSearchIndex);
  else input.removeAttribute("aria-activedescendant");
  box.querySelectorAll("li[data-i]").forEach(li => li.addEventListener("click", () => _chooseMenuSearch(Number(li.dataset.i))));
}

function _chooseMenuSearch(i) {
  const box = document.getElementById("menu-search-results");
  const r = box && box._results ? box._results[i] : null;
  if (!r) return;
  closeMenuSearch();
  // 메뉴에서 못 찾아 검색으로 간 화면(2026-12-18, 개선 효과 기록) — 검색어는 남기지 않고 간 화면만, 합계로
  if (r.kind === "tab") api("POST", "/api/ux/event", { kind: "menu_search", key: r.id }).catch(() => {});
  if (r.kind === "tab") selectTab(r.id);
  else if (r.kind === "work") openWorkPanel();
  else if (r.kind === "conv") _openConversationFromNotification(r.id);
  else if (r.kind === "brief") selectTab("briefs").then(ok => { if (ok !== false && currentTab === "briefs") renderTaskList(r.id); });
  else if (r.kind === "deliv") openTaskWorkspace(r.taskId);
  else openManualAt(r.target);
}

function openMenuSearch() {
  if (!ME) return;
  let overlay = document.getElementById("menu-search");
  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "menu-search";
    overlay.innerHTML =
      '<div class="menu-search-panel" role="dialog" aria-label="메뉴 찾기">' +
      '<input id="menu-search-input" type="search" placeholder="화면·하는 일, 또는 대화·업무 요청·결과물 속 낱말(예: 비용, 결재, 회의록)" aria-label="메뉴와 내용 찾기" autocomplete="off" role="combobox" aria-autocomplete="list" aria-controls="menu-search-results" aria-expanded="false">' +
      '<ul id="menu-search-results" role="listbox" aria-label="찾은 결과"></ul>' +
      '<p class="muted menu-search-tip">↑↓로 고르고 Enter · Esc로 닫기 · 초성(예: ㅂㅇ)으로도 찾습니다</p></div>';
    document.body.appendChild(overlay);
    overlay.addEventListener("click", ev => { if (ev.target === overlay) closeMenuSearch(); });
    const input = overlay.querySelector("#menu-search-input");
    input.addEventListener("input", () => { _menuSearchIndex = 0; _renderMenuSearch(); });
    input.addEventListener("keydown", ev => {
      const box = document.getElementById("menu-search-results");
      const n = box && box._results ? box._results.length : 0;
      if (ev.key === "ArrowDown") { ev.preventDefault(); _menuSearchIndex = n ? (_menuSearchIndex + 1) % n : 0; _renderMenuSearch(); }
      else if (ev.key === "ArrowUp") { ev.preventDefault(); _menuSearchIndex = n ? (_menuSearchIndex - 1 + n) % n : 0; _renderMenuSearch(); }
      else if (ev.key === "Enter") { ev.preventDefault(); _chooseMenuSearch(_menuSearchIndex); }
      else if (ev.key === "Escape") { ev.preventDefault(); closeMenuSearch(); }
    });
  }
  overlay.hidden = false;
  _menuSearchIndex = 0;
  const input = document.getElementById("menu-search-input");
  input.value = "";
  _renderMenuSearch();
  input.focus();
}

function closeMenuSearch() {
  const overlay = document.getElementById("menu-search");
  if (overlay && !overlay.hidden) {
    overlay.hidden = true;
    restoreFocusAfterDialog();  // 닫으면 연 자리로(2026-12-01, 접근성 6차)
  }
}

document.addEventListener("keydown", ev => {
  if ((ev.ctrlKey || ev.metaKey) && (ev.key === "k" || ev.key === "K")) {
    if (!ME) return;
    ev.preventDefault();
    const overlay = document.getElementById("menu-search");
    if (overlay && !overlay.hidden) closeMenuSearch(); else openMenuSearch();
  }
});
document.getElementById("menu-search-btn").addEventListener("click", openMenuSearch);
document.getElementById("screen-help-btn").addEventListener("click", openHelpForCurrentScreen);
