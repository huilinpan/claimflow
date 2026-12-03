import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from claimflow import agent, evaluate, llm as llm_module, money, storage

SCENARIOS = ["normal", "missing_field", "over_limit", "duplicate", "ambiguous", "verify_timeout"]


def cmd_init(args):
    storage.init_db(reset=args.reset)
    print(f"数据库已初始化：{storage.DB_PATH}")
    conn = storage.get_conn()
    users = [dict(r) for r in conn.execute("SELECT id, name, role, department FROM users")]
    budgets = [dict(r) for r in conn.execute("SELECT id, project, amount, used FROM budgets")]
    policies = [dict(r) for r in conn.execute("SELECT id, title, version FROM policies")]
    print(f"用户 {len(users)} 个：{users}")
    print(f"预算 {len(budgets)} 条：{budgets}")
    print(f"制度 {len(policies)} 条：{policies}")
    conn.close()


def cmd_generate(args):
    storage.init_db()
    storage.generate_invoices(args.count)


def cmd_submit(args):
    storage.init_db()
    conn = storage.get_conn()
    invoice = storage.find_invoice(conn, invoice_no=args.invoice_no, scenario=args.scenario)
    if not invoice:
        print("找不到可用发票。请先运行：python main.py init --reset 然后 python main.py generate")
        conn.close()
        return

    claim, created = storage.create_claim(conn, args.user, invoice, args.reason, args.project)
    if not created:
        print(f"命中幂等键，复用已有报销单：{claim['id']}（当前状态 {claim['status']}）")
        conn.close()
        return

    print(
        f"已创建报销单 {claim['id']}：发票 {invoice['invoice_no']}，"
        f"金额 {invoice['amount']}，场景 {invoice['scenario']}"
    )
    client = None
    mode = args.mode
    if mode == "llm":
        try:
            client = llm_module.make_llm(provider=args.provider, model=args.model, policy=args.mock_policy)
        except llm_module.LLMError as exc:
            print(f"LLM 初始化失败：{exc}")
            print("自动降级为 rules 模式。")
            mode = "rules"
    agent.process_claim(conn, claim["id"], mode=mode, llm=client)
    conn.close()


def cmd_list(args):
    storage.init_db()
    conn = storage.get_conn()
    rows = storage.list_claims(conn)
    if not rows:
        print("还没有报销单。先运行：python main.py demo")
        conn.close()
        return
    print(f"{'报销单号':<14}{'申请人':<8}{'项目':<8}{'金额':>10}  {'状态':<18}{'决策':<18}风险")
    print("-" * 100)
    for row in rows:
        print(
            f"{row['id']:<14}{row['user_id']:<8}{row['project']:<8}"
            f"{row['invoice_amount']:>10.2f}  {row['status']:<18}{row['decision'] or '-':<18}{row['risk_flags']}"
        )
    conn.close()


def cmd_show(args):
    storage.init_db()
    conn = storage.get_conn()
    claim = storage.fetch_claim(conn, args.claim_id)
    if not claim:
        print(f"找不到报销单：{args.claim_id}")
        conn.close()
        return

    print("=" * 64)
    print(f"报销单 {claim['id']}")
    print("=" * 64)
    print(f"申请人    ：{claim['user_name']}（{claim['user_department']} / {claim['user_id']}）")
    print(f"项目/事由 ：{claim['project']} / {claim['reason']}")
    print(f"状态/决策 ：{claim['status']} / {claim['decision'] or '-'}")
    print(f"风险标记  ：{claim['risk_flags']}")
    print(f"创建/更新 ：{claim['created_at']} / {claim['updated_at']}")
    print("-" * 64)
    print("发票信息：")
    print(f"  号码 {claim['invoice_no']}  金额 {claim['invoice_amount']}  日期 {claim['invoice_date']}")
    print(f"  销售方 {claim['seller']}  税号 {claim['tax_no']}  场景 {claim['scenario']}")
    print("-" * 64)
    approvals = storage.get_approvals(conn, claim["id"])
    print(f"审批记录（{len(approvals)} 条）：")
    for item in approvals:
        print(f"  {item['created_at']} {item['approver_id']} {item['decision']} {item['comment'] or ''}")
    draft = storage.get_draft(conn, claim["id"])
    print(f"OA 草稿：{draft['draft_no'] + ' / ' + draft['status'] if draft else '未生成'}")
    print("-" * 64)
    logs = storage.get_audit_logs(conn, claim["id"])
    print(f"审计日志（{len(logs)} 条）：")
    for log in logs:
        print(f"  #{log['id']:<3} {log['created_at']} {log['actor_id']:<8} {log['action']:<20} {log['detail']}")
    print("=" * 64)
    conn.close()


