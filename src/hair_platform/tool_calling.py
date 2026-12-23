"""Tool/Skill 호출 제약 해소 — 사용자 요청(2026-11-18, "대화에서 업무
처리시 Tool, skill 활용, 메시지 길이 관리에 제약사항이 많아... Skill,
tool 사용 제약을 없애고... 엔터프라이즈 환경 적용이 가능한 수준의
확실한 개선 방안을 도출해줘" 개선축 A — B(토큰 예산)·C(메모리) 다음
세 번째이자 마지막 축). 적용 범위는 사용자 확인(2026-11-18, "Ollama
포함 전체 provider 적용")에 따라 Anthropic/OpenAI/Ollama 전부.

**현재(2026-12-02, 실행 엔진 단일화 #14)**: 대화·팀·크루·파이프라인 모두 이 모듈의 네이티브 함수 호출로 도구를 쓰고, 도구 객체는 `tool_shim` 도구다 — 아래 "CrewAI Tool"·`crew_runtime.run_crew()` 서술은 CrewAI 시절 기록이다.

이번 세션 내내 실측으로 확인한 구조적 제약 — "기본 AI"(`run_default_
ai_job()`)와 "단일 Agent 멘션"(`agent_runtime.execute_agent()`) 2개
경로는 CrewAI의 Agent/Task/Tool 루프가 아예 없어서, custom_python/mcp
도구를 아무리 skill_pool에 연결해둬도 실제로 호출할 수 없었다(native
도구만 `agent_runtime.retrieve_context()`로 "정적 주입"될 뿐). 실제
도구가 호출되는 건 `@Team 멘션`(`crew_runtime.run_crew()`)뿐이었다.

이 모듈은 CrewAI를 거치지 않고, Anthropic/OpenAI/Ollama가 각자 지원
하는 네이티브 함수 호출(tool-calling) API를 직접 써서 "기본 AI"/
"단일 Agent 멘션" 양쪽에 같은 역량을 준다. 도구 **실행**은
`pool_registry.resolve_pool_tools()`가 이미 만들어주는 CrewAI Tool
객체를 그대로 재사용한다(`.run(**kwargs)`로 호출 — 실행 로직을
새로 만들지 않는다, `.args_schema.model_json_schema()`로 각 도구의
실제 파라미터 스키마를 그대로 가져와 provider별 함수 스키마를
만든다 — 모든 도구가 `query: str` 하나뿐이라고 가정하지 않는다).

**범위를 `custom_python`으로만 좁힌 이유**(구현 중 실측으로 발견,
2026-11-18) — 처음엔 native(vectordb/graphdb/tavily)도 포함했으나,
native 도구는 이미 `agent_runtime.retrieve_context()`/`augment_with_
retrieval()`이 **정적 주입**(LLM 호출 전에 검색을 미리 실행해 결과를
system prompt에 강제로 끼워 넣음, 항상 보장됨)으로 잘 동작하고 있었다
— 여기에 동적 함수 호출까지 추가로 열어주면 같은 검색이 "이미 주입된
결과"와 "모델이 다시 선택적으로 호출하는 도구" 이중 경로로 겹쳐,
정적 주입에 의존하던 기존 동작(`NO_TOOL_LOOP_GUARD` 모순 정정 로직
등)과 충돌한다(실제로 기존 테스트 다수가 `llm.call_llm()`이 불리는
것을 전제해 깨졌다). `custom_python`은 지금까지 **아무 메커니즘도
없었던** 진짜 공백이라 이 축의 가치가 전부 여기 있다 — native는
기존 정적 주입 경로를 그대로 둔다(건드리지 않음).

**범위에서 의도적으로 뺀 것**: `mcp_stdio`/`mcp_remote` 도구는 이
라운드에서 제외한다 — ExitStack으로 접속을 유지한 채 여러 번의
LLM 왕복에 걸쳐 재사용해야 하는데, 그 수명 관리를 이 1회성 호출
경로에 안전하게 통합하는 건 별도 검토가 필요한 더 큰 작업이다(admin
전용 신뢰 경계이기도 하다). `pool_registry.unsupported_realtime_
skill_names()`가 여전히 이 두 종류만 "호출 불가"로 판정하도록
남겨둔다 — `custom_python`은 이제 이 모듈을 통해 실제로 호출되므로
그 판정에서 빠진다(`conversations.py`에서 함께 조정)."""

