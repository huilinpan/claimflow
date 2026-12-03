"""Agent 工具集：抽取、验真、查重、检索制度、查预算、建草稿、通知。

每个工具都是普通 Python 函数，输入输出都是字典，方便 v1 直接包成
Function Calling / MCP Tool。
"""

import uuid
from datetime import date

from . import storage
from .money import normalize_amount


class ToolError(Exception):
    """工具调用失败时抛出，code 用于上层决定降级策略。"""

    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def extract_invoice(invoice):
    """工具 1：把发票原始字段整理成结构化结果，并报告缺失字段。"""
    required = ["invoice_no", "invoice_date", "seller", "amount", "tax_no"]
    fields = {f: invoice.get(f) for f in required}
    fields["amount"] = normalize_amount(fields.get("amount"))
    missing = [f for f in required if fields.get(f) in (None, "", 0)]
    confidence = 0.99 if not missing else round(0.55 + 0.08 * (len(required) - len(missing)), 2)
    return {"fields": fields, "missing": missing, "confidence": confidence}


def verify_invoice(conn, invoice_no):
    """工具 2：调用税务平台验真（v0 用模拟实现）。"""
    if not invoice_no:
        raise ToolError("missing_invoice_no", "发票号码为空，无法验真")
    if str(invoice_no).startswith("ERR-"):
        raise ToolError("verify_timeout", "税务平台超时，请稍后重试")
    return {
        "invoice_no": invoice_no,
        "valid": True,
        "platform": "mock-tax-platform",
        "latency_ms": 120,
    }


def check_duplicate(conn, invoice):
    """工具 3：按发票号码查重，返回已经存在的另一张发票或 None。"""
    invoice_no = invoice.get("invoice_no")
    if not invoice_no:
        return None
    row = conn.execute(
        "SELECT * FROM invoices WHERE invoice_no = ? AND id != ? LIMIT 1",
        (invoice_no, invoice.get("id")),
    ).fetchone()
    return dict(row) if row else None


def search_policy(conn, query, top_k=3):
    """工具 4：检索制度库。PostgreSQL 优先向量检索，失败或空结果回退 n-gram 关键词。"""
    if getattr(conn, "is_postgres", False):
        try:
            results = storage.search_policies_vector(conn, query, top_k)
            if results:
                return results
        except Exception:
            pass
    return storage.search_policies_keyword(conn, query, top_k)


def query_budget(conn, department, project, amount=0):
    """工具 5：查询项目预算，返回总额、已用、冻结、剩余、是否充足。"""
    row = conn.execute(
        "SELECT * FROM budgets WHERE department = ? AND project = ? ORDER BY period DESC LIMIT 1",
        (department, project),
    ).fetchone()
    if not row:
        return {
            "found": False,
            "budget_id": None,
            "amount": 0.0,
            "used": 0.0,
            "frozen": 0.0,
            "remaining": 0.0,
            "enough": False,
        }
    remaining = round(row["amount"] - row["used"] - row["frozen"], 2)
    return {
        "found": True,
        "budget_id": row["id"],
        "amount": float(row["amount"]),
        "used": float(row["used"]),
        "frozen": float(row["frozen"]),
        "remaining": remaining,
        "enough": float(amount) <= remaining,
    }


def create_claim_draft(conn, claim_id):
    """工具 6：在 OA 系统创建报销草稿，幂等（同一报销单只建一次）。"""
    existing = storage.get_draft(conn, claim_id)
    if existing:
        return existing, False

    draft_no = "OA-" + date.today().strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6].upper()
    draft_id = storage.new_id("D")
    conn.execute(
        "INSERT INTO oa_drafts (id, claim_id, draft_no, status, created_at) VALUES (?,?,?,?,?)",
        (draft_id, claim_id, draft_no, "created", storage.today_str()),
    )
    storage.add_audit(conn, "system", "oa.create_draft", "claim", claim_id, {"draft_no": draft_no})
    conn.commit()
    return storage.get_draft(conn, claim_id), True


def notify_user(conn, user_id, message, claim_id=None):
    """附赠工具：发站内通知，并写入审计日志。"""
    storage.add_audit(
        conn,
        "system",
        "notify.user",
        "claim" if claim_id else "user",
        claim_id or user_id,
        {"user_id": user_id, "message": message, "channel": "in_app"},
    )
    print(f"    [通知] -> {user_id}：{message}")
    return {"user_id": user_id, "message": message, "channel": "in_app"}
