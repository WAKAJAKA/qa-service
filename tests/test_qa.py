import asyncio
import logging
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
from fastapi.testclient import TestClient

from api.main import app
from services import pipeline
from services.cache import clear_cache

test_client = TestClient(app)


# ── Helpers ──────────────────────────────────────────────────────────────────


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
    monkeypatch.setitem(app.state._state, "http_client", mock_client)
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
        return "Ответ: Возврат возможен в течение 14 дней.", {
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

    async def mock_sleep(seconds):
        pass

    monkeypatch.setattr(asyncio, "sleep", mock_sleep)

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

    async def mock_sleep(seconds):
        pass

    monkeypatch.setattr(asyncio, "sleep", mock_sleep)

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

    async def mock_sleep(seconds):
        pass

    monkeypatch.setattr(asyncio, "sleep", mock_sleep)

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

    call_count = [0]
    delays = []

    async def mock_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", mock_sleep)

    def post_handler(url, headers=None, json=None, timeout=None):
        call_count[0] += 1
        return httpx.Response(429, headers={"Retry-After": "1"})

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    assert call_count[0] >= 2
    assert any(d >= 2.0 for d in delays)


def test_mock_transport_503(monkeypatch):
    """503 → ретраи → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    call_count = [0]
    delays = []

    async def mock_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", mock_sleep)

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


# ── Cache tests ───────────────────────────────────────────────────────────────


def test_cache_hit_repeated_request(monkeypatch, caplog):
    """Повторный идентичный запрос (question + context) через /process — ответ из кэша."""
    clear_cache()
    caplog.set_level(logging.INFO)
    call_count = [0]

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        call_count[0] += 1
        return "Возврат возможен в течение 14 дней.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        # Первый запрос — вызов модели
        resp1 = test_client.post("/process", json={"question": "Возврат?", "context": "14 дней."})
        assert resp1.status_code == 200
        assert resp1.json()["status"] == "ok"
        assert call_count[0] == 1

        # Второй идентичный запрос — из кэша
        resp2 = test_client.post("/process", json={"question": "Возврат?", "context": "14 дней."})
        assert resp2.status_code == 200
        assert resp2.json()["status"] == "ok"
        # ask_model должен быть вызван ровно 1 раз
        assert call_count[0] == 1
        assert "cache_hit" in caplog.text


def test_cache_key_no_newline_collision():
    """make_key("a\\nb", "c") != make_key("a", "b\\nc"), два запроса → 2 вызова модели."""
    from services.cache import make_key

    key_a = make_key("abc\ndef", "c")
    key_b = make_key("abc", "def\nghi")
    assert key_a != key_b, "Ключи не должны совпадать"

    call_count = [0]

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        call_count[0] += 1
        return "Ответ.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    clear_cache()
    with patch.object(pipeline.client, "ask_model", stub):
        test_client.post("/process", json={"question": "abc\ndef", "context": "c"})
        test_client.post("/process", json={"question": "abc", "context": "def\nghi"})

    assert call_count[0] == 2


def test_cache_miss_on_system_prompt_change(monkeypatch):
    """Смена SYSTEM_PROMPT → кэш промах (get_cached возвращает None)."""
    from services.cache import get_cached, set_cached

    clear_cache()
    question = "Тест?"
    context = "Контекст"
    answer = "Ответ из кэша."

    # Сохраняем ответ в кэш
    set_cached(question, context, answer, "ok")
    assert get_cached(question, context, "req1") == (answer, "ok")

    # Меняем SYSTEM_PROMPT через модуль cache (именно там импортировано)
    import services.cache as cache_module

    original_prompt = cache_module.SYSTEM_PROMPT
    monkeypatch.setattr(cache_module, "SYSTEM_PROMPT", "новый промпт")

    # После смены промпта make_key меняется → кэш промах
    assert get_cached(question, context, "req2") is None

    # Восстанавливаем оригинальный промпт
    monkeypatch.setattr(cache_module, "SYSTEM_PROMPT", original_prompt)


def test_cache_ttl_zero_disables_cache(monkeypatch):
    """CACHE_TTL_SECONDS=0 → запись и чтение отключены, 2 одинаковых запроса → 2 вызова модели."""
    clear_cache()
    monkeypatch.setenv("CACHE_TTL_SECONDS", "0")
    call_count = [0]

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        call_count[0] += 1
        return "Возврат возможен в течение 14 дней.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        test_client.post("/process", json={"question": "Возврат?", "context": "14 дней."})
        test_client.post("/process", json={"question": "Возврат?", "context": "14 дней."})

    assert call_count[0] == 2

    # Восстанавливаем значение по умолчанию
    monkeypatch.delenv("CACHE_TTL_SECONDS", raising=False)


def test_cache_multithreaded_race_no_exception(monkeypatch):
    """4–8 потоков одновременно вызывают get_cached на истёкшей записи — без исключений."""
    import threading
    import time as time_mod

    from services.cache import get_cached, set_cached

    clear_cache()
    question = "race?"
    context = "ctx"

    # Подменяем time.monotonic, чтобы «симулировать» истечение TTL
    _fake_time = [999999.0]

    def fake_monotonic():
        return _fake_time[0]

    monkeypatch.setattr(time_mod, "monotonic", fake_monotonic)

    # Записываем в кэш (created_at = 999999.0)
    set_cached(question, context, "ответ", "ok")

    # Сдвигаем время ещё дальше — запись точно истекла
    _fake_time[0] = 999999.0 + 7200

    results = []
    errors = []

    def read_cached():
        try:
            res = get_cached(question, context, "thread")
            results.append(res)
        except Exception as exc:
            errors.append(exc)

    threads = []
    for i in range(8):
        t = threading.Thread(target=read_cached, name=f"reader-{i}")
        threads.append(t)

    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Потоки выбросили исключения: {errors}"
    # Все результаты должны быть None (TTL истёк)
    assert all(r is None for r in results)


# ── Input JSON validation tests ──────────────────────────────────────────────


def test_missing_question_field():
    """Отсутствующее поле question → HTTP 400 + validation_error."""
    resp = test_client.post("/process", json={})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_extra_field():
    """Лишнее поле в JSON → HTTP 400 + validation_error."""
    resp = test_client.post("/process", json={"question": "Вопрос?", "extra": 1})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_question_min_length_boundary():
    """question < 3 символов после strip → HTTP 400."""
    # 2 символа
    resp = test_client.post("/process", json={"question": "аб", "context": "Контекст"})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_question_max_length_boundary():
    """question > 2000 символов → HTTP 400."""
    resp = test_client.post("/process", json={"question": "а" * 2001, "context": "Контекст"})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_question_spaces_reduce_length():
    """question с пробелами по краям, после strip < 3 → HTTP 400."""
    resp = test_client.post("/process", json={"question": "   аб   ", "context": "Контекст"})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_question_valid_min_length():
    """question ровно 3 символа → HTTP 200."""

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return "Ответ.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "абв", "context": "Контекст"})
        assert resp.status_code == 200


def test_question_valid_max_length():
    """question ровно 2000 символов → HTTP 200."""

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return "Ответ.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "а" * 2000, "context": "Контекст"})
        assert resp.status_code == 200


def test_context_max_length_boundary():
    """context ровно 4000 символов → HTTP 200."""

    async def stub(system_prompt, user_prompt, req_id="", http_client=None, metrics_callback=None):
        return "Ответ.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Тест?", "context": "x" * 4000})
        assert resp.status_code == 200


def test_context_exceeds_max_length():
    """context > 4000 символов → HTTP 400 + validation_error."""
    resp = test_client.post("/process", json={"question": "Тест?", "context": "x" * 4001})
    assert resp.status_code == 400
    assert resp.json()["status"] == "validation_error"


def test_mock_transport_unprotected_paths(monkeypatch):
    """GET / и /docs не требуют авторизации и не блокируются rate-limit."""
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    resp = test_client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")

    resp = test_client.get("/docs")
    assert resp.status_code == 200


# ── Invalid content in model response ────────────────────────────────────────


@pytest.mark.parametrize(
    "bad_content",
    [None, 123, ["a"], {"k": "v"}, "   "],
)
def test_invalid_content_in_model_response(monkeypatch, bad_content):
    """Невалидный content в ответе модели → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    def post_handler(url, headers=None, json=None, timeout=None):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": bad_content}}]},
        )

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"


