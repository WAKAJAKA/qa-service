import logging

from llm import client
from llm.client import ModelUnavailableError
from llm.prompt import SYSTEM_PROMPT, build_user_prompt
from services.cache import get_cached, set_cached
from services.postprocess import InternalError, is_dont_know, postprocess

logger = logging.getLogger("qa_service")

FALLBACK_ANSWER = "Сервис временно не может ответить на вопрос."


async def run_pipeline(
    question: str, context: str, req_id: str
) -> tuple[str, str]:
    cached = get_cached(question, context, req_id)
    if cached is not None:
        return cached

    user_prompt = build_user_prompt(question, context)
    logger.info(
        "промпт_собран req_id=%s prompt_len=%d", req_id, len(user_prompt)
    )

    try:
        raw_answer = await client.ask_model(
            SYSTEM_PROMPT, user_prompt, req_id=req_id
        )
    except ModelUnavailableError as exc:
        logger.error("вызов_модели req_id=%s event=%s", req_id, exc.reason)
        return FALLBACK_ANSWER, "degraded"

    logger.info("ответ_модели req_id=%s", req_id)
    try:
        answer = postprocess(raw_answer)
    except InternalError as exc:
        logger.error("постобработка_ошибка req_id=%s error=%s", req_id, exc)
        return FALLBACK_ANSWER, "degraded"

    if not is_dont_know(answer):
        set_cached(question, context, answer, "ok")
        logger.info("кэш_записан req_id=%s", req_id)
    else:
        logger.info("кэш_пропущен req_id=%s reason=don't_know", req_id)

    return answer, "ok"
