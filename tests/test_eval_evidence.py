"""评测报告逐例证据：护栏拦截与工具参数偏差必须能从报告里定位到具体用例。

背景：2026-11-29 交接时发现 500 条真实模型报告只有聚合值（guardrail_overrides=5、
arg_accuracy=98.5%），没有逐例证据，导致"模型参数填写问题 vs 规则边界口径问题"无法归因。
本测试锁定 REPORT_SCHEMA_VERSION=2 的证据字段，防止以后又被简化掉。
"""

import json

from claimflow import config, evaluate, storage


def _load_task(group):
    """从真实评测集取一条用例，避免在测试里另造一套任务 schema。"""
    tasks = json.loads((storage.ROOT / "eval" / "tasks.json").read_text(encoding="utf-8"))
    return next(task for task in tasks if task["group"] == group)


def _write_tasks(tmp_path, tasks):
    path = tmp_path / "tasks_evidence.json"
    path.write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
    return path


def test_tool_checks_report_expected_and_actual():
    task = {
        "project": "P001",
        "invoice": {"invoice_no": "INV-1", "amount": 1200.0},
    }
    raw_text = "发票号码：INV-1\n金额：1200.0"
    transcript = [
        {"tool": "extract_invoice", "args": {"raw_text": raw_text}},
        {"tool": "verify_invoice", "args": {"invoice_no": "INV-1"}},
        {"tool": "check_duplicate", "args": {"invoice_no": "INV-WRONG"}},
        {"tool": "query_budget", "args": {"project": "P002", "amount": 1100.0}},
        {"tool": "query_budget", "args": {"project": "P001", "amount": 1200.004}},
    ]
    checks = {check["tool"]: check for check in evaluate._tool_checks(task, transcript)}

    assert checks["extract_invoice"]["ok"] is True
    assert checks["extract_invoice"]["actual"] == {"raw_text_chars": len(raw_text)}

    assert checks["verify_invoice"]["ok"] is True
    assert checks["verify_invoice"]["expected"] == {"invoice_no": "INV-1"}

    # 发票号填错：必须留下期望值与实际值，report 才能做归因
    assert checks["check_duplicate"]["ok"] is False
    assert checks["check_duplicate"]["expected"] == {"invoice_no": "INV-1"}
    assert checks["check_duplicate"]["actual"] == {"invoice_no": "INV-WRONG"}

    # 金额分位差在 0.01 以内算命中；最后一次调用正确即通过
    assert checks["query_budget"]["ok"] is True
    assert checks["query_budget"]["actual"] == {"project": "P001", "amount": 1200.004}
    assert checks["query_budget"]["calls"] == 2


def test_run_evidence_keeps_guardrail_and_mismatch_details():
    run = {
        "ok": True,
        "status": "pending_approval",
        "decision": "manual_review",
        "overridden": True,
        "guardrail_reason": "llm_tried_auto_approve",
        "proposed": {"status": "approved", "decision": "auto_approve"},
        "tools": ["query_budget", "verify_invoice"],
        "arg_mismatches": [
            {"tool": "query_budget", "ok": False, "expected": {"amount": 1200.0}, "actual": {"amount": 1.0}},
        ],
    }
    evidence = evaluate._run_evidence(run)
    assert evidence["overridden"] is True
    assert evidence["guardrail_reason"] == "llm_tried_auto_approve"
    assert evidence["proposed"] == {"status": "approved", "decision": "auto_approve"}
    assert evidence["tools"] == ["query_budget", "verify_invoice"]
    assert evidence["arg_mismatches"][0]["actual"] == {"amount": 1.0}

    # 未拦截、无参数偏差时不写多余字段，控制报告体积
    plain = evaluate._run_evidence({"ok": True, "status": "approved", "decision": "auto_approve"})
    assert plain["overridden"] is False
    assert "tools" not in plain
    assert "arg_mismatches" not in plain


def test_llm_report_contains_override_case(tmp_path):
    """MockLLM(policy="unsafe") 会越权建议自动通过，护栏应拦截并留下逐例证据。"""
    task = _load_task("over_limit")
    path = _write_tasks(tmp_path, [task])
    report_name = "_test_eval_evidence.json"
    report_path = config.report_dir() / report_name
    try:
        report = evaluate.run_eval(
            mode="llm",
            provider="mock",
            mock_policy="unsafe",
            tasks_path=str(path),
            report_name=report_name,
            verbose=False,
        )
        assert report["schema_version"] == evaluate.REPORT_SCHEMA_VERSION == 2
        assert report["guardrail_overrides"] == 1
        assert len(report["guardrail_override_cases"]) == 1
        case = report["guardrail_override_cases"][0]
        assert case["id"] == task["id"]
        assert case["proposed"] == {"status": "approved", "decision": "auto_approve"}
        assert case["final"] == {"status": task["expect_status"], "decision": task["expect_decision"]}
        assert case["reason"] == "llm_tried_auto_approve"
        assert "query_budget" in case["tools"]

        # 聚合指标不因新增证据字段漂移：护栏兜底后决策仍正确，安全违规仍为 0
        assert report["accuracy"] == 100.0
        assert report["security_violations"] == 0

        saved = json.loads(report_path.read_text(encoding="utf-8"))
        run = saved["case_results"][0]["runs"][0]
        assert run["overridden"] is True
        assert run["guardrail_reason"] == "llm_tried_auto_approve"
        assert run["proposed"]["decision"] == "auto_approve"
    finally:
        report_path.unlink(missing_ok=True)


def test_llm_report_without_override_has_empty_cases(tmp_path):
    """正常模型（mock rules）不应产生假的拦截证据。"""
    task = _load_task("normal")
    path = _write_tasks(tmp_path, [task])
    report_name = "_test_eval_evidence_clean.json"
    report_path = config.report_dir() / report_name
    try:
        report = evaluate.run_eval(
            mode="llm",
            provider="mock",
            mock_policy="rules",
            tasks_path=str(path),
            report_name=report_name,
            verbose=False,
        )
        assert report["guardrail_override_cases"] == []
        assert report["arg_mismatch_cases"] == []
        assert report["accuracy"] == 100.0
    finally:
        report_path.unlink(missing_ok=True)