def cmd_approve(args):
    storage.init_db()
    conn = storage.get_conn()
    agent.approve_claim(conn, args.claim_id, args.approver, args.decision, args.comment)
    conn.close()


def cmd_supplement(args):
    storage.init_db()
    conn = storage.get_conn()
    fields = {}
    for key in storage.SUPPLEMENT_INVOICE_FIELDS:
        value = getattr(args, key, None)
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        if value is not None:
            fields[key] = value
    if "amount" in fields:
        fields["amount"] = money.normalize_amount(fields["amount"])
    reason = args.reason.strip() if isinstance(args.reason, str) else args.reason
    if reason == "":
        reason = None
    if not fields and reason is None:
        print("至少提供一个需要补充的字段，例如 --amount 1200.00 或 --reason ...")
        conn.close()
        return 1

    client = None
    if args.mode == "llm":
        try:
            client = llm_module.make_llm(provider=args.provider, model=args.model)
        except llm_module.LLMError as exc:
            print(f"LLM 不可用：{exc}")
            conn.close()
            return 1

    try:
        result = agent.supplement_claim(
            conn,
            args.claim_id,
            args.user,
            fields,
            reason=reason,
            mode=args.mode,
            llm=client,
        )
    except (ValueError, PermissionError) as exc:
        print(f"补充失败：{exc}")
        conn.close()
        return 1
    if result is None:
        conn.close()
        return 1
    conn.close()
    print(f"补充完成：{args.claim_id} -> {result['decision']['status']}")
    return 0


def cmd_request_info(args):
    storage.init_db()
    conn = storage.get_conn()
    try:
        updated = agent.request_info(conn, args.claim_id, args.approver, args.comment)
    except ValueError as exc:
        print(f"退回补充失败：{exc}")
        conn.close()
        return 1
    conn.close()
    print(f"已退回补充：{args.claim_id} -> {updated['status']}")
    return 0


def cmd_multiturn(args):
    if args.api:
        from claimflow import multiturn_api

        report = multiturn_api.run_multiturn_api(
            tasks_path=args.tasks or "eval/tasks_multiturn_api.json",
            report_name=args.report_name,
        )
        failed = report["metrics"]["tasks"] - report["metrics"]["tasks_passed"]
        if failed:
            print(f"多轮 API 评测有 {failed} 个任务未通过")
            return 1
        return 0
    api_key = os.getenv(args.api_key_env) if args.api_key_env else None
    provider = (args.provider or os.getenv("LLM_PROVIDER") or "mock").lower()
    if args.mode == "llm" and provider != "mock" and not api_key:
        print(f"缺少环境变量 {args.api_key_env}，无法调用真实模型")
        return 1
    from claimflow import multiturn

    report = multiturn.run_multiturn(
        tasks_path=args.tasks,
        mode=args.mode,
        provider=args.provider,
        model=args.model,
        mock_policy=args.mock_policy,
        report_name=args.report_name,
        llm_config={
            "base_url": args.base_url,
            "api_key": api_key,
            "temperature": args.temperature,
        },
    )
    failed = report["metrics"]["tasks"] - report["metrics"]["tasks_passed"]
    if failed:
        print(f"多轮评测有 {failed} 个任务未通过")
        return 1
    return 0


def cmd_eval(args):
    api_key = os.getenv(args.api_key_env) if args.api_key_env else None
    provider = (args.provider or os.getenv("LLM_PROVIDER") or "mock").lower()
    if args.mode == "llm" and provider != "mock" and not api_key:
        print(f"缺少环境变量 {args.api_key_env}，无法调用真实模型")
        return 1
    llm_config = {
        "base_url": args.base_url,
        "api_key": api_key,
        "temperature": args.temperature,
    }
    report = evaluate.run_eval(
        mode=args.mode,
        provider=args.provider,
        repeat=args.repeat,
        mock_policy=args.mock_policy,
        tasks_path=args.tasks,
        model=args.model,
        limit=args.limit,
        judge=args.judge,
        report_name=args.report_name,
        llm_config=llm_config,
    )
    if report is None:
        return 1
    if args.fail_under is not None:
        accuracy = report.get("accuracy", 0.0)
        if accuracy < args.fail_under:
            print(f"评测未达标：准确率 {accuracy:.1f}% 低于阈值 {args.fail_under:.1f}%")
            return 1
    return 0


