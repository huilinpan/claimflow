"""表格发票 v5（外币 + 含税/折扣组合）契约。"""

from __future__ import annotations

import json
from pathlib import Path

from claimflow import rules

ROOT = Path(__file__).resolve().parents[1]
DATASET = json.loads(
    (ROOT / "eval" / "tasks_table_v5.json").read_text(encoding="utf-8")
)


def test_table_v5_counts_and_groups():
    assert len(DATASET) == 10
    assert len({task["id"] for task in DATASET}) == 10
    assert {task["group"] for task in DATASET} == {
        "fx_tax_included",
        "fx_tax_exclusive",
        "fx_discount",
        "fx_discount_over_limit",
        "fx_tax_over_limit",
        "fx_tax_error",
        "fx_budget",
    }


def test_table_v5_labels_match_rules_engine():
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
