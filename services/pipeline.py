import logging
import time

import httpx

from llm import client
from llm.client import ModelUnavailableError
from llm.prompt import SYSTEM_PROMPT, build_user_prompt
from services.cache import get_cached, set_cached
from services.metrics import inc_cache_hit
from services.postprocess import InternalError, is_dont_know, postprocess

logger = logging.getLogger("qa_service")

FALLBACK_ANSWER = "Сервис временно не может ответить на вопрос."


async def run_pipeline(
    question: str,
    context: str,
    req_id: str,
    http_client: httpx.AsyncClient,
) -> tuple[str, str, dict]:
    metrics: dict = {
        "duration_ms": 0.0,
        "llm_duration_ms": 0.0,
        "upstream_status": None,
        "retries": 0,
        "cache_hit": False,
    }
    start = time.monotonic()

    if not context.strip():
        logger.info("контекст_пустой req_id=%s", req_id)
        metrics["duration_ms"] = (time.monotonic() - start) * 1000
        return "Не знаю", "ok", metrics

    cached = get_cached(question, context, req_id)
    if cached is not None:
        answer, status = cached
        inc_cache_hit()
        metrics["cache_hit"] = True
        metrics["duration_ms"] = (time.monotonic() - start) * 1000
        return answer, status, metrics

    user_prompt = build_user_prompt(question, context)
    logger.info("промпт_собран req_id=%s prompt_len=%d", req_id, len(user_prompt))

    try:
        raw_answer, llm_metrics = await client.ask_model(
            SYSTEM_PROMPT, user_prompt, req_id=req_id, http_client=http_client
        )
    except ModelUnavailableError as exc:
        logger.error("вызов_модели req_id=%s event=%s", req_id, exc)
        metrics["duration_ms"] = (time.monotonic() - start) * 1000
        return FALLBACK_ANSWER, "degraded", metrics

    # Обновляем метрики из LLM-клиента
    metrics["llm_duration_ms"] = llm_metrics.get("llm_duration_ms")
    metrics["upstream_status"] = llm_metrics.get("upstream_status")
    metrics["retries"] = llm_metrics.get("retries")
    metrics["duration_ms"] = (time.monotonic() - start) * 1000

    logger.info("ответ_модели req_id=%s", req_id)
    try:
        answer = postprocess(raw_answer)
    except InternalError as exc:
        logger.error("постобработка_ошибка req_id=%s error=%s", req_id, exc)
        return FALLBACK_ANSWER, "degraded", metrics

    if not is_dont_know(answer):
        set_cached(question, context, answer, "ok")
        logger.info("кэш_записан req_id=%s", req_id)
    else:
        logger.info("кэш_пропущен req_id=%s reason=don't_know", req_id)

    return answer, "ok", metrics
