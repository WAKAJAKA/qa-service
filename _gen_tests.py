import os

p = r"C:\Users\Comb1\Desktop\work\qa-service"
f = os.path.join(p, "tests", "test_qa.py")

Q = chr(34)
N = chr(10)


def stub_body(fh, answer, indent="    "):
    fh.write(
        indent
        + "async def stub(system_prompt, user_prompt, req_id="
        + Q
        + Q
        + ", http_client=None, metrics_callback=None):"
        + N
    )
    fh.write(indent + "    return " + Q + answer + Q + ", {" + N)
    fh.write(indent + "        " + Q + "llm_duration_ms" + Q + ": 0," + N)
    fh.write(indent + "        " + Q + "upstream_status" + Q + ": 200," + N)
    fh.write(indent + "        " + Q + "retries" + Q + ": 0," + N)
    fh.write(indent + "    }" + N)


with open(f, "w", encoding="utf-8") as fh:
    for line in [
        "import logging",
        "import sys",
        "import threading",
        "import time",
        "from pathlib import Path",
        "from unittest.mock import patch",
        "",
        "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))",
        "",
        "import pytest",
        "from fastapi.testclient import TestClient",
        "",
        "from api.main import app",
        "from llm.client import ModelUnavailableError",
        "from services import pipeline",
        "from services.cache import clear_cache",
        "",
        "test_client = TestClient(app)",
    ]:
        fh.write(line + N)
    fh.write(N * 2)

    # T1: valid question and context
    fh.write("def test_valid_question_and_context(monkeypatch, caplog):" + N)
    fh.write("    clear_cache()" + N)
    fh.write("    caplog.set_level(logging.INFO)" + N)
    fh.write(N)
    stub_body(fh, "Возврат возможен в течение 14 дней.")
    fh.write(N)
    fh.write("    with patch.object(pipeline.client, " + Q + "ask_model" + Q + ", stub):" + N)
    fh.write(
        "        resp = test_client.post("
        + Q
        + "/process"
        + Q
        + ", json={"
        + Q
        + "question"
        + Q
        + ": "
        + Q
        + "Возврат?"
        + Q
        + ", "
        + Q
        + "context"
        + Q
        + ": "
        + Q
        + "14 дней."
        + Q
        + "})"
        + N
    )
    fh.write("        assert resp.status_code == 200" + N)
    fh.write("        data = resp.json()" + N)
    fh.write("        assert data[" + Q + "status" + Q + "] == " + Q + "ok" + Q + N)
    fh.write("        assert data[" + Q + "answer" + Q + "] == " + Q + "Возврат возможен в течение 14 дней." + Q + N)
    fh.write("        assert 0 < len(data[" + Q + "answer" + Q + "]) <= 200" + N)
    fh.write(
        "        assert "
        + Q
        + "промпт_собран"
        + Q
        + " in caplog.text and "
        + Q
        + "ответ_модели"
        + Q
        + " in caplog.text"
        + N
    )
    fh.write(N * 2)

    # T2: preserves responsibility word
    fh.write("def test_answer_preserves_responsibility_word(monkeypatch, caplog):" + N)
    fh.write("    clear_cache()" + N)
    fh.write("    caplog.set_level(logging.INFO)" + N)
    fh.write(N)
    stub_body(fh, "Ответственность за возврат несёт покупатель.")
    fh.write(N)
    fh.write("    with patch.object(pipeline.client, " + Q + "ask_model" + Q + ", stub):" + N)
    fh.write(
        "        resp = test_client.post("
        + Q
        + "/process"
        + Q
        + ", json={"
        + Q
        + "question"
        + Q
        + ": "
        + Q
        + "Кто несёт ответственность?"
        + Q
        + ", "
        + Q
        + "context"
        + Q
        + ": "
        + Q
        + "Текст"
        + Q
        + "})"
        + N
    )
    fh.write("        assert resp.status_code == 200" + N)
    fh.write("        assert " + Q + "Ответственность" + Q + " in resp.json()[" + Q + "answer" + Q + "]" + N)
    fh.write(N * 2)

    # T3: rejects two sentences
    fh.write("def test_answer_rejects_two_sentences(monkeypatch, caplog):" + N)
    fh.write("    clear_cache()" + N)
    fh.write("    caplog.set_level(logging.INFO)" + N)
    fh.write(N)
    stub_body(fh, "Первое предложение. Второе предложение.")
    fh.write(N)
    fh.write("    with patch.object(pipeline.client, " + Q + "ask_model" + Q + ", stub):" + N)
    fh.write(
        "        resp = test_client.post("
        + Q
        + "/process"
        + Q
        + ", json={"
        + Q
        + "question"
        + Q
        + ": "
        + Q
        + "Тест?"
        + Q
        + ", "
        + Q
        + "context"
        + Q
        + ": "
        + Q
        + "Контекст"
        + Q
        + "})"
        + N
    )
    fh.write("        assert resp.status_code == 200" + N)
    fh.write("        assert resp.json()[" + Q + "status" + Q + "] == " + Q + "degraded" + N)
    fh.write(N * 2)

    # T4: validation errors
    fh.write("def test_validation_errors(caplog):" + N)
    fh.write("    caplog.set_level(logging.INFO)" + N)
    fh.write("    bad = [" + N)
    fh.write("        {" + Q + "question" + Q + ": " + Q + Q + "}," + N)
    fh.write("        {" + Q + "question" + Q + ": " + Q + " " + Q + "}," + N)
    fh.write("        {" + Q + "question" + Q + ": " + Q + "а" + Q + "}," + N)
    fh.write(
        "        {"
        + Q
        + "question"
        + Q
        + ": "
        + Q
        + "Вопрос?"
        + Q
        + ", "
        + Q
        + "context"
        + Q
        + ": "
        + Q
        + "x"
        + Q
        + " * 5000},"
        + N
    )
    fh.write("    ]" + N)
    fh.write("    for payload in bad:" + N)
    fh.write("        resp = test_client.post(" + Q + "/process" + Q + ", json=payload)" + N)
    fh.write("        assert resp.status_code == 400" + N)
    fh.write("        assert resp.json()[" + Q + "status" + Q + "] == " + Q + "validation_error" + N)
    fh.write("    assert " + Q + "промпт_собран" + Q + " not in caplog.text" + N)
    fh.write(N * 2)

print("part1 done")
