from dotenv import load_dotenv

load_dotenv()

import asyncio
import json
import logging
import logging.handlers
import time
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from config.settings import (
    get_llm_max_concurrent,
    get_log_file_backup_count,
    get_log_file_max_bytes,
    get_log_level,
    get_rate_limit_requests,
    get_rate_limit_window_seconds,
    get_request_budget_seconds,
    get_service_api_key,
    validate_settings,
)
from services.metrics import format_metrics, inc_requests
from services.pipeline import run_pipeline

BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Настройки авторизации / rate-limit / concurrency
# ---------------------------------------------------------------------------

_service_api_key = get_service_api_key()
_llm_semaphore = None
_rate_limit_requests = get_rate_limit_requests()
_rate_limit_window = get_rate_limit_window_seconds()
# { client_key: [timestamp, ...] }
_rate_limit_buckets: dict[str, list[float]] = defaultdict(list)
_rate_limit_lock = None


def _get_semaphore():
    """Ленивая инициализация semaphore для LLM."""
    global _llm_semaphore
    if _llm_semaphore is None:
        _llm_semaphore = asyncio.Semaphore(get_llm_max_concurrent())
    return _llm_semaphore


def _get_rate_limit_lock():
    """Ленивая инициализация asyncio.Lock для rate-limit."""
    global _rate_limit_lock
    if _rate_limit_lock is None:
        _rate_limit_lock = asyncio.Lock()
    return _rate_limit_lock


async def _check_rate_limit(client_key: str) -> bool:
    """Возвращает True если запрос проходит лимит, False если нужно отклонить (429)."""
    now = time.monotonic()
    lock = _get_rate_limit_lock()
    async with lock:
        bucket = _rate_limit_buckets[client_key]
        # Удаляем старые записи за пределами окна
        cutoff = now - _rate_limit_window
        while bucket and bucket[0] < cutoff:
            bucket.pop(0)
        if len(bucket) >= _rate_limit_requests:
            return False
        bucket.append(now)
        return True


# ---------------------------------------------------------------------------
# JSON-форматтер
# ---------------------------------------------------------------------------


class _JSONFormatter(logging.Formatter):
    """Форматирует записи логов в JSON."""

    def format(self, record: logging.LogRecord) -> str:
        msg_dict = {
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }
        # Добавляем дополнительные поля из record
        for extra_key in ("req_id", "duration_ms", "llm_duration_ms", "upstream_status", "retries", "cache_hit"):
            if hasattr(record, extra_key):
                msg_dict[extra_key] = getattr(record, extra_key)

        return json.dumps(msg_dict, ensure_ascii=False)


class _ContextFilter(logging.Filter):
    """Добавляет req_id ко всем записям логов."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "req_id"):
            record.req_id = ""
        return True


_log_max_bytes = get_log_file_max_bytes()
_log_backup_count = get_log_file_backup_count()

_root_logger = logging.getLogger()
_root_logger.handlers.clear()

_root_logger.addHandler(logging.StreamHandler())
_root_logger.addHandler(
    logging.handlers.RotatingFileHandler(
        BASE_DIR / "qa_service.log",
        maxBytes=_log_max_bytes,
        backupCount=_log_backup_count,
        encoding="utf-8",
    )
)
for handler in _root_logger.handlers:
    handler.setFormatter(_JSONFormatter())
    handler.addFilter(_ContextFilter())

_root_logger.setLevel(getattr(logging, get_log_level().upper(), logging.INFO))

logger = logging.getLogger("qa_service")


@asynccontextmanager
async def lifespan(application: FastAPI):
    validate_settings()
    budget = get_request_budget_seconds()
    application.state.http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(timeout=budget, connect=5.0),
    )
    logger.info("http_client создан budget=%.0fs", budget)
    yield
    client = application.state.http_client
    await client.aclose()
    logger.info("http_client закрыт")


app = FastAPI(
    lifespan=lifespan,
    title="QA Service",
    description=(
        "Сервис отвечает на вопросы строго по переданному контексту "
        "через внешний LLM-API. Если ответа в контексте нет — возвращает "
        "«Не знаю». При недоступности модели — fallback-сообщение."
    ),
    version="1.0.0",
)

# Инициализация http_client для TestClient (TestClient не запускает lifespan)
app.state.http_client = httpx.AsyncClient(
    timeout=httpx.Timeout(timeout=30, connect=5.0),
)


class QARequest(BaseModel):
    """Тело запроса к /process."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=3,
        max_length=2000,
        description=("Вопрос пользователя. Строка от 3 до 2000 символов. Пробелы по краям обрезаются."),
        examples=["Какой адрес электронной почты у отдела продаж?"],
    )
    context: str = Field(
        default="",
        max_length=4000,
        description=("Справочный текст для формирования ответа. Максимум 4000 символов. Может быть пустым."),
        examples=[("Отдел продаж: sales@example.com\nОтдел поддержки: support@example.com")],
    )

    @field_validator("question", mode="before")
    @classmethod
    def validate_question(cls, value: object) -> str:
        if value is None:
            raise ValueError("question не может быть null")
        if not isinstance(value, str):
            raise ValueError("question должен быть строкой")
        return value.strip()

    @field_validator("context", mode="before")
    @classmethod
    def validate_context(cls, value: object) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("context должен быть строкой")
        return value.strip()


# ── Middleware: авторизация ──────────────────────────────────────────────────

