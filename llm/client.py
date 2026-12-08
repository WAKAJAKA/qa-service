import asyncio
import logging
import random
import time

import httpx

from config.settings import (
    get_llm_api_key,
    get_llm_base_url,
    get_llm_model,
    get_llm_timeout_seconds,
    get_max_retries,
    get_openai_project,
    get_request_budget_seconds,
    get_retry_delay,
)
from services.metrics import inc_model_error, inc_model_ok, inc_model_timeout, inc_retries

logger = logging.getLogger("qa_service")


def _extract_retry_after(response: httpx.Response) -> float | None:
    """Возвращает задержку из заголовка Retry-After (число секунд), если она >= текущей задержки."""
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        value = int(raw)
        if value >= 0:
            return float(value)
    except (ValueError, TypeError):
        pass
    return None


class ModelUnavailableError(Exception):
    def __init__(self, reason: str = "недоступность") -> None:
        self.reason = reason
        super().__init__(reason)


def _should_retry(exc: BaseException) -> bool:
    """Определяет, стоит ли повторять запрос (таймауты, сетевые сбои, 5xx и 429)."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        # 401/403 и любые другие 4xx кроме 429 — НЕ ретраим
        if 400 <= status < 500 and status != 429:
            return False
        return status == 429 or 500 <= status < 600
    # Сетевые ошибки: ConnectError, ReadError, ConnectTimeout и т.д.
    if isinstance(exc, httpx.NetworkError):
        return True
    return isinstance(
        exc,
        (
            httpx.TimeoutException
            | httpx.RemoteProtocolError
            | ConnectionError
            | OSError
        ),
    )


def _compute_backoff(attempt: int) -> float:
    """Экспоненциальный backoff с jitter: base_delay * 2^attempt + random(0, 1)."""
    base_delay = get_retry_delay()
    return base_delay * (2.0**attempt) + random.random()


async def ask_model(
    system_prompt: str,
    user_prompt: str,
    req_id: str = "",
    http_client: httpx.AsyncClient | None = None,
    metrics_callback=None,
) -> tuple[str, dict]:
    """
    Отправляет запрос к LLM-API и возвращает ответ.

    Args:
        metrics_callback: вызывается после каждой реальной попытки.
            Принимает (attempt, total_attempts, success: bool, status: int|None, exc_type: str).

    Returns:
        Кортеж (answer, metrics) где metrics содержит:
        - llm_duration_ms: длительность вызова в мс
        - upstream_status: HTTP-статус последнего ответа
        - retries: число выполненных ретраев
    """
    api_key = get_llm_api_key()
    base_url = get_llm_base_url()

    if not api_key or not base_url:
        raise ModelUnavailableError("недоступность")

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}

    # Добавляем заголовок OpenAI-Project, если он задан
    project = get_openai_project()
    if project:
        headers["OpenAI-Project"] = project

    payload = {
        "model": get_llm_model(),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    max_retries_count = get_max_retries()
    budget = get_request_budget_seconds()
    timeout = get_llm_timeout_seconds()
    owned_client = http_client is None
    if owned_client:
        http_client = httpx.AsyncClient()

    last_exc: BaseException | None = None
    _start_time = time.monotonic()
    upstream_status: int | None = None
    retry_count = 0
    attempt = 0

    try:
        for attempt in range(1, max_retries_count + 1):
            try:
                response = await http_client.post(url, headers=headers, json=payload, timeout=timeout)
                upstream_status = response.status_code
                response.raise_for_status()
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                if not isinstance(content, str):
                    logger.error(
                        "структура_ответа_неверна req_id=%s type=%s value=%s",
                        req_id,
                        type(content).__name__,
                        content,
                    )
                    if metrics_callback:
                        metrics_callback(attempt, max_retries_count, False, upstream_status, "invalid_response")
                    inc_model_error()
                    raise ModelUnavailableError("неверная_структура_ответа")
                cleaned = content.strip()
                if not cleaned:
                    logger.error(
                        "пустой_ответ_модели req_id=%s",
                        req_id,
                    )
                    if metrics_callback:
                        metrics_callback(attempt, max_retries_count, False, upstream_status, "empty_response")
                    inc_model_error()
                    raise ModelUnavailableError("пустой_ответ")

                # Успешный ответ
                llm_duration_ms = (time.monotonic() - _start_time) * 1000
                if metrics_callback:
                    metrics_callback(attempt, max_retries_count, True, upstream_status, None)
                inc_model_ok()
                return cleaned, {
                    "llm_duration_ms": llm_duration_ms,
                    "upstream_status": upstream_status,
                    "retries": retry_count,
                }
            except httpx.TimeoutException as exc:
                last_exc = exc
                if metrics_callback:
                    metrics_callback(attempt, max_retries_count, False, upstream_status, "timeout")
            except (
                httpx.RemoteProtocolError,
                ConnectionError,
                OSError,
                httpx.HTTPError,
                KeyError,
                IndexError,
                TypeError,
                ValueError,
            ) as exc:
                last_exc = exc
                if metrics_callback:
                    metrics_callback(attempt, max_retries_count, False, upstream_status, type(exc).__name__)

            # --- Проверка бюджета после запроса ---
            if attempt < max_retries_count and _should_retry(last_exc):
                remaining = budget - (time.monotonic() - _start_time)
                if remaining <= 0:
                    logger.warning(
                        "бюджет_исчерпан req_id=%s attempt=%d/%d",
                        req_id,
                        attempt,
                        max_retries_count,
                    )
                    break

                # Экспоненциальный backoff с jitter
                delay = _compute_backoff(attempt)

                # Для 429 — учитываем Retry-After заголовок
                if isinstance(last_exc, httpx.HTTPStatusError):
                    status = last_exc.response.status_code
                    if status == 429:
                        retry_after = _extract_retry_after(last_exc.response)
                        if retry_after is not None and retry_after > delay:
                            delay = retry_after

                # Не спать, если задержка превышает остаток бюджета
                if delay > remaining:
                    logger.warning(
                        "бюджет_исчерпан req_id=%s attempt=%d/%d delay=%.1f > remaining=%.1f",
                        req_id,
                        attempt,
                        max_retries_count,
                        delay,
                        remaining,
                    )
                    break

                retry_count += 1
                inc_retries(1)
                logger.warning(
                    "ретраи_повтор req_id=%s attempt=%d/%d delay=%.1fs error=%s",
                    req_id,
                    attempt,
                    max_retries_count,
                    delay,
                    type(last_exc).__name__,
                )
                await asyncio.sleep(delay)
            else:
                break

        llm_duration_ms = (time.monotonic() - _start_time) * 1000
        logger.warning(
            "попытки_исчерпаны req_id=%s attempt=%d/%d upstream_status=%s retries=%d duration_ms=%.0f",
            req_id,
            attempt,
            max_retries_count,
            upstream_status,
            retry_count,
            llm_duration_ms,
        )
        if isinstance(last_exc, httpx.TimeoutException):
            inc_model_timeout()
            raise ModelUnavailableError("timeout") from last_exc
        inc_model_error()
        raise ModelUnavailableError("недоступность") from last_exc
    finally:
        if owned_client:
            await http_client.aclose()
