# QA Service

Сервис отвечает на пользовательский вопрос строго по переданному контексту через внешний LLM-API.

## Установка и запуск

Заведи переменные из `.env.example` в окружении (или `.env`), затем выполни:

```bash
pip install -r requirements.txt
uvicorn api.main:app --host 0.0.0.0 --port 8000
CI checked