import hashlib
import logging
import threading
import time

from config.settings import get_cache_ttl_seconds

logger = logging.getLogger("qa_service")

_MAX_CACHE_SIZE = 1000  # ограничение на размер кэша
_cache: dict[str, tuple[str, str, float]] = {}
_cache_lock = threading.Lock()


def make_key(question: str, context: str) -> str:
    raw = f"{question}\n{context}".encode()
    return hashlib.sha256(raw).hexdigest()


def _evict_expired() -> None:
    """Удаляет просроченные записи из кэша."""
    ttl = get_cache_ttl_seconds()
    now = time.monotonic()
    expired_keys = [
        key
        for key, (_, _, created_at) in _cache.items()
        if ttl > 0 and (now - created_at) > ttl
    ]
    for key in expired_keys:
        _cache.pop(key, None)


def get_cached(
    question: str, context: str, req_id: str
) -> tuple[str, str] | None:
    ttl = get_cache_ttl_seconds()
    key = make_key(question, context)
    with _cache_lock:
        _evict_expired()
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
    with _cache_lock:
        if len(_cache) >= _MAX_CACHE_SIZE:
            oldest_key = min(
                _cache, key=lambda k: _cache[k][2]
            )
            _cache.pop(oldest_key)
            logger.info("cache_evict max_size_reached")
        _cache[key] = (answer, status, time.monotonic())


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
