import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.main import app
from services import pipeline
from services.cache import clear_cache

test_client = TestClient(app)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _reload_main_module():
    """Перезагружает api.main через importlib.reload, возвращая перезагруженный модуль."""
    import importlib

    import api.main as main_mod

    main_mod = importlib.reload(main_mod)
    return main_mod


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clear_cache():
    """Очищаем кэш перед каждым тестом."""
    clear_cache()
    yield
    clear_cache()


# ── Auth tests ───────────────────────────────────────────────────────────────


def test_auth_missing_key_skips_check(monkeypatch, caplog):
    """Когда SERVICE_API_KEY не задан — авторизация пропускает все запросы."""
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    async def stub(
        system_prompt,
        user_prompt,
        req_id="",
        max_retries=None,
        retry_delay=None,
        http_client=None,
        metrics_callback=None,
    ):
        return "Ответ", {"llm_duration_ms": 0, "upstream_status": 200, "retries": 0}

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
        assert resp.status_code == 200


def test_auth_invalid_key_returns_401(monkeypatch, caplog):
    """Неверный X-Service-Key → 401."""
    monkeypatch.setenv("SERVICE_API_KEY", "my-secret")
    main_mod = _reload_main_module()

    tc = TestClient(main_mod.app)
    resp = tc.post(
        "/process",
        json={"question": "Тест?", "context": "Контекст"},
        headers={"X-Service-Key": "wrong"},
    )
    assert resp.status_code == 401
    data = resp.json()
    assert data["status"] == "unauthorized"
    assert "error" in data
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)


def test_auth_valid_key_passes(monkeypatch, caplog):
    """Верный X-Service-Key → запрос проходит (возвращает degraded т.к. LLM не доступна)."""
    monkeypatch.setenv("SERVICE_API_KEY", "my-secret")
    main_mod = _reload_main_module()

    tc = TestClient(main_mod.app)
    resp = tc.post(
        "/process",
        json={"question": "Тест?", "context": "Контекст"},
        headers={"X-Service-Key": "my-secret"},
    )
    # Auth прошёл, LLM недоступна → degraded
    assert resp.status_code == 200
    assert resp.json()["status"] == "degraded"
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)


# ── Rate limit tests ─────────────────────────────────────────────────────────


def test_rate_limit_returns_429(monkeypatch, caplog):
    """При превышении лимита запросов → 429 — тестируем _check_rate_limit напрямую."""
    monkeypatch.setenv("SERVICE_API_KEY", "my-secret")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1")
    monkeypatch.setenv("RATE_LIMIT_WINDOW", "60")
    main_mod = _reload_main_module()

    # Сбрасываем bucket после reload
    main_mod._rate_limit_buckets.clear()

    async def run():
        # 1-й запрос: bucket=[], len=0 < 1 → True
        allowed1 = await main_mod._check_rate_limit("client-1")
        assert allowed1 is True

        # 2-й запрос: bucket=[t1], len=1 >= 1 → False
        allowed2 = await main_mod._check_rate_limit("client-1")
        assert allowed2 is False

    asyncio.run(run())
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    monkeypatch.delenv("RATE_LIMIT_REQUESTS", raising=False)
    monkeypatch.delenv("RATE_LIMIT_WINDOW", raising=False)


def test_rate_limit_different_clients_independent(monkeypatch, caplog):
    """Разные клиенты имеют независимые лимиты."""
    monkeypatch.setenv("SERVICE_API_KEY", "my-secret")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS", "1")
    monkeypatch.setenv("RATE_LIMIT_WINDOW", "60")
    main_mod = _reload_main_module()

    main_mod._rate_limit_buckets.clear()

    async def run():
        # Клиент A: 1-й запрос проходит
        assert await main_mod._check_rate_limit("client-A") is True
        # Клиент A: 2-й запрос — лимит исчерпан
        assert await main_mod._check_rate_limit("client-A") is False
        # Клиент B: свой лимит — 1-й запрос проходит
        assert await main_mod._check_rate_limit("client-B") is True

    asyncio.run(run())
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    monkeypatch.delenv("RATE_LIMIT_REQUESTS", raising=False)
    monkeypatch.delenv("RATE_LIMIT_WINDOW", raising=False)


