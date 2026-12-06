import asyncio
import logging
import os

import httpx

from config.settings import (
    get_llm_api_key,
    get_llm_base_url,
    get_llm_timeout_seconds,
)

logger = logging.getLogger("qa_service")


def _get_max_retries() -> int:
    return int(os.environ.get("LLM_MAX_RETRIES", "3"))


def _get_retry_delay() -> float:
    return float(os.environ.get("LLM_RETRY_DELAY", "1.0"))


class ModelUnavailableError(Exception):
    def __init__(self, reason: str = "недоступность") -> None:
        self.reason = reason
        super().__init__(reason)


def _should_retry(exc: BaseException) -> bool:
    """Определяет, стоит ли повторять запрос (таймауты, сетевые сбои, 5xx и 429)."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or 500 <= status < 600
    return isinstance(
        exc,
        (httpx.TimeoutException, httpx.RemoteProtocolError, ConnectionError, OSError),
    )


async def ask_model(
    system_prompt: str,
    user_prompt: str,
    req_id: str = "",
    max_retries: int | None = None,
    retry_delay: float | None = None,
) -> str:
    if max_retries is None:
        max_retries = _get_max_retries()
    if retry_delay is None:
        retry_delay = _get_retry_delay()

    api_key = get_llm_api_key()
    base_url = get_llm_base_url()
    timeout = get_llm_timeout_seconds()

    if not api_key or not base_url:
        raise ModelUnavailableError("недоступность")

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {
        "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    last_exc: BaseException | None = None

    for attempt in range(1, max_retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as http_client:
                response = await http_client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                return str(data["choices"][0]["message"]["content"])
        except httpx.TimeoutException as exc:
            last_exc = exc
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

        if attempt < max_retries and _should_retry(last_exc):
            logger.warning(
                "ретраи_повтор req_id=%s attempt=%d/%d delay=%.1fs error=%s",
                req_id,
                attempt,
                max_retries,
                retry_delay * attempt,
                type(last_exc).__name__,
            )
            await asyncio.sleep(retry_delay * attempt)
        else:
            break

    if isinstance(last_exc, httpx.TimeoutException):
        raise ModelUnavailableError("timeout") from last_exc
    raise ModelUnavailableError("недоступность") from last_exc
