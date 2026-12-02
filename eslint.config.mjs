// 웹 화면 JS 정적 검사(2026-12-02, SW 아키텍처·QC 점검 #10). 화면 코드는 빌드 없이 `webui_assets/js/*.js` 30개를
// `js/ORDER` 순서로 이어 붙여 한 <script>로 넣는다 — 파일마다 따로 검사하면 다른 파일의 함수를 모두 "정의 안 됨"으로
// 잘못 잡으므로, scripts/lint_js.py가 이어 붙인 한 덩어리(브라우저가 실제로 받는 것)를 검사하고 줄 번호를 원래 파일로 되돌린다.
import js from "@eslint/js";
import globals from "globals";

export default [
  js.configs.recommended,
  {
    files: ["**/*.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "script",
      globals: {
        ...globals.browser,
        // CDN 라이브러리(index.html)
        hljs: "readonly", marked: "readonly", DOMPurify: "readonly", mermaid: "readonly", Chart: "readonly",
        Drawflow: "readonly", Diff: "readonly", CodeMirror: "readonly",
      },
    },
    rules: {
      // 한 스크립트로 이어 붙이므로 파일 사이에서 같은 이름을 다시 선언하면 뒤 것이 앞 것을 조용히 덮는다 — 반드시 잡는다.
      "no-redeclare": "error",
      // 쓰이지 않는 값은 경고(이어 붙인 덩어리라 다른 파일에서 쓰는 최상위 함수는 정상적으로 "쓰임"으로 잡힌다).
      "no-unused-vars": ["warn", { args: "none", caughtErrors: "none", varsIgnorePattern: "^_" }],
    },
  },
];
