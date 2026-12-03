// 화면 JS 파일별 의존 검사(2026-12-02, 아키텍처 점검 #10 — `scripts/js_deps.py`·`scripts/lint_js.py`).
// 30개 파일은 한 <script>로 이어 붙어 서로의 최상위 이름을 그대로 쓴다. 파일마다 머리에 쓰는 이름(`/* global … */`)과
// 내주는 이름(`/* exported … */`)을 적고, 파일 하나씩 검사해 적지 않은 이름을 쓰거나(no-undef) 아무도 안 쓰는 이름을
// 내주면(no-unused-vars) 오류로 잡는다 — 파일 사이 의존이 머리에 드러나고 어긋나면 CI가 막는다.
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
        hljs: "readonly", marked: "readonly", DOMPurify: "readonly", mermaid: "readonly", Chart: "readonly",
        Drawflow: "readonly", Diff: "readonly", CodeMirror: "readonly",
      },
    },
    rules: {
      "no-undef": "error",
      "no-unused-vars": ["error", { vars: "local", args: "none", caughtErrors: "none", varsIgnorePattern: "^_" }],  // 내주는 목록은 js_deps --check가 맞춘다
      // 파일 하나만 보므로 다른 규칙(빈 블록 등)은 이어 붙인 덩어리 검사(eslint.config.mjs)가 맡는다.
      "no-empty": "off", "no-useless-escape": "off", "no-prototype-builtins": "off", "no-control-regex": "off",
      "no-cond-assign": "off", "no-fallthrough": "off", "no-case-declarations": "off", "no-misleading-character-class": "off",
    },
  },
];
