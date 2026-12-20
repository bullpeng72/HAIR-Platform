"""팀·크루 실행 테스트용 가짜 모델 호출(2026-12-02, #14 E2 — 팀·크루가 직접 호출 엔진 `team_runtime`으로 바뀜).

예전 테스트는 CrewAI의 `Crew.kickoff`를 바꿔 끼웠다. 이제 참여자 한 명이 `agent_runtime.execute_agent` 한 번이라, 그 함수를
바꿔 끼우고 참여자 순서대로 정해 둔 결과를 돌려준다(모자라면 마지막 값을 되풀이). 받은 호출(`agent_id`·프롬프트)을 기록한다."""

from __future__ import annotations

from unittest.mock import patch


class EngineCalls(list):
    def prompts_for(self, agent_id: int) -> list[str]:
        return [c["prompt"] for c in self if c["agent_id"] == agent_id]


def fake_engine(outputs: list[str] | None = None, *, error: BaseException | None = None, fail_at: int | None = None,
                retrieved: list[str | None] | None = None):
    """`with fake_engine(["A 결과", "B 결과"]) as calls:` — `error`면 첫 호출부터, `fail_at=n`이면 n번째(0부터) 호출에서 실패.
    `retrieved`(KNW-02, 2026-12-20)는 호출 순서대로 `retrieval_sink`에 채울 조회 결과 — 호출부가 sink를 안 넘기면 무시한다."""
    calls = EngineCalls()
    outs = list(outputs or ["결과"])
    rets = list(retrieved or [])

    def _execute(conn, agent_id, actor_id, prompt, provider=None, model=None, **kwargs):
        index = len(calls)
        calls.append({"agent_id": agent_id, "prompt": prompt, "provider": provider, "model": model})
        if error is not None and (fail_at is None or index >= fail_at):
            raise error
        sink = kwargs.get("retrieval_sink")
        if sink is not None and index < len(rets):
            sink["retrieved_context"] = rets[index]
        return outs[index] if index < len(outs) else outs[-1]

    class _Ctx:
        def __enter__(self):
            self._p = patch("hair_platform.agent_runtime.execute_agent", side_effect=_execute)
            self._p.__enter__()
            return calls

        def __exit__(self, *exc):
            return self._p.__exit__(*exc)

    return _Ctx()