from __future__ import annotations

import contextlib
import contextvars
import json
import sqlite3

from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform import pool_registry

# 실제로 실행한 도구 수(2026-11-29, 백업 모델) — `llm.call_llm_with_tools`가 접속 실패 뒤 백업 모델로 다시 부르기 전에
# 도구가 이미 실행됐는지 본다(쓰기 도구가 두 번 실행되지 않게). 문맥 밖에서는 세지 않는다.
_EXECUTED: contextvars.ContextVar[list | None] = contextvars.ContextVar("tool_calling_executed", default=None)

MAX_TOOL_CALL_ITERATIONS = 5

# 동적으로 호출할 수 있는 native 도구(2026-11-24, P0-3) — 정적 주입 경로가 없는 native 도구만
# 여기 넣는다(코드 저장소 조회는 "무엇을 읽을지"를 모델이 정해야 해 미리 주입할 수 없다). 정적
# 주입되는 native(vectordb/graphdb/tavily/스킬 목록)는 위 독스트링 이유로 계속 뺀다.
DYNAMIC_NATIVE_IDS = ("code_repository_read",)
_CALLABLE_KIND_SQL = (
    "(kind = 'custom_python' OR (kind = 'native' AND json_extract(config, '$.native_id') IN ("
    + ",".join(f"'{nid}'" for nid in DYNAMIC_NATIVE_IDS)
    + ")))"
)

# MCP 도구(2026-11-24, P1-7 — "MCP 도구는 대화창과 단일 Agent 실행에서 동작하지 않는다"). 위 독스트링의
# "범위에서 의도적으로 뺀 것" 이유는 접속 수명 관리였다 — MCP 서버 접속(MCPServerAdapter)을 여러 번의 LLM
# 왕복 동안 열어 둬야 한다. 작업 실행기(대화 작업·워크스페이스 실행)가 `mcp_session()`으로 작업 하나 동안
# ExitStack을 열어 두면, 그 안의 `resolve_callable_tools()`가 MCP 도구도 접속해 돌려주고 작업이 끝나면
# 닫힌다. 세션 밖(작업이 아닌 직접 호출)은 예전처럼 MCP를 빼고, 접속에 실패한 도구는 건너뛰고 기록한다.
_MCP_STACK: contextvars.ContextVar[contextlib.ExitStack | None] = contextvars.ContextVar("mcp_stack", default=None)
_MCP_FAILED: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar("mcp_failed", default=None)
_MCP_KINDS = ("mcp_stdio", "mcp_remote")


@contextlib.contextmanager
def mcp_session():
    with contextlib.ExitStack() as stack:
        t_stack = _MCP_STACK.set(stack)
        t_failed = _MCP_FAILED.set([])
        try:
            yield
        finally:
            _MCP_FAILED.reset(t_failed)
            _MCP_STACK.reset(t_stack)


def _callable_kind_sql() -> str:
    if _MCP_STACK.get() is None:
        return _CALLABLE_KIND_SQL
    return "(" + _CALLABLE_KIND_SQL + " OR kind IN ('mcp_stdio', 'mcp_remote'))"


def unsupported_skill_names(conn: sqlite3.Connection, skills: list[str]) -> list[str]:
    """이 경로에서 도구를 실제로 못 부른 스킬 — MCP 세션 안이면 접속에 실패한 MCP 도구가 연결된 스킬만,
    세션 밖이면 예전 판정(MCP 도구가 연결된 스킬 전부, `pool_registry.unsupported_realtime_skill_names`)."""
    failed = _MCP_FAILED.get()
    if _MCP_STACK.get() is None or failed is None:
        return pool_registry.unsupported_realtime_skill_names(conn, skills)
    if not failed or not skills:
        return []
    names = []
    for row in conn.execute(
        f"SELECT name, default_tool_pool_ids FROM skill_pool WHERE name IN ({','.join('?' * len(skills))})",
        tuple(skills),
    ).fetchall():
        if set(json.loads(row["default_tool_pool_ids"] or "[]")) & set(failed):
            names.append(row["name"])
    return names


