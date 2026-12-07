import asyncio
import logging
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from fastapi.testclient import TestClient

from api.main import app
from services import pipeline
from services.cache import clear_cache

test_client = TestClient(app)


# ── Helpers ──────────────────────────────────────────────────────────────────


class _MockAsyncClient:
    """Mock httpx.AsyncClient для тестирования без реальных HTTP-вызовов."""

    def __init__(self, post_handler):
        self._post_handler = post_handler
        self.aclosed = False
        self.call_count = 0

    async def post(self, url, headers=None, json=None, timeout=None):
        self.call_count += 1
        return await asyncio.get_event_loop().run_in_executor(None, self._post_handler, url, headers, json, timeout)

    async def aclose(self):
        self.aclosed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()


def _mock_async_client_factory(post_handler):
    """Возвращает класс-заменитель httpx.AsyncClient."""

    class MockAsyncClient(_MockAsyncClient):
        def __init__(self, *a, **kw):
            super().__init__(post_handler)

    return MockAsyncClient


def _make_mock_http_client(post_handler):
    """Создаёт mock-клиент для патча app.state.http_client."""

    class MockHTTPClient:
        def __init__(self):
            self.aclosed = False
            self.call_count = 0

        async def post(self, url, headers=None, json=None, timeout=None):
            self.call_count += 1
            response = post_handler(url, headers, json, timeout)
            # httpx.Response.raise_for_status() требует request для создания
            # HTTPStatusError; всегда прикрепляем заглушку.
            response.request = httpx.Request("POST", url, headers=headers, json=json)
            return response

        async def aclose(self):
            self.aclosed = True

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            await self.aclose()

    return MockHTTPClient()


def _patch_app_http_client(monkeypatch, post_handler):
    """Патчит app.state.http_client mock-клиентом."""
    mock_client = _make_mock_http_client(post_handler)
    # Прямая запись в _state, чтобы State.__getattr__ её видел.
    app.state._state["http_client"] = mock_client
    # ask_model проверяет LLM_API_KEY и LLM_BASE_URL; без них он сразу
    # raises ModelUnavailableError и не доходит до HTTP-вызова.
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:8080")
    # Бюджет 30 сек — достаточно для минимум одного ретрая с exponential backoff.
    monkeypatch.setenv("REQUEST_BUDGET_SECONDS", "30")
    return mock_client


# ── Existing tests (fixed) ───────────────────────────────────────────────────


def test_valid_question_and_context(monkeypatch, caplog):
    clear_cache()
    caplog.set_level(logging.INFO)

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return "Возврат возможен в течение 14 дней.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Возврат?", "context": "14 дней."})
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["answer"] == "Возврат возможен в течение 14 дней."
        assert 0 < len(data["answer"]) <= 200
        assert "промпт_собран" in caplog.text and "ответ_модели" in caplog.text


def test_answer_preserves_responsibility_word(monkeypatch, caplog):
    clear_cache()
    caplog.set_level(logging.INFO)

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return "Ответственность за возврат несёт покупатель.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Кто несёт ответственность?", "context": "Текст"})
        assert resp.status_code == 200
        assert "Ответственность" in resp.json()["answer"]


def test_answer_rejects_two_sentences(monkeypatch, caplog):
    clear_cache()
    caplog.set_level(logging.INFO)

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return "Первое предложение. Второе предложение.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "degraded"


def test_validation_errors(caplog):
    caplog.set_level(logging.INFO)
    bad = [
        {"question": ""},
        {"question": " "},
        {"question": "а"},
        {"question": "Вопрос?", "context": "x" * 5000},
    ]
    for payload in bad:
        resp = test_client.post("/process", json=payload)
        assert resp.status_code == 400
        assert resp.json()["status"] == "validation_error"
    assert "промпт_собран" not in caplog.text


# ── MockTransport tests (патчим app.state.http_client через monkeypatch) ──────


def test_mock_transport_connect_error(monkeypatch):
    """ConnectError → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    def post_handler(url, headers=None, json=None, timeout=None):
        raise httpx.ConnectError("connection refused")

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"


def test_mock_transport_network_error(monkeypatch):
    """NetworkError → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    def post_handler(url, headers=None, json=None, timeout=None):
        raise httpx.NetworkError("network error")

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"


