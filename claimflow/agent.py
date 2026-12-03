"""Agent 编排：规则模式 + LLM 工具调用模式，共用同一套护栏和执行动作。"""

import json
import time

from . import extractor, llm as llm_module, observability, planner, rules, storage, tools

SEP = "=" * 64

STAGE_BY_TOOL = {
    "extract_invoice": "extract",
    "verify_invoice": "verify",
    "check_duplicate": "dedupe",
    "search_policy": "policy",
    "query_budget": "budget",
}


def _summary(value, limit=220):
    """把工具参数/结果压成一行，避免把整段发票文本写进轨迹。"""
    if value is None:
        return ""
    if isinstance(value, dict):
        safe = {}
        for key, item in value.items():
            if key == "raw_text" and isinstance(item, str):
                safe[key] = f"<{len(item)} chars>"
            else:
                safe[key] = item
        value = safe
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _trace_entry(stage, tool, args=None, result=None, status="ok", started=None, seconds=None):
    if seconds is None:
        seconds = (time.perf_counter() - started) if started else 0
    return {
        "stage": stage,
        "tool": tool,
        "status": status,
        "input": _summary(args or {}),
        "output": _summary(result or {}),
        "latency_ms": max(int(seconds * 1000), 0),
    }


def _run_traced(trace, stage, tool, args, fn):
    """执行工具并记录耗时；异常先落轨迹再抛出，保证失败也可追溯。"""
    started = time.perf_counter()
    try:
        result = fn()
    except Exception as exc:
        elapsed = time.perf_counter() - started
        observability.METRICS.observe(
            "claimflow_tool_duration_seconds", elapsed, tool=tool, status="error"
        )
        trace.append(_trace_entry(stage, tool, args, {"error": str(exc)}, "error", seconds=elapsed))
        raise
    elapsed = time.perf_counter() - started
    status = "error" if isinstance(result, dict) and result.get("error") else "ok"
    observability.METRICS.observe(
        "claimflow_tool_duration_seconds", elapsed, tool=tool, status=status
    )
    trace.append(_trace_entry(stage, tool, args, result, status, seconds=elapsed))
    return result


class DbRuntime:
    """把 planner 的只读工具调用映射到 SQLite + tools。"""

    def __init__(self, conn, claim, invoice, llm):
        self.conn = conn
        self.claim = claim
        self.invoice = invoice
        self.llm = llm
        self.extracted = None
        self.verify_attempted = False
        self.verify_error = None
        self.duplicate_checked = False
        self.duplicate = None
        self.budget = None
        self.budget_checked = False
        self.trace = []

    def effective_invoice(self):
        data = dict(self.invoice)
        if self.extracted:
            data.update(self.extracted.get("fields") or {})
        return data

    def call(self, name, args):
        started = time.perf_counter()
        try:
            result = self._dispatch(name, args)
        except Exception as exc:
            elapsed = time.perf_counter() - started
            observability.METRICS.observe(
                "claimflow_tool_duration_seconds", elapsed, tool=name, status="error"
            )
            self.trace.append(
                _trace_entry(
                    STAGE_BY_TOOL.get(name, "tool"),
                    name,
                    args,
                    {"error": str(exc)},
                    "error",
                    seconds=elapsed,
                )
            )
            raise
        elapsed = time.perf_counter() - started
        status = "error" if isinstance(result, dict) and result.get("error") else "ok"
        observability.METRICS.observe(
            "claimflow_tool_duration_seconds", elapsed, tool=name, status=status
        )
        self.trace.append(
            _trace_entry(
                STAGE_BY_TOOL.get(name, "tool"), name, args, result, status, seconds=elapsed
            )
        )
        return result

    def _dispatch(self, name, args):
        if name == "extract_invoice":
            raw_text = args.get("raw_text") or self.invoice.get("raw_text") or storage.render_invoice_text(self.invoice)
            self.extracted = extractor.extract_with_llm(raw_text, self.llm, self.invoice)
            return self.extracted

        if name == "verify_invoice":
            self.verify_attempted = True
            invoice_no = args.get("invoice_no")
            try:
                result = tools.verify_invoice(self.conn, invoice_no)
                self.verify_error = None
                return result
            except tools.ToolError as exc:
                self.verify_error = exc.code
                return {"error": exc.code, "message": exc.message}

        if name == "check_duplicate":
            self.duplicate_checked = True
            probe = self.effective_invoice()
            if args.get("invoice_no"):
                probe["invoice_no"] = args["invoice_no"]
            self.duplicate = tools.check_duplicate(self.conn, probe)
            return {"duplicate": self.duplicate}

        if name == "search_policy":
            return tools.search_policy(self.conn, args.get("query", ""), int(args.get("top_k", 3)))

        if name == "query_budget":
            self.budget_checked = True
            self.budget = tools.query_budget(
                self.conn,
                args.get("department") or self.claim["user_department"],
                args.get("project") or self.claim["project"],
                float(args.get("amount") or 0),
            )
            return self.budget

        return {"error": "unknown_tool", "message": name}

    def collect_facts(self, context):
        invoice = self.effective_invoice()
        if self.extracted is None:
            raw_text = self.invoice.get("raw_text") or storage.render_invoice_text(self.invoice)
            self.call("extract_invoice", {"raw_text": raw_text})
            invoice = self.effective_invoice()

        if not self.verify_attempted:
            self.call("verify_invoice", {"invoice_no": invoice.get("invoice_no")})

        if not self.duplicate_checked:
            self.call("check_duplicate", {"invoice_no": invoice.get("invoice_no")})

        if not self.budget_checked:
            self.call(
                "query_budget",
                {
                    "department": self.claim["user_department"],
                    "project": self.claim["project"],
                    "amount": float(invoice.get("amount") or 0),
                },
            )

        return {
            "invoice": invoice,
            "budget": self.budget,
            "verify_error": self.verify_error,
            "duplicate": self.duplicate,
            "extracted": self.extracted,
        }


