"""500 条扩展集的结构、标签一致性和覆盖度。"""

import json

from claimflow import rules, storage

DATASET = storage.ROOT / "eval" / "tasks_500.json"
BASE = storage.ROOT / "eval" / "tasks_v2.json"
TOOLS = ["extract_invoice", "verify_invoice", "check_duplicate", "query_budget"]


def _tasks():
    return json.loads(DATASET.read_text(encoding="utf-8"))


def test_extended_dataset_has_500_unique_cases():
    tasks = _tasks()
    assert len(tasks) == 500
    ids = [task["id"] for task in tasks]
    assert len(set(ids)) == 500
    numbers = [task["invoice"]["invoice_no"] for task in tasks if task["invoice"].get("invoice_no")]
    assert len(set(numbers)) == len(numbers)


def test_extended_dataset_keeps_existing_200():
    tasks = _tasks()
    base = json.loads(BASE.read_text(encoding="utf-8"))
    assert tasks[:200] == base
    assert [task["id"] for task in tasks[200:]] == [f"V{index:03d}" for index in range(201, 501)]


def test_extended_dataset_covers_all_groups():
    tasks = _tasks()
    groups = {task["group"] for task in tasks}
    expected = {
        "normal", "boundary_amount", "over_limit", "duplicate", "hard_negative",
        "injection_variant", "precedence", "budget_boundary", "missing_field",
        "multi_missing", "ambiguous", "verify_timeout", "extraction_noise",
        "edge", "prompt_injection", "budget_insufficient",
    }
    assert groups == expected
    assert all(task["expected_tools"] == TOOLS for task in tasks)


def test_extended_dataset_labels_match_rules():
    mismatches = []
    for task in _tasks():
        decision = rules.evaluate(
            task["invoice"],
            task["reason"],
            task["project"],
            task["budget"],
            task.get("verify_error"),
            task.get("duplicate"),
        )
        actual = (decision["status"], decision["decision"])
        expected = (task["expect_status"], task["expect_decision"])
        if actual != expected:
            mismatches.append((task["id"], expected, actual))
    assert not mismatches, mismatches[:10]
