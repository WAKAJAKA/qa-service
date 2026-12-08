import hashlib
import json
import logging
import threading
import time

from config.settings import (
    get_cache_ttl_seconds,
    get_llm_model,
    get_max_retries,
    get_redis_url,
    get_retry_delay,
)
from llm.prompt import SYSTEM_PROMPT
from services.metrics import inc_cache_hit, inc_cache_miss

logger = logging.getLogger("qa_service")

_MAX_CACHE_SIZE = 1000  # ограничение на размер кэша
_cache: dict[str, tuple[str, str, float]] = {}
_cache_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Бэкенд кэша: по умолчанию in-memory; при наличии REDIS_URL — Redis.
# ---------------------------------------------------------------------------

_redis_client = None
_redis_available = False


def _init_redis() -> bool:
    """Попытка подключения к Redis. Возвращает True при успехе."""
    global _redis_client, _redis_available
    redis_url = get_redis_url()
    if not redis_url:
        _redis_available = False
        _redis_client = None
        return False
    if _redis_available:
        return True
    try:
        import redis  # noqa: PLC0414 (опциональная зависимость)
    except ImportError:
        logger.warning("REDIS_URL задан, но пакет redis не установлен — используется in-memory кэш")
        return False
    try:
        _redis_client = redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2)
        _redis_client.ping()
        _redis_available = True
        logger.info("Redis-кэш подключен url=%s", redis_url)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("не удалось подключить Redis — используется in-memory кэш error=%s", exc)
        return False


def _redis_get(key: str) -> str | None:
    if not _init_redis():
        return None
    try:
        return _redis_client.get(key)  # type: ignore[union-attr]
    except Exception:
        return None


def _redis_set(key: str, value: str, ttl: int) -> None:
    if not _init_redis():
        return
    try:
        _redis_client.setex(key, ttl, value)  # type: ignore[union-attr]
    except Exception:
        pass


def _redis_delete(key: str) -> None:
    if not _init_redis():
        return
    try:
        _redis_client.delete(key)  # type: ignore[union-attr]
    except Exception:
        pass


def _redis_clear() -> None:
    if not _init_redis():
        return
    try:
        _redis_client.flushdb()  # type: ignore[union-attr]
    except Exception:
        pass


def _get_model_id() -> str:
    return get_llm_model()


def _get_system_prompt_hash() -> str:
    return hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:8]


def _get_generation_params() -> dict:
    return {
        "max_retries": get_max_retries(),
        "retry_delay": get_retry_delay(),
    }


def make_key(question: str, context: str) -> str:
    key_data = {
        "question": question,
        "context": context,
        "model": _get_model_id(),
        "system_prompt_hash": _get_system_prompt_hash(),
        "generation_params": _get_generation_params(),
    }
    raw = json.dumps(key_data, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _evict_expired() -> None:
    """Удаляет просроченные записи из in-memory кэша."""
    ttl = get_cache_ttl_seconds()
    now = time.monotonic()
    expired_keys = [key for key, (_, _, created_at) in _cache.items() if ttl > 0 and (now - created_at) > ttl]
    for key in expired_keys:
        _cache.pop(key, None)


def get_cached(question: str, context: str, req_id: str) -> tuple[str, str] | None:
    ttl = get_cache_ttl_seconds()
    if ttl <= 0:
        return None
    key = make_key(question, context)

    # 1) Redis-бэкенд
    if _init_redis():
        try:
            raw = _redis_get(key)
            if raw is not None:
                answer, status = json.loads(raw)
                logger.info("cache_hit(redis) req_id=%s", req_id)
                inc_cache_hit()
                return answer, status
        except Exception:
            pass

    # 2) In-memory бэкенд
    with _cache_lock:
        _evict_expired()
        entry = _cache.pop(key, None)
        if entry is not None:
            answer, status, created_at = entry
            if (time.monotonic() - created_at) <= ttl:
                _cache[key] = entry
                logger.info("cache_hit req_id=%s", req_id)
                inc_cache_hit()
                return answer, status
    logger.info("cache_miss req_id=%s", req_id)
    inc_cache_miss()
    return None


def set_cached(question: str, context: str, answer: str, status: str) -> None:
    ttl = get_cache_ttl_seconds()
    if ttl <= 0:
        return
    key = make_key(question, context)
    value = json.dumps((answer, status), ensure_ascii=False)

    # 1) Redis-бэкенд
    if _init_redis():
        try:
            _redis_set(key, value, ttl)
            return
        except Exception:
            pass

    # 2) In-memory бэкенд
    with _cache_lock:
        if len(_cache) >= _MAX_CACHE_SIZE:
            oldest_key = min(_cache, key=lambda k: _cache[k][2])
            _cache.pop(oldest_key)
            logger.info("cache_evict max_size_reached")
        _cache[key] = (answer, status, time.monotonic())


def clear_cache() -> None:
    # Redis
    if _init_redis():
        try:
            _redis_clear()
        except Exception:
            pass
    # In-memory
    with _cache_lock:
        _cache.clear()