def test_rate_limit_without_auth_skipped(monkeypatch):
    """Без SERVICE_API_KEY rate limit не применяется."""
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    # Перезагружаем модуль, чтобы middleware подхватил отсутствие ключа
    main_mod = _reload_main_module()

    async def stub(
        system_prompt,
        user_prompt,
        req_id="",
        max_retries=None,
        retry_delay=None,
        http_client=None,
        metrics_callback=None,
    ):
        return "Ответ", {"llm_duration_ms": 0, "upstream_status": 200, "retries": 0}

    tc = TestClient(main_mod.app)

    with patch.object(pipeline.client, "ask_model", stub):
        for _ in range(100):
            resp = tc.post("/process", json={"question": "Тест?", "context": "Контекст"})
            assert resp.status_code == 200


# ── Redis cache tests ────────────────────────────────────────────────────────


def test_redis_cache_get_set():
    """Проверяет, что при mock Redis get_cached/set_cached работают через Redis."""
    import importlib
    import sys as _sys

    import services.cache as cache_module

    redis_backup = _sys.modules.pop("redis", None)

    try:
        mock_redis_instance = MagicMock()
        mock_redis_instance.get.return_value = None
        mock_redis_instance.setex.return_value = None
        mock_redis_instance.ping.return_value = True

        mock_redis_module = MagicMock()
        mock_redis_module.from_url.return_value = mock_redis_instance

        # Прямая установка в sys.modules + установка REDIS_URL
        _sys.modules["redis"] = mock_redis_module
        os.environ["REDIS_URL"] = "redis://localhost:6379"

        # Перезагружаем services.cache, чтобы он подхватил mock Redis
        cache_module = importlib.reload(cache_module)

        # _redis_available становится True после первого вызова _init_redis()
        result = cache_module.get_cached("q1", "ctx1", "req-1")
        assert result is None
        assert cache_module._redis_available is True

        # set_cached должен вызвать redis.setex
        cache_module.set_cached("q1", "ctx1", "Ответ", "ok")
        assert mock_redis_instance.setex.call_count == 1

        # get_cached с существующим ключом
        mock_redis_instance.get.return_value = json.dumps(("Ответ из Redis", "ok"))
        result = cache_module.get_cached("q1", "ctx1", "req-2")
        assert result == ("Ответ из Redis", "ok")

        # clear_cache
        cache_module.clear_cache()
        assert mock_redis_instance.flushdb.call_count >= 1
    finally:
        _sys.modules.pop("redis", None)
        if redis_backup:
            _sys.modules["redis"] = redis_backup
        os.environ.pop("REDIS_URL", None)
        # Восстанавливаем исходный модуль
        import services.cache as _cache_mod

        importlib.reload(_cache_mod)


def test_redis_unavailable_falls_back_to_memory():
    """При недоступности Redis кэш работает на in-memory."""
    os.environ.pop("REDIS_URL", None)

    import importlib

    import services.cache as cache_module

    cache_module = importlib.reload(cache_module)

    assert cache_module._redis_available is False

    cache_module.set_cached("q1", "ctx1", "Ответ", "ok")
    result = cache_module.get_cached("q1", "ctx1", "req-1")
    assert result == ("Ответ", "ok")

    cache_module.clear_cache()


def test_redis_import_error_falls_back(monkeypatch):
    """Если пакет redis не установлен — graceful fallback на in-memory."""
    import importlib
    import sys as _sys

    import services.cache as cache_module

    redis_backup = _sys.modules.pop("redis", None)

    try:
        monkeypatch.setitem(sys.modules, "redis", None)
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")

        # Перезагружаем services.cache, чтобы он подхватил отсутствие redis
        cache_module = importlib.reload(cache_module)

        assert cache_module._redis_available is False

        cache_module.set_cached("q1", "ctx1", "Ответ", "ok")
        result = cache_module.get_cached("q1", "ctx1", "req-1")
        assert result == ("Ответ", "ok")
    finally:
        os.environ.pop("REDIS_URL", None)
        if redis_backup:
            _sys.modules["redis"] = redis_backup
        # Восстанавливаем исходный модуль
        import services.cache as _cache_mod

        importlib.reload(_cache_mod)
