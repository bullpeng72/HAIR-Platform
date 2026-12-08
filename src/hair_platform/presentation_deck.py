"""HAIR 덱 — HTML 발표자료 디자인 시스템 + "프레젠테이션작성" 스킬.

사용자 요청(2026-11-20, "프레젠테이션작성 skill을 새로 추가해줘, 참조의
내용을 분석해 품질 높은 HTML 방식의 발표자료 생성이 가능하도록 skill 개발").

설계 판단 — 왜 프롬프트만이 아니라 "플랫폼 내장 디자인 시스템"인가:
실측(2026-11-19, AGT-REF-012 "프레젠테이션 자료 작성자")으로 48,929자짜리
HTML 산출물의 대부분이 모델이 매번 새로 쓴 CSS였다 — 로컬 모델에서 생성에
수 분이 걸렸고(2026-11-13 응답 잘림 보고), 배경색·글자색 대비 버그
(2026-11-16 보고)도 그 CSS에서 났다. 그래서 디자인은 이 모듈이 한 번
정의하고, 모델은 정해진 클래스로 **슬라이드 마크업만** 쓴다.
`finalize()`가 저장 시점에 CSS를 문서 안에 인라인으로 넣어, 외부 리소스
없이 혼자 열리는(오프라인·다운로드·인쇄) 완전한 HTML 문서로 만든다.

참조(라이선스 고지 — 아이디어·규칙·토큰 값을 각색해 사용):
- korean-report-skills (Apache-2.0, https://github.com/JangHyun-bin/korean-report-skills)
  — 단일 강조색 토큰, 타일(표면) 교차 규칙, 테두리 기반 콜아웃, 세로선·
  줄무늬 없는 표, 상태 배지, 한국어 보고 문체(평서체·의인화/과장/번역투 금지).
- build-html-ppt (MIT, https://github.com/mclub4/build-html-ppt) — 슬라이드당
  주장 1개, "작업 기록이 아니라 근거의 의미"를 말하는 제목, 구성 유형(composition
  family) 교차, 청중 의사결정 순서, 1280×720 기준 캔버스와 최소 글자 크기,
  설계된 결말. (그 저장소의 한국어 문장 규칙은 epoko77-ai/im-not-ai에서 각색.)
"""

from __future__ import annotations

import html as html_lib
import json
import re
import sqlite3
from typing import overload

SKILL_NAME = "프레젠테이션작성"

