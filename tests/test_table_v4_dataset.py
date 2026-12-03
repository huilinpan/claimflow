"""表格发票 v4（多币种）契约：题数与规则标签必须自洽。"""

from __future__ import annotations

import json
from pathlib import Path

from claimflow import rules

ROOT = Path(__file__).resolve().parents[1]
DATASET = json.loads(
    (ROOT / "eval" / "tasks_table_v4.json").read_text(encoding="utf-8")
)


def test_table_v4_counts_and_groups():
    assert len(DATASET) == 10
    assert len({task["id"] for task in DATASET}) == 10
    assert {task["group"] for task in DATASET} == {
        "fx_approved",
        "fx_over_limit",
        "fx_budget",
        "fx_error",
    }
    assert any(task["invoice"].get("currency") == "USD" for task in DATASET)
    assert any(task["invoice"].get("currency") == "EUR" for task in DATASET)
    assert any("exchange_rate" not in task["invoice"] for task in DATASET)


def test_table_v4_labels_match_rules_engine():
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