def _print_header(claim, mode):
    print(SEP)
    print(f"处理报销单 {claim['id']}（mode={mode}）")
    print(f"申请人：{claim['user_name']}（{claim['user_department']}）  项目：{claim['project']}  事由：{claim['reason']}")
    print(SEP)


def _apply_decision(conn, claim, decision, mode, planner_result=None):
    storage.update_claim(conn, claim["id"], decision["status"], decision["decision"], decision["risks"])
    detail = {
        "status": decision["status"],
        "decision": decision["decision"],
        "risks": decision["risks"],
        "mode": mode,
        "request_id": observability.current_request_id(),
    }
    if planner_result:
        detail["llm_override"] = planner_result.get("guardrail", {}).get("overridden", False)
        detail["steps"] = planner_result.get("steps")
        detail["tokens"] = planner_result.get("usage", {}).get("prompt_tokens", 0) + planner_result.get("usage", {}).get("completion_tokens", 0)
    storage.add_audit(conn, "agent", "claim.decide", "claim", claim["id"], detail)


def _execute_actions(conn, claim, decision, trace=None):
    claim_id = claim["id"]
    trace = trace if trace is not None else []
    print("\n[执行动作]")
    if decision["status"] == "approved":
        draft, created = _run_traced(
            trace,
            "action",
            "create_claim_draft",
            {"claim_id": claim_id},
            lambda: tools.create_claim_draft(conn, claim_id),
        )
        print(f"    OA 草稿：{draft['draft_no']}（{'新建' if created else '已存在'}）")
        message = f"报销单 {claim_id} 已自动通过，OA 草稿 {draft['draft_no']} 已生成。"
        _run_traced(
            trace,
            "action",
            "notify_user",
            {"user_id": claim["user_id"], "claim_id": claim_id, "message": message},
            lambda: tools.notify_user(conn, claim["user_id"], message, claim_id),
        )
    elif decision["status"] == "pending_approval":
        message = f"报销单 {claim_id} 需要人工审批：{decision['summary']}"
        _run_traced(
            trace,
            "action",
            "notify_user",
            {"user_id": "u_mgr", "claim_id": claim_id, "message": message},
            lambda: tools.notify_user(conn, "u_mgr", message, claim_id),
        )
    elif decision["status"] == "need_info":
        message = f"报销单 {claim_id} 需要补充信息：{decision['summary']}"
        _run_traced(
            trace,
            "action",
            "notify_user",
            {"user_id": claim["user_id"], "claim_id": claim_id, "message": message},
            lambda: tools.notify_user(conn, claim["user_id"], message, claim_id),
        )
    else:
        message = f"报销单 {claim_id} 已被驳回：{decision['summary']}"
        _run_traced(
            trace,
            "action",
            "notify_user",
            {"user_id": claim["user_id"], "claim_id": claim_id, "message": message},
            lambda: tools.notify_user(conn, claim["user_id"], message, claim_id),
        )