# ---------------------------------------------------------------------------
# 디자인 시스템 CSS
# ---------------------------------------------------------------------------
# 단위: `--px`는 "1280×720 논리 캔버스의 1px" — 슬라이드가 어떤 크기로
# 그려지든(목록 보기 카드 / 전체화면 슬라이드쇼) 같은 비율로 축소·확대된다
# (build-html-ppt의 "고정 1280×720 무대를 균일하게 스케일" 원칙을 JS 없이
# CSS 컨테이너 단위로 구현). `--px`는 자식 요소에서 계산되므로 `.slide` 자신의
# 패딩은 %(너비 기준)로 둔다.
DECK_CSS = ("""
.hair-deck{--accent:#0066cc;--accent-soft:rgba(0,102,204,.08);--on-accent:#fff;
 --ink:#1d1d1f;--ink-2:#3a3a3c;--ink-3:#6e6e73;--surface:#fff;--surface-2:#f5f5f7;
 --rule:#e0e0e3;--mark:#fbeaa0;--mark-ink:#1d1d1f;
 --font:'Pretendard','Pretendard Variable','Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',sans-serif;
 --mono:'SF Mono',ui-monospace,Menlo,Consolas,monospace;
 font-family:var(--font);color:var(--ink);background:#e8e8ec;padding:24px 0;margin:0;
 -webkit-font-smoothing:antialiased;word-break:keep-all;overflow-wrap:break-word}
.hair-deck[data-accent=teal]{--accent:#0b7a75;--accent-soft:rgba(11,122,117,.08)}
.hair-deck[data-accent=indigo]{--accent:#4338ca;--accent-soft:rgba(67,56,202,.08)}
.hair-deck[data-accent=orange]{--accent:#c2410c;--accent-soft:rgba(194,65,12,.08)}
.hair-deck[data-accent=green]{--accent:#15803d;--accent-soft:rgba(21,128,61,.08)}
html,body{margin:0;padding:0;background:#e8e8ec}
.hair-deck *{box-sizing:border-box}
.hair-deck .slide{position:relative;width:min(1280px,calc(100vw - 32px));aspect-ratio:16/9;
 margin:0 auto 24px;container-type:size;overflow:hidden;display:flex;flex-direction:column;
 justify-content:safe center;padding:4.8% 6.25%;background:var(--surface);color:var(--ink);
 border:1px solid var(--rule);--px:min(calc(100cqw / 1120),calc(100cqh / 597))}
/* 컨테이너 단위는 패딩을 뺀 내용 영역 기준이다 — 1280×720에서 내용 영역은
   1120×597(패딩 6.25%·4.8%, 둘 다 너비 기준)이므로 그 값으로 나눠야 1:1이 된다.
   모델이 부품 클래스(cols·metrics…)를 section 자체에 붙여도 슬라이드는
   세로 흐름을 유지한다(실측: "slide cols c3"가 슬라이드 전체를 격자로 만들었다). */
.hair-deck section.slide{display:flex;grid-template-columns:none}
/* 표면 — 인접 슬라이드는 같은 표면을 쓰지 않는다. dark는 핵심 2~3장에만 */
.hair-deck .slide.parch{--surface:#f5f5f7;--surface-2:#fff}
.hair-deck .slide.dark,.hair-deck .slide.black{--ink:#fff;--ink-2:#d6d6da;--ink-3:#9a9aa0;
 --rule:#3a3a3e;--surface-2:rgba(255,255,255,.08);--accent:#4da3ff;--accent-soft:rgba(77,163,255,.14)}
.hair-deck[data-accent=teal] .slide.dark,.hair-deck[data-accent=teal] .slide.black{--accent:#3fc1b9}
.hair-deck[data-accent=indigo] .slide.dark,.hair-deck[data-accent=indigo] .slide.black{--accent:#8b8cf8}
.hair-deck[data-accent=orange] .slide.dark,.hair-deck[data-accent=orange] .slide.black{--accent:#fb923c}
.hair-deck[data-accent=green] .slide.dark,.hair-deck[data-accent=green] .slide.black{--accent:#4ade80}
.hair-deck .slide.dark{--surface:#26262a}
.hair-deck .slide.black{--surface:#0b0b0d}
/* 흐름 — 첫 요소 외에는 위 간격을 준다. 출처 줄은 맨 아래로 */
.hair-deck .slide>*{margin:0}
.hair-deck .slide>*+*{margin-top:calc(var(--px)*22)}
.hair-deck .slide>.src{margin-top:auto;padding-top:calc(var(--px)*14)}
.hair-deck .slide:has(>.src)>:first-child{margin-top:auto}
/* 타이포 — 본문 최소 16px(1280 기준) */
.hair-deck .eyebrow{font-size:calc(var(--px)*16);font-weight:600;letter-spacing:.06em;color:var(--accent)}
.hair-deck .eyebrow+h1,.hair-deck .eyebrow+h2{margin-top:calc(var(--px)*10)}
.hair-deck h1,.hair-deck h2,.hair-deck h3{font-weight:700;color:var(--head,var(--ink));font-family:var(--font-head,inherit);text-wrap:balance}
.hair-deck h1.hero{font-size:calc(var(--px)*60);line-height:1.18;letter-spacing:-.025em;max-width:92%}
.hair-deck h2{font-size:calc(var(--px)*40);line-height:1.25;letter-spacing:-.02em;max-width:90%}
.hair-deck h3{font-size:calc(var(--px)*22);line-height:1.35;letter-spacing:-.01em}
.hair-deck .sub{font-size:calc(var(--px)*22);line-height:1.5;color:var(--ink-2);max-width:85%}
.hair-deck p,.hair-deck li,.hair-deck td,.hair-deck th{font-size:calc(var(--px)*20);line-height:1.55;color:var(--ink-2)}
.hair-deck small,.hair-deck .muted{font-size:calc(var(--px)*16);color:var(--ink-3)}
.hair-deck strong,.hair-deck b{font-weight:700;color:var(--ink)}
.hair-deck mark{background:var(--mark);color:var(--mark-ink);padding:0 .15em;border-radius:3px}
.hair-deck code{font-family:var(--mono);font-size:.9em;background:var(--surface-2);padding:.05em .3em;border-radius:4px}
.hair-deck .src{font-size:calc(var(--px)*14);line-height:1.4;color:var(--ink-3)}
/* 표지 · 결말 */
.hair-deck .slide.cover .rule{width:calc(var(--px)*64);height:1px;background:var(--ink-3)}
.hair-deck .meta{font-size:calc(var(--px)*18);line-height:1.6;color:var(--ink-3)}
.hair-deck .slide.statement h2{font-size:calc(var(--px)*54);line-height:1.22;max-width:88%}
.hair-deck .chapter-no{font-size:calc(var(--px)*96);font-weight:700;line-height:1;color:var(--accent)}
/* 목록 — 강조색 사각 표식, 항목당 2줄 이내 권장 */
.hair-deck ul.points{list-style:none;padding:0}
.hair-deck ul.points li{position:relative;padding-left:calc(var(--px)*26)}
.hair-deck ul.points li+li{margin-top:calc(var(--px)*12)}
.hair-deck ul.points li::before{content:"";position:absolute;left:0;top:.62em;
 width:calc(var(--px)*9);height:calc(var(--px)*9);background:var(--accent);border-radius:2px}
.hair-deck ol.points{padding-left:1.2em}
.hair-deck ol.points li+li{margin-top:calc(var(--px)*10)}
/* 단 나누기 — split은 좁은 주장 단 + 넓은 근거 단 */
.hair-deck .cols{display:grid;grid-template-columns:1fr 1fr;gap:calc(var(--px)*48);align-items:start}
.hair-deck .cols.c3{grid-template-columns:repeat(3,1fr);gap:calc(var(--px)*32)}
.hair-deck .cols.split{grid-template-columns:5fr 7fr}
.hair-deck .cols>*>*+*{margin-top:calc(var(--px)*12)}
/* 지표 카드 — 2~4개. 측정 안 된 값은 .gap(점선)으로 같은 무게로 보인다 */
.hair-deck .metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(0,1fr));gap:calc(var(--px)*24)}
.hair-deck .metric{border:1px solid var(--rule);border-radius:calc(var(--px)*16);padding:calc(var(--px)*26)}
.hair-deck .metric .mlabel{font-size:calc(var(--px)*16);color:var(--ink-3)}
.hair-deck .metric .mval{font-size:calc(var(--px)*52);font-weight:700;line-height:1.05;
 letter-spacing:-.02em;color:var(--ink);margin-top:calc(var(--px)*8)}
.hair-deck .metric .mval small{font-size:.42em;color:var(--ink-3);font-weight:600}
.hair-deck .metric .mnote{font-size:calc(var(--px)*15);color:var(--ink-3);margin-top:calc(var(--px)*8)}
.hair-deck .metric.key{border-color:var(--accent);background:var(--accent-soft)}
.hair-deck .metric.gap{border-style:dashed;background:var(--surface-2)}
.hair-deck .metric.gap .mval{color:var(--ink-3)}
.hair-deck .big .num{font-size:calc(var(--px)*120);font-weight:700;line-height:1;color:var(--accent);letter-spacing:-.03em}
.hair-deck .big .label{font-size:calc(var(--px)*24);color:var(--ink-2);margin-top:calc(var(--px)*12)}
/* 표 — 세로선·줄무늬 없음. 헤더 아래 굵은 선, 행 사이 가는 선 */
.hair-deck table{width:100%;border-collapse:collapse}
.hair-deck th{text-align:left;font-size:calc(var(--px)*15);font-weight:600;color:var(--ink-3);
 border-bottom:1.5px solid var(--ink);padding:calc(var(--px)*8) calc(var(--px)*12) calc(var(--px)*8) 0}
.hair-deck td{border-bottom:1px solid var(--rule);padding:calc(var(--px)*10) calc(var(--px)*12) calc(var(--px)*10) 0;vertical-align:top}
.hair-deck table.num td:not(:first-child),.hair-deck table.num th:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}
.hair-deck tr.hl td{background:var(--accent-soft);color:var(--ink)}
/* 긴 표(2026-11-21 실측: 제안서 덱 요구사항 표 13행이 슬라이드를 넘쳐 제목·마지막 행이 잘림) —
   행이 많을수록 행 간격·글자를 줄인다. 넘치면 위에서부터 보이도록 .slide는 safe center. */
.hair-deck .slide:has(tr:nth-child(8)) td,.hair-deck .slide:has(tr:nth-child(8)) th{
 padding-top:calc(var(--px)*5);padding-bottom:calc(var(--px)*5);font-size:calc(var(--px)*16)}
.hair-deck .slide:has(tr:nth-child(12)) td,.hair-deck .slide:has(tr:nth-child(12)) th{
 padding-top:calc(var(--px)*3);padding-bottom:calc(var(--px)*3);font-size:calc(var(--px)*13.5)}
.hair-deck .slide:has(tr:nth-child(12))>*+*{margin-top:calc(var(--px)*12)}
/* 절차 · 타임라인 */
.hair-deck .steps{display:grid;grid-auto-flow:column;grid-auto-columns:1fr;gap:calc(var(--px)*20)}
.hair-deck .step{border-top:calc(var(--px)*3) solid var(--accent);padding-top:calc(var(--px)*16)}
.hair-deck .step .n{font-size:calc(var(--px)*15);font-weight:700;color:var(--accent);letter-spacing:.04em}
.hair-deck .step h3{margin-top:calc(var(--px)*6)}
.hair-deck .step p{font-size:calc(var(--px)*17);margin-top:calc(var(--px)*6)}
.hair-deck .step.now{background:var(--accent-soft);padding:calc(var(--px)*16)}
/* 막대 비교 — <div class="bar" style="--v:72"> (0~100) */
.hair-deck .bars{display:grid;gap:calc(var(--px)*14)}
.hair-deck .bar{display:grid;grid-template-columns:28% 1fr calc(var(--px)*110);align-items:center;gap:calc(var(--px)*16)}
.hair-deck .bar .bl{font-size:calc(var(--px)*18);color:var(--ink-2)}
.hair-deck .bar .bt{height:calc(var(--px)*18);background:var(--surface-2);border-radius:calc(var(--px)*4);overflow:hidden}
.hair-deck .bar .bt::before{content:"";display:block;height:100%;width:calc(var(--v,0)*1%);background:var(--ink-3)}
.hair-deck .bar.key .bt::before{background:var(--accent)}
.hair-deck .bar .bv{font-size:calc(var(--px)*18);font-weight:600;color:var(--ink);text-align:right;font-variant-numeric:tabular-nums}
/* 차트(Chart.js) — 플랫폼이 data-chart(JSON)를 읽어 그린다(2026-11-21) */
.hair-deck .hair-chart{position:relative;width:100%;height:calc(var(--px)*340)}
.hair-deck .cols .hair-chart{height:calc(var(--px)*300)}
/* 콜아웃 — 색이 아니라 테두리 위치·두께로 구분 */
.hair-deck .finding,.hair-deck .note,.hair-deck .warn,.hair-deck .claim,.hair-deck .ask{
 border-radius:calc(var(--px)*12);padding:calc(var(--px)*20) calc(var(--px)*24)}
.hair-deck .finding{border:1px solid var(--rule);border-left:calc(var(--px)*4) solid var(--accent)}
.hair-deck .warn{border:1px solid var(--rule);border-left:calc(var(--px)*4) solid var(--ink)}
.hair-deck .note{border:1px solid var(--rule)}
.hair-deck .claim{background:var(--surface-2)}
.hair-deck .ask{background:var(--accent-soft);border:1px solid var(--accent)}
.hair-deck .ask h3{color:var(--accent)}
.hair-deck .cav{border-top:1px solid var(--rule);margin-top:calc(var(--px)*12);padding-top:calc(var(--px)*10);
 font-size:calc(var(--px)*15);color:var(--ink-3)}
/* 상태 배지 — 채움(측정됨) → 외곽선(구현됨) → 점선(미측정) */
.hair-deck .bdg{display:inline-block;font-size:calc(var(--px)*13);font-weight:600;line-height:1.5;
 padding:0 calc(var(--px)*9);border-radius:999px;vertical-align:.12em;white-space:nowrap}
.hair-deck .bdg.meas{background:var(--accent);color:var(--on-accent)}
.hair-deck .bdg.impl{color:var(--accent);border:1px solid var(--accent)}
.hair-deck .bdg.none{color:var(--ink-3);border:1px dashed var(--ink-3)}
/* 인용 */
.hair-deck blockquote{border-left:calc(var(--px)*4) solid var(--accent);padding-left:calc(var(--px)*28)}
.hair-deck blockquote p{font-size:calc(var(--px)*34);line-height:1.4;color:var(--ink);font-weight:600}
.hair-deck blockquote .who{font-size:calc(var(--px)*17);color:var(--ink-3);font-weight:400;margin-top:calc(var(--px)*14)}
/* 인쇄 — 슬라이드 1장 = 1페이지(16:9) */
@media print{
 @page{size:1280px 720px;margin:0}
 html,body,.hair-deck{background:none;padding:0}
 .hair-deck .slide{width:1280px;height:720px;margin:0;border:none;break-after:page;
  -webkit-print-color-adjust:exact;print-color-adjust:exact}
}
"""
+ """
/* ── 테마(2026-12-08, 발표자료 생성 옵션) — hair-deck의 data-theme. 부품은 모두 토큰(--surface·--ink·--accent…)을 쓰므로
   테마는 토큰 값 한 벌 + 제목 색(--head)·제목 글꼴(--font-head)·장식 몇 가지다. --head는 밝은 표면에만 둔다(어두운 장은
   흰 글자 그대로). 그라디언트 바탕은 끝에 단색을 함께 적는다 — 그 단색이 글자 대비를 재는 기준(어두운 끝·밝은 끝 중
   대비가 낮은 쪽)이다. 2026-12-08 사용자 보고 "기본·따뜻한 문서·고대비 차이가 별로 나지 않음" — 제목 색·글꼴·띠로 구분을 키웠다. */
.hair-deck{--serif:'Noto Serif KR','Nanum Myeongjo','AppleMyungjo','Batang','Times New Roman',serif}
/* 미니멀 — 모두 흰 바탕, 장마다 위쪽 강조색 가는 선, 가벼운 제목 */
.hair-deck[data-theme=minimal] .slide{--surface:#fff;--surface-2:#f6f6f8;--rule:#e6e6ea;border-top:calc(var(--px,1px)*5) solid var(--accent)}
.hair-deck[data-theme=minimal] .slide.parch{--surface:#fafafb;--surface-2:#fff}
.hair-deck[data-theme=minimal] .slide.dark,.hair-deck[data-theme=minimal] .slide.black{--surface:#fff;
 --ink:#1d1d1f;--ink-2:#3a3a3c;--ink-3:#66666b;--rule:#e6e6ea;--surface-2:#f6f6f8;--accent:inherit;--accent-soft:inherit}
.hair-deck[data-theme=minimal] h1,.hair-deck[data-theme=minimal] h2,.hair-deck[data-theme=minimal] h3{font-weight:600}
/* 다크 — 모든 장이 어두운 바탕 */
.hair-deck[data-theme=dark]{background:#111113}
.hair-deck[data-theme=dark] .slide{--surface:#1c1c1f;--surface-2:rgba(255,255,255,.07);--ink:#f5f5f7;
 --ink-2:#d6d6da;--ink-3:#a8a8ad;--rule:#3a3a3e;--accent:#4da3ff;--accent-soft:rgba(77,163,255,.14);border-color:#2c2c30}
.hair-deck[data-theme=dark] .slide.parch{--surface:#26262a}
.hair-deck[data-theme=dark] .slide.dark{--surface:#2e2e33}
.hair-deck[data-theme=dark] .slide.black{--surface:#0b0b0d}
.hair-deck[data-theme=dark][data-accent=teal] .slide{--accent:#3fc1b9;--accent-soft:rgba(63,193,185,.14)}
.hair-deck[data-theme=dark][data-accent=indigo] .slide{--accent:#8b8cf8;--accent-soft:rgba(139,140,248,.16)}
.hair-deck[data-theme=dark][data-accent=orange] .slide{--accent:#fb923c;--accent-soft:rgba(251,146,60,.14)}
.hair-deck[data-theme=dark][data-accent=green] .slide{--accent:#4ade80;--accent-soft:rgba(74,222,128,.14)}
/* 따뜻한 문서 — 종이 바탕, 명조 제목, 갈색 제목·이중 밑줄 */
.hair-deck[data-theme=warm]{background:#e9e3d8;--font-head:var(--serif)}
.hair-deck[data-theme=warm] .slide{--surface:#fcf9f4;--surface-2:#f3ece0;--ink:#2b2622;--ink-2:#463e37;
 --ink-3:#6a5f54;--rule:#e3d8c6;border-color:#e3d8c6}
.hair-deck[data-theme=warm] .slide:not(.dark):not(.black){--head:#5b2c12}
.hair-deck[data-theme=warm] .slide:not(.cover):not(.statement) h2{padding-bottom:calc(var(--px)*10);border-bottom:calc(var(--px)*4) double var(--rule)}
.hair-deck[data-theme=warm] .slide.parch{--surface:#f9f5ee;--surface-2:#fffdfa}
.hair-deck[data-theme=warm] .slide.dark{--surface:#2e2924;--ink:#fbf8f3;--ink-2:#e6ddd0;--ink-3:#bdb2a4;--rule:#4a4239}
.hair-deck[data-theme=warm] .slide.black{--surface:#1a1612;--ink:#fbf8f3;--ink-2:#e6ddd0;--ink-3:#bdb2a4;--rule:#3d362f}
/* 고대비 — 흰 바탕·검은 글자, 굵은 제목과 두꺼운 밑줄, 검은 테두리(먼 거리·저시력) */
.hair-deck[data-theme=contrast]{background:#fff}
.hair-deck[data-theme=contrast] .slide{--surface:#fff;--surface-2:#f0f0f0;--ink:#000;--ink-2:#111;--ink-3:#333;
 --rule:#000;border:calc(var(--px,1px)*4) solid #000}
.hair-deck[data-theme=contrast] h1,.hair-deck[data-theme=contrast] h2,.hair-deck[data-theme=contrast] h3{font-weight:800}
.hair-deck[data-theme=contrast] .slide:not(.cover) h2{text-decoration:underline;text-decoration-color:var(--accent);
 text-decoration-thickness:calc(var(--px)*6);text-underline-offset:calc(var(--px)*10)}
.hair-deck[data-theme=contrast] .slide.parch{--surface:#fff}
.hair-deck[data-theme=contrast] .slide.dark,.hair-deck[data-theme=contrast] .slide.black{--surface:#000;--ink:#fff;
 --ink-2:#fff;--ink-3:#e6e6e6;--rule:#fff;--surface-2:#1a1a1a}
/* 기업 보고(네이비) — 장마다 위쪽 남색 띠, 남색 제목, 남색 표지 */
.hair-deck[data-theme=corporate]{background:#dfe4ec}
.hair-deck[data-theme=corporate] .slide{--surface:linear-gradient(#13294b,#13294b) top/100% 2.2% no-repeat #f7f9fc;
 --surface-2:#e9eef6;--ink:#1b2433;--ink-2:#3a4558;--ink-3:#56627a;--rule:#d5dce8;border-color:#d5dce8}
.hair-deck[data-theme=corporate] .slide:not(.dark):not(.black){--head:#13294b}
.hair-deck[data-theme=corporate] .slide.parch{--surface:linear-gradient(#13294b,#13294b) top/100% 2.2% no-repeat #f1f4f9;--surface-2:#fff}
.hair-deck[data-theme=corporate] .slide.dark,.hair-deck[data-theme=corporate] .slide.black{--ink:#fff;--ink-2:#dbe4f3;
 --ink-3:#b3c2da;--rule:#3a5a8c;--surface-2:rgba(255,255,255,.08);--accent:#9cc7ff;--accent-soft:rgba(156,199,255,.16)}
.hair-deck[data-theme=corporate] .slide.dark{--surface:#1d3a66}
.hair-deck[data-theme=corporate] .slide.black{--surface:#13294b}
/* 블루 그라디언트 — 하늘색 그라디언트 바탕, 짙은 파랑 표지 */
.hair-deck[data-theme=ocean]{background:#d9e6f5}
.hair-deck[data-theme=ocean] .slide{--surface:linear-gradient(135deg,#fbfdff,#eff6fe) #eff6fe;--surface-2:#fff;
 --ink:#0f2238;--ink-2:#2c4661;--ink-3:#4c6480;--rule:#c9daee;border-color:#c9daee}
.hair-deck[data-theme=ocean] .slide:not(.dark):not(.black){--head:#0b3a6f}
.hair-deck[data-theme=ocean] .slide.parch{--surface:linear-gradient(135deg,#f4f9ff,#eef5fe) #eef5fe;--surface-2:#fbfdff}
.hair-deck[data-theme=ocean] .slide.dark,.hair-deck[data-theme=ocean] .slide.black{--ink:#fff;--ink-2:#dce9f8;
 --ink-3:#b9cfe9;--rule:#2d5a92;--surface-2:rgba(255,255,255,.1);--accent:#9fd0ff;--accent-soft:rgba(159,208,255,.16)}
.hair-deck[data-theme=ocean] .slide.dark{--surface:linear-gradient(135deg,#0f2f57,#174a85) #174a85}
.hair-deck[data-theme=ocean] .slide.black{--surface:linear-gradient(135deg,#071a33,#0e4a8f) #0e4a8f}
/* 포레스트 — 옅은 초록 바탕, 짙은 숲색 제목·표지 */
.hair-deck[data-theme=forest]{background:#dde6d8}
.hair-deck[data-theme=forest] .slide{--surface:#f6f9f4;--surface-2:#e8eee4;--ink:#1c2a20;--ink-2:#34463a;
 --ink-3:#52655a;--rule:#d6e0d1;border-color:#d6e0d1}
.hair-deck[data-theme=forest] .slide:not(.dark):not(.black){--head:#1f3d2b}
.hair-deck[data-theme=forest] .slide.parch{--surface:#f3f7f0;--surface-2:#fbfdfa}
.hair-deck[data-theme=forest] .slide.dark,.hair-deck[data-theme=forest] .slide.black{--ink:#fff;--ink-2:#dce9e0;
 --ink-3:#b5cdbb;--rule:#3f6b51;--surface-2:rgba(255,255,255,.09);--accent:#9ee6b8;--accent-soft:rgba(158,230,184,.16)}
.hair-deck[data-theme=forest] .slide.dark{--surface:#24412f}
.hair-deck[data-theme=forest] .slide.black{--surface:linear-gradient(135deg,#132619,#24503a) #24503a}
/* 선셋 — 따뜻한 흰 바탕, 적갈색 제목, 노을빛 그라디언트 표지 */
.hair-deck[data-theme=sunset]{background:#f3e3d6}
.hair-deck[data-theme=sunset] .slide{--surface:#fffaf5;--surface-2:#fdeee0;--ink:#2a1710;--ink-2:#4b2c20;
 --ink-3:#6b4638;--rule:#f1dccb;border-color:#f1dccb}
.hair-deck[data-theme=sunset] .slide:not(.dark):not(.black){--head:#7c2d12}
.hair-deck[data-theme=sunset] .slide.parch{--surface:#fff6ee;--surface-2:#fffaf5}
.hair-deck[data-theme=sunset] .slide.dark,.hair-deck[data-theme=sunset] .slide.black{--ink:#fff;--ink-2:#fde4d3;
 --ink-3:#f3c4a8;--rule:#8a3a1c;--surface-2:rgba(255,255,255,.1);--accent:#ffd0ad;--accent-soft:rgba(255,208,173,.16)}
.hair-deck[data-theme=sunset] .slide.dark{--surface:#4a1d0f}
.hair-deck[data-theme=sunset] .slide.black{--surface:linear-gradient(135deg,#3b0f06,#7a2c12) #7a2c12}
/* 흑백 인쇄 — 신문·보고서처럼 흰 바탕·명조·검은 줄, 색은 강조 표시(mark)만 */
.hair-deck[data-theme=mono]{background:#e6e6e6;--font-head:var(--serif)}
.hair-deck[data-theme=mono] .slide,.hair-deck[data-theme=mono] .slide.dark,.hair-deck[data-theme=mono] .slide.black{
 --accent:#111;--accent-soft:rgba(0,0,0,.06)}
.hair-deck[data-theme=mono] .slide{--surface:#fff;--surface-2:#f4f4f4;--ink:#111;--ink-2:#2b2b2b;--ink-3:#555;--rule:#111;border-color:#bdbdbd}
.hair-deck[data-theme=mono] .slide:not(.dark):not(.black){--head:#000}
.hair-deck[data-theme=mono] .slide.parch{--surface:#f8f8f8}
.hair-deck[data-theme=mono] .slide:not(.cover):not(.statement) h2{padding-bottom:calc(var(--px)*10);border-bottom:calc(var(--px)*2) solid #111}
.hair-deck[data-theme=mono] .slide.dark,.hair-deck[data-theme=mono] .slide.black{--surface:#111;--ink:#fff;--ink-2:#e8e8e8;
 --ink-3:#c4c4c4;--rule:#fff;--surface-2:rgba(255,255,255,.08);--accent:#fff}
/* 글꼴 — 테마 기본 / 고딕 / 명조(설치된 글꼴만 — 외부 글꼴은 오프라인에서 깨진다) */
.hair-deck[data-font=serif]{--font:var(--serif);--font-head:var(--serif)}
.hair-deck[data-font=sans]{--font-head:var(--font)}
/* 글자 크기(--px = 1280×720 기준 1px) — 작게 0.9배·크게 1.1배 */
.hair-deck[data-density=compact] .slide{--px:min(calc(100cqw / 1244),calc(100cqh / 663))}
.hair-deck[data-density=large] .slide{--px:min(calc(100cqw / 1018),calc(100cqh / 543))}
/* 꼬리말·쪽 번호 — 표지는 빼고, 슬라이드 아래 여백(패딩)에 작게 */
.hair-deck[data-footer] .slide:not(.cover)::after{content:var(--deck-footer);position:absolute;left:6.25%;bottom:1.6%;
 font-size:calc(var(--px,1px)*13);color:var(--ink-3);max-width:70%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* 쪽 번호는 플랫폼이 장마다 data-page로 적는다 — 슬라이드가 크기 컨테이너라 CSS counter는 장마다 갇혀 모두 1이 됐다 */
.hair-deck[data-page-numbers] .slide:not(.cover)[data-page]::before{content:attr(data-page);position:absolute;right:6.25%;
 bottom:1.6%;font-size:calc(var(--px,1px)*13);color:var(--ink-3);font-variant-numeric:tabular-nums}
""").strip()

