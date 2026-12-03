"""制度检索：n-gram 关键词、检索评测指标和 embedding 配置校验。"""

import pytest

from claimflow import embeddings, retrieval_eval, storage


def test_keyword_search_prefers_expected_policy(client):
    conn = storage.get_conn()
    try:
        results = storage.search_policies_keyword(conn, "出差住宿酒店每晚限额", 3)
    finally:
        conn.close()
    assert results
    assert results[0]["id"] == "p_travel"


def test_hash_embedding_dimension():
    assert embeddings.provider() == "hash"
    assert embeddings.dimension() == 256
    vector = embeddings.embed("发票抬头必须是公司全称")
    assert len(vector) == 256


def test_retrieval_eval_report(client, monkeypatch, tmp_path):
    monkeypatch.setenv("CLAIMFLOW_REPORT_DIR", str(tmp_path))
    report = retrieval_eval.run_retrieval_eval(top_k=3, report_name="retrieval_test.json")
    assert report["policies"] >= 9
    assert report["queries"] == 27
    assert 0.0 <= report["keyword"]["recall_at_k"] <= 1.0
    assert 0.0 <= report["embedding"]["mrr"] <= 1.0
    assert report["keyword"]["recall_at_k"] >= 0.8
    assert (tmp_path / "retrieval_test.json").exists()


def test_openai_provider_requires_base_url(monkeypatch):
    monkeypatch.setenv("CLAIMFLOW_EMBEDDING_PROVIDER", "openai")
    monkeypatch.delenv("CLAIMFLOW_EMBEDDING_BASE_URL", raising=False)
    with pytest.raises(embeddings.EmbeddingError, match="CLAIMFLOW_EMBEDDING_BASE_URL"):
        embeddings.embed("测试")