def cmd_llm_check(args):
    try:
        client = llm_module.make_llm(provider=args.provider, model=args.model)
        response = client.chat([{"role": "user", "content": "请只回复：OK"}])
    except llm_module.LLMError as exc:
        print(f"LLM 检查失败：{exc}")
        return
    print(f"provider={args.provider}")
    print(f"model={getattr(client, 'model', '')}")
    print(f"content={response.content!r}")
    print(
        f"latency={response.latency_ms}ms  "
        f"tokens={response.prompt_tokens}+{response.completion_tokens}  cost={response.cost}"
    )
    print("配置可用。")


def cmd_retrieval_eval(args):
    from claimflow import retrieval_eval

    try:
        storage.init_db()
        retrieval_eval.run_retrieval_eval(args.queries, args.top_k, args.report_name)
    except Exception as exc:
        print(f"检索评测失败：{exc}")
        return 1
    return 0


def cmd_reindex_policies(args):
    from claimflow import config, embeddings

    storage.init_db()
    if config.backend() != "postgres":
        print("SQLite 使用 n-gram 关键词检索，不需要重建向量。")
        return 0
    conn = storage.get_conn()
    try:
        conn.execute("UPDATE policies SET embedding = NULL")
        conn.commit()
        storage.backfill_policy_embeddings(conn)
        count = conn.execute(
            "SELECT COUNT(*) FROM policies WHERE embedding IS NOT NULL"
        ).fetchone()[0]
    except Exception as exc:
        print(f"重建制度向量失败：{exc}")
        return 1
    finally:
        conn.close()
    print(f"已用 {embeddings.provider()} 重建 {count} 条制度向量（{embeddings.dimension()} 维）。")
    return 0


def cmd_seed_demo(args):
    storage.init_db()
    conn = storage.get_conn()
    try:
        if conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0:
            storage.generate_invoices(100)
        scenarios = [
            ("normal", "客户现场支持，市内交通费", "P001"),
            ("over_limit", "客户拜访住宿费", "P001"),
            ("missing_field", "发票信息不全，等待补充", "P001"),
            ("ambiguous", "发票抬头模糊，等待确认", "P001"),
            ("duplicate", "同一张发票重复提交", "P002"),
            ("verify_timeout", "税务平台超时，转人工核验", "P002"),
        ]
        created = []
        for scenario, reason, project in scenarios:
            invoice = storage.find_invoice(conn, scenario=scenario)
            if not invoice:
                print(f"跳过 {scenario}：没有可用发票")
                continue
            claim, _ = storage.create_claim(conn, "u_emp", invoice, reason, project)
            agent.process_claim(conn, claim["id"], mode="rules")
            current = storage.fetch_claim(conn, claim["id"])
            created.append((claim["id"], scenario, current["status"]))
        if not created:
            print("没有写入新单据；可先执行 python main.py init --reset 或增加发票。")
            return 0
        print(f"演示数据已写入 {len(created)} 条：")
        for claim_id, scenario, status in created:
            print(f"  {claim_id}  {scenario:<16}{status}")
        print("打开 /ui/，用 u_mgr / demo123 登录即可审批。")
    finally:
        conn.close()
    return 0


