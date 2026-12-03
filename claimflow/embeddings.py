"""可选文本向量后端：默认 hash，零依赖可复现。

- `hash`：字符级 hashing trick，256 维，用于离线 demo 和回归基线；
- `openai`：任意 OpenAI 兼容 `/embeddings` 接口（OpenAI / SiliconFlow / Qwen 等）；
- `local`：可选 sentence-transformers 本地模型（如 BAAI/bge-small-zh-v1.5）。

通过 CLAIMFLOW_EMBEDDING_PROVIDER 切换；其余后端均为懒加载，不装依赖也能跑 CLI。
"""

import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request

DIM = 256

_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]")
_MODEL_CACHE = {}
_DIM_CACHE = {}


class EmbeddingError(Exception):
    """向量后端不可用或返回格式异常。"""


def provider():
    return os.environ.get("CLAIMFLOW_EMBEDDING_PROVIDER", "hash").strip().lower()


def model_name():
    if provider() == "local":
        return os.environ.get("CLAIMFLOW_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
    if provider() == "openai":
        return os.environ.get("CLAIMFLOW_EMBEDDING_MODEL", "text-embedding-3-small")
    return "hash-256"


def tokenize(text):
    """字符 / 单词 + 中文相邻二元组，供 hash 向量和关键词检索共用。"""
    base = _TOKEN_RE.findall((text or "").lower())
    tokens = list(base)
    for left, right in zip(base, base[1:]):
        if "\u4e00" <= left <= "\u9fff" and "\u4e00" <= right <= "\u9fff":
            tokens.append(left + right)
    return tokens


def _hash_embed(text):
    vector = [0.0] * DIM
    for token in tokenize(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "little") % DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [round(value / norm, 6) for value in vector]


def _openai_config():
    base = os.environ.get("CLAIMFLOW_EMBEDDING_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise EmbeddingError(
            "缺少 CLAIMFLOW_EMBEDDING_BASE_URL，例如 https://api.openai.com/v1"
        )
    key = os.environ.get("CLAIMFLOW_EMBEDDING_API_KEY") or os.environ.get("LLM_API_KEY", "")
    if not key:
        raise EmbeddingError("缺少 CLAIMFLOW_EMBEDDING_API_KEY 或 LLM_API_KEY")
    return base, key, model_name()


def _openai_embed(texts):
    base, key, model = _openai_config()
    payload = json.dumps({"model": model, "input": texts}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        base + "/embeddings",
        data=payload,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")[:200]
        raise EmbeddingError(f"embedding HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise EmbeddingError(f"embedding 请求失败：{exc}") from exc

    items = sorted(body.get("data") or [], key=lambda item: item.get("index", 0))
    vectors = [item.get("embedding") for item in items]
    if len(vectors) != len(texts) or any(not vector for vector in vectors):
        raise EmbeddingError("embedding 返回数量或内容异常")
    return vectors


def _local_model():
    name = model_name()
    cached = _MODEL_CACHE.get(name)
    if cached is not None:
        return cached
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise EmbeddingError(
            "local embedding 需要安装 sentence-transformers：python -m pip install sentence-transformers"
        ) from exc
    try:
        model = SentenceTransformer(name)
    except Exception as exc:
        raise EmbeddingError(f"加载本地 embedding 模型失败：{name}：{exc}") from exc
    _MODEL_CACHE[name] = model
    return model


def _local_embed(texts):
    model = _local_model()
    vectors = model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=32,
        show_progress_bar=False,
    )
    return [list(map(float, vector)) for vector in vectors]


def embed_batch(texts):
    if not texts:
        return []
    current = provider()
    if current == "hash":
        return [_hash_embed(text) for text in texts]
    if current == "openai":
        return _openai_embed(list(texts))
    if current == "local":
        return _local_embed(list(texts))
    raise EmbeddingError(f"未知 embedding provider：{current}")


def embed(text):
    return embed_batch([text or ""])[0]


BGE_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


def embed_query(text):
    """查询向量。BGE 官方建议短查询加检索指令，文档侧不加。"""
    query = text or ""
    if provider() == "local" and "bge" in model_name().lower():
        query = BGE_QUERY_PREFIX + query
    return embed(query)


def dimension():
    current = provider()
    if current == "hash":
        return DIM
    if current == "local":
        return int(_local_model().get_sentence_embedding_dimension())
    if current == "openai":
        base, _, model = _openai_config()
        key = ("openai", base, model)
        if key not in _DIM_CACHE:
            _DIM_CACHE[key] = len(embed("dimension probe"))
        return _DIM_CACHE[key]
    raise EmbeddingError(f"未知 embedding provider：{current}")


def to_vector_literal(vector):
    """转成 pgvector 接受的 '[0.1,0.2,...]' 文本。"""
    return "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