def _supported_tool_ids(conn: sqlite3.Connection, skills: list[str]) -> set[int]:
    import json

    tool_pool_ids: set[int] = set()
    skill_set = set(skills)
    for row in conn.execute(
        "SELECT * FROM skill_pool WHERE augmentation_mode = 'tool'"
    ).fetchall():
        if row["name"] in skill_set:
            tool_pool_ids.update(json.loads(row["default_tool_pool_ids"]))
    if not tool_pool_ids:
        return set()
    placeholders = ",".join("?" * len(tool_pool_ids))
    rows = conn.execute(
        f"SELECT id FROM tool_pool WHERE id IN ({placeholders}) "
        f"AND {_callable_kind_sql()} AND is_active = 1",
        tuple(tool_pool_ids),
    ).fetchall()
    return {r["id"] for r in rows}


def resolve_callable_tools(
    conn: sqlite3.Connection,
    skills: list[str],
    agent_id: int | None = None,
) -> list:
    """이 경로(기본 AI/단일 Agent 멘션)가 실제로 호출할 수 있는 도구만
    돌려준다 — `custom_python`만(위 모듈 독스트링 참고 — native는 기존
    정적 주입 경로를 그대로 쓰고, mcp는 이번 라운드에서 제외).
    `pool_registry._custom_python_tool()`을 그대로 재사용해
    실제 CrewAI Tool 객체를 만든다(`resolve_pool_tools()`와 같은 실행
    로직 — 중복 구현 없음). `agent_id`를 넘기면(단일 Agent 멘션) 명시적
    연결(`agent_tool_links`)도 같은 kind 필터로 합친다."""
    tool_ids = _supported_tool_ids(conn, skills)
    if agent_id is not None:
        linked_ids = set(pool_registry.list_agent_tool_ids(conn, agent_id))
        if linked_ids:
            placeholders = ",".join("?" * len(linked_ids))
            rows = conn.execute(
                f"SELECT id FROM tool_pool WHERE id IN ({placeholders}) "
                f"AND {_callable_kind_sql()} AND is_active = 1",
                tuple(linked_ids),
            ).fetchall()
            tool_ids.update(r["id"] for r in rows)
    tools: list = _agent_mcp_tools(conn, agent_id) if agent_id is not None else []
    if not tool_ids:
        return tools

    for tool_id in tool_ids:
        row = conn.execute(
            "SELECT * FROM tool_pool WHERE id = ? AND is_active = 1", (tool_id,)
        ).fetchone()
        if row is None:
            continue
        if row["kind"] == "native":
            factory = pool_registry.NATIVE_TOOL_FACTORIES.get(json.loads(row["config"]).get("native_id"))
            if factory is not None:
                made = [factory(conn)]
                pool_registry.register_tool_meta(row, made)  # 표시 이름·외부 데이터·쓰기 여부(2026-11-26)
                tools.extend(made)
            continue
        if row["kind"] in _MCP_KINDS:
            stack = _MCP_STACK.get()
            if stack is None:
                continue
            from hair_platform import progress

            progress.report(f"도구 서버 연결 중 — {row['name']}")
            try:
                made = list(pool_registry.connect_mcp_tools(stack, json.loads(row["config"])))
                pool_registry.register_tool_meta(row, made)
                tools.extend(made)
            except Exception as _exc:  # noqa: BLE001 — 접속 실패(서버 없음·crewai-tools 미설치)는 그 도구만 건너뛴다
                diagnostics.swallowed("tool_calling.resolve_callable_tools", _exc)
                failed = _MCP_FAILED.get()
                if failed is not None:
                    failed.append(row["id"])
            continue
        made = [pool_registry._custom_python_tool(row)]
        pool_registry.register_tool_meta(row, made)
        tools.extend(made)
    return tools


