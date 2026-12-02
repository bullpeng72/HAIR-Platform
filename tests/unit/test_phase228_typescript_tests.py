"""TypeScript 결과물 테스트 실행(2026-12-01) — 예전엔 TypeScript·JSX는 구조·구문까지만 봤다. Node 22의 형식 지우기로
형식 표기만 쓴 TypeScript는 실제로 실행하고, enum 같은 TS 전용 문법은 실패가 아니라 "측정 안 함"으로 알린다."""

from __future__ import annotations

import shutil

import pytest

from hair_platform import code_tests

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None or not code_tests.node_supports_typescript(),
                                reason="node가 없거나 TypeScript 실행을 지원하지 않는 버전(22.6 미만)")

TS_OUTPUT = '''`src/price.ts`
```ts
export function total(items: { price: number; qty: number }[]): number {
  return items.reduce((s: number, i) => s + i.price * i.qty, 0);
}
```

```typescript
// price.test.ts
import { test } from "node:test";
import assert from "node:assert";
import { total } from "../src/price";

test("sums price x qty", () => {
  const n: number = total([{ price: 2, qty: 3 }, { price: 1, qty: 1 }]);
  assert.strictEqual(n, 7);
});
test("empty is zero", () => { assert.strictEqual(total([]), 0); });
```
'''


@pytest.fixture
def local_run(monkeypatch):
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name == "docker" else real_which(name))
    monkeypatch.setenv("HAIR_ALLOW_LOCAL_CODE_RUN", "1")


def test_typescript_blocks_become_ts_files():
    files = code_tests.extract_js_files(TS_OUTPUT)
    assert set(files) == {"price.mts", "price.test.mts"}  # import/export 문법 → .mts
    assert '"./price.mts"' in files["price.test.mts"]
    tsx = "```tsx\n// App.tsx\nexport default () => <div/>;\n```\n```ts\n// App.test.tsx\ntest('x', () => {});\n```"
    assert code_tests.extract_js_files(tsx) == {}  # TSX는 실행 대상이 아니다


@needs_node
def test_typescript_tests_run_and_fail_correctly(local_run):
    g = code_tests.compute_test_execution(TS_OUTPUT)
    assert g["status"] == "pass" and g["total"] == 2 and g["passed_count"] == 2, g
    broken = TS_OUTPUT.replace("s + i.price * i.qty", "s + i.price")
    g = code_tests.compute_test_execution(broken)
    assert g["status"] == "fail" and "sums price x qty" in g["failures"][0]["test"]


@needs_node
def test_ts_only_syntax_is_not_measured_rather_than_failed(local_run):
    out = ('```ts\n// color.test.ts\nimport { test } from "node:test";\nenum Color { Red, Blue }\n'
           'test("x", () => { if (Color.Red !== 0) throw new Error("no"); });\n```')
    g = code_tests.compute_test_execution(out)
    assert g["languages"]["node"].get("not_measured") is True, g
    assert "TypeScript 전용 문법" in g["languages"]["node"]["reason"]
    assert g["passed"] is True


def test_docker_command_enables_type_stripping(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd

        class P:
            stdout = '{"total": 0, "passed": 0, "failures": []}'
            stderr = ""
        return P()

    monkeypatch.setattr(code_tests.subprocess, "run", fake_run)
    code_tests.run_js_tests(code_tests.extract_js_files(TS_OUTPUT), "docker")
    assert "--experimental-strip-types" in seen["cmd"] and "--network=none" in seen["cmd"]


def test_old_local_node_reports_not_measured(local_run, monkeypatch):
    monkeypatch.setattr(code_tests, "node_supports_typescript", lambda: False)
    g = code_tests.compute_test_execution(TS_OUTPUT)
    if NODE is None:
        return  # node가 없으면 그 이유가 먼저
    assert g["languages"]["node"]["not_measured"] is True and "22.6" in g["languages"]["node"]["reason"]
