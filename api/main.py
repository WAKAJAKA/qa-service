import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, field_validator

from config.settings import get_log_level
from services.pipeline import run_pipeline

logging.basicConfig(
    level=getattr(logging, get_log_level().upper(), logging.INFO),
    format="%(levelname)s %(message)s",
)
logger = logging.getLogger("qa_service")

app = FastAPI()


class QARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    context: str | None = ""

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


@app.post("/process")
async def process(payload: QARequest, request: Request) -> JSONResponse:
    req_id = getattr(request.state, "req_id", uuid.uuid4().hex[:12])
    logger.info(
        "валидация_успех req_id=%s question_len=%d context_len=%d",
        req_id,
        len(payload.question),
        len(payload.context or ""),
    )
    try:
        answer, status = await run_pipeline(
            question=payload.question,
            context=payload.context or "",
            req_id=req_id,
        )
    except (OSError, RuntimeError, TimeoutError) as exc:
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
