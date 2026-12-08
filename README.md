# QA Service

Микросервис вопросов и ответов (Q&A) для службы поддержки: отвечает на вопрос пользователя **строго по переданному контексту** через внешний LLM-API.

---

## Что умеет сервис

- Принимает вопрос и контекст по HTTP (`POST /process`) и через веб-интерфейс (`GET /`).
- Отвечает коротко (до 200 символов) и старается опираться на факты из контекста; если ответа там нет — возвращает `«Не знаю»`.
  Сервис передаёт модели переданный контекст, но LLM-модель может допускать ошибки.
- Кэширует успешные ответы в памяти (ключ зависит от вопроса и контекста, время жизни задаётся через `CACHE_TTL_SECONDS`).
- При недоступности или таймауте модели не падает, а возвращает безопасный ответ `degraded` со статусом HTTP 200.
- Повторяет запросы к модели при временных сбоях (настраивается через `LLM_MAX_RETRIES`).

---

## Быстрый старт

Инструкция ниже — для человека, который впервые открыл этот репозиторий. Следуйте шагам **по порядку**, не пропуская ни одного.

### Шаг 1 — Установите Git

1. Откройте [git-scm.com/downloads](https://git-scm.com/downloads)
2. Скачайте и установите Git (можно оставить все настройки по умолчанию)
3. Откройте терминал (PowerShell на Windows, Terminal на macOS/Linux)
4. Проверьте установку:

```bash
git --version
```

Команда должна вывести номер версии, например `git version 2.43.0`.

### Шаг 2 — Установите Python

1. Откройте [python.org/downloads](https://www.python.org/downloads/)
2. Скачайте Python **3.10 или новее**
3. **При установке на Windows** обязательно отметьте галочкой `Add Python to PATH`
4. Проверьте установку (в том же или новом терминале):

```bash
python --version
pip --version
```

Обе команды должны вывести номер версии.

### Шаг 3 — Клонируйте репозиторий

В терминале выполните:

```bash
git clone https://github.com/WAKAJAKA/qa-service.git
cd qa-service
```

Вы скачали проект и перешли в его папку.

### Шаг 4 — Создайте виртуальное окружение

Виртуальное окружение изолирует зависимости проекта от других программ на вашем компьютере.

**Windows (PowerShell):**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

После активации в начале строки терминала появится `( .venv )`.

### Шаг 5 — Установите зависимости

```bash
pip install -r requirements.txt
```

Это установит все библиотеки, нужные для работы проекта, тестов и проверки кода.

### Шаг 6 — Настройте переменные окружения

Скопируйте шаблон настроек:

```bash
cp .env.example .env
```

Откройте файл `.env` любым текстовым редактором (Notepad, VS Code, Sublime Text) и замените значения на свои:

```env
LLM_API_KEY=ваш_api_ключ
LLM_BASE_URL=https://ai.api.example.com/v1
LLM_MODEL=gpt-4o-mini
```

Остальные поля (`LLM_TIMEOUT_SECONDS`, `LOG_LEVEL`, `CACHE_TTL_SECONDS`) можно не трогать — у них есть значения по умолчанию.

> **Совет:** файл `.env` не попадает в Git (он в `.gitignore`), поэтому ваши ключи в безопасности.

### Профиль окружения (APP_ENV)

Переменная `APP_ENV` переключает весь набор настроек между режимами разработки и продакшена:

| Переменная | Значения по умолчанию | `dev` | `prod` |
|------------|----------------------|-------|--------|
| `APP_ENV` | `dev` | — | `prod` |
| Уровень логирования | `INFO` | `DEBUG` | `WARNING` |
| Повторные попытки | — | 3 | 2 |
| Задержка ретрая | — | 1.0 с | 0.5 с |
| Таймаут запроса | — | 15 с | 10 с |
| TTL кэша | — | 3600 с | 7200 с |

### Заголовок OpenAI-Project

Переменная `LLM_OPENAI_PROJECT` задаёт идентификатор проекта. Если она не пуста, сервис автоматически добавляет заголовок `OpenAI-Project: <значение>` к каждому HTTP-запросу к LLM. Это необходимо для провайдеров, поддерживающих multi-tenancy через project ID (например, OpenRouter).

### Шаг 7 — Запустите сервер

**Основной способ (рекомендуется):**

```bash
python main.py
```

**Альтернативный способ (uvicorn напрямую):**

**Windows (PowerShell):**

```powershell
Start-Process "http://127.0.0.1:8000"
.venv\Scripts\uvicorn.exe api.main:app --host 127.0.0.1 --port 8000
```

**Linux / macOS:**

```bash
(sleep 1 && xdg-open http://127.0.0.1:8000 2>/dev/null || open http://127.0.0.1:8000) & uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Вы должны увидеть:

```
INFO:     Uvicorn running on http://127.0.0.1:8000
```

Оставьте этот терминал открытым — сервер работает в фоновом режиме. Браузер нужно открыть вручную: http://127.0.0.1:8000

### Шаг 8 — Проверьте через браузер

Откройте в браузере:

- **Веб-интерфейс:** http://127.0.0.1:8000
- **Swagger-документация:** http://127.0.0.1:8000/docs

На странице Swagger вы увидите все доступные эндпоинты и сможете отправлять запросы прямо из браузера.

### Шаг 9 — Проверьте через терминал

Откройте **новый** терминал (первый оставьте с запущенным сервером) и выполните:

```bash
curl -X POST http://127.0.0.1:8000/process \
  -H "Content-Type: application/json" \
  -d '{"question": "Какой адрес электронной почты у отдела продаж?", "context": "Отдел продаж: sales@example.com"}'
```

Вы должны получить ответ:

```json
{"answer": "sales@example.com", "status": "ok"}
```

### Шаг 10 — Запустите тесты

В том же терминале (сервер останавливать не нужно):

```bash
pytest
```

Вы должны увидеть:

```
58 passed
```

Все 58 тестов прошли — сервис работает корректно.

### Шаг 11 — Проверьте стиль кода

```bash
ruff check .
ruff format --check .
```

Обе команды должны завершиться без ошибок.

---

### Что делать, если что-то не работает

| Проблема | Решение |
|----------|---------|
| `git: command not found` | Установите Git (Шаг 1) |
| `python: command not found` | Установите Python и добавьте в PATH (Шаг 2) |
| `pip install` выдаёт ошибку | Попробуйте `python -m pip install -r requirements.txt` |
| Сервер не запускается | Проверьте, что файл `.env` существует; отсутствие `LLM_API_KEY` не мешает старту — запросы к модели перейдут в режим `degraded` |
| `curl: command not found` | PowerShell: `Invoke-RestMethod -Uri http://127.0.0.1:8000/process -Method POST -ContentType "application/json" -Body '{"question":"Вопрос?","context":"Контекст"}'` |
| Тесты не проходят | Проверьте, что `pytest` установлен: `pip install pytest` |
| `ruff` не найден | `pip install ruff` |

---

## API

### POST /process

Отправляет вопрос и получает ответ.

**Заголовок:** `Content-Type: application/json`

**Тело запроса:**

| Поле | Тип | Обязательно | Ограничения |
|------|-----|-------------|-------------|
| `question` | string | Да | От 3 до 2000 символов |
| `context` | string | Нет | До 4000 символов (при пустом — ответ «Не знаю») |

**Пример запроса (curl):**

```bash
curl -X POST http://127.0.0.1:8000/process \
  -H "Content-Type: application/json" \
  -d '{"question": "Сколько дней на возврат?", "context": "Возврат возможен в течение 14 дней."}'
```

**Варианты ответа:**

| Сценарий | Код | Тело |
|----------|-----|------|
| Успех | 200 | `{"answer": "Возврат возможен в течение 14 дней.", "status": "ok"}` |
| Ошибка валидации | 400 | `{"error": "question должен быть от 3 до 2000 символов", "status": "validation_error"}` |
| Модель недоступна | 200 | `{"answer": "Сервис временно не может ответить на вопрос.", "status": "degraded"}` |

### Примеры на языках

**Python:**

```python
import httpx

response = httpx.post(
    "http://127.0.0.1:8000/process",
    json={
        "question": "Какой адрес электронной почты у отдела продаж?",
        "context": "Отдел продаж: sales@example.com",
    },
)
print(response.json()["answer"])
```

**JavaScript (fetch):**

```javascript
fetch("http://127.0.0.1:8000/process", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    question: "Какой адрес электронной почты у отдела продаж?",
    context: "Отдел продаж: sales@example.com"
  })
})
  .then(res => res.json())
  .then(data => console.log(data.answer));
```

---

## Веб-интерфейс

Сервис открывает удобную страницу для пользователей. На ней можно вставить текст-контекст, задать вопрос и получить ответ — без командной строки.

1. Запустите сервер (см. Шаг 7).
2. Откройте http://127.0.0.1:8000.

На странице — форма с полями «Ваш вопрос» и «Контекст». Результат показывает статус: `ok`, `degraded` или `error`.

---

## Сценарии работы

### Сценарий 1 — Успешный ответ

```bash
curl -X POST http://127.0.0.1:8000/process \
  -H "Content-Type: application/json" \
  -d '{"question": "Возврат?", "context": "Возврат возможен в течение 14 дней."}'
```

**Результат:** `{"answer": "Возврат возможен в течение 14 дней.", "status": "ok"}`

### Сценарий 2 — Ответа нет в контексте

```bash
curl -X POST http://127.0.0.1:8000/process \
  -H "Content-Type: application/json" \
  -d '{"question": "Срок гарантии?", "context": "Возврат возможен в течение 14 дней."}'
```

**Результат:** `{"answer": "Не знаю", "status": "ok"}`

### Сценарий 3 — Fallback: модель недоступна

При отключённом интернете или неверном API-ключе сервис возвращает:

```json
{"answer": "Сервис временно не может ответить на вопрос.", "status": "degraded"}
```

### Сценарий 4 — Кэширование

Одинаковый вопрос + контекст возвращает ответ из кэша без обращения к модели.

---

## Тесты и проверка кода

В проекте 58 модульных тестов (вызов модели подменяется заглушкой, API-ключ не требуется):

### tests/test_qa.py — 49 тестов

| № | Тест | Что проверяет |
|---|------|---------------|
| 1 | `test_valid_question_and_context` | Успешный ответ, проверка логов |
| 2 | `test_answer_preserves_responsibility_word` | Сохранение слова «Ответственность» |
| 3 | `test_answer_rejects_two_sentences` | Отклонение ответа из двух предложений |
| 4 | `test_validation_errors` | Ошибка 400 при пустом/коротком/длинном контексте |
| 5 | `test_mock_transport_connect_error` | ConnectError → degraded |
| 6 | `test_mock_transport_network_error` | NetworkError → degraded |
| 7 | `test_mock_transport_timeout_exception` | TimeoutException → degraded |
| 8 | `test_mock_transport_429_with_retry_after` | 429 с Retry-After → ретраи → degraded |
| 9 | `test_mock_transport_503` | 503 → ретраи → degraded |
| 10 | `test_mock_transport_401_unauthorized` | 401 → без ретраев → degraded |
| 11 | `test_mock_transport_success` | Успешный ответ через mock-транспорт |
| 12 | `test_mock_transport_success_calls_correct_metrics` | Проверка payload запроса |
| 13 | `test_invalid_content_none` | context: None → «Не знаю» |
| 14 | `test_invalid_content_int` | context: int → validation_error |
| 15 | `test_invalid_content_list` | context: list → validation_error |
| 16 | `test_invalid_content_dict` | context: dict → validation_error |
| 17 | `test_invalid_question_none` | question: None → validation_error |
| 18 | `test_invalid_question_int` | question: int → validation_error |
| 19 | `test_empty_question` | question: "" → validation_error |
| 20 | `test_empty_context_ok` | Пустой context → «Не знаю» |
| 21 | `test_answer_exceeds_200_chars` | Ответ > 200 символов → degraded |
| 22 | `test_cache_hit_repeated_request` | Повторный запрос → ответ из кэша |
| 23 | `test_cache_key_no_newline_collision` | Ключи кэша не коллидуют на \n |
| 24 | `test_cache_miss_on_system_prompt_change` | Смена SYSTEM_PROMPT → кэш промах |
| 25 | `test_cache_ttl_zero_disables_cache` | CACHE_TTL_SECONDS=0 → кэш отключён |
| 26 | `test_cache_multithreaded_race_no_exception` | Многопоточный доступ без исключений |
| 27 | `test_missing_question_field` | Отсутствующее question → 400 |
| 28 | `test_extra_field` | Лишнее поле → 400 |
| 29 | `test_question_min_length_boundary` | question < 3 символов → 400 |
| 30 | `test_question_max_length_boundary` | question > 2000 символов → 400 |
| 31 | `test_question_spaces_reduce_length` | question с пробелами → 400 |
| 32 | `test_question_valid_min_length` | question ровно 3 символа → 200 |
| 33 | `test_question_valid_max_length` | question ровно 2000 символов → 200 |
| 34 | `test_context_max_length_boundary` | context ровно 4000 символов → 200 |
| 35 | `test_context_exceeds_max_length` | context > 4000 → 400 |
| 36 | `test_mock_transport_unprotected_paths` | GET / и /docs без авторизации |
| 37 | `test_invalid_content_in_model_response` (5 вариантов) | Невалидный content → degraded |
| 38–42 | `test_validate_settings_invalid_env` (5 вариантов) | Невалидные env-переменные → ValueError |
| 43 | `test_corrupted_llm_response_empty_json` | Пустой JSON в ответе LLM → degraded |
| 44 | `test_corrupted_llm_response_empty_choices` | Пустые choices в ответе LLM → degraded |
| 45 | `test_missing_llm_api_key` | Отсутствие LLM_API_KEY → degraded |

### tests/test_new_features.py — 9 тестов

| № | Тест | Что проверяет |
|---|------|---------------|
| 1 | `test_auth_missing_key_skips_check` | Без SERVICE_API_KEY — авторизация пропускает |
| 2 | `test_auth_invalid_key_returns_401` | Неверный X-Service-Key → 401 |
| 3 | `test_auth_valid_key_passes` | Верный X-Service-Key → запрос проходит |
| 4 | `test_rate_limit_returns_429` | Превышение лимита → 429 |
| 5 | `test_rate_limit_different_clients_independent` | Независимые лимиты по клиентам |
| 6 | `test_rate_limit_without_auth_skipped` | Без SERVICE_API_KEY rate-limit не применяется |
| 7 | `test_redis_cache_get_set` | Redis-кэш: get/set |
| 8 | `test_redis_unavailable_falls_back_to_memory` | Redis недоступен → fallback на in-memory |
| 9 | `test_redis_import_error_falls_back` | redis не установлен → fallback на in-memory |

```bash
ruff check .
ruff format --check .
pytest
```

Эти же проверки автоматически запускаются в **GitHub Actions** (`.github/workflows/ci.yml`) при каждом push и pull request.

---

## Структура проекта

```
qa-service/
├── api/                # FastAPI-приложение, маршруты GET / и POST /process
├── config/             # Чтение настроек из переменных окружения
├── llm/                # Системный/пользовательский промпты, HTTP-клиент к LLM
├── services/           # Пайплайн обработки, кэш с TTL, метрики, пост-обработка ответа
│   ├── cache.py        # In-memory и Redis-кэш
│   ├── metrics.py      # Счётчики (Prometheus format)
│   ├── pipeline.py     # Основной пайплайн обработки
│   └── postprocess.py  # Очистка и обрезка ответа
├── tests/              # Автотесты на pytest
│   ├── test_qa.py      # 49 основных теста
│   └── test_new_features.py  # 9 тестов (auth, rate-limit, Redis)
├── web/                # HTML-страница веб-интерфейса
├── conftest.py         # Глобальные настройки pytest
├── test_report.md      # Отчёт о проверке сервиса
├── .github/            # CI/CD (GitHub Actions)
├── .env.example        # Пример настроек
├── main.py             # Точка входа: python main.py
├── pyproject.toml      # Настройки ruff
├── requirements.txt    # Зависимости
└── .gitignore
```

---

## Как работает обработка вопроса

1. Сервис получает запрос с вопросом и контекстом.
2. Проверяет кэш — если ответ готов, возвращает его.
3. Отправляет запрос к LLM.
4. Очищает ответ и проверяет длину (до 200 символов).
5. Сохраняет ответ в кэш (кроме «Не знаю»).
6. При сбое модели — возвращает fallback-ответ со статусом `degraded`.

---

## Документация API (Swagger)

После запуска сервера:

- **Swagger UI:** http://127.0.0.1:8000/docs
- **ReDoc:** http://127.0.0.1:8000/redoc

Здесь можно посмотреть все эндпоинты и протестировать запросы из браузера.
