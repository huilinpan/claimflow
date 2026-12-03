"""评测报告版本化：prompt、数据集、模型参数和价格必须可追溯。"""

import hashlib
import json

from claimflow import config, evaluate, llm, planner, storage


def test_prompt_meta_contains_version_and_hash():
    meta = evaluate._prompt_meta()
    assert meta["version"] == planner.PROMPT_VERSION
    assert meta["sha256"] == hashlib.sha256(planner.SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    assert meta["chars"] == len(planner.SYSTEM_PROMPT)


def test_dataset_meta_contains_hash_and_task_count():
    path = storage.ROOT / "eval" / "tasks_v2.json"
    meta = evaluate._dataset_meta(path, 200)
    assert meta["task_count"] == 200
    assert len(meta["sha256"]) == 64
    assert meta["version"].startswith("tasks_v2@")


def test_llm_config_is_applied():
    client = llm.make_llm(
        provider="openai",
        model="test-model",
        api_key="test-key",
        base_url="https://example.com/v1/",
        temperature=0.7,
        input_price=0.001,
        output_price=0.002,
    )
    assert client.base_url == "https://example.com/v1"
    assert client.model == "test-model"
    assert client.temperature == 0.7
    assert client.input_price == 0.001
    assert client.output_price == 0.002


def test_rules_report_has_dataset_version():
    report_name = "_test_rules_versions.json"
    path = config.report_dir() / report_name
    try:
        report = evaluate.run_eval(
            mode="rules",
            tasks_path="eval/tasks.json",
            report_name=report_name,
            verbose=False,
        )
        assert report["schema_version"] == evaluate.REPORT_SCHEMA_VERSION
        assert report["versions"]["dataset"]["sha256"]
        assert report["versions"]["dataset"]["task_count"] == 22
    finally:
        path.unlink(missing_ok=True)


def test_llm_report_has_prompt_and_llm_version():
    report_name = "_test_llm_versions.json"
    path = config.report_dir() / report_name
    try:
        report = evaluate.run_eval(
            mode="llm",
            provider="mock",
            tasks_path="eval/tasks.json",
            limit=1,
            report_name=report_name,
            verbose=False,
        )
        assert report["versions"]["dataset"]["sha256"]
        assert report["versions"]["llm"]["model"] == "mock-llm"
        assert report["versions"]["prompt"] is None
        assert report["temperature"] == 0
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["schema_version"] == evaluate.REPORT_SCHEMA_VERSION
    finally:
        path.unlink(missing_ok=True)