_CSS_MARKER = 'id="hair-deck-css"'
_DECK_RE = re.compile(r"""class\s*=\s*["'][^"']*\bhair-deck\b""", re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:html|HTML)?[ \t]*\n(.*?)(?:\n```|\Z)", re.DOTALL)
_DOC_RE = re.compile(r"(<!DOCTYPE\s+html.*?</html\s*>|<html[\s>].*?</html\s*>)", re.DOTALL | re.IGNORECASE)
_DOC_OPEN_RE = re.compile(r"(<!DOCTYPE\s+html.*|<html[\s>].*)", re.DOTALL | re.IGNORECASE)
_MAIN_RE = re.compile(
    r"""<main\b[^>]*class\s*=\s*["'][^"']*\bhair-deck\b.*?(?:</main\s*>|\Z)""",
    re.DOTALL | re.IGNORECASE,
)
_HEAD_OPEN_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_HTML_OPEN_RE = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_TITLE_TAG_RE = re.compile(r"<title\b", re.IGNORECASE)
_FIRST_HEADING_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1\s*>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")


def is_deck(text: str | None) -> bool:
    """HAIR 덱 마크업(`class="hair-deck"`)을 쓴 산출물인가."""
    return bool(text) and "hair-deck" in text and bool(_DECK_RE.search(text))


def _extract_markup(text: str) -> str:
    """앞뒤 설명 문장·코드펜스를 걷어 내고 덱 마크업만 꺼낸다 — 로컬 모델이
    "다음은 발표자료입니다:" 같은 문장을 붙이면 대화 화면이 HTML 문서로
    인식하지 못해(첫 글자가 `<!DOCTYPE`이어야 함) 원문 그대로 보였다."""
    for m in _FENCE_RE.finditer(text):
        if _DECK_RE.search(m.group(1)):
            text = m.group(1)
            break
    doc = _DOC_RE.search(text) or _DOC_OPEN_RE.search(text)
    if doc and _DECK_RE.search(doc.group(1)):
        return doc.group(1).strip()
    main = _MAIN_RE.search(text)
    if main:
        return main.group(0).strip()
    return text.strip()


def _title_from(markup: str) -> str:
    m = _FIRST_HEADING_RE.search(markup)
    if not m:
        return "발표자료"
    title = " ".join(_TAG_RE.sub(" ", m.group(1)).split())
    return title[:80] or "발표자료"


@overload
def finalize(text: str, options: dict | None = None) -> str: ...
@overload
def finalize(text: None, options: dict | None = None) -> None: ...
def finalize(text: str | None, options: dict | None = None) -> str | None:
    """덱 마크업이면 디자인 시스템 CSS를 넣은 완전한 HTML 문서로 만든다.
    덱이 아니면 그대로 돌려준다(모든 산출물 저장 경로에서 안전하게 호출할
    수 있다). 이미 CSS가 들어 있으면 그대로(멱등) — 모델이 따로 쓴
    `<style>`은 지우지 않고, 디자인 시스템 뒤에 오게 해 의도한 덮어쓰기는
    그대로 적용된다."""
    if not is_deck(text):
        return text
    assert text is not None
    doc = _with_chart_runtime(
        _with_css(_normalize_slide_classes(_fences_to_deck_charts(_extract_markup(text))))
    )
    # 발표자료 생성 옵션(2026-12-08) — 사용자가 고른 겉모양을 적는다(없으면 모델이 쓴 그대로)
    return _apply_appearance(doc, options) if options is not None else doc


# 정의되지 않은 클래스 감지(2026-11-21 실측 — 모델이 metrics·steps 대신 hair-bignum·
# hair-bullets 같은 클래스를 새로 만들어 핵심 수치 장이 서식 없는 글자로 보였다). 덱 CSS와
# 출력 형식 안내에 나오는 클래스가 "정의된 클래스"다 — 목록을 코드에 따로 적지 않고 두
# 원천에서 뽑아, CSS·안내가 바뀌면 자동으로 따라간다.
_CSS_CLASS_RE = re.compile(r"\.([a-zA-Z][a-zA-Z0-9_-]*)")
_CLASS_ATTR_RE = re.compile(r"""\bclass\s*=\s*["']([^"']*)["']""", re.IGNORECASE)


def defined_classes() -> list[str]:
    names = set(_CSS_CLASS_RE.findall(DECK_CSS))
    for attr in _CLASS_ATTR_RE.findall(SKILL_OUTPUT_FORMAT):
        names.update(attr.split())
    # 출력 형식 안내의 "구성유형·표면" 이름(cover·statement·split …, light·parch·dark·black).
    names.update(_SLIDE_CLASS_NAMES.split("|"))
    # 영문 클래스명만(안내문의 "구성유형"·"표면" 같은 한글 자리표시어 제외).
    return sorted(n for n in names if n.isascii() and not n[0].isdigit())


def undefined_classes(html_text: str | None) -> list[str]:
    """덱 안에서 쓰였지만 디자인 시스템에 없는 클래스(덱이 아니면 빈 목록)."""
    if not is_deck(html_text):
        return []
    assert html_text is not None
    known = set(defined_classes())
    used: set[str] = set()
    for attr in _CLASS_ATTR_RE.findall(html_text):
        used.update(attr.split())
    return sorted(c for c in used if c not in known)


# 슬라이드 클래스 보정(2026-11-21 실측 — 모델이 "slide cover" 대신 "hair-slide hair-cover"
# 를 써서 덱 CSS·슬라이드쇼가 슬라이드를 하나도 못 찾았다). <section>의 class에서 덱이
# 정의한 이름에 "hair-" 접두어가 붙은 것만 접두어를 뗀다(그 밖의 클래스는 그대로).
_SLIDE_CLASS_NAMES = (
    "slide|cover|statement|split|metrics|big|compare|bars|process|chapter|quote|decision|"
    "light|parch|dark|black"
)
_SECTION_CLASS_RE = re.compile(r"""(<section\b[^>]*\bclass\s*=\s*["'])([^"']*)(["'])""", re.IGNORECASE)
_HAIR_PREFIXED_RE = re.compile(rf"\bhair-({_SLIDE_CLASS_NAMES})\b")


def _normalize_slide_classes(markup: str) -> str:
    def repl(m: re.Match) -> str:
        fixed = _HAIR_PREFIXED_RE.sub(r"\1", m.group(2))
        return f"{m.group(1)}{fixed}{m.group(3)}"

    markup = _SECTION_CLASS_RE.sub(repl, markup)
    # 모든 요소: "hair-" + 정의된 클래스(예: hair-decision·hair-note·hair-metrics)는 접두어를
    # 뗀다 — 모델이 덱 클래스를 의도하고 접두어만 붙인 경우다. hair-deck·hair-chart처럼 원래
    # 정의된 이름과, 정의에 없는 이름(hair-bignum 등)은 그대로 둔다(화면에서 경고로 표시).
    known = set(defined_classes())

    def fix_attr(m: re.Match) -> str:
        tokens = [
            t[5:] if t.startswith("hair-") and t not in known and t[5:] in known else t
            for t in m.group(2).split()
        ]
        return f"{m.group(1)}{' '.join(tokens)}{m.group(3)}"

    return _ANY_CLASS_ATTR_RE.sub(fix_attr, markup)


_ANY_CLASS_ATTR_RE = re.compile(r"""(\bclass\s*=\s*["'])([^"']*)(["'])""", re.IGNORECASE)


# 덱 안에 마크다운식 ```chart 펜스를 쓴 경우의 보정(2026-11-21 실측 — 프레젠테이션
# Agent가 덱 HTML 안에 ```chart 펜스 3개를 그대로 넣어 글자로 보였다). JSON이 올바르면
# 덱 차트 컴포넌트로 바꾸고, 아니면 그대로 둔다.
_CHART_FENCE_RE = re.compile(r"```chart[ \t]*\n(.*?)\n[ \t]*```", re.DOTALL)


def _fences_to_deck_charts(markup: str) -> str:
    def repl(m: re.Match) -> str:
        raw = m.group(1).strip()
        try:
            json.loads(raw)
        except ValueError:
            return m.group(0)
        return f'<div class="hair-chart" data-chart="{html_lib.escape(raw, quote=True)}"></div>'

    return _CHART_FENCE_RE.sub(repl, markup)


# 덱 차트 런타임(2026-11-21, "데이터 시각화 스킬을 에이전트에 적극 활용") — 모델은
# <script>를 쓰지 않고 `<div class="hair-chart" data-chart='{...}'>`만 쓴다. 덱에 차트가
# 있을 때만 플랫폼과 같은 Chart.js(고정 버전)와 초기화 코드를 넣는다. data-chart는 간단
# 형식(type·labels·series·unit·title)과 Chart.js 전체 설정({type, data, options}) 둘 다
# 받는다 — '차트 생성기' 도구 결과를 그대로 넣어도 그려진다. 색은 덱 강조색을 따른다.
CHART_JS_URL = "https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"
_CHART_MARKER = 'id="hair-deck-charts"'
_CHART_RUNTIME = (
    f'<script src="{CHART_JS_URL}"></script>\n'
    f"<script {_CHART_MARKER}>\n"
    "(function(){\n"
    "function v(el,n,d){var x=getComputedStyle(el).getPropertyValue(n).trim();return x||d;}\n"
    "function build(el){var spec;try{spec=JSON.parse(el.getAttribute('data-chart'));}catch(e){"
    "el.textContent='차트 데이터를 읽지 못했습니다';return;}\n"
    " var canvas=document.createElement('canvas');el.appendChild(canvas);\n"
    " var accent=v(el,'--accent','#0066cc'),ink2=v(el,'--ink-2','#3a3a3c'),ink3=v(el,'--ink-3','#6e6e73'),"
    "rule=v(el,'--rule','#d2d2d7');\n"
    " var pal=[accent,ink3,'#a1a1a6','#c7c7cc','#5b6b7a','#d9d9de'];\n"
    " if(spec.data&&spec.type){spec.options=spec.options||{};spec.options.maintainAspectRatio=false;"
    "spec.options.animation=false;var rd=(spec.type==='pie'||spec.type==='doughnut');"
    "(spec.data.datasets||[]).forEach(function(d,i){if(!d.backgroundColor){d.backgroundColor=rd?"
    "(spec.data.labels||[]).map(function(_,j){return pal[j%pal.length];}):pal[i%pal.length];}"
    "if(!d.borderColor){d.borderColor=rd?v(el,'--surface','#fff'):pal[i%pal.length];}});"
    "new Chart(canvas,spec);return;}\n"
    " var type=spec.type||spec.chart_type||'bar',labels=spec.labels||[],series=spec.series||{},"
    "names=Object.keys(series),round=(type==='pie'||type==='doughnut');\n"
    " var ds=names.map(function(n,i){var c=pal[i%pal.length];return{label:n,data:series[n],"
    "backgroundColor:round?labels.map(function(_,j){return pal[j%pal.length];}):c,"
    "borderColor:round?v(el,'--surface','#fff'):c,borderWidth:2,tension:.25,pointRadius:3,fill:false};});\n"
    " new Chart(canvas,{type:type,data:{labels:labels,datasets:ds},options:{responsive:true,"
    "maintainAspectRatio:false,animation:false,plugins:{legend:{display:round||names.length>1,"
    "labels:{color:ink2}},title:{display:!!spec.title,text:spec.title,color:ink2}},"
    "scales:round?{}:{x:{ticks:{color:ink3},grid:{display:false}},y:{beginAtZero:true,"
    "ticks:{color:ink3},grid:{color:rule},title:{display:!!spec.unit,text:spec.unit,color:ink3}}}}});}\n"
    # 한 슬라이드에 차트가 여러 개면 높이를 줄여 본문이 슬라이드 밖으로 밀리지 않게 한다
    # (2026-11-21 실측: 차트 2개를 세로로 쌓은 장의 결론 문장이 잘렸다). 차트를 감싼 구조가
    # 모델마다 달라 CSS 형제 선택자로는 못 잡아, 슬라이드 단위로 센다.
    "function run(){if(!window.Chart)return;document.querySelectorAll('.hair-deck .slide')"
    ".forEach(function(s){var cs=s.querySelectorAll('.hair-chart');if(cs.length>1)cs.forEach("
    "function(c){c.style.height='calc(var(--px)*'+(cs.length>2?150:190)+')';});});"
    "document.querySelectorAll('.hair-deck .hair-chart')"
    ".forEach(function(el){if(!el.querySelector('canvas'))build(el);});}\n"
    "if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run);else run();\n"
    "window.addEventListener('load',run);\n"
    "})();\n</script>"
)
_HAS_CHART_RE = re.compile(r"""class\s*=\s*["'][^"']*\bhair-chart\b""", re.IGNORECASE)
_BODY_CLOSE_RE = re.compile(r"</body\s*>", re.IGNORECASE)


def _with_chart_runtime(doc: str) -> str:
    """덱에 차트가 있고 런타임이 아직 없으면 </body> 앞에 넣는다(멱등)."""
    if _CHART_MARKER in doc or not _HAS_CHART_RE.search(doc):
        return doc
    close = None
    for close in _BODY_CLOSE_RE.finditer(doc):  # noqa: B007 — 마지막 </body>를 찾으려고 끝까지 돈다
        pass
    if close is None:
        return doc + "\n" + _CHART_RUNTIME
    return doc[: close.start()] + _CHART_RUNTIME + "\n" + doc[close.start():]


def _with_css(markup: str) -> str:
    if _CSS_MARKER in markup:
        return markup
    style = f"<style {_CSS_MARKER}>\n{DECK_CSS}\n</style>"
    head_open = _HEAD_OPEN_RE.search(markup)
    if head_open:
        insert_at = head_open.end()
        extra = ""
        if "charset" not in markup[: insert_at + 400].lower():
            extra = '<meta charset="utf-8">'
        return markup[:insert_at] + extra + style + markup[insert_at:]
    html_open = _HTML_OPEN_RE.search(markup)
    if html_open:
        head = (
            '<head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            + ("" if _TITLE_TAG_RE.search(markup) else f"<title>{html_lib.escape(_title_from(markup))}</title>")
            + style
            + "</head>"
        )
        return markup[: html_open.end()] + head + markup[html_open.end():]
    body = markup if _MAIN_RE.match(markup) else f'<main class="hair-deck">{markup}</main>'
    return (
        '<!DOCTYPE html>\n<html lang="ko">\n<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html_lib.escape(_title_from(markup))}</title>{style}</head>\n"
        f"<body>\n{body}\n</body>\n</html>"
    )


@overload
def finalize_with_type(text: str, content_type: str | None, options: dict | None = None) -> tuple[str, str | None]: ...
@overload
def finalize_with_type(text: None, content_type: str | None, options: dict | None = None) -> tuple[None, str | None]: ...
def finalize_with_type(
    text: str | None, content_type: str | None, options: dict | None = None
) -> tuple[str | None, str | None]:
    """산출물(deliverable) 저장용 — 덱이면 완성된 HTML과 `'html'`을, 아니면
    입력 그대로를 돌려준다. 갤러리·업무 화면은 `content_type`으로 렌더링
    방식을 고르므로(`'html'`이어야 iframe 슬라이드쇼로 보인다), 요청 타입이
    text/markdown이었어도 덱이면 html로 바로잡는다."""
    if not is_deck(text):
        return text, content_type
    return finalize(text, options), "html"


# ---------------------------------------------------------------------------
# 발표자료 생성 옵션(2026-12-08, 사용자 요청 "HTML 방식 발표자료 생성 시 테마 등 생성 옵션을 정하는 기능")
# ---------------------------------------------------------------------------
# 옵션은 두 종류다.
# - 겉모양(테마·강조색·글자 크기·꼬리말·쪽 번호) — 플랫폼이 저장할 때(`finalize`) `<main class="hair-deck">`의 속성으로
#   적는다. 디자인은 원래 플랫폼 몫이라 AI 호출 없이 적용되고, 만든 뒤에도 "테마 바꾸기"로 바꿀 수 있다(`restyle`).
#   모델이 쓴 data-accent 등은 사용자가 고른 값으로 덮어쓴다("AI가 고름"이면 모델 값을 둔다).
# - 내용(청중·분량·문체·발표 날짜·발표자) — 생성 지시에 "발표 조건"으로 붙인다(`content_instruction`). 바꾸려면 다시 만든다.
# 적용 순서: 할 일에 저장한 옵션(`tasks.deck_options`) > 회사 기본값(`org_policy.deck_defaults`) > 아래 기본값.

THEMES = {
    "default": "기본",
    "minimal": "미니멀(흰 바탕)",
    "dark": "다크",
    "warm": "따뜻한 문서(명조)",
    "contrast": "고대비",
    "corporate": "기업 보고(네이비)",
    "ocean": "블루 그라디언트",
    "forest": "포레스트",
    "sunset": "선셋",
    "mono": "흑백 인쇄(명조)",
}
FONTS = {"auto": "테마 기본", "sans": "고딕", "serif": "명조"}
ACCENTS = {"auto": "AI가 고름", "blue": "파랑", "teal": "청록", "indigo": "남색", "orange": "주황", "green": "초록"}
DENSITIES = {"normal": "보통", "compact": "작게(내용이 많을 때)", "large": "크게(큰 화면·먼 거리)"}
AUDIENCES = {
    "general": ("일반", ""),
    "executive": ("임원 보고", "결정·영향·리스크·요청 사항을 앞에 두고, 세부 근거는 뒤로 보낸다."),
    "technical": ("기술 공유", "구체적인 대상(시스템·코드·수치)을 앞에 두고, 구조·절차·예외를 충분히 보인다."),
    "education": ("교육", "개념 → 예시 → 정리 순서로, 한 장에 개념 하나만 다루고 용어를 처음 나올 때 풀어 쓴다."),
    "proposal": ("제안", "문제 → 해결안 → 기대 효과(수치) → 비용·일정 → 요청 사항 순서로 설득한다."),
}
LENGTHS = {"short": ("짧게", 5, 8), "normal": ("보통", 8, 15), "long": ("자세히", 15, 25)}
TONES = {"plain": "평서체(~한다·~이다)", "polite": "합니다체(~합니다·~입니다)"}

APPEARANCE_KEYS = ("theme", "accent", "font", "density", "footer", "page_numbers")
CONTENT_KEYS = ("audience", "length", "tone", "date", "presenter")
DEFAULT_OPTIONS: dict = {
    "theme": "default", "accent": "auto", "font": "auto", "density": "normal", "footer": "", "page_numbers": False,
    "audience": "general", "length": "normal", "tone": "plain", "date": "", "presenter": "",
}
MAX_FOOTER_CHARS = 60
MAX_META_CHARS = 40
_UNSAFE_TEXT_RE = re.compile(r"""[<>"'\\{};\x00-\x1f]""")


def option_catalog() -> dict:
    """화면이 그리는 선택지 — 이름표는 여기 한 곳에만 둔다."""
    return {
        "themes": [[k, v] for k, v in THEMES.items()],
        "accents": [[k, v] for k, v in ACCENTS.items()],
        "densities": [[k, v] for k, v in DENSITIES.items()],
        "fonts": [[k, v] for k, v in FONTS.items()],
        "audiences": [[k, v[0]] for k, v in AUDIENCES.items()],
        "lengths": [[k, f"{v[0]}({v[1]}~{v[2]}장)"] for k, v in LENGTHS.items()],
        "tones": [[k, v] for k, v in TONES.items()],
        "defaults": dict(DEFAULT_OPTIONS),
        "max_footer_chars": MAX_FOOTER_CHARS,
    }


def _clean_text(value: object, limit: int, label: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise ValueError(f"deck_option_too_long:{label}")
    # 꼬리말은 CSS 문자열(`--deck-footer`)로, 날짜·발표자는 지시문으로 들어간다 — 따옴표·꺾쇠·역슬래시는 빼 둔다
    return _UNSAFE_TEXT_RE.sub("", text)


def normalize_options(raw: dict | None, base: dict | None = None) -> dict:
    """입력 옵션을 검사해 완전한 옵션으로 만든다(빠진 값은 `base` → 기본값). 알 수 없는 값은 ValueError."""
    out = dict(DEFAULT_OPTIONS)
    out.update({k: v for k, v in (base or {}).items() if k in DEFAULT_OPTIONS})
    if raw is None:
        return out
    if not isinstance(raw, dict):
        raise ValueError("deck_options_invalid")
    for key, choices in (("theme", THEMES), ("accent", ACCENTS), ("font", FONTS), ("density", DENSITIES),
                         ("audience", AUDIENCES), ("length", LENGTHS), ("tone", TONES)):
        if key in raw and raw[key] is not None:
            if raw[key] not in choices:
                raise ValueError(f"deck_option_unknown:{key}")
            out[key] = raw[key]
    if "footer" in raw:
        out["footer"] = _clean_text(raw["footer"], MAX_FOOTER_CHARS, "footer")
    for key in ("date", "presenter"):
        if key in raw:
            out[key] = _clean_text(raw[key], MAX_META_CHARS, key)
    if "page_numbers" in raw:
        out["page_numbers"] = bool(raw["page_numbers"])
    return out


def parse_stored(text: str | None) -> dict | None:
    if not text:
        return None
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def org_defaults(conn) -> dict:
    """회사 기본값(admin, 조직 정책) — 없거나 깨졌으면 내장 기본값."""
    try:
        row = conn.execute("SELECT deck_defaults FROM org_policy WHERE id = 1").fetchone()
    except sqlite3.OperationalError:  # 버전 9 이전 DB·테이블 없음
        row = None
    try:
        return normalize_options(parse_stored(row[0]) if row else None)
    except ValueError:
        return dict(DEFAULT_OPTIONS)


def stored_task_options(conn, task_id: int | None) -> dict | None:
    if task_id is None:
        return None
    try:
        row = conn.execute("SELECT deck_options FROM tasks WHERE id = ?", (task_id,)).fetchone()
    except sqlite3.OperationalError:  # 버전 9 이전 DB
        return None
    return parse_stored(row[0]) if row else None


def options_for_task(conn, task_id: int | None) -> dict:
    """이 할 일의 발표자료 옵션 — 할 일에 저장한 값 > 회사 기본값 > 내장 기본값."""
    base = org_defaults(conn)
    try:
        return normalize_options(stored_task_options(conn, task_id), base=base)
    except ValueError:
        return base


def content_instruction(options: dict) -> str:
    """생성 지시에 붙일 "발표 조건" — 기본값과 같은 항목은 적지 않는다(로컬 모델 지시문을 짧게)."""
    o = normalize_options(options)
    lines = []
    label, lo, hi = LENGTHS[o["length"]]
    lines.append(f"- 분량: {lo}~{hi}장(표지·결말 포함)")
    if o["audience"] != "general":
        name, rule = AUDIENCES[o["audience"]]
        lines.append(f"- 청중·목적: {name} — {rule}")
    if o["tone"] != "plain":
        lines.append(f"- 문체: {TONES[o['tone']]}로 통일한다(평서체와 섞지 않는다).")
    if o["date"] or o["presenter"]:
        meta = " · ".join(x for x in (o["date"], o["presenter"]) if x)
        lines.append(f"- 표지의 .meta에 \"{meta}\"를 그대로 쓴다(날짜·발표자를 지어내지 않는다).")
    lines.append("- 디자인(테마·색·꼬리말·쪽 번호)은 플랫폼이 넣는다 — <style>을 쓰지 않는다.")
    return "[발표 조건]\n" + "\n".join(lines)


def format_instruction(conn, task_id: int | None, content_type: str, instructions: dict[str, str]) -> str:
    """결과물 형식 지시 — HTML이고 이 할 일에 발표자료 옵션이 있으면 "발표 조건"을 덧붙인다."""
    base = instructions.get(content_type, "")
    if content_type != "html" or stored_task_options(conn, task_id) is None:
        return base
    extra = content_instruction(options_for_task(conn, task_id))
    return f"{base}\n\n{extra}" if base else extra


_MAIN_OPEN_RE = re.compile(r"""<main\b[^>]*class\s*=\s*["'][^"']*\bhair-deck\b[^"']*["'][^>]*>""", re.IGNORECASE)
_OWN_ATTR_RE = re.compile(
    r"""\s+(?:data-theme|data-font|data-density|data-footer|data-page-numbers|style)\s*=\s*(?:"[^"]*"|'[^']*')""", re.IGNORECASE)
_SLIDE_OPEN_RE = re.compile(r"""<section\b[^>]*class\s*=\s*["'][^"']*\bslide\b[^"']*["'][^>]*>""", re.IGNORECASE)
_PAGE_ATTR_RE = re.compile(r"""\s+data-page\s*=\s*(?:"[^"]*"|'[^']*')""", re.IGNORECASE)


def _number_slides(doc: str, on: bool) -> str:
    """쪽 번호를 장마다 data-page로 적는다(켜면 1부터, 끄면 지운다). 표지도 번호를 세지만 그리지는 않는다(CSS)."""
    count = 0

    def one(m: re.Match) -> str:
        nonlocal count
        count += 1
        tag = _PAGE_ATTR_RE.sub("", m.group(0))
        return tag[:-1].rstrip() + f' data-page="{count}">' if on else tag

    return _SLIDE_OPEN_RE.sub(one, doc)
_ACCENT_ATTR_RE = re.compile(r"""\s+data-accent\s*=\s*(?:"[^"]*"|'[^']*')""", re.IGNORECASE)
_CSS_BLOCK_RE = re.compile(r"<style\s+" + re.escape(_CSS_MARKER) + r"\s*>.*?</style\s*>", re.DOTALL | re.IGNORECASE)


def _apply_appearance(doc: str, options: dict) -> str:
    """완성된 덱 문서에 겉모양 옵션을 적는다 — 디자인 시스템 CSS를 지금 판으로 바꾸고 `<main>` 속성을 고친다(멱등)."""
    o = normalize_options(options)
    doc = _CSS_BLOCK_RE.sub(lambda _m: f"<style {_CSS_MARKER}>\n{DECK_CSS}\n</style>", doc, count=1)
    m = _MAIN_OPEN_RE.search(doc)
    if not m:
        return doc
    tag = _OWN_ATTR_RE.sub("", m.group(0))
    if o["accent"] != "auto":
        tag = _ACCENT_ATTR_RE.sub("", tag)
    attrs = []
    if o["theme"] != "default":
        attrs.append(f'data-theme="{o["theme"]}"')
    if o["accent"] != "auto":
        attrs.append(f'data-accent="{o["accent"]}"')
    if o["font"] != "auto":
        attrs.append(f'data-font="{o["font"]}"')
    if o["density"] != "normal":
        attrs.append(f'data-density="{o["density"]}"')
    if o["page_numbers"]:
        attrs.append('data-page-numbers="1"')
    if o["footer"]:
        attrs.append('data-footer="1"')
        attrs.append(f'style="--deck-footer:\'{html_lib.escape(o["footer"], quote=True)}\'"')
    if attrs:
        tag = tag[:-1].rstrip() + " " + " ".join(attrs) + ">"
    return _number_slides(doc[: m.start()] + tag + doc[m.end():], bool(o["page_numbers"]))


# PowerPoint 내보내기용 테마(2026-12-08) — 덱 CSS와 같은 값. 밝은 장(light·parch)과 어두운 장(dark·black·표지)을 따로 칠하고,
# 그라디언트 표지는 두 색으로(`exports.to_pptx`). 2026-12-08 사용자 요청 "PowerPoint로 받기 시 테마 적용" — 처음엔 덱 전체를
# 한 가지 바탕색으로만 칠해 어두운 표지·장이 밝게 나왔고, 제목 색·글꼴·표 색도 따라가지 않았다.
_L = {"bg": "FFFFFF", "bg2": "F5F5F7", "ink": "1D1D1F", "head": "1D1D1F", "muted": "6E6E73", "rule": "E0E0E3"}
_D = {"bg": "26262A", "bg_black": "0B0B0D", "ink": "FFFFFF", "head": "FFFFFF", "muted": "9A9AA0", "rule": "3A3A3E"}
PPTX_THEMES: dict[str, dict] = {
    "default": {"light": _L, "dark": _D},
    "minimal": {"light": _L, "dark": {**_L, "bg_black": "FFFFFF", "light_ink": True}},
    "dark": {"light": {"bg": "1C1C1F", "bg2": "26262A", "ink": "F5F5F7", "head": "F5F5F7", "muted": "A8A8AD", "rule": "3A3A3E"},
             "dark": {**_D, "bg": "2E2E33"}, "all_dark": True},
    "warm": {"light": {"bg": "FCF9F4", "bg2": "F9F5EE", "ink": "2B2622", "head": "5B2C12", "muted": "6A5F54", "rule": "E3D8C6"},
             "dark": {"bg": "2E2924", "bg_black": "1A1612", "ink": "FBF8F3", "head": "FBF8F3", "muted": "BDB2A4", "rule": "4A4239"},
             "serif": True},
    "contrast": {"light": {"bg": "FFFFFF", "bg2": "FFFFFF", "ink": "000000", "head": "000000", "muted": "333333", "rule": "000000"},
                 "dark": {"bg": "000000", "bg_black": "000000", "ink": "FFFFFF", "head": "FFFFFF", "muted": "E6E6E6", "rule": "FFFFFF"}},
    "corporate": {"light": {"bg": "F7F9FC", "bg2": "F1F4F9", "ink": "1B2433", "head": "13294B", "muted": "56627A", "rule": "D5DCE8"},
                  "dark": {"bg": "1D3A66", "bg_black": "13294B", "ink": "FFFFFF", "head": "FFFFFF", "muted": "B3C2DA", "rule": "3A5A8C"},
                  "band": "13294B", "dark_accent": "9CC7FF"},
    "ocean": {"light": {"bg": "EFF6FE", "bg2": "EEF5FE", "ink": "0F2238", "head": "0B3A6F", "muted": "4C6480", "rule": "C9DAEE"},
              "dark": {"bg": "174A85", "bg_black": "0E4A8F", "grad": ("0F2F57", "174A85"), "grad_black": ("071A33", "0E4A8F"),
                       "ink": "FFFFFF", "head": "FFFFFF", "muted": "B9CFE9", "rule": "2D5A92"}, "dark_accent": "9FD0FF"},
    "forest": {"light": {"bg": "F6F9F4", "bg2": "F3F7F0", "ink": "1C2A20", "head": "1F3D2B", "muted": "52655A", "rule": "D6E0D1"},
               "dark": {"bg": "24412F", "bg_black": "24503A", "grad_black": ("132619", "24503A"),
                        "ink": "FFFFFF", "head": "FFFFFF", "muted": "B5CDBB", "rule": "3F6B51"}, "dark_accent": "9EE6B8"},
    "sunset": {"light": {"bg": "FFFAF5", "bg2": "FFF6EE", "ink": "2A1710", "head": "7C2D12", "muted": "6B4638", "rule": "F1DCCB"},
               "dark": {"bg": "4A1D0F", "bg_black": "7A2C12", "grad_black": ("3B0F06", "7A2C12"),
                        "ink": "FFFFFF", "head": "FFFFFF", "muted": "F3C4A8", "rule": "8A3A1C"}, "dark_accent": "FFD0AD"},
    "mono": {"light": {"bg": "FFFFFF", "bg2": "F8F8F8", "ink": "111111", "head": "000000", "muted": "555555", "rule": "111111"},
             "dark": {"bg": "111111", "bg_black": "111111", "ink": "FFFFFF", "head": "FFFFFF", "muted": "C4C4C4", "rule": "FFFFFF"},
             "serif": True, "accent": "111111", "dark_accent": "FFFFFF"},
}
PPTX_ACCENTS = {"blue": "0066CC", "teal": "0B7A75", "indigo": "4338CA", "orange": "C2410C", "green": "15803D"}
PPTX_DARK_ACCENTS = {"blue": "4DA3FF", "teal": "3FC1B9", "indigo": "8B8CF8", "orange": "FB923C", "green": "4ADE80"}
# 한글 글꼴 — Windows PowerPoint 기본인 "맑은 고딕"·"바탕". 그 글꼴이 없는 컴퓨터(Mac 등)가 비슷한 글꼴로 바꾸도록 글꼴 계열
# (고딕=swiss·명조=roman)과 한글 문자 집합을 함께 적는다(`exports._set_font`) — 계열 없이 이름만 적으면 Mac 미리보기에서
# 고딕이 명조로 바뀌어 보였다(2026-12-08 실측).
PPTX_FONTS: dict[str, str | None] = {"sans": "맑은 고딕", "serif": "바탕"}
PPTX_FONT_FAMILY = {"맑은 고딕": "34", "바탕": "18"}  # pitchFamily: 가변폭(2) + swiss(0x20)=34 / roman(0x10)=18


def pptx_theme(doc: str | None) -> dict:
    """덱의 겉모양을 PowerPoint 칠하기 값으로 — 밝은 장·어두운 장 색, 강조색, 글꼴, 꼬리말·쪽 번호."""
    look = appearance_of(doc)
    t = PPTX_THEMES[look["theme"]]
    accent = look["accent"] if look["accent"] in PPTX_ACCENTS else "blue"
    serif = look["font"] == "serif" or (look["font"] == "auto" and t.get("serif"))
    return {
        "theme": look["theme"], "light": t["light"], "dark": t["dark"], "all_dark": bool(t.get("all_dark")),
        "band": t.get("band"),
        "accent": t.get("accent") or (PPTX_DARK_ACCENTS[accent] if t.get("all_dark") else PPTX_ACCENTS[accent]),
        "dark_accent": t.get("dark_accent") or PPTX_DARK_ACCENTS[accent],
        "font_head": PPTX_FONTS["serif" if serif else "sans"],
        "font_body": PPTX_FONTS["serif" if look["font"] == "serif" else "sans"],
        "footer": look["footer"], "page_numbers": look["page_numbers"],
    }


_SLIDE_COUNT_RE = re.compile(r"(\d{1,2})\s*(?:장|슬라이드|페이지|쪽)")


def slide_count_check(request: str | None, doc: str | None) -> dict | None:
    """요청이 장 수를 정했으면("10장으로 구성") 실제 슬라이드 수와 견준다(2026-12-08 — 예전엔 Gate A가 "10장"이라는 낱말이
    본문에 있는지로 재서, 정확히 10장을 만들어도 "요청한 내용에 제대로 답했는지"로 걸렸다). 덱이 아니거나 장 수가 없으면 None."""
    if not request or not doc or not is_deck(doc):
        return None
    m = _SLIDE_COUNT_RE.search(request)
    if not m:
        return None
    expected, actual = int(m.group(1)), len(_SLIDE_OPEN_RE.findall(doc))
    ok = actual == expected
    return {"score": 1.0 if ok else 0.0, "status": "pass" if ok else "warn", "passed": ok, "advisory": True,
            "expected": expected, "actual": actual}


def appearance_of(doc: str | None) -> dict:
    """덱 문서에 적힌 겉모양(테마 바꾸기 창의 처음 값)."""
    out = {k: DEFAULT_OPTIONS[k] for k in APPEARANCE_KEYS}
    m = _MAIN_OPEN_RE.search(doc or "")
    if not m:
        return out
    tag = m.group(0)

    def attr(name: str) -> str | None:
        hit = re.search(rf"""\s{name}\s*=\s*["']([^"']*)["']""", tag, re.IGNORECASE)
        return hit.group(1) if hit else None

    if attr("data-theme") in THEMES:
        out["theme"] = attr("data-theme")
    if attr("data-accent") in ACCENTS:
        out["accent"] = attr("data-accent")
    if attr("data-font") in FONTS:
        out["font"] = attr("data-font")
    if attr("data-density") in DENSITIES:
        out["density"] = attr("data-density")
    out["page_numbers"] = attr("data-page-numbers") is not None
    footer = re.search(r"--deck-footer:&#x27;(.*?)&#x27;", tag) or re.search(r"--deck-footer:'(.*?)'", tag)
    if footer:
        out["footer"] = html_lib.unescape(footer.group(1))
    return out


def restyle(doc: str, appearance: dict) -> str:
    """이미 만든 덱의 겉모양만 바꾼다(테마 바꾸기) — 슬라이드 내용은 그대로, AI 호출 없음."""
    if not is_deck(doc):
        raise ValueError("not_a_deck")
    current = appearance_of(doc)
    wanted = {**current, **{k: v for k, v in (appearance or {}).items() if k in APPEARANCE_KEYS}}
    return _apply_appearance(finalize(doc), wanted)


# ---------------------------------------------------------------------------
# 스킬 정의 — `skill_pool` 시드(`db._seed_presentation_skill`)가 그대로 쓴다.
# 로컬 모델 시스템 프롬프트에 그대로 들어가므로 짧고 규칙 위주로 쓴다.
# ---------------------------------------------------------------------------
SKILL_DESCRIPTION = (
    "청중과 목적에 맞춘 HTML 발표자료를 HAIR 덱 디자인 시스템으로 작성하는 역량 — "
    "디자인(CSS)은 플랫폼이 자동으로 넣으므로 정해진 클래스로 슬라이드 마크업만 쓴다. "
    "슬라이드마다 주장 하나, 제목은 근거의 의미를 말하고, 구성 유형을 섞어 설계된 결말로 끝낸다"
)

SKILL_OUTPUT_FORMAT = """\
아래 골격의 HTML 문서 하나만 출력한다(앞뒤 설명 문장·코드펜스 금지). <style>·<script>·외부 링크·이미지·이모지를 쓰지 않는다 — 디자인은 플랫폼이 넣는다.
<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>발표 제목</title></head><body>
<main class="hair-deck" data-accent="blue">  (강조색 1개: blue|teal|indigo|orange|green)
<section class="slide cover black"><p class="eyebrow">분류·행사</p><h1 class="hero">제목</h1><div class="rule"></div><p class="meta">날짜 · 조직 · 발표자</p></section>
<section class="slide 구성유형 표면"><p class="eyebrow">장 이름</p><h2>제목</h2> …본문… <p class="src">출처·기준일</p></section>
section에는 slide·구성유형·표면 클래스만 붙이고, cols·metrics·steps 같은 부품 클래스는 안쪽 div에 붙인다.
</main></body></html>
표면: light(기본)·parch·dark·black — 이웃 슬라이드와 다른 표면, dark는 핵심 2~3장만, 표지·결말은 black.
구성유형과 본문 부품:
- cover: h1.hero, .rule, .meta
- statement: h2 하나(핵심 주장) + p.sub
- split: <div class="cols split"><div>주장·해석</div><div>근거(표·목록·막대)</div></div>
- metrics: <div class="metrics"><div class="metric key"><p class="mlabel">지표</p><p class="mval">42<small>%</small></p><p class="mnote">기준</p></div>…</div> (2~4개, 미측정은 metric gap)
- big: <div class="big"><p class="num">3.2배</p><p class="label">의미</p></div>
- compare: <table class="num"><tr><th>…</th></tr><tr class="hl"><td>…</td></tr></table> (강조 행 1개)
- bars: <div class="bars"><div class="bar key" style="--v:72"><span class="bl">항목</span><span class="bt"></span><span class="bv">72%</span></div></div> (--v는 0~100)
- chart: <div class="hair-chart" data-chart='{"type":"line","title":"월별 매출","labels":["1월","2월","3월"],"series":{"매출":[12,15,18]},"unit":"억 원"}'></div> (type: bar 비교·line 추이·doughnut 구성비 — 수치는 본문·자료의 값만, 그림은 플랫폼이 그린다. 추이·구성비나 계열이 2개 이상이면 bars 대신 chart)
- process: <div class="steps"><div class="step"><p class="n">01</p><h3>단계</h3><p>설명</p></div>…</div> (3~5단계, 현재 단계 step now)
- chapter: <p class="chapter-no">02</p><h2>장 제목</h2>
- quote: <blockquote><p>인용</p><p class="who">— 출처</p></blockquote>
- decision: <div class="ask"><h3>요청 사항</h3><ul class="points"><li>…</li></ul></div>
공통: ul.points(항목 5개 이하·각 2줄 이내), .cols / .cols.c3, .finding(결론)·.warn(주의)·.note(범위)·.claim, .cav(결론의 한계), .bdg.meas/.impl/.none(상태), <mark>(장당 1곳), <strong>"""

SKILL_CONSTRAINTS = """\
[구성] ① 청중·목적을 먼저 정하고 의사결정 순서로 배치한다: 주제와 청중이 얻을 것 → 공통 맥락 → 근거·대비 → 결정·제안 → 세부(구현·아키텍처·예외) → 결말. 임원 보고는 결정·영향·리스크·요청을 앞에, 기술 공유는 구체적 대상을 앞에 둔다. ② 슬라이드마다 주장 1개. ③ 8~15장이면 구성유형을 5가지 이상 섞고, 같은 유형 3장 연속·카드 나열(metrics/cols.c3) 남발을 피한다. ④ 표지는 주제가 3초 안에 보이게, 결말(decision 또는 black statement)은 처음 약속에 답하고 다음 행동 하나를 남긴다 — "감사합니다"·Q&A 장으로 끝내지 않는다.
[제목] ⑤ 제목은 작성자가 한 일(비교했다·분석했다·살펴봤다)이 아니라 근거가 뜻하는 바를 말한다 — 나쁜 예 "시장 10개사를 비교했다", 좋은 예 "상위 2개사가 점유율의 60%를 차지한다". 표본 수·기간·기준은 eyebrow나 .src로 내린다. ⑥ 설정·구성·비교·아키텍처 장은 명사구나 짧은 비교 라벨("현행 vs 개선안")을 쓰고, '-다'로 끝나는 제목은 3장 연속 쓰지 않으며 전체의 40%를 넘기지 않는다. ⑦ 제목만 순서대로 읽어도 주장의 흐름이 보여야 한다.
[문장] ⑧ 평서체(~한다·~이다)로 통일하고 합니다체와 섞지 않는다. ⑨ 상투어(결론적으로·주목할 만하다·시사하는 바가 크다·~를 통해·~에 있어서)와 '또한·따라서'로 시작하는 문장 연속, 첫째·둘째·셋째식 기계적 병렬을 피한다. ⑩ 의인화·과장·위협 표현 대신 수치·조건·행동으로 쓴다. ⑪ 공식 한국어 명칭을 쓰고 영어는 고유명사·약어·규격만 남긴다. 중국어·한자 문자(예: 个人)를 섞지 않는다.
[근거] ⑫ 숫자는 단위와 함께 쓰고, 자료에 기준일·출처가 있으면 .src에 둔다. 주어진 자료·대화에 없는 수치·연도·날짜·출처·표본 수·담당 부서·목표치를 지어내지 않는다 — 없으면 .src를 생략하거나 "확인 필요"로 두고, 빈 지표는 metric gap으로 비워 둔다. 계산한 수치(증감률·배수·평균)는 식으로 다시 확인한다. ⑬ 결론과 그 한계(.cav)는 같은 상자에 둔다.
[화면] ⑭ 한 장에 담기지 않으면 글자를 줄이지 말고 슬라이드를 나눈다. ⑮ 강조색은 하나(포인터로만), 상태는 색이 아니라 .bdg로 표시한다. ⑯ 내용 없는 큰 상자·장식용 빈 카드를 만들지 않는다. ⑰ 표지·statement·chapter를 뺀 본문 장은 화면의 절반 이상을 의미 있는 내용으로 채운다 — 단(cols)마다 한 문장으로 끝내지 말고 근거(수치·사례·비교·조건)를 2~4개 담는다. ⑱ 출력 형식에 나온 클래스만 쓴다 — 목록에 없는 클래스(예: hair-bignum·hair-bullets·hair-note)를 새로 만들면 디자인이 적용되지 않는다. 핵심 수치는 metrics, 단계·과제는 steps, 결정 요청은 ask, 발표 노트는 슬라이드에 넣지 않는다."""

SKILL_EXAMPLES = (
    "제목 고치기 — '경쟁사 5곳의 가격을 조사했다' → '경쟁사 평균 대비 18% 높은 가격이 "
    "이탈 1순위 원인이다' / 'Static Exporter와 Dynamic Exporter의 설정 방식을 비교한다' → "
    "'Static vs Dynamic Exporter' / '데이터가 말해 주는 것' → '분기 매출 추이'"
)
