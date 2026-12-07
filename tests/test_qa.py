import logging
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from api.main import app
from llm.client import ModelUnavailableError
from services import pipeline
from services.cache import clear_cache

test_client = TestClient(app)


def test_valid_question_and_context(monkeypatch, caplog):
    clear_cache()
    caplog.set_level(logging.INFO)

    async def stub(system_prompt, user_prompt, req_id="", max_retries=None, retry_delay=None, http_client=None):
        return "Ответ: Возврат возможен в течение 14 дней.", {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        resp = test_client.post("/process", json={"question": "Возврат?", "context": "14 дней."})
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok" and 0 < len(data["answer"]) <= 200
        assert "промпт_собран" in caplog.text and "ответ_модели" in caplog.text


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


def test_model_unavailable_degraded(monkeypatch, caplog):
    clear_cache()
    caplog.set_level(logging.INFO)

    async def fail(system_prompt, user_prompt, req_id="", max_retries=None, retry_delay=None, http_client=None):
        raise ModelUnavailableError("timeout")

    with patch.object(pipeline.client, "ask_model", fail):
        resp = test_client.post("/process", json={"question": "Какой статус?", "context": "Активен"})
        assert resp.status_code == 200
        assert resp.json() == {
            "answer": "Сервис временно не может ответить на вопрос.",
            "status": "degraded",
        }
        assert any(r.levelname == "ERROR" and "вызов_модели" in r.message for r in caplog.records)


def test_context_cache_key_and_empty_context(monkeypatch):
    clear_cache()
    calls = 0

    async def stub(system_prompt, user_prompt, req_id="", max_retries=None, retry_delay=None, http_client=None):
        nonlocal calls
        calls += 1
        # Empty context: "--- КОНТЕКСТ ---\n\n--- КОНЕЦ КОНТЕКСТА ---"
        is_empty = "--- КОНТЕКСТ ---\n\n--- КОНЕЦ КОНТЕКСТА ---" in user_prompt
        return ("Не знаю" if is_empty else f"Ответ {calls}"), {
            "llm_duration_ms": 0,
            "upstream_status": 200,
            "retries": 0,
        }

    with patch.object(pipeline.client, "ask_model", stub):
        r1 = test_client.post("/process", json={"question": "Цена?", "context": "1"})
        r2 = test_client.post("/process", json={"question": "Цена?", "context": "2"})
        r3 = test_client.post("/process", json={"question": "Цена?"})
        assert calls == 2 and r1.json()["answer"] != r2.json()["answer"]
        assert r3.json() == {"answer": "Не знаю", "status": "ok"}