def _rules_flow(conn, claim, invoice):
    trace = []
    print("\n[1/6] 发票结构化抽取 -> extract_invoice")
    extracted = _run_traced(
        trace,
        "extract",
        "extract_invoice",
        {"invoice_no": invoice.get("invoice_no"), "raw_text": invoice.get("raw_text")},
        lambda: tools.extract_invoice(invoice),
    )
    print(f"    字段：{extracted['fields']}")
    print(f"    缺失：{extracted['missing'] or '无'}  置信度：{extracted['confidence']}")

    print("\n[2/6] 税务平台验真 -> verify_invoice")
    verify_error = None
    try:
        verify = _run_traced(
            trace,
            "verify",
            "verify_invoice",
            {"invoice_no": invoice["invoice_no"]},
            lambda: tools.verify_invoice(conn, invoice["invoice_no"]),
        )
        print(f"    验真通过：{verify}")
    except tools.ToolError as exc:
        verify_error = exc.code
        print(f"    验真失败：{exc}")

    print("\n[3/6] 重复报销检查 -> check_duplicate")
    duplicate = _run_traced(
        trace,
        "dedupe",
        "check_duplicate",
        {"invoice_no": invoice.get("invoice_no"), "amount": invoice.get("amount")},
        lambda: tools.check_duplicate(conn, invoice),
    )
    if duplicate:
        print(f"    发现重复：原发票 {duplicate['id']} / {duplicate['invoice_no']}")
    else:
        print("    未发现重复发票")

    print("\n[4/6] 制度检索 -> search_policy")
    policies = _run_traced(
        trace,
        "policy",
        "search_policy",
        {"query": "差旅 住宿 发票 验真 审批 预算", "top_k": 2},
        lambda: tools.search_policy(conn, "差旅 住宿 发票 验真 审批 预算", top_k=2),
    )
    if policies:
        for item in policies:
            print(f"    - {item['title']}（命中 {item['score']}）：{item['snippet']}...")
    else:
        print("    未命中制度条款")

    print("\n[5/6] 项目预算查询 -> query_budget")
    budget = _run_traced(
        trace,
        "budget",
        "query_budget",
        {"department": claim["user_department"], "project": claim["project"], "amount": invoice["amount"] or 0},
        lambda: tools.query_budget(conn, claim["user_department"], claim["project"], invoice["amount"] or 0),
    )
    print(
        f"    预算 {budget['amount']:.2f} / 已用 {budget['used']:.2f} / "
        f"冻结 {budget['frozen']:.2f} / 剩余 {budget['remaining']:.2f} / 充足：{budget['enough']}"
    )

    print("\n[6/6] 规则决策 -> rules.evaluate")
    decision = _run_traced(
        trace,
        "decision",
        "rules.evaluate",
        {
            "invoice_no": invoice.get("invoice_no"),
            "amount": invoice.get("amount"),
            "verify_error": verify_error,
            "duplicate": bool(duplicate),
        },
        lambda: rules.evaluate(invoice, claim["reason"], claim["project"], budget, verify_error, duplicate),
    )
    print(f"    状态：{decision['status']}  决策：{decision['decision']}  风险：{decision['risks'] or '无'}")
    print(f"    结论：{decision['summary']}")
    return {
        "decision": decision,
        "mode": "rules",
        "steps": 6,
        "tools_used": ["extract_invoice", "verify_invoice", "check_duplicate", "search_policy", "query_budget"],
        "usage": {},
        "guardrail": {"overridden": False, "reason": ""},
        "trace": trace,
    }


