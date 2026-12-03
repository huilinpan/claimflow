"""重复运行结果与配对显著性检验。"""

from claimflow import evaluate, storage
from eval.compare_models import _bootstrap_diff, _mcnemar_exact, _significance


def _report(name, values):
    return (
        {"name": name},
        {
            "case_results": [
                {"id": f"C{index}", "pass_all": value}
                for index, value in enumerate(values)
            ]
        },
    )


def test_mcnemar_exact_boundaries():
    assert _mcnemar_exact(0, 0) == 1.0
    assert _mcnemar_exact(10, 0) == 0.001953125
    assert _mcnemar_exact(0, 10) == 0.001953125


def test_bootstrap_diff_is_zero_for_identical_models():
    values = [1, 0, 1, 1, 0, 1]
    assert _bootstrap_diff(values, values) == (0.0, 0.0)


def test_significance_detects_discordant_cases():
    baseline = _report("A", [True] * 10)
    compare = _report("B", [True] * 4 + [False] * 6)
    markdown, details = _significance([baseline, compare])
    assert details[0]["only_baseline"] == 6
    assert details[0]["only_compare"] == 0
    assert details[0]["mcnemar_p"] < 0.05
    assert "差异显著" in markdown


def test_significance_reports_ceiling_effect():
    baseline = _report("A", [True] * 10)
    compare = _report("B", [True] * 10)
    markdown, details = _significance([baseline, compare])
    assert details[0]["mcnemar_p"] == 1.0
    assert "天花板" in markdown


def test_case_results_keep_all_repeats():
    report_name = "_test_repeat3.json"
    path = storage.ROOT / "eval" / "reports" / report_name
    try:
        report = evaluate.run_eval(
            mode="llm",
            provider="mock",
            tasks_path="eval/tasks.json",
            limit=1,
            repeat=3,
            report_name=report_name,
            verbose=False,
        )
        case = report["case_results"][0]
        assert case["total_runs"] == 3
        assert len(case["runs"]) == 3
        assert report["pass_k"] == 100.0
    finally:
        path.unlink(missing_ok=True)
