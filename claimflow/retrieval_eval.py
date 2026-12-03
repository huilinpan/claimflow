"""制度检索评测：对比 n-gram 关键词与当前 embedding 后端的 Recall@K / MRR。

不依赖 pgvector，直接对制度文本做向量余弦排序，因此 SQLite 环境也能跑；
PostgreSQL 下 pgvector 走的是同一批 embedding，指标口径一致。
"""

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from . import config, embeddings, storage

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUERIES = ROOT / "eval" / "retrieval_queries.json"


def _cosine(left, right):
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    return dot / ((left_norm * right_norm) or 1.0)


def _load_queries(path):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    queries = payload.get("queries", [])
    if not queries:
        raise ValueError(f"评测集为空：{path}")
    return queries


def _metrics(rankings, queries, top_k):
    recall = 0
    reciprocal = 0.0
    for ranked_ids, item in zip(rankings, queries):
        expected = set(item.get("expected") or [])
        rank = next((index + 1 for index, pid in enumerate(ranked_ids) if pid in expected), None)
        if rank is not None:
            if rank <= top_k:
                recall += 1
            reciprocal += 1.0 / rank
    total = len(queries) or 1
    return {
        "recall_at_k": round(recall / total, 4),
        "mrr": round(reciprocal / total, 4),
    }


def run_retrieval_eval(queries_path=None, top_k=3, report_name=None):
    queries_path = Path(queries_path or DEFAULT_QUERIES)
    queries = _load_queries(queries_path)
    conn = storage.get_conn()
    try:
        policies = [
            dict(row)
            for row in conn.execute("SELECT id, title, content FROM policies ORDER BY id")
        ]
        if not policies:
            raise RuntimeError("制度库为空，请先运行 python main.py init")

        keyword_rankings = [
            [item["id"] for item in storage.search_policies_keyword(conn, item["query"], top_k)]
            for item in queries
        ]
    finally:
        conn.close()

    policy_texts = [f"{policy['title']}\n{policy['content']}" for policy in policies]
    policy_vectors = embeddings.embed_batch(policy_texts)
    query_vectors = [embeddings.embed_query(item["query"]) for item in queries]
    embedding_rankings = []
    for vector in query_vectors:
        scored = sorted(
            zip(policy_vectors, [policy["id"] for policy in policies]),
            key=lambda pair: -_cosine(vector, pair[0]),
        )
        embedding_rankings.append([pid for _, pid in scored[:top_k]])

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": embeddings.provider(),
        "model": embeddings.model_name(),
        "dimension": len(policy_vectors[0]),
        "top_k": top_k,
        "policies": len(policies),
        "queries": len(queries),
        "keyword": _metrics(keyword_rankings, queries, top_k),
        "embedding": _metrics(embedding_rankings, queries, top_k),
        "details": [
            {
                "id": item["id"],
                "query": item["query"],
                "expected": item.get("expected", []),
                "keyword": keyword_rankings[index],
                "embedding": embedding_rankings[index],
            }
            for index, item in enumerate(queries)
        ],
    }

    report_dir = config.report_dir()
    report_dir.mkdir(parents=True, exist_ok=True)
    filename = report_name or f"retrieval_{embeddings.provider()}.json"
    report_path = report_dir / filename
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report["report_path"] = str(report_path)

    print(
        f"制度检索评测：{report['policies']} 条制度 / {report['queries']} 条查询 / "
        f"top_k={top_k} / provider={report['provider']} ({report['dimension']} 维)"
    )
    print("-" * 58)
    print(f"{'后端':<16}{'Recall@' + str(top_k):<14}MRR")
    print(f"{'keyword':<16}{report['keyword']['recall_at_k']:<14.4f}{report['keyword']['mrr']:.4f}")
    print(
        f"{report['provider']:<16}{report['embedding']['recall_at_k']:<14.4f}"
        f"{report['embedding']['mrr']:.4f}"
    )
    print(f"报告：{report_path}")
    return report
