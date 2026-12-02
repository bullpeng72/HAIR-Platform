"""테스트용 MCP 서버(stdio) — `tests/unit/test_phase240_mcp_client.py`가 하위 프로세스로 띄운다(네트워크 없음)."""

from mcp.server.fastmcp import FastMCP

server = FastMCP("hair-test")


@server.tool()
def add(a: int, b: int) -> str:
    """두 수를 더한다."""
    return str(a + b)


@server.tool()
def fail(reason: str) -> str:
    """항상 실패한다."""
    raise ValueError(reason)


if __name__ == "__main__":
    server.run()