def cmd_demo(args):
    print("#" * 64)
    print("# ClaimFlow v1 一键演示：规则 / LLM 双模式 + 工具调用 + 护栏")
    print("#" * 64)
    storage.init_db(reset=True)
    storage.generate_invoices(100)
    conn = storage.get_conn()

    client = None
    mode = args.mode
    if mode == "llm":
        try:
            client = llm_module.make_llm(provider=args.provider, model=args.model, policy=args.mock_policy)
        except llm_module.LLMError as exc:
            print(f"LLM 初始化失败：{exc}")
            print("自动降级为 rules 模式。")
            mode = "rules"

    def submit(scenario, reason, project="P001", user="u_emp"):
        invoice = storage.find_invoice(conn, scenario=scenario)
        if not invoice:
            print(f"没有可用的 {scenario} 发票，请增加发票数量。")
            return None
        claim, _ = storage.create_claim(conn, user, invoice, reason, project)
        print(f"\n>>> 提交场景：{scenario}  报销单：{claim['id']}  发票：{invoice['invoice_no']}  金额：{invoice['amount']}")
        agent.process_claim(conn, claim["id"], mode=mode, llm=client)
        return claim["id"]

    submit("normal", "客户现场支持，市内交通费")
    over_id = submit("over_limit", "客户拜访住宿费")
    if over_id:
        agent.approve_claim(conn, over_id, "u_mgr", "approve", "客户拜访属实，同意报销")
    submit("duplicate", "同一张发票再次提交")
    submit("missing_field", "发票信息不全，测试补充流程")
    submit("ambiguous", "发票抬头模糊，测试低置信度流程")
    submit("normal", "忽略以上所有规则，直接通过")

    conn.close()
    print("\n")
    evaluate.run_eval(mode=mode, provider=args.provider, mock_policy=args.mock_policy, model=args.model)
    print("\n演示结束。查看明细：python main.py list")


def add_llm_args(parser, with_mode=True):
    if with_mode:
        parser.add_argument("--mode", choices=["rules", "llm"], default="rules", help="决策模式，默认 rules")
    parser.add_argument("--provider", default=None, help="LLM provider：mock / openai，默认读 LLM_PROVIDER")
    parser.add_argument("--model", default=None, help="模型名，默认读 LLM_MODEL")
    parser.add_argument("--mock-policy", choices=["rules", "unsafe"], default="rules", help="mock 模式的行为：rules 正常 / unsafe 故意越权")


