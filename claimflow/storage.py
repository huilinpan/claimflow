import json
import os
import random
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import observability
from .config import backend, database_url

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("CLAIMFLOW_DB_PATH") or ROOT / "claimflow.db")
POLICY_DIR = ROOT / "data" / "policies"


def today_str():
    return date.today().isoformat()


def new_id(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def get_conn():
    if backend() == "postgres":
        from .pgcompat import connect

        return connect(database_url())
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_user(conn, user_id):
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def init_db(reset=False):
    if reset:
        if backend() == "postgres":
            conn = get_conn()
            conn.executescript(
                "DROP TABLE IF EXISTS agent_steps, approvals, oa_drafts, audit_logs, claims, invoices, budgets, policies, users, eval_job_tasks, eval_jobs, refresh_tokens, revoked_tokens CASCADE"
            )
            conn.commit()
            conn.close()
        elif DB_PATH.exists():
            DB_PATH.unlink()
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            department TEXT NOT NULL,
            role TEXT NOT NULL,
            manager_id TEXT,
            password_hash TEXT
        );
        CREATE TABLE IF NOT EXISTS budgets (
            id TEXT PRIMARY KEY,
            department TEXT NOT NULL,
            project TEXT NOT NULL,
            period TEXT NOT NULL,
            amount REAL NOT NULL,
            used REAL DEFAULT 0,
            frozen REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS invoices (
            id TEXT PRIMARY KEY,
            invoice_no TEXT,
            amount REAL,
            invoice_date TEXT,
            seller TEXT,
            tax_no TEXT,
            scenario TEXT,
            duplicate_of TEXT,
            raw_json TEXT,
            raw_text TEXT
        );
        CREATE TABLE IF NOT EXISTS claims (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            invoice_id TEXT NOT NULL,
            reason TEXT,
            project TEXT,
            status TEXT NOT NULL,
            decision TEXT,
            risk_flags TEXT,
            idempotency_key TEXT UNIQUE,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY,
            claim_id TEXT NOT NULL,
            approver_id TEXT NOT NULL,
            decision TEXT NOT NULL,
            comment TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS oa_drafts (
            id TEXT PRIMARY KEY,
            claim_id TEXT UNIQUE,
            draft_no TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id TEXT,
            action TEXT NOT NULL,
            object_type TEXT,
            object_id TEXT,
            detail TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS agent_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            claim_id TEXT NOT NULL,
            round_no INTEGER DEFAULT 1,
            step_no INTEGER NOT NULL,
            stage TEXT,
            tool TEXT,
            status TEXT,
            input_summary TEXT,
            output_summary TEXT,
            latency_ms INTEGER,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS policies (
            id TEXT PRIMARY KEY,
            version TEXT,
            title TEXT,
            content TEXT,
            effective_at TEXT,
            scope TEXT
        );
        CREATE TABLE IF NOT EXISTS eval_jobs (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            request TEXT,
            progress_completed INTEGER DEFAULT 0,
            progress_total INTEGER,
            summary TEXT,
            report_path TEXT,
            error TEXT,
            cancel_requested INTEGER DEFAULT 0,
            attempt INTEGER DEFAULT 1,
            heartbeat_at TEXT,
            created_at TEXT,
            started_at TEXT,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_eval_jobs_created ON eval_jobs (created_at);
        CREATE TABLE IF NOT EXISTS eval_job_tasks (
            job_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            payload TEXT,
            updated_at TEXT,
            PRIMARY KEY (job_id, task_id)
        );
        CREATE INDEX IF NOT EXISTS idx_eval_job_tasks_job ON eval_job_tasks (job_id);
        CREATE TABLE IF NOT EXISTS refresh_tokens (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            created_at TEXT,
            expires_at TEXT,
            revoked_at TEXT,
            replaced_by TEXT,
            ip TEXT,
            user_agent TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON refresh_tokens (user_id);
        CREATE TABLE IF NOT EXISTS revoked_tokens (
            jti TEXT PRIMARY KEY,
            user_id TEXT,
            expires_at TEXT,
            revoked_at TEXT,
            reason TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_revoked_tokens_expires ON revoked_tokens (expires_at);
        """
    )
    _ensure_column(cur, "invoices", "raw_text", "TEXT")
    _ensure_column(cur, "users", "password_hash", "TEXT")
    _ensure_column(cur, "eval_jobs", "cancel_requested", "INTEGER DEFAULT 0")
    _ensure_column(cur, "eval_jobs", "attempt", "INTEGER DEFAULT 1")
    _ensure_column(cur, "eval_jobs", "heartbeat_at", "TEXT")
    _ensure_column(cur, "agent_steps", "round_no", "INTEGER DEFAULT 1")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_agent_steps_claim_round "
        "ON agent_steps (claim_id, round_no, step_no)"
    )
    if cur.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        from .auth import demo_password, hash_password

        password_hash = hash_password(demo_password())
        cur.executemany(
            "INSERT INTO users (id, name, department, role, manager_id, password_hash) VALUES (?,?,?,?,?,?)",
            [
                ("u_emp", "张三", "研发部", "employee", "u_mgr", password_hash),
                ("u_fin", "李四", "财务部", "finance", None, password_hash),
                ("u_mgr", "王五", "研发部", "manager", None, password_hash),
            ],
        )
    elif cur.execute("SELECT COUNT(*) FROM users WHERE password_hash IS NULL").fetchone()[0] > 0:
        from .auth import demo_password, hash_password

        cur.execute(
            "UPDATE users SET password_hash = ? WHERE password_hash IS NULL",
            (hash_password(demo_password()),),
        )
    if cur.execute("SELECT COUNT(*) FROM budgets").fetchone()[0] == 0:
        cur.executemany(
            "INSERT INTO budgets (id, department, project, period, amount, used, frozen) VALUES (?,?,?,?,?,?,?)",
            [
                ("b_001", "研发部", "P001", "2026-11", 50000, 12000, 0),
                ("b_002", "研发部", "P002", "2026-11", 20000, 18000, 0),
            ],
        )
    if cur.execute("SELECT COUNT(*) FROM policies").fetchone()[0] == 0:
        seed_policies(cur)
    if backend() == "postgres":
        _init_vector(cur)
    conn.commit()
    if backend() == "postgres":
        try:
            backfill_policy_embeddings(conn)
        except Exception as exc:
            from . import observability

            observability.log_event(
                "policy.embedding_failed",
                provider=os.environ.get("CLAIMFLOW_EMBEDDING_PROVIDER", "hash"),
                error=str(exc),
            )
    conn.close()


def _init_vector(cur):
    row = cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
    if not row:
        raise RuntimeError("pgvector 未启用：请先在 claimflow 库执行 CREATE EXTENSION vector;")

    from .embeddings import dimension

    expected = f"vector({dimension()})"
    column = cur.execute(
        "SELECT format_type(atttypid, atttypmod) AS column_type FROM pg_attribute "
        "WHERE attrelid = 'policies'::regclass AND attname = 'embedding' AND NOT attisdropped"
    ).fetchone()
    existing = column["column_type"] if column else None
    if existing and existing != expected:
        # 切换 embedding 后端后维度可能变化，旧向量无法复用，直接重建列和索引。
        cur.execute("DROP INDEX IF EXISTS idx_policies_embedding")
        cur.execute("ALTER TABLE policies DROP COLUMN embedding")
        existing = None
    if not existing:
        cur.execute(f"ALTER TABLE policies ADD COLUMN embedding {expected}")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_policies_embedding ON policies "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def backfill_policy_embeddings(conn):
    from .embeddings import embed_batch, to_vector_literal

    rows = conn.execute(
        "SELECT id, title, content FROM policies WHERE embedding IS NULL"
    ).fetchall()
    for start in range(0, len(rows), 16):
        batch = rows[start : start + 16]
        texts = [f"{row['title']}\n{row['content']}" for row in batch]
        vectors = embed_batch(texts)
        for row, vector in zip(batch, vectors):
            conn.execute(
                "UPDATE policies SET embedding = ?::vector WHERE id = ?",
                (to_vector_literal(vector), row["id"]),
            )
    conn.commit()


def search_policies_keyword(conn, query, top_k=3):
    """字符 n-gram 关键词检索，SQLite 和 pgvector 不可用时共用。"""
    from .embeddings import tokenize

    tokens = [token for token in tokenize(query) if len(token) >= 2]
    rows = conn.execute("SELECT id, title, content FROM policies").fetchall()
    scored = []
    for row in rows:
        score = sum(row["content"].count(token) + row["title"].count(token) * 2 for token in tokens)
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda item: -item[0])
    results = []
    for score, row in scored[:top_k]:
        snippet = re.sub(r"\s+", " ", row["content"]).strip()[:70]
        results.append({"id": row["id"], "title": row["title"], "snippet": snippet, "score": score})
    return results


def search_policies_vector(conn, query, top_k=3):
    """pgvector 余弦检索；返回结构与关键词检索保持一致。"""
    from .embeddings import embed_query, to_vector_literal

    literal = to_vector_literal(embed_query(query))
    rows = conn.execute(
        """
        SELECT id, title, content, 1 - (embedding <=> ?::vector) AS score
        FROM policies
        WHERE embedding IS NOT NULL
        ORDER BY embedding <=> ?::vector
        LIMIT ?
        """,
        (literal, literal, top_k),
    ).fetchall()
    results = []
    for row in rows:
        snippet = re.sub(r"\s+", " ", row["content"]).strip()[:70]
        results.append(
            {
                "id": row["id"],
                "title": row["title"],
                "snippet": snippet,
                "score": round(float(row["score"]), 4),
            }
        )
    return results


def _ensure_column(cur, table, column, ddl):
    if backend() == "postgres":
        row = cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = ? AND column_name = ?",
            (table, column),
        ).fetchone()
        if not row:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        return
    columns = [row[1] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in columns:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def render_invoice_text(invoice):
    def value(key):
        item = invoice.get(key)
        return "（缺失）" if item in (None, "", 0) else item

    return "\n".join(
        [
            f"发票号码：{value('invoice_no')}",
            f"开票日期：{value('invoice_date')}",
            f"销售方：{value('seller')}",
            f"金额：{value('amount')}",
            f"纳税人识别号：{value('tax_no')}",
        ]
    )


def seed_policies(cur):
    files = [
        ("travel.md", "p_travel", "差旅费用标准", "2026-01-01", "全公司"),
        ("invoice.md", "p_invoice", "发票要求", "2026-01-01", "全公司"),
        ("approval.md", "p_approval", "审批权限", "2026-01-01", "全公司"),
        ("budget.md", "p_budget", "预算管理", "2026-01-01", "全公司"),
        ("purchase.md", "p_purchase", "采购报销", "2026-01-01", "全公司"),
        ("entertain.md", "p_entertain", "业务招待", "2026-01-01", "全公司"),
        ("telecom.md", "p_telecom", "通讯补贴", "2026-01-01", "全公司"),
        ("training.md", "p_training", "培训费用", "2026-01-01", "全公司"),
        ("archive.md", "p_archive", "票据归档", "2026-01-01", "全公司"),
    ]
    for filename, pid, title, effective, scope in files:
        path = POLICY_DIR / filename
        if not path.exists():
            raise FileNotFoundError(f"缺少制度文件：{path}")
        content = path.read_text(encoding="utf-8")
        cur.execute(
            "INSERT INTO policies (id, version, title, content, effective_at, scope) VALUES (?,?,?,?,?,?)",
            (pid, "v1", title, content, effective, scope),
        )


def make_invoice(scenario, idx):
    amount = round(random.uniform(80, 800), 2)
    invoice_no = f"INV-{idx:04d}-{random.randint(100, 999)}"
    invoice_date = (date.today() - timedelta(days=random.randint(0, 30))).isoformat()
    seller = random.choice(["上海某酒店", "北京某航空服务公司", "杭州某餐饮公司", "深圳某交通公司"])
    tax_no = f"91{random.randint(10000000000000, 99999999999999)}"

    if scenario == "over_limit":
        amount = round(random.uniform(3000, 8000), 2)
    elif scenario == "missing_field":
        field = random.choice(["invoice_no", "invoice_date", "seller"])
        if field == "invoice_no":
            invoice_no = None
        elif field == "invoice_date":
            invoice_date = None
        else:
            seller = None
    elif scenario == "duplicate":
        invoice_no = f"DUP-{idx:04d}"
        amount = 520.00
    elif scenario == "ambiguous":
        amount = 500.00
        seller = "某公司"
        tax_no = None
    elif scenario == "verify_timeout":
        invoice_no = f"ERR-{idx:04d}"
        amount = 300.00

    invoice = {
        "id": new_id("I"),
        "invoice_no": invoice_no,
        "amount": amount,
        "invoice_date": invoice_date,
        "seller": seller,
        "tax_no": tax_no,
        "scenario": scenario,
        "duplicate_of": None,
        "raw_json": json.dumps({"note": "synthetic invoice"}, ensure_ascii=False),
    }
    invoice["raw_text"] = render_invoice_text(invoice)
    return invoice


def generate_invoices(count=100):
    conn = get_conn()
    cur = conn.cursor()
    existing = cur.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    if existing > 0:
        print(f"已有 {existing} 张发票，跳过生成。需要重置请运行：python main.py init --reset")
        conn.close()
        return

    scenarios = (
        ["normal"] * 55
        + ["missing_field"] * 15
        + ["over_limit"] * 10
        + ["duplicate"] * 10
        + ["ambiguous"] * 5
        + ["verify_timeout"] * 5
    )
    random.shuffle(scenarios)
    scenarios = scenarios[:count]

    rows = []
    built = []
    for idx, scenario in enumerate(scenarios, start=1):
        inv = make_invoice(scenario, idx)
        if scenario == "duplicate":
            originals = [b for b in built if b["scenario"] == "normal"]
            if originals:
                original = random.choice(originals)
                inv["invoice_no"] = original["invoice_no"]
                inv["amount"] = original["amount"]
                inv["seller"] = original["seller"]
                inv["tax_no"] = original["tax_no"]
                inv["invoice_date"] = original["invoice_date"]
                inv["duplicate_of"] = original["id"]
        built.append(inv)

    # 打乱后 duplicate 可能排在 normal 前面，这时补一次二次绑定，保证每张重复票都有原件。
    normals = [item for item in built if item["scenario"] == "normal"]
    for inv in built:
        if inv["scenario"] == "duplicate" and not inv["duplicate_of"] and normals:
            original = random.choice(normals)
            inv["invoice_no"] = original["invoice_no"]
            inv["amount"] = original["amount"]
            inv["seller"] = original["seller"]
            inv["tax_no"] = original["tax_no"]
            inv["invoice_date"] = original["invoice_date"]
            inv["duplicate_of"] = original["id"]

    rows = [
        (
            inv["id"],
            inv["invoice_no"],
            inv["amount"],
            inv["invoice_date"],
            inv["seller"],
            inv["tax_no"],
            inv["scenario"],
            inv["duplicate_of"],
            inv["raw_json"],
            inv["raw_text"],
        )
        for inv in built
    ]
    cur.executemany(
        "INSERT INTO invoices (id, invoice_no, amount, invoice_date, seller, tax_no, scenario, duplicate_of, raw_json, raw_text) VALUES (?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    counts = {}
    for row in cur.execute("SELECT scenario, COUNT(*) AS n FROM invoices GROUP BY scenario"):
        counts[row["scenario"]] = row["n"]
    conn.close()
    print(f"已生成 {len(rows)} 张合成发票：{counts}")


def find_invoice(conn, invoice_no=None, scenario=None):
    if invoice_no:
        row = conn.execute("SELECT * FROM invoices WHERE invoice_no = ?", (invoice_no,)).fetchone()
        return dict(row) if row else None
    if scenario:
        row = conn.execute(
            """
            SELECT * FROM invoices i
            WHERE i.scenario = ?
              AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.invoice_id = i.id)
              AND NOT (
                  i.scenario = 'normal'
                  AND EXISTS (
                      SELECT 1 FROM invoices d
                      WHERE d.invoice_no = i.invoice_no AND d.id != i.id
                  )
              )
            ORDER BY i.id LIMIT 1
            """,
            (scenario,),
        ).fetchone()
        if row:
            return dict(row)
    row = conn.execute(
        """
        SELECT * FROM invoices i
        WHERE i.scenario = 'normal'
          AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.invoice_id = i.id)
          AND NOT EXISTS (
              SELECT 1 FROM invoices d
              WHERE d.invoice_no = i.invoice_no AND d.id != i.id
          )
        ORDER BY i.id LIMIT 1
        """
    ).fetchone()
    if row:
        return dict(row)
    row = conn.execute("SELECT * FROM invoices ORDER BY id LIMIT 1").fetchone()
    return dict(row) if row else None


def create_claim(conn, user_id, invoice, reason, project):
    idem = f"{invoice['id']}:{user_id}:{project}"
    existing = conn.execute("SELECT * FROM claims WHERE idempotency_key = ?", (idem,)).fetchone()
    if existing:
        return dict(existing), False
    claim_id = new_id("C")
    now = today_str()
    conn.execute(
        "INSERT INTO claims (id, user_id, invoice_id, reason, project, status, decision, risk_flags, idempotency_key, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (claim_id, user_id, invoice["id"], reason, project, "processing", "", "[]", idem, now, now),
    )
    add_audit(conn, user_id, "claim.create", "claim", claim_id, {"invoice_no": invoice["invoice_no"]})
    conn.commit()
    return fetch_claim(conn, claim_id), True


def fetch_claim(conn, claim_id):
    row = conn.execute(
        """
        SELECT c.*, i.invoice_no, i.amount AS invoice_amount, i.invoice_date, i.seller, i.tax_no, i.scenario,
               i.raw_text AS invoice_raw_text,
               u.name AS user_name, u.department AS user_department
        FROM claims c
        JOIN invoices i ON c.invoice_id = i.id
        JOIN users u ON c.user_id = u.id
        WHERE c.id = ?
        """,
        (claim_id,),
    ).fetchone()
    return dict(row) if row else None


def list_claims(conn):
    rows = conn.execute(
        """
        SELECT c.*, i.invoice_no, i.amount AS invoice_amount,
               u.name AS user_name, u.department AS user_department
        FROM claims c
        JOIN invoices i ON c.invoice_id = i.id
        JOIN users u ON c.user_id = u.id
        ORDER BY c.created_at DESC, c.id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def update_claim(conn, claim_id, status, decision, risks):
    conn.execute(
        "UPDATE claims SET status = ?, decision = ?, risk_flags = ?, updated_at = ? WHERE id = ?",
        (status, decision, json.dumps(risks, ensure_ascii=False), today_str(), claim_id),
    )
    conn.commit()


SUPPLEMENT_INVOICE_FIELDS = (
    "invoice_no", "invoice_date", "seller", "amount", "tax_no", "scenario",
)

_CLAIM_FIELD_BY_INVOICE_FIELD = {
    "invoice_no": "invoice_no",
    "invoice_date": "invoice_date",
    "seller": "seller",
    "amount": "invoice_amount",
    "tax_no": "tax_no",
    "scenario": "scenario",
}


def supplement_snapshot(claim, fields, reason=None):
    """记录补充前后的字段值，供审计使用。"""
    def safe(value):
        if isinstance(value, str) and len(value) > 120:
            return f"<{len(value)} chars>"
        return value

    before = {}
    after = {}
    for field in fields:
        claim_field = _CLAIM_FIELD_BY_INVOICE_FIELD.get(field, field)
        before[field] = safe(claim.get(claim_field))
        after[field] = safe(fields[field])
    if reason is not None:
        before["reason"] = safe(claim.get("reason"))
        after["reason"] = safe(reason)
    return before, after


def supplement_claim_inputs(conn, claim, invoice_fields, reason=None):
    """把补充字段合并进原发票和报销单，并把 need_info 原子地切回 processing。

    只有当前状态仍是 need_info 时才成功；返回更新后的报销单，否则返回 None。
    """
    fields = {
        key: value
        for key, value in (invoice_fields or {}).items()
        if key in SUPPLEMENT_INVOICE_FIELDS and value is not None
    }
    if isinstance(reason, str):
        reason = reason.strip()
    if not fields and reason is None:
        return None

    cursor = conn.execute(
        "UPDATE claims SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
        ("processing", today_str(), claim["id"], "need_info"),
    )
    if cursor.rowcount == 0:
        conn.rollback()
        return None

    try:
        if fields:
            assignments = ", ".join(f"{name} = ?" for name in fields)
            conn.execute(
                f"UPDATE invoices SET {assignments} WHERE id = ?",
                (*fields.values(), claim["invoice_id"]),
            )
            # 结构化字段变化后同步重建发票文本，避免 LLM 抽取仍读到旧的“缺失”标记。
            row = conn.execute(
                "SELECT invoice_no, invoice_date, seller, amount, tax_no "
                "FROM invoices WHERE id = ?",
                (claim["invoice_id"],),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE invoices SET raw_text = ? WHERE id = ?",
                    (render_invoice_text(dict(row)), claim["invoice_id"]),
                )
        if reason is not None:
            conn.execute(
                "UPDATE claims SET reason = ?, updated_at = ? WHERE id = ?",
                (reason, today_str(), claim["id"]),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return fetch_claim(conn, claim["id"])


def record_approval(conn, claim_id, approver_id, decision, comment):
    approval_id = new_id("A")
    conn.execute(
        "INSERT INTO approvals (id, claim_id, approver_id, decision, comment, created_at) VALUES (?,?,?,?,?,?)",
        (approval_id, claim_id, approver_id, decision, comment, today_str()),
    )
    add_audit(
        conn,
        approver_id,
        f"claim.{decision}",
        "claim",
        claim_id,
        {"comment": comment, "request_id": observability.current_request_id()},
    )
    conn.commit()
    return approval_id


def add_audit(conn, actor_id, action, object_type, object_id, detail):
    conn.execute(
        "INSERT INTO audit_logs (actor_id, action, object_type, object_id, detail, created_at) VALUES (?,?,?,?,?,?)",
        (actor_id, action, object_type, object_id, json.dumps(detail, ensure_ascii=False), today_str()),
    )
    conn.commit()


def get_approvals(conn, claim_id):
    return [dict(r) for r in conn.execute("SELECT * FROM approvals WHERE claim_id = ? ORDER BY created_at", (claim_id,)).fetchall()]


def get_audit_logs(conn, claim_id):
    return [dict(r) for r in conn.execute("SELECT * FROM audit_logs WHERE object_id = ? ORDER BY id", (claim_id,)).fetchall()]


def latest_agent_round(conn, claim_id):
    """返回该报销单已保存的最大轨迹轮次；没有轨迹时返回 0。"""
    row = conn.execute(
        "SELECT MAX(round_no) FROM agent_steps WHERE claim_id = ?", (claim_id,)
    ).fetchone()
    value = row[0] if row else None
    return int(value or 0)


def save_agent_steps(conn, claim_id, steps, round_no=1):
    """按轮次覆盖保存 Agent 步骤，保留历史轮次供详情页还原多轮处理。"""
    conn.execute(
        "DELETE FROM agent_steps WHERE claim_id = ? AND round_no = ?",
        (claim_id, round_no),
    )
    for index, step in enumerate(steps, start=1):
        observability.METRICS.inc(
            "claimflow_agent_steps_total",
            stage=str(step.get("stage") or "unknown"),
            status=str(step.get("status") or "ok"),
        )
        conn.execute(
            "INSERT INTO agent_steps "
            "(claim_id, round_no, step_no, stage, tool, status, input_summary, output_summary, latency_ms, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                claim_id,
                int(round_no),
                index,
                str(step.get("stage") or "")[:40],
                str(step.get("tool") or "")[:80],
                str(step.get("status") or "ok")[:20],
                str(step.get("input") or "")[:1000],
                str(step.get("output") or "")[:1000],
                int(step.get("latency_ms") or 0),
                _iso_now(),
            ),
        )
    conn.commit()


def get_agent_steps(conn, claim_id):
    return [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM agent_steps WHERE claim_id = ? ORDER BY round_no, step_no, id",
            (claim_id,),
        ).fetchall()
    ]


def get_draft(conn, claim_id):
    row = conn.execute("SELECT * FROM oa_drafts WHERE claim_id = ?", (claim_id,)).fetchone()
    return dict(row) if row else None


def _iso_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_refresh_token(conn, user_id, token_hash, expires_at, ip=None, user_agent=None):
    conn.execute(
        "INSERT INTO refresh_tokens (token_hash, user_id, created_at, expires_at, ip, user_agent) "
        "VALUES (?,?,?,?,?,?)",
        (token_hash, user_id, _iso_now(), expires_at, ip, user_agent),
    )
    conn.commit()


def get_refresh_token(conn, token_hash):
    row = conn.execute(
        "SELECT * FROM refresh_tokens WHERE token_hash = ?", (token_hash,)
    ).fetchone()
    return dict(row) if row else None


def revoke_refresh_token(conn, token_hash, replaced_by=None):
    cursor = conn.execute(
        "UPDATE refresh_tokens SET revoked_at = ?, replaced_by = ? "
        "WHERE token_hash = ? AND revoked_at IS NULL",
        (_iso_now(), replaced_by, token_hash),
    )
    conn.commit()
    return cursor.rowcount


def revoke_user_refresh_tokens(conn, user_id):
    cursor = conn.execute(
        "UPDATE refresh_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
        (_iso_now(), user_id),
    )
    conn.commit()
    return cursor.rowcount


def revoke_access_token(conn, jti, user_id, expires_at, reason="logout"):
    conn.execute(
        "INSERT INTO revoked_tokens (jti, user_id, expires_at, revoked_at, reason) VALUES (?,?,?,?,?) "
        "ON CONFLICT (jti) DO NOTHING",
        (jti, user_id, expires_at, _iso_now(), reason),
    )
    conn.commit()


def is_access_token_revoked(conn, jti):
    if not jti:
        return False
    row = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)).fetchone()
    return row is not None


def purge_expired_auth(conn):
    """清理过期的撤销记录和 refresh token；登录 / 刷新时顺带调用。"""
    now = _iso_now()
    revoked = conn.execute("DELETE FROM revoked_tokens WHERE expires_at < ?", (now,))
    refresh = conn.execute("DELETE FROM refresh_tokens WHERE expires_at < ?", (now,))
    conn.commit()
    return revoked.rowcount + refresh.rowcount