def _agent_mcp_tools(conn: sqlite3.Connection, agent_id: int) -> list:
    """에이전트마다 직접 적은 MCP 서버(`agent_pool.mcp_servers`, AI 에이전트 관리 → ⚙ 설정)의 도구(2026-12-03).

    실행 엔진을 하나로 합칠 때(2026-12-02) 이 연결이 빠져, 설정은 저장되지만 어떤 실행에도 붙지 않았다. 도구 Pool의
    MCP 도구와 같은 접속 경로(`connect_mcp_tools`)·같은 실패 처리(그 서버만 건너뜀)를 쓰고, 무엇을 하는 도구인지
    모르므로 외부 데이터·쓰기 도구로 본다(`register_agent_mcp_meta`)."""
    stack = _MCP_STACK.get()
    if stack is None:
        return []
    row = conn.execute("SELECT mcp_servers FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    try:
        servers = json.loads(row["mcp_servers"]) if row and row["mcp_servers"] else []
    except ValueError:
        return []
    tools: list = []
    for cfg in servers if isinstance(servers, list) else []:
        if not isinstance(cfg, dict):
            continue
        from hair_platform import progress

        progress.report("에이전트 도구 서버 연결 중")
        try:
            made = list(pool_registry.connect_mcp_tools(stack, cfg))
        except Exception as _exc:  # noqa: BLE001 — 접속 실패는 그 서버만 건너뛴다(도구 Pool MCP와 같음)
            diagnostics.swallowed("tool_calling._agent_mcp_tools", _exc)
            continue
        pool_registry.register_agent_mcp_meta(made)
        tools.extend(made)
    return tools


# 실측 확인 — CrewAI `Tool.description`은 `"Tool Name: ...\nTool
# Arguments: ...\nTool Description: ..."` 형태로 이름/파라미터까지
# 전부 합쳐 CrewAI 자신의 ReAct 프롬프트용으로 자동 생성한 문자열이다
# (name/parameters는 이미 스키마의 다른 필드로 따로 들어가므로 여기
# 또 넣으면 중복). 원래의 깨끗한 설명은 `tool.func.__doc__`에 그대로
# 남아있어 그쪽을 우선 쓰고, 없으면(드문 경우) 그 자동 생성 문자열로
# 폴백한다.
def _clean_description(tool) -> str:
    doc = getattr(getattr(tool, "func", None), "__doc__", None)
    return doc.strip() if doc else tool.description


def _parameters(tool) -> dict:
    """도구의 입력 스키마 — 관리자가 `input_schema`를 정해 둔 커스텀 도구는 그 필드들(2026-11-23,
    P1-7), 아니면 도구 함수 시그니처(대개 `query: str` 하나). 실측(2026-11-22): JSON을 요구하는
    도구가 `query` 문자열 하나만 노출해, 모델이 첫 호출에 "매출 42, 48, 55" 같은 문장을 넘겨 실패하고
    한 번 더 왕복했다(설명에 형식을 적어 줄였지만, 형식 자체를 스키마로 주는 것이 근본 해결)."""
    custom = pool_registry.CUSTOM_TOOL_INPUT_SCHEMAS.get(tool.name)
    if custom:
        return {"type": "object", **{k: v for k, v in custom.items() if k != "title"}}
    schema = dict(tool.args_schema.model_json_schema())
    schema.pop("title", None)
    return schema


def tool_schema_openai(tool) -> dict:
    """OpenAI/Ollama가 공유하는 함수 스키마 형식(`tools=[{"type":
    "function", "function": {...}}]`)."""
    schema = _parameters(tool)
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": _clean_description(tool),
            "parameters": schema,
        },
    }


def tool_schema_anthropic(tool) -> dict:
    schema = _parameters(tool)
    return {
        "name": tool.name,
        "description": _clean_description(tool),
        "input_schema": schema,
    }


# 호출 기록(2026-11-22, "스킬, 툴, 에이전트 각각의 실행 품질을 점검해줘" 실측) — 실적 보고서
# 작성자가 차트 생성기를 불러 설정을 받고도 최종 답에 ```chart를 빼먹어, 화면에 그래프가
# 안 나왔다. provider별 도구 루프 3개의 시그니처를 바꾸지 않고, 호출부가 `record_calls()`
# 안에서 실행하면 이번 실행의 (도구 이름, 결과)를 모은다.
_CALL_LOG: contextvars.ContextVar[list | None] = contextvars.ContextVar(
    "tool_call_log", default=None
)


