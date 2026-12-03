"""表格发票 v2（折扣行）契约：题数与规则标签必须自洽。"""

from __future__ import annotations

import json
from pathlib import Path

from claimflow import rules

ROOT = Path(__file__).resolve().parents[1]
DATASET = json.loads(
    (ROOT / "eval" / "tasks_table_v2.json").read_text(encoding="utf-8")
)


def test_table_v2_counts_and_groups():
    assert len(DATASET) == 10
    assert len({task["id"] for task in DATASET}) == 10
    assert {task["group"] for task in DATASET} == {
        "discount_valid",
        "discount_error",
        "discount_over_limit",
        "discount_boundary",
        "discount_budget",
    }
    discount_rows = [
        item
        for task in DATASET
        for item in task["invoice"]["items"]
        if item.get("discount") or str(item.get("kind") or "").strip() == "折扣"
    ]
    assert len(discount_rows) >= 10


def test_table_v2_labels_match_rules_engine():
    for task in DATASET:
        actual = rules.evaluate(
            task["invoice"],
            task["reason"],
            task["project"],
            task["budget"],
            verify_error=task.get("verify_error"),
            duplicate=task.get("duplicate"),
        )
        assert (actual["status"], actual["decision"]) == (
            task["expect_status"],
            task["expect_decision"],
        ), task["id"]