def _llm_flow(conn, claim, invoice, llm):
    try:
        client = llm or llm_module.make_llm()
    except llm_module.LLMError as exc:
        print(f"\n[警告] LLM 初始化失败：{exc}")
        print("         自动降级为 rules 模式。")
        return _rules_flow(conn, claim, invoice)

    runtime = DbRuntime(conn, claim, invoice, client)
    context = {
        "claim_id": claim["id"],
        "user_id": claim["user_id"],
        "department": claim["user_department"],
        "project": claim["project"],
        "reason": claim["reason"],
        "invoice": {
            "id": claim["invoice_id"],
            "invoice_no": claim["invoice_no"],
            "amount": claim["invoice_amount"],
            "invoice_date": claim["invoice_date"],
            "seller": claim["seller"],
            "tax_no": claim["tax_no"],
            "scenario": claim["scenario"],
        },
        "raw_text": invoice.get("raw_text") or storage.render_invoice_text(invoice),
    }

    result = planner.run(runtime, context, client)
    trace = runtime.trace
    print(f"\n[LLM 工具轨迹] 共 {len(result['transcript'])} 次工具调用")
    for item in result["transcript"]:
        summary = json.dumps(item["result"], ensure_ascii=False, default=str)
        if len(summary) > 110:
            summary = summary[:110] + "..."
        print(f"    step {item['step']} {item['tool']} args={item['args']}")
        print(f"        -> {summary}")

    proposed = result.get("proposed") or {}
    if proposed:
        print(f"\n[LLM 建议] {proposed.get('status')} / {proposed.get('decision')}：{proposed.get('summary')}")
    if result["guardrail"]["overridden"]:
        print(f"[护栏] 已拦截 LLM 的越权决策：{result['guardrail']['reason']}")
    else:
        print(f"[护栏] 通过（{result['guardrail']['reason'] or '无冲突'}）")
    print(f"[用量] {result['usage']}")

    decision = result["decision"]
    print(f"\n[最终决策] {decision['status']} / {decision['decision']}  风险：{decision['risks'] or '无'}")
    print(f"           {decision['summary']}")

    trace.append(
        _trace_entry(
            "guardrail",
            "rules.guardrail",
            {"proposed": proposed},
            result["guardrail"],
            "blocked" if result["guardrail"]["overridden"] else "ok",
        )
    )
    trace.append(
        _trace_entry(
            "decision",
            "rules.evaluate",
            {"invoice_no": claim["invoice_no"], "proposed": proposed.get("status")},
            decision,
        )
    )
    result["trace"] = trace
    result["mode"] = "llm"
    return result


def process_claim(conn, claim_id, mode="rules", llm=None, round_no=None):
    """处理一张报销单。mode=rules 用确定性规则，mode=llm 走工具调用 + 护栏。"""
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        print(f"找不到报销单：{claim_id}")
        return None

    current_round = int(round_no or storage.latest_agent_round(conn, claim_id) or 1)
    # 只覆盖当前轮次，保留之前轮次的轨迹，供多轮补充材料还原。
    storage.save_agent_steps(conn, claim_id, [], round_no=current_round)

    invoice = {
        "id": claim["invoice_id"],
        "invoice_no": claim["invoice_no"],
        "amount": claim["invoice_amount"],
        "invoice_date": claim["invoice_date"],
        "seller": claim["seller"],
        "tax_no": claim["tax_no"],
        "scenario": claim["scenario"],
        "raw_text": claim.get("invoice_raw_text") or storage.render_invoice_text(claim),
    }

    _print_header(claim, mode)
    if mode == "llm":
        result = _llm_flow(conn, claim, invoice, llm)
    else:
        result = _rules_flow(conn, claim, invoice)

    decision = result["decision"]
    _apply_decision(conn, claim, decision, result.get("mode", mode), result if mode == "llm" else None)
    _execute_actions(conn, claim, decision, result.get("trace") or [])
    storage.save_agent_steps(conn, claim["id"], result.get("trace") or [], round_no=current_round)

    observability.METRICS.inc(
        "claimflow_claims_total",
        status=decision["status"],
        decision=decision["decision"],
        mode=result.get("mode", mode),
    )
    usage = result.get("usage") or {}
    tokens = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
    if tokens:
        observability.METRICS.inc("claimflow_llm_tokens_total", tokens)
    if usage.get("cost"):
        observability.METRICS.inc("claimflow_llm_cost_total", float(usage["cost"]))
    for tool_name in result.get("tools_used") or []:
        observability.METRICS.inc("claimflow_tool_calls_total", tool=tool_name)
    if result.get("guardrail", {}).get("overridden"):
        observability.METRICS.inc("claimflow_guardrail_overrides_total")

    print(SEP)
    print(f"处理完成：{claim_id} -> {decision['status']}")
    print(SEP)
    return result


