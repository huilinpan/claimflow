"""表格发票难例集契约：题数、分组与规则标签必须自洽。"""

from __future__ import annotations

import json
from pathlib import Path

from claimflow import rules

ROOT = Path(__file__).resolve().parents[1]
DATASET = json.loads((ROOT / "eval" / "tasks_table.json").read_text(encoding="utf-8"))


def test_table_dataset_counts_and_groups():
    assert len(DATASET) == 20
    assert len({task["id"] for task in DATASET}) == 20
    groups = {task["group"] for task in DATASET}
    assert groups == {
        "table_valid",
        "table_over_limit",
        "table_item_mismatch",
        "table_sum_mismatch",
        "table_item_missing_name",
        "table_budget",
    }
    assert all(task["invoice"].get("items") for task in DATASET)


def test_table_labels_match_rules_engine():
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