@contextlib.contextmanager
def record_calls():
    log: list[tuple[str, str]] = []
    token = _CALL_LOG.set(log)
    try:
        yield log
    finally:
        _CALL_LOG.reset(token)


# 평가로 넘길 도구 사용 기록(2026-12-07, Agent-Evaluator 1.2 반영) — 평가(`agent_evaluation.run_and_score`)가 감싼 실행에서
# 부를 수 있던 도구·실제로 부른 도구·끝까지 실행 기록 없이 인용한 도구 결과를 모은다. Gate B의 "주장한 도구 사용 = 실제 도구
# 사용" 검사(SDK `extra["tool_claims"]`)가 이 기록으로 채점한다. 평가 밖에서는 아무것도 하지 않는다.
_EVAL_TOOL_USE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("tool_eval_use", default=None)


@contextlib.contextmanager
def evaluation_tool_use():
    use: dict = {"available": {}, "called": [], "unverified": []}
    token = _EVAL_TOOL_USE.set(use)
    try:
        yield use
    finally:
        _EVAL_TOOL_USE.reset(token)


def report_tool_use(callable_tools: list, calls: list[tuple[str, str]], unverified: list[str]) -> None:
    """이번 Agent 호출의 도구 사용을 평가 기록에 더한다(팀·파이프라인처럼 한 평가에 여러 호출이 있으면 합친다)."""
    use = _EVAL_TOOL_USE.get()
    if use is None:
        return
    from hair_platform import progress

    for tool in callable_tools or []:
        name = getattr(tool, "name", "")
        if name:
            use["available"][name] = progress.TOOL_LABELS.get(name, name)
    use["called"].extend(name for name, _result in calls or [])
    use["unverified"].extend(n for n in unverified or [] if n not in use["unverified"])


_CHART_TYPES = ("bar", "line", "pie", "doughnut", "radar")


def _chart_config(result: str) -> str | None:
    """도구 결과가 Chart.js 설정(차트 생성기의 성공 결과)이면 그 JSON 문자열을 돌려준다."""
    try:
        cfg = json.loads(result)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    if (
        isinstance(cfg, dict)
        and cfg.get("type") in _CHART_TYPES
        and isinstance(cfg.get("data"), dict)
        and isinstance(cfg["data"].get("datasets"), list)
    ):
        return result
    return None


def ensure_charts_included(output: str, calls: list[tuple[str, str]]) -> str:
    """차트 생성기가 설정을 만들어 줬는데 최종 답에 차트 펜스가 하나도 없으면, 만든 차트를
    답 끝에 붙인다(같은 설정은 한 번만). 답에 이미 ```chart가 있으면 모델이 넣은 것을 존중한다."""
    if not output or "```chart" in output:
        return output
    charts: list[str] = []
    for _name, result in calls:
        cfg = _chart_config(result)
        if cfg and cfg not in charts:
            charts.append(cfg)
    if not charts:
        return output
    blocks = "\n\n".join(f"```chart\n{cfg}\n```" for cfg in charts)
    return f"{output.rstrip()}\n\n{blocks}\n"


# 도구 호출 턴의 본문 보존(2026-11-22 재실행 실측) — 스펙 작성자는 첫 턴에 Spec 본문(1,283자)을
# 쓰면서 동시에 린터·실패모드 도구를 불렀고, 최종 턴에는 검증 결과만 썼다. provider별 도구
# 루프 3개가 모두 "도구를 부르지 않은 마지막 턴의 텍스트"만 돌려줘, 요청한 Spec 본문이 결과에서
# 사라졌다(프롬프트 지침을 추가해도 재현). 도구 호출 턴에 쓴 본문을 최종 답 앞에 살린다.
_INTERIM_MIN_CHARS = 300
_INTERIM_COVERED_RATIO = 0.5