# Эндпоинты, которые не требуют авторизации и rate-limit
_UNPROTECTED_PATHS = frozenset(("/", "/docs", "/redoc", "/openapi.json"))


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Проверяет SERVICE_API_KEY через заголовок X-Service-Key.
    Если ключ не задан — пропускает все запросы.
    unprotected-пэты (/, /docs) всегда пропускаются.
    """
    if _service_api_key and request.url.path not in _UNPROTECTED_PATHS:
        key = request.headers.get("X-Service-Key", "")
        if key != _service_api_key:
            req_id = uuid.uuid4().hex[:12]
            logger.warning("неавторизованный_запрос req_id=%s path=%s", req_id, request.url.path)
            return JSONResponse(
                status_code=401,
                content={"error": "Неверный ключ авторизации.", "status": "unauthorized"},
            )
    return await call_next(request)


# ── Middleware: rate limit ───────────────────────────────────────────────────


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Ограничивает число запросов на клиента за окно времени.
    Работает только когда SERVICE_API_KEY задан.
    unprotected-пэты (/, /docs) всегда пропускаются.
    """
    if _service_api_key and request.url.path not in _UNPROTECTED_PATHS:
        # Клиент определяется по X-Service-Key, иначе по IP
        client_key = request.headers.get("X-Service-Key", request.client.host) if request.client else "unknown"
        allowed = await _check_rate_limit(client_key)
        if not allowed:
            req_id = uuid.uuid4().hex[:12]
            logger.warning("rate_limit_превышен req_id=%s client=%s", req_id, client_key)
            return JSONResponse(
                status_code=429,
                content={
                    "error": "Слишком много запросов. Попробуйте позже.",
                    "status": "rate_limited",
                },
                headers={"Retry-After": str(_rate_limit_window)},
            )
    return await call_next(request)


# ── Middleware: логирование ──────────────────────────────────────────────────


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    req_id = uuid.uuid4().hex[:12]
    request.state.req_id = req_id
    if request.url.path == "/process":
        logger.info("запрос_принят req_id=%s", req_id)
    return await call_next(request)


# ── LLM concurrency limiter (обёртка над /process) ──────────────────────────


@asynccontextmanager
async def _llm_concurrency():
    """Контекстный менеджер для ограничения одновременных вызовов LLM."""
    sem = _get_semaphore()
    await sem.acquire()
    try:
        yield
    finally:
        sem.release()


# ── Exception handlers ───────────────────────────────────────────────────────


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    req_id = getattr(request.state, "req_id", uuid.uuid4().hex[:12])
    errors = exc.errors()
    raw_msg = str(errors[0].get("msg", "")) if errors else ""
    message = raw_msg.removeprefix("Value error, ") or "Ошибка валидации"
    logger.info("результат_отдан req_id=%s", req_id)
    return JSONResponse(
        status_code=400,
        content={"error": message, "status": "validation_error"},
    )


# ── Models ───────────────────────────────────────────────────────────────────


@app.get("/", response_class=HTMLResponse)
async def home() -> HTMLResponse:
    """Возвращает веб-интерфейс Q&A-сервиса."""
    html = (BASE_DIR / "web" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


class QAResponse(BaseModel):
    """Успешный ответ."""

    answer: str = Field(description="Ответ на вопрос или «Не знаю»")
    status: Literal["ok", "degraded"] = Field(description='Статус: "ok" — успешно, "degraded" — модель недоступна')


class ErrorResponse(BaseModel):
    """Ошибка."""

    error: str = Field(description="Описание ошибки")
    status: Literal["validation_error", "error"] = Field(
        description='Статус: "validation_error" — ошибка валидации, "error" — внутренняя ошибка'
    )


# ── Endpoints ────────────────────────────────────────────────────────────────


@app.post(
    "/process",
    response_model=QAResponse,
    responses={
        400: {
            "model": ErrorResponse,
            "description": "Ошибка валидации: пустой, слишком короткий или слишком длинный вопрос/контекст.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Внутренняя ошибка сервиса: непредвиденный сбой.",
        },
    },
    summary="Отправить вопрос и получить ответ",
    description=(
        "Принимает вопрос и необязательный контекст. "
        "Возвращает ответ LLM-модели, основанный строго на контексте. "
        "Если ответа в контексте нет — «Не знаю». "
        "Если модель недоступна — статус «degraded» с fallback-сообщением."
    ),
)
async def process(payload: QARequest, request: Request) -> QAResponse | ErrorResponse:
    req_id = getattr(request.state, "req_id", uuid.uuid4().hex[:12])
    http_client = request.app.state.http_client
    start = time.monotonic()

    # Ограничиваем одновременные вызовы LLM
    async with _llm_concurrency():
        try:
            answer, status, metrics = await run_pipeline(
                question=payload.question,
                context=payload.context or "",
                req_id=req_id,
                http_client=http_client,
            )
        except Exception as exc:  # noqa: BLE001
            duration_ms = (time.monotonic() - start) * 1000
            inc_requests(duration_ms=duration_ms)
            logger.error(
                "внутренняя_ошибка req_id=%s error=%s",
                req_id,
                exc,
                extra={"duration_ms": duration_ms},
            )
            return JSONResponse(
                status_code=500,
                content=ErrorResponse(error="Внутренняя ошибка сервиса.", status="error").model_dump(),
            )

    duration_ms = (time.monotonic() - start) * 1000
    inc_requests(total=1, duration_ms=duration_ms)

    logger.info(
        "результат_отдан req_id=%s",
        req_id,
        extra={
            "duration_ms": metrics.get("duration_ms"),
            "llm_duration_ms": metrics.get("llm_duration_ms"),
            "upstream_status": metrics.get("upstream_status"),
            "retries": metrics.get("retries"),
            "cache_hit": metrics.get("cache_hit"),
        },
    )
    return QAResponse(answer=answer, status=status)


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics_endpoint() -> PlainTextResponse:
    """Возвращает метрики в Prometheus exposition format."""
    return PlainTextResponse(
        content=format_metrics(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
