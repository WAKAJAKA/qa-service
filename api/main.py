import logging
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from config.settings import get_log_level
from services.pipeline import run_pipeline

load_dotenv()

logging.basicConfig(
    level=getattr(logging, get_log_level().upper(), logging.INFO),
    format="%(levelname)s %(message)s",
)
logger = logging.getLogger("qa_service")

BASE_DIR = Path(__file__).resolve().parent.parent

app = FastAPI(
    title="QA Service",
    description=(
        "Сервис отвечает на вопросы строго по переданному контексту "
        "через внешний LLM-API. Если ответа в контексте нет — возвращает "
        "«Не знаю». При недоступности модели — fallback-сообщение."
    ),
    version="1.0.0",
)


class QARequest(BaseModel):
    """Тело запроса к /process."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        description=(
            "Вопрос пользователя. Строка от 3 до 2000 символов. "
            "Пробелы по краям обрезаются."
        ),
        examples=["Какой адрес электронной почты у отдела продаж?"],
    )
    context: str | None = Field(
        default="",
        description=(
            "Справочный текст для формирования ответа. "
            "Максимум 4000 символов. Может быть пустым."
        ),
        examples=[
            (
                "Отдел продаж: sales@example.com\n"
                "Отдел поддержки: support@example.com"
            )
        ],
    )

    @field_validator("question", mode="before")
    @classmethod
    def validate_question(cls, value: object) -> str:
        if not isinstance(value, str):
            raise TypeError("question должен быть строкой")
        cleaned = value.strip()
        if len(cleaned) < 3 or len(cleaned) > 2000:
            raise ValueError("question должен быть от 3 до 2000 символов")
        return cleaned

    @field_validator("context", mode="before")
    @classmethod
    def validate_context(cls, value: object) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise TypeError("context должен быть строкой")
        if len(value) > 4000:
            raise ValueError("context не должен превышать 4000 символов")
        return value.strip()


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    req_id = uuid.uuid4().hex[:12]
    request.state.req_id = req_id
    if request.url.path == "/process":
        logger.info("запрос_принят req_id=%s", req_id)
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    req_id = getattr(request.state, "req_id", uuid.uuid4().hex[:12])
    errors = exc.errors()
    raw_msg = str(errors[0].get("msg", "")) if errors else ""
    message = raw_msg.removeprefix("Value error, ") or "Ошибка валидации"
    logger.info("результат_отдан req_id=%s", req_id)
    return JSONResponse(
        status_code=400,
        content={"error": message, "status": "validation_error"},
    )


@app.get("/", response_class=HTMLResponse)
async def home() -> HTMLResponse:
    """Возвращает веб-интерфейс Q&A-сервиса."""
    html = (BASE_DIR / "web" / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


class QAResponse(BaseModel):
    """Успешный ответ."""

    answer: str = Field(description="Ответ на вопрос или «Не знаю»")
    status: str = Field(
        description='Статус: "ok" — успешно, "degraded" — модель недоступна'
    )


class ErrorResponse(BaseModel):
    """Ошибка."""

    error: str = Field(description="Описание ошибки")
    status: str = Field(description='Всегда "validation_error" или "error"')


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
async def process(
    payload: QARequest, request: Request
) -> JSONResponse:
    req_id = getattr(request.state, "req_id", uuid.uuid4().hex[:12])
    try:
        answer, status = await run_pipeline(
            question=payload.question,
            context=payload.context or "",
            req_id=req_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("внутренняя_ошибка req_id=%s error=%s", req_id, exc)
        return JSONResponse(
            status_code=500,
            content={"error": "Внутренняя ошибка сервиса.", "status": "error"},
        )

    logger.info("результат_отдан req_id=%s", req_id)
    return JSONResponse(
        status_code=200,
        content={"answer": answer, "status": status},
    )
