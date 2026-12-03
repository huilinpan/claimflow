"""ClaimFlow MCP Server：把 5 个只读工具暴露给任意 MCP 客户端。

启动（stdio，供 Claude Desktop / Trae 等客户端拉起）：
    python mcp_server.py

工具全部只读，不会创建、修改或删除任何数据。写操作（建 OA 草稿、通知、
状态流转）仍然只由 agent.py 在决策之后执行。
"""

from typing import Any

from mcp.server.mcpserver import MCPServer

from claimflow import __version__, storage, tools

server = MCPServer(
    name="claimflow",
    version=__version__,
    instructions=(
        "ClaimFlow 企业费用报销只读工具集，提供预算查询、制度检索、发票查重、"
        "税务验真和发票结构化抽取。所有工具只读，不会修改数据。"
    ),
)

_initialized = False


def _conn():
    global _initialized
    if not _initialized:
        storage.init_db()
        _initialized = True
    return storage.get_conn()


@server.tool()
def query_budget(department: str, project: str, amount: float = 0) -> dict[str, Any]:
    """查询部门项目预算，返回总额、已用、冻结、剩余，以及 amount 是否在剩余额度内。"""
    conn = _conn()
    try:
        return tools.query_budget(conn, department, project, float(amount))
    finally:
        conn.close()


@server.tool()
def search_policy(query: str, top_k: int = 3) -> dict[str, Any]:
    """按关键词检索差旅、发票、审批制度，返回最相关的条款摘要和命中分数。"""
    conn = _conn()
    try:
        top_k = max(1, min(int(top_k), 10))
        results = tools.search_policy(conn, query, top_k)
        return {"query": query, "count": len(results), "results": results}
    finally:
        conn.close()


@server.tool()
def check_duplicate(invoice_no: str, exclude_invoice_id: str = "") -> dict[str, Any]:
    """按发票号码查重；exclude_invoice_id 用于排除当前发票自身。"""
    conn = _conn()
    try:
        invoice = {"invoice_no": invoice_no, "id": exclude_invoice_id or ""}
        duplicate = tools.check_duplicate(conn, invoice)
        return {"invoice_no": invoice_no, "duplicated": duplicate is not None, "duplicate": duplicate}
    finally:
        conn.close()


@server.tool()
def verify_invoice(invoice_no: str) -> dict[str, Any]:
    """调用模拟税务平台验真；以 ERR- 开头的发票号会模拟平台超时。"""
    conn = _conn()
    try:
        return tools.verify_invoice(conn, invoice_no)
    except tools.ToolError as exc:
        return {"invoice_no": invoice_no, "valid": False, "error": exc.code, "message": exc.message}
    finally:
        conn.close()


@server.tool()
def extract_invoice(invoice_no: str) -> dict[str, Any]:
    """按发票号读取数据库中的发票，返回结构化字段、缺失字段和置信度。"""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT * FROM invoices WHERE invoice_no = ? ORDER BY id LIMIT 1",
            (invoice_no,),
        ).fetchone()
        if not row:
            return {"found": False, "invoice_no": invoice_no, "message": "发票不存在"}
        invoice = dict(row)
        extracted = tools.extract_invoice(invoice)
        return {"found": True, "invoice_id": invoice["id"], "invoice_no": invoice_no, **extracted}
    finally:
        conn.close()


if __name__ == "__main__":
    server.run(transport="stdio")