def test_mock_transport_timeout_exception(monkeypatch):
    """TimeoutException → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    def post_handler(url, headers=None, json=None, timeout=None):
        raise httpx.TimeoutException("timeout")

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"


def test_mock_transport_429_with_retry_after(monkeypatch):
    """429 с Retry-After → ретраи → degraded (исчерпание)."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    monkeypatch.setenv("REQUEST_BUDGET_SECONDS", "1")

    call_count = [0]

    def post_handler(url, headers=None, json=None, timeout=None):
        call_count[0] += 1
        return httpx.Response(429, headers={"Retry-After": "1"})

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert call_count[0] >= 2


def test_mock_transport_503(monkeypatch):
    """503 → ретраи → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    monkeypatch.setenv("REQUEST_BUDGET_SECONDS", "1")

    call_count = [0]

    def post_handler(url, headers=None, json=None, timeout=None):
        call_count[0] += 1
        return httpx.Response(503)

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert call_count[0] >= 2


def test_mock_transport_401_unauthorized(monkeypatch):
    """401 → НЕ ретраим (4xx кроме 429) → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    call_count = [0]

    def post_handler(url, headers=None, json=None, timeout=None):
        call_count[0] += 1
        return httpx.Response(401, json={"detail": "invalid api key"})

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert call_count[0] == 1


def test_mock_transport_success(monkeypatch):
    """Успешный ответ через mock-транспорт → ok."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    monkeypatch.setenv("REQUEST_BUDGET_SECONDS", "1")

    def post_handler(url, headers=None, json=None, timeout=None):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Короткий ответ."}}]},
        )

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["answer"] == "Короткий ответ."


def test_mock_transport_success_calls_correct_metrics(monkeypatch):
    """Успешный запрос через mock-транспорт → ok + проверка payload."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)
    monkeypatch.setenv("REQUEST_BUDGET_SECONDS", "1")

    captured_json = [None]

    def post_handler(url, headers=None, json=None, timeout=None):
        captured_json[0] = json
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Ответ по контексту."}}]},
        )

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert captured_json[0] is not None
    assert "model" in captured_json[0]
    assert "messages" in captured_json[0]


# ── Invalid content type tests ───────────────────────────────────────────────


def test_invalid_content_none(monkeypatch):
    """content: None → преобразуется в "" (field_validator), ответ "Не знаю"."""
    clear_cache()
    resp = test_client.post("/process", json={"question": "Тест?", "context": None})
    assert resp.status_code == 200
    assert resp.json()["answer"] == "Не знаю"


def test_invalid_content_int(monkeypatch):
    """content: int → validation_error."""
    clear_cache()
    resp = test_client.post("/process", json={"question": "Тест?", "context": 42})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_invalid_content_list(monkeypatch):
    """content: list → validation_error."""
    clear_cache()
    resp = test_client.post("/process", json={"question": "Тест?", "context": [1, 2]})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_invalid_content_dict(monkeypatch):
    """content: dict → validation_error."""
    clear_cache()
    resp = test_client.post("/process", json={"question": "Тест?", "context": {"key": "value"}})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_invalid_question_none(monkeypatch):
    """question: None → validation_error."""
    clear_cache()
    resp = test_client.post("/process", json={"question": None, "context": "Контекст"})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_invalid_question_int(monkeypatch):
    """question: int → validation_error."""
    clear_cache()
    resp = test_client.post("/process", json={"question": 42, "context": "Контекст"})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_empty_question(monkeypatch):
    """question: "" → validation_error (min_length=3)."""
    clear_cache()
    resp = test_client.post("/process", json={"question": "", "context": "Контекст"})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_empty_context_ok(monkeypatch):
    """Пустой context → "Не знаю"."""
    clear_cache()
    resp = test_client.post("/process", json={"question": "Тест?", "context": ""})
    assert resp.status_code == 200
    data = resp.json()
    assert data["answer"] == "Не знаю"
    assert data["status"] == "ok"


def test_answer_exceeds_200_chars(monkeypatch, caplog):
    """Ответ > 200 символов → InternalError → degraded."""
    clear_cache()
    caplog.set_level(logging.INFO)

    long_answer = "А" * 201

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return long_answer, {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "degraded"


def test_mock_transport_unprotected_paths(monkeypatch):
    """GET / и /docs не требуют авторизации и не блокируются rate-limit."""
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    resp = test_client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")

    resp = test_client.get("/docs")
    assert resp.status_code == 200