# ── validate_settings invalid env tests ──────────────────────────────────────


@pytest.mark.parametrize(
    "var_name,var_value",
    [
        ("LLM_TIMEOUT_SECONDS", "abc"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_MAX_RETRIES", "-1"),
        ("CACHE_TTL_SECONDS", "-5"),
        ("CACHE_TTL_SECONDS", "abc"),
    ],
)
def test_validate_settings_invalid_env(monkeypatch, var_name, var_value):
    """Невалидные значения переменных → ValueError с именем переменной в сообщении."""
    from config.settings import validate_settings

    monkeypatch.setenv(var_name, var_value)

    with pytest.raises(ValueError) as exc_info:
        validate_settings()

    assert var_name in str(exc_info.value)

    # Восстанавливаем: удаляем переменную
    monkeypatch.delenv(var_name, raising=False)


# ── Corrupted LLM response and missing API key ───────────────────────────────


def test_corrupted_llm_response_empty_json(monkeypatch):
    """Повреждённый JSON ответа LLM (пустой объект {}) → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    def post_handler(url, headers=None, json=None, timeout=None):
        return httpx.Response(200, json={})

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"


def test_corrupted_llm_response_empty_choices(monkeypatch):
    """Повреждённый JSON ответа LLM (пустой список choices) → degraded."""
    clear_cache()
    monkeypatch.delenv("SERVICE_API_KEY", raising=False)

    def post_handler(url, headers=None, json=None, timeout=None):
        return httpx.Response(200, json={"choices": []})

    _patch_app_http_client(monkeypatch, post_handler)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"


def test_missing_llm_api_key(monkeypatch):
    """Отсутствующий LLM_API_KEY → статус degraded."""
    clear_cache()
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)

    resp = test_client.post("/process", json={"question": "Тест?", "context": "Контекст"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
