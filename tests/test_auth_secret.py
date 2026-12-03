"""JWT 密钥 fail-fast：生产模式拒绝默认/弱密钥，演示模式保持零配置可跑。"""

from __future__ import annotations

import pytest

from claimflow import auth


def _production(monkeypatch, secret: str | None):
    monkeypatch.setenv("CLAIMFLOW_ENV", "production")
    if secret is None:
        monkeypatch.delenv("CLAIMFLOW_JWT_SECRET", raising=False)
    else:
        monkeypatch.setenv("CLAIMFLOW_JWT_SECRET", secret)


def test_production_rejects_default_secret(monkeypatch):
    _production(monkeypatch, None)
    with pytest.raises(RuntimeError, match="CLAIMFLOW_JWT_SECRET"):
        auth.validate_secret()


def test_production_rejects_weak_secret(monkeypatch):
    _production(monkeypatch, "change-me-before-exposing")
    with pytest.raises(RuntimeError):
        auth.validate_secret()


def test_production_rejects_short_secret(monkeypatch):
    _production(monkeypatch, "short-secret")
    with pytest.raises(RuntimeError):
        auth.validate_secret()


def test_production_accepts_strong_secret(monkeypatch):
    _production(monkeypatch, "x" * 40)
    auth.validate_secret()


def test_demo_allows_default_secret(monkeypatch):
    monkeypatch.delenv("CLAIMFLOW_ENV", raising=False)
    monkeypatch.delenv("CLAIMFLOW_JWT_SECRET", raising=False)
    auth.validate_secret()