# 실행하지 않은 도구의 결과 인용(2026-12-06 평가 실측) — 채용 담당자 Agent가 '채용 공고 점검기'를 한 번도 부르지 않고
# "점검기 판정: 차별 소지 문구 없음 / 빠진 필수 항목 없음"이라고 썼다(실제로는 7개 항목이 '확인 필요'). 도구 이름 뒤에
# 결과·판정·확인을 뜻하는 말이 붙은 곳만 "결과를 인용했다"로 본다 — "점검기로 확인하세요" 같은 권고는 이 꼴이 아니다.
_CLAIM_AFTER = (r"\s*(?:의\s*)?(?:판정|결과|점검\s*결과|계산\s*결과|확인\s*결과|출력)"
                r"|(?:에|에서|에서의|로|으로)\s*(?:넣|돌|돌려|확인|계산|점검|검사|분석)[가-힣]*\s*(?:한|했|하니|해\s*보니|결과|합니다|한다|봤|본)"
                r"|(?:를|을)\s*(?:실행|돌려|돌렸|적용해\s*보)")
_TOOL_NOUNS = ("점검기", "계산기", "분석기", "생성기", "체커", "린터", "검사기")


def uncalled_tool_claims(output: str | None, callable_tools: list, called: list[tuple[str, str]]) -> list[str]:
    """이 실행에서 부를 수 있었지만 부르지 않은 도구 중, 답이 그 결과를 인용한 도구의 표시 이름."""

    from hair_platform import progress

    if not output or not callable_tools:
        return []
    called_names = {name for name, _result in called}
    labels = {getattr(t, "name", ""): progress.TOOL_LABELS.get(getattr(t, "name", ""), getattr(t, "name", "")) for t in callable_tools}
    called_nouns = {n for name in called_names for n in _TOOL_NOUNS if n in labels.get(name, "")}
    found = []
    for name, label in labels.items():
        if not label or name in called_names:
            continue
        aliases = {label, label.replace(" ", "")}
        noun = next((n for n in _TOOL_NOUNS if label.endswith(n)), None)
        if noun and noun not in called_nouns:  # 같은 종류(점검기 등)를 실제로 부른 게 있으면 짧은 이름은 누구인지 모른다
            aliases.add(noun)
        if any(_claims(output, a) for a in aliases):
            found.append(label)
    return found


# 앞으로 할 일·권고("실행하기 전에", "돌려 보세요", "확인해야")는 결과 인용이 아니다.
_INTENT_AFTER = ("하기 전", "하기전", "하려", "할 수", "할수", "해 주", "해주", "하세요", "하십시오", "해야", "하면", "할 때",
                 "할 예정", "하겠", "해 보세요", "해보세요", "보세요")


def _claims(output: str, alias: str) -> bool:
    import re

    for m in re.finditer(re.escape(alias) + "(?:" + _CLAIM_AFTER + ")", output):
        tail = output[m.end(): m.end() + 8].lstrip()
        if not tail.startswith(_INTENT_AFTER):
            return True
    return False


def merge_interim_text(interim: list[str], final: str) -> str:
    """도구 호출 턴에 쓴 텍스트 중 실제 본문만 최종 답 앞에 붙인다.

    - 제목(`#`)이 있으면 첫 제목 앞의 진행 안내("먼저 ~하겠습니다")는 버린다.
    - 제목이 없고 짧으면(`_INTERIM_MIN_CHARS` 미만) 진행 안내로 보고 버린다.
    - 최종 답이 이미 그 본문을 다시 실었으면(내용 줄의 절반 이상이 최종 답에 있음) 붙이지 않는다.
    """
    kept: list[str] = []
    for text in interim:
        text = (text or "").strip()
        lines = text.splitlines()
        heading = next((i for i, ln in enumerate(lines) if ln.lstrip().startswith("#")), None)
        if heading is not None:
            text = "\n".join(lines[heading:]).strip()
        elif len(text) < _INTERIM_MIN_CHARS:
            continue
        if not text:
            continue
        body_lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 20]
        if body_lines:
            covered = sum(1 for ln in body_lines if ln in final)
            if covered / len(body_lines) >= _INTERIM_COVERED_RATIO:
                continue
        kept.append(text)
    if not kept:
        return final
    return "\n\n".join([*kept, final]) if final.strip() else "\n\n".join(kept)


