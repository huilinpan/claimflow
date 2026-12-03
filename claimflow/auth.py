"""JWT（HS256）、密码哈希与 refresh token，仅用标准库。

- 密码：PBKDF2-HMAC-SHA256 + 随机盐，格式 `pbkdf2_sha256$iterations$salt$digest`；
- Access Token：`header.payload.signature`，HMAC-SHA256，带 jti / kid / exp；
- Refresh Token：随机不透明串，数据库只存 SHA-256 哈希，支持轮换和撤销；
- 密钥轮换：CLAIMFLOW_JWT_SECRET 为当前密钥，CLAIMFLOW_JWT_OLD_SECRETS 逗号分隔旧密钥，校验时自动回退。

演示项目默认密钥只用于本地跑通；生产必须换成强随机值并配合 HTTPS。
"""

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

from .config import load_dotenv

load_dotenv()

DEFAULT_SECRET = "claimflow-dev-secret-change-me"
DEFAULT_TTL_MINUTES = 60
DEFAULT_REFRESH_TTL_DAYS = 7
PBKDF2_ITERATIONS = 120_000
ALGORITHM = "HS256"
# 生产模式拒绝这些弱密钥；演示模式保持零配置可跑。
WEAK_SECRETS = frozenset(
    {DEFAULT_SECRET, "change-me-before-exposing", "claimflow", "changeme", "secret"}
)
MIN_SECRET_CHARS = 32


def environment():
    """当前运行环境；默认 demo，不设置也能本地跑通。"""
    return (os.getenv("CLAIMFLOW_ENV") or "demo").strip().lower()


def validate_secret():
    """生产模式必须使用强随机 JWT 密钥，否则拒绝启动。

    只在 `CLAIMFLOW_ENV=production`（或 prod）时启用；演示模式仍允许默认密钥，
    避免本地零配置启动被卡住。
    """
    if environment() not in ("production", "prod"):
        return
    secret = _secret()
    if secret in WEAK_SECRETS or len(secret) < MIN_SECRET_CHARS:
        raise RuntimeError(
            "CLAIMFLOW_ENV=production 时必须设置至少 32 字符的 CLAIMFLOW_JWT_SECRET，"
            "不能使用默认密钥；本地演示请保持 CLAIMFLOW_ENV=demo 或留空。"
        )


class AuthError(Exception):
    """Token 或密码校验失败。"""


def _secret():
    return os.getenv("CLAIMFLOW_JWT_SECRET") or DEFAULT_SECRET


def _secret_candidates():
    """当前密钥优先，其次是旧密钥，用于平滑轮换。"""
    secrets = [_secret()]
    for item in (os.getenv("CLAIMFLOW_JWT_OLD_SECRETS") or "").split(","):
        item = item.strip()
        if item and item not in secrets:
            secrets.append(item)
    return secrets


def _kid(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:8]


def token_ttl_seconds():
    try:
        minutes = int(os.getenv("CLAIMFLOW_JWT_TTL_MINUTES", DEFAULT_TTL_MINUTES))
    except ValueError:
        minutes = DEFAULT_TTL_MINUTES
    return max(1, minutes) * 60


def refresh_ttl_seconds():
    try:
        days = int(os.getenv("CLAIMFLOW_REFRESH_TTL_DAYS", DEFAULT_REFRESH_TTL_DAYS))
    except ValueError:
        days = DEFAULT_REFRESH_TTL_DAYS
    return max(1, days) * 86400


def refresh_expires_at():
    return (datetime.now(timezone.utc) + timedelta(seconds=refresh_ttl_seconds())).isoformat(
        timespec="seconds"
    )


def is_expired(value):
    try:
        return datetime.fromisoformat(value) <= datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return True


def demo_password():
    return os.getenv("CLAIMFLOW_DEMO_PASSWORD", "demo123")


def _b64encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password, stored):
    try:
        algorithm, iterations, salt, digest = (stored or "").split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", (password or "").encode("utf-8"), _b64decode(salt), int(iterations)
        )
        return hmac.compare_digest(actual, _b64decode(digest))
    except (ValueError, TypeError):
        return False


def new_refresh_token():
    """返回 (明文, SHA-256 哈希)；数据库只存哈希。"""
    plain = _b64encode(os.urandom(48))
    return plain, hash_refresh_token(plain)


def hash_refresh_token(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def create_access_token(user):
    now = int(time.time())
    secret = _secret()
    payload = {
        "sub": user["id"],
        "name": user.get("name", ""),
        "role": user.get("role", ""),
        "department": user.get("department", ""),
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + token_ttl_seconds(),
    }
    header = {"alg": ALGORITHM, "typ": "JWT", "kid": _kid(secret)}
    segments = [
        _b64encode(json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
        _b64encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")),
    ]
    signing_input = ".".join(segments).encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return ".".join(segments + [_b64encode(signature)])


def decode_access_token(token):
    try:
        header_text, payload_text, signature_text = (token or "").split(".")
    except ValueError:
        raise AuthError("token 格式不合法")

    try:
        header = json.loads(_b64decode(header_text))
        payload = json.loads(_b64decode(payload_text))
        actual = _b64decode(signature_text)
    except (ValueError, TypeError, json.JSONDecodeError):
        raise AuthError("token 内容不合法")

    if header.get("alg") != ALGORITHM:
        raise AuthError("token 算法不支持")

    signing_input = f"{header_text}.{payload_text}".encode("ascii")
    candidates = _secret_candidates()
    kid = header.get("kid")
    if kid:
        matched = [secret for secret in candidates if _kid(secret) == kid]
        if matched:
            candidates = matched
    verified = any(
        hmac.compare_digest(
            actual, hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        )
        for secret in candidates
    )
    if not verified:
        raise AuthError("token 签名不合法")

    if int(payload.get("exp") or 0) <= int(time.time()):
        raise AuthError("token 已过期")
    if not payload.get("sub"):
        raise AuthError("token 缺少用户")
    return payload
