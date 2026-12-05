import hashlib
import logging
import time

from config.settings import get_cache_ttl_seconds

logger = logging.getLogger("qa_service")

_cache: dict[str, tuple[str, str, float]] = {}


def make_key(question: str, context: str) -> str:
    raw = f"{question}\n{context}".encode()
    return hashlib.sha256(raw).hexdigest()


def get_cached(
    question: str, context: str, req_id: str
) -> tuple[str, str] | None:
    ttl = get_cache_ttl_seconds()
    key = make_key(question, context)
    entry = _cache.get(key)
    if entry is not None:
        answer, status, created_at = entry
        if ttl > 0 and (time.monotonic() - created_at) <= ttl:
            logger.info("cache_hit req_id=%s", req_id)
            return answer, status
        _cache.pop(key, None)
    logger.info("cache_miss req_id=%s", req_id)
    return None


def set_cached(
    question: str, context: str, answer: str, status: str
) -> None:
    key = make_key(question, context)
    _cache[key] = (answer, status, time.monotonic())


def clear_cache() -> None:
    _cache.clear()