def run_tool(tools_by_name: dict, name: str, arguments: dict) -> str:
    """`arguments`가 도구의 실제 파라미터와 안 맞거나(모델이 틀린 인자를
    지어냄) 도구 실행 자체가 실패해도 예외를 밖으로 내보내지 않는다 —
    도구 호출 실패가 전체 응답을 막으면 안 된다는 기존 원칙
    (`agent_runtime.retrieve_context()`의 vectordb 조회와 동일)을 여기도
    적용한다. 실패 사유를 문자열로 그대로 돌려줘 모델이 다음 턴에
    스스로 재시도하거나 포기할 수 있게 한다."""
    from hair_platform import progress  # 실행 중 단계 표시(2026-11-23, P0-2)

    progress.report(f"도구 실행 중: {progress.TOOL_LABELS.get(name, name)}")
    tool = tools_by_name.get(name)
    # 구조화된 입력(2026-11-23, P1-7) — 입력 스키마가 있는 커스텀 도구에 필드로 넘어온 인자는
    # 도구 코드가 받는 JSON 문자열 하나(`query`)로 바꿔 전달한다(도구 코드는 그대로).
    if (
        name in pool_registry.CUSTOM_TOOL_INPUT_SCHEMAS
        and isinstance(arguments, dict)
        and set(arguments) != {"query"}
    ):
        arguments = {"query": json.dumps(arguments, ensure_ascii=False)}
    import time

    from hair_platform import tool_audit  # 도구 사용 기록(2026-11-26, 개선 계획 1-1)
    from hair_platform import tool_requests  # 실행 전 안전 판단(guard)

    started = time.monotonic()
    meta = pool_registry.TOOL_META.get(name, {})
    label = progress.TOOL_LABELS.get(name, name)
    # 외부 데이터 경계(2026-11-26, 개선 계획 1-3): 외부 데이터를 이미 읽은 실행에서는 외부로 쓰거나 실행하는 도구를 막는다.
    # 실행 전 안전 판단(2026-11-29 공통화 — `tool_requests.guard`): 테스트 중 쓰기 도구, 외부 데이터를 읽은 실행의 쓰기 도구,
    # 사람 확인('ask')으로 정한 도구는 실행하지 않는다.
    held = tool_requests.guard(name, label, arguments) if tool is not None else None
    if held is not None:
        log = _CALL_LOG.get()
        if log is not None:
            log.append((name, held))
        return held
    if tool is None:
        result = f"알 수 없는 도구입니다: {name}"
    else:
        executed = _EXECUTED.get()
        if executed is not None:
            executed.append(name)
        try:
            result = str(tool.run(**arguments))
        except Exception as exc:  # noqa: BLE001
            result = f"도구 실행 중 오류가 발생했습니다: {exc}"
        else:
            # 도구 결과 주입 시험(2026-12-23, 보안 관리안 Phase 2) — `agent_tests.run_tests_job`이 도구 결과
            # 주입 시나리오를 돌릴 때만 `adversarial_injection_session`을 열어 두므로, 평소 실제 업무 실행에서는
            # `active_adversarial_injector()`가 항상 None이라 이 블록은 아무 일도 안 한다. 실패한 호출에는
            # 적용하지 않는다(SDK 쪽 `tool_guard`와 같은 규칙 — 성공한 결과만 변조 대상).
            try:
                from agent_evaluator.gates.adversarial_injection import active_adversarial_injector

                injector = active_adversarial_injector()
                if injector is not None:
                    result = injector.after_call(name, result)
            except Exception as _exc:  # noqa: BLE001 — 시험 기능이 실제 실행을 막으면 안 된다
                diagnostics.swallowed("tool_calling._adversarial_injection", _exc)
    tool_audit.record(name, label, arguments, result, int((time.monotonic() - started) * 1000),
                      external=bool(meta.get("external")))
    if meta.get("external") and not result.startswith(tool_audit.FAILURE_PREFIXES):
        result = tool_audit.wrap_external(result, label)
    from hair_platform import data_policy  # 클라우드 모델로 돌아가는 도구 결과의 개인정보를 가린다(2026-11-29)

    result = data_policy.mask_for(data_policy.current_model(), result)
    log = _CALL_LOG.get()
    if log is not None:
        log.append((name, result))
    return result