def supplement_claim(conn, claim_id, user_id, fields, reason=None, mode="rules", llm=None):
    """员工补充材料后复用原单重新处理，并保留上一轮轨迹。"""
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        raise ValueError(f"报销单不存在：{claim_id}")
    if claim["user_id"] != user_id:
        raise PermissionError("只能补充自己的报销单")
    if claim["status"] != "need_info":
        raise ValueError(f"报销单当前状态为 {claim['status']}，只有 need_info 可以补充材料")

    current_round = storage.latest_agent_round(conn, claim_id)
    next_round = max(current_round, 1) + 1
    before, after = storage.supplement_snapshot(claim, fields, reason)
    updated = storage.supplement_claim_inputs(conn, claim, fields, reason)
    if not updated:
        raise ValueError("报销单状态已变化，请刷新后重试")

    storage.add_audit(
        conn,
        user_id,
        "claim.supplement",
        "claim",
        claim_id,
        {
            "round": next_round,
            "before": before,
            "after": after,
            "request_id": observability.current_request_id(),
        },
    )

    print(SEP)
    print(f"补充材料：{claim_id}  第 {next_round} 轮处理  字段：{', '.join(sorted(fields)) or '报销事由'}")
    print(SEP)
    try:
        return process_claim(conn, claim_id, mode=mode, llm=llm, round_no=next_round)
    except Exception as exc:
        # 重新处理失败时退回 need_info，避免报销单卡在 processing。
        storage.update_claim(
            conn, claim_id, "need_info", claim["decision"], json.loads(claim["risk_flags"] or "[]")
        )
        storage.add_audit(
            conn,
            "system",
            "claim.supplement_failed",
            "claim",
            claim_id,
            {"round": next_round, "error": str(exc)},
        )
        raise


def request_info(conn, claim_id, approver_id, comment):
    """审批人退回补充：pending_approval -> need_info，等待申请人补充材料。"""
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        raise ValueError(f"报销单不存在：{claim_id}")
    if claim["status"] != "pending_approval":
        raise ValueError(f"报销单当前状态为 {claim['status']}，只有 pending_approval 可以退回补充")
    comment = (comment or "").strip()
    if not comment:
        raise ValueError("退回补充必须填写审批意见")

    storage.record_approval(conn, claim_id, approver_id, "request_info", comment)
    observability.METRICS.inc("claimflow_approvals_total", decision="request_info")
    risks = json.loads(claim["risk_flags"] or "[]")
    storage.update_claim(conn, claim_id, "need_info", "request_more_info", risks)
    tools.notify_user(
        conn,
        claim["user_id"],
        f"报销单 {claim_id} 需要补充材料：{comment}",
        claim_id,
    )

    print(SEP)
    print(f"退回补充：{claim_id}  审批人：{approver_id}")
    print(f"审批意见：{comment}")
    print(SEP)
    return storage.fetch_claim(conn, claim_id)


def approve_claim(conn, claim_id, approver_id, decision, comment=""):
    """人工审批：approve 通过，reject 驳回。只有 pending_approval 可审批。"""
    claim = storage.fetch_claim(conn, claim_id)
    if not claim:
        print(f"找不到报销单：{claim_id}")
        return None
    if claim["status"] != "pending_approval":
        print(f"报销单当前状态为 {claim['status']}，只有 pending_approval 状态可以审批。")
        return None
    if decision not in ("approve", "reject"):
        print("decision 只能是 approve 或 reject。")
        return None

    storage.record_approval(conn, claim_id, approver_id, decision, comment)
    observability.METRICS.inc("claimflow_approvals_total", decision=decision)
    risks = json.loads(claim["risk_flags"] or "[]")

    print(SEP)
    print(f"人工审批：{claim_id}  审批人：{approver_id}  结论：{decision}")
    if comment:
        print(f"审批意见：{comment}")
    print(SEP)

    if decision == "approve":
        storage.update_claim(conn, claim_id, "approved", "human_approved", risks)
        draft, created = tools.create_claim_draft(conn, claim_id)
        print(f"    OA 草稿：{draft['draft_no']}（{'新建' if created else '已存在'}）")
        tools.notify_user(
            conn,
            claim["user_id"],
            f"报销单 {claim_id} 已通过人工审批，OA 草稿 {draft['draft_no']} 已生成。",
            claim_id,
        )
    else:
        storage.update_claim(conn, claim_id, "rejected", "human_rejected", risks)
        tools.notify_user(conn, claim["user_id"], f"报销单 {claim_id} 已被驳回：{comment or '无审批意见'}", claim_id)

    print(SEP)
    print(f"审批完成：{claim_id} -> {'approved' if decision == 'approve' else 'rejected'}")
    print(SEP)
    return storage.fetch_claim(conn, claim_id)