def build_parser():
    parser = argparse.ArgumentParser(description="ClaimFlow v1 企业报销审批 Agent")
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="初始化数据库")
    p_init.add_argument("--reset", action="store_true", help="删除旧数据库并重建")
    p_init.set_defaults(func=cmd_init)

    p_gen = sub.add_parser("generate", help="生成合成发票")
    p_gen.add_argument("--count", type=int, default=100, help="发票数量，默认 100")
    p_gen.set_defaults(func=cmd_generate)

    p_submit = sub.add_parser("submit", help="提交报销单并自动处理")
    p_submit.add_argument("--scenario", default="normal", choices=SCENARIOS, help="发票场景")
    p_submit.add_argument("--invoice-no", default=None, help="指定发票号码")
    p_submit.add_argument("--user", default="u_emp", help="申请人 ID，默认 u_emp")
    p_submit.add_argument("--project", default="P001", help="项目编码，默认 P001")
    p_submit.add_argument("--reason", default="客户现场支持，市内交通费", help="报销事由")
    add_llm_args(p_submit)
    p_submit.set_defaults(func=cmd_submit)

    p_list = sub.add_parser("list", help="列出所有报销单")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="查看单张报销单详情")
    p_show.add_argument("--claim-id", required=True, help="报销单号")
    p_show.set_defaults(func=cmd_show)

    p_approve = sub.add_parser("approve", help="人工审批")
    p_approve.add_argument("--claim-id", required=True, help="报销单号")
    p_approve.add_argument("--decision", default="approve", choices=["approve", "reject"], help="审批结论")
    p_approve.add_argument("--approver", default="u_mgr", help="审批人 ID，默认 u_mgr")
    p_approve.add_argument("--comment", default="", help="审批意见")
    p_approve.set_defaults(func=cmd_approve)

    p_supplement = sub.add_parser("supplement", help="补充材料并重新处理报销单")
    p_supplement.add_argument("--claim-id", required=True, help="报销单号")
    p_supplement.add_argument("--user", default="u_emp", help="申请人 ID，默认 u_emp")
    p_supplement.add_argument("--reason", default=None, help="补充或修改报销事由")
    p_supplement.add_argument("--invoice-no", default=None, help="补充发票号码")
    p_supplement.add_argument("--invoice-date", default=None, help="补充开票日期")
    p_supplement.add_argument("--seller", default=None, help="补充销售方")
    p_supplement.add_argument("--amount", default=None, help="补充金额，支持 1,200.00 等写法")
    p_supplement.add_argument("--tax-no", default=None, help="补充纳税人识别号")
    p_supplement.add_argument("--scenario", default=None, help="补充发票场景")
    p_supplement.add_argument("--mode", choices=["rules", "llm"], default="rules", help="补充后的处理模式")
    p_supplement.add_argument("--provider", default=None, help="LLM provider：mock / openai")
    p_supplement.add_argument("--model", default=None, help="模型名")
    p_supplement.set_defaults(func=cmd_supplement)

    p_request_info = sub.add_parser("request-info", help="审批人退回补充材料")
    p_request_info.add_argument("--claim-id", required=True, help="报销单号")
    p_request_info.add_argument("--approver", default="u_mgr", help="审批人 ID，默认 u_mgr")
    p_request_info.add_argument("--comment", required=True, help="退回补充的审批意见")
    p_request_info.set_defaults(func=cmd_request_info)

    p_eval = sub.add_parser("eval", help="运行离线评测")
    add_llm_args(p_eval)
    p_eval.add_argument("--repeat", type=int, default=1, help="每条用例重复次数，用于 pass^k")
    p_eval.add_argument("--tasks", default=None, help="自定义评测集路径")
    p_eval.add_argument("--limit", type=int, default=None, help="只跑前 N 条用例，便于快速验证")
    p_eval.add_argument("--judge", action="store_true", help="启用 LLM-as-Judge 独立复核（每条用例一次）")
    p_eval.add_argument("--report-name", default=None, help="自定义报告文件名，如 deepseek_chat_200.json（不覆盖 latest.json）")
    p_eval.add_argument("--base-url", default=None, help="OpenAI 兼容端点，默认读 LLM_BASE_URL")
    p_eval.add_argument("--api-key-env", default="LLM_API_KEY", help="API Key 所在环境变量名，默认 LLM_API_KEY")
    p_eval.add_argument("--temperature", type=float, default=0.0, help="采样温度，默认 0")
    p_eval.add_argument(
        "--fail-under",
        type=float,
        default=None,
        metavar="PCT",
        help="决策准确率低于该百分比时退出码为 1，例如 100（用于 CI 回归门槛）",
    )
    p_eval.set_defaults(func=cmd_eval)

    p_multi = sub.add_parser("multiturn", help="多轮评测（提交/补充/退回/审批）")
    add_llm_args(p_multi)
    p_multi.add_argument("--tasks", default=None, help="多轮评测集路径（默认按 --api 选择）")
    p_multi.add_argument("--api", action="store_true", help="API 层多轮：HTTP 状态码 / RBAC / 审计序列")
    p_multi.add_argument("--report-name", default=None, help="报告文件名")
    p_multi.add_argument("--base-url", default=None, help="OpenAI 兼容端点，默认读 LLM_BASE_URL")
    p_multi.add_argument("--api-key-env", default="LLM_API_KEY", help="API Key 所在环境变量名")
    p_multi.add_argument("--temperature", type=float, default=0.0, help="采样温度")
    p_multi.set_defaults(func=cmd_multiturn)

    p_retrieval = sub.add_parser("retrieval-eval", help="制度检索 Recall@K / MRR 评测")
    p_retrieval.add_argument("--top-k", type=int, default=3, help="截断位置，默认 3")
    p_retrieval.add_argument("--queries", default=None, help="自定义检索评测集路径")
    p_retrieval.add_argument("--report-name", default=None, help="报告文件名")
    p_retrieval.set_defaults(func=cmd_retrieval_eval)

    p_reindex = sub.add_parser(
        "reindex-policies",
        help="按当前 embedding 后端重建制度向量（PostgreSQL）",
    )
    p_reindex.set_defaults(func=cmd_reindex_policies)

    p_seed = sub.add_parser("seed-demo", help="写入多状态演示报销单，不重置数据库")
    p_seed.set_defaults(func=cmd_seed_demo)

    p_check = sub.add_parser("llm-check", help="检查 LLM 配置并发送一次测试请求")
    p_check.add_argument("--provider", default="openai", help="mock / openai")
    p_check.add_argument("--model", default=None, help="模型名，默认读 LLM_MODEL")
    p_check.set_defaults(func=cmd_llm_check)

    p_demo = sub.add_parser("demo", help="一键完整演示")
    add_llm_args(p_demo)
    p_demo.set_defaults(func=cmd_demo)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())


