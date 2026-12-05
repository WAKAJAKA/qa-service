import os

import httpx

from config.settings import (
    get_llm_api_key,
    get_llm_base_url,
    get_llm_timeout_seconds,
)


class ModelUnavailable(Exception):
    def __init__(self, reason: str = "недоступность") -> None:
        self.reason = reason
        super().__init__(reason)


async def ask_model(system_prompt: str, user_prompt: str) -> str:
    api_key = get_llm_api_key()
    base_url = get_llm_base_url()
    timeout = get_llm_timeout_seconds()

    if not api_key or not base_url:
        raise ModelUnavailable("недоступность")

    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {
        "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as http_client:
            response = await http_client.post(
                url, headers=headers, json=payload
            )
            response.raise_for_status()
            data = response.json()
            return str(data["choices"][0]["message"]["content"])
    except httpx.TimeoutException as exc:
        raise ModelUnavailable("timeout") from exc
    except (
        httpx.HTTPError,
        KeyError,
        IndexError,
        TypeError,
        ValueError,
    ) as exc:
        raise ModelUnavailable("недоступность") from exc