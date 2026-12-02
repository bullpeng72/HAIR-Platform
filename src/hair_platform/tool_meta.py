"""도구 호출 이름 → 표시 이름·보안 속성(외부·부작용·사람 확인·감시) 표(2026-12-02, 계층 정리 #4 2단계 — 서로 부르던 두 모듈의 순환 제거).

예전엔 `pool_registry.TOOL_META`에 있어, 도구 감사(`tool_audit`)가 그 표를 읽으려고 `pool_registry`를 거꾸로 불렀다.
표 자체만 이 기반 모듈로 옮겼다 — `pool_registry.TOOL_META`는 같은 객체라 예전 이름도 그대로 동작한다(채우는 일은
여전히 `pool_registry.register_tool_meta`)."""

from __future__ import annotations

TOOL_META: dict[str, dict] = {}
