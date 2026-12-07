"""Модуль метрик: счётчики доступности модели, ретраев и fallback-ответов."""

from __future__ import annotations

import threading
from typing import Any

_lock = threading.Lock()

# Счётчики доступности модели
_model_ok: int = 0
_model_error: int = 0
_model_timeout: int = 0

# Счётчики ретраев и fallback-ответов
_retries_total: int = 0
_fallback_total: int = 0

# Счётчики кэша
_cache_hits: int = 0
_cache_misses: int = 0

# Счётчик запросов
_requests_total: int = 0

# Сумма длительностей запросов (для среднего)
_requests_duration_sum: float = 0.0


def inc_model_ok() -> None:
    global _model_ok  # noqa: PLW0603
    with _lock:
        _model_ok += 1


def inc_model_error() -> None:
    global _model_error  # noqa: PLW0603
    with _lock:
        _model_error += 1


def inc_model_timeout() -> None:
    global _model_timeout  # noqa: PLW0603
    with _lock:
        _model_timeout += 1


def inc_retries(count: int = 1) -> None:
    global _retries_total  # noqa: PLW0603
    with _lock:
        _retries_total += count


def inc_fallback() -> None:
    global _fallback_total  # noqa: PLW0603
    with _lock:
        _fallback_total += 1


def inc_cache_hit() -> None:
    global _cache_hits  # noqa: PLW0603
    with _lock:
        _cache_hits += 1


def inc_cache_miss() -> None:
    global _cache_misses  # noqa: PLW0603
    with _lock:
        _cache_misses += 1


def inc_requests(total: int = 1, duration_ms: float = 0.0) -> None:
    global _requests_total, _requests_duration_sum  # noqa: PLW0603
    with _lock:
        _requests_total += total
        _requests_duration_sum += duration_ms


def get_model_metrics() -> dict[str, Any]:
    """Возвращает текущие значения всех счётчиков."""
    with _lock:
        return {
            "model_ok": _model_ok,
            "model_error": _model_error,
            "model_timeout": _model_timeout,
            "retries_total": _retries_total,
            "fallback_total": _fallback_total,
            "cache_hits": _cache_hits,
            "cache_misses": _cache_misses,
            "requests_total": _requests_total,
            "requests_duration_sum_ms": _requests_duration_sum,
        }


def format_metrics() -> str:
    """Форматирует метрики в Prometheus exposition format."""
    m = get_model_metrics()
    lines = [
        "# HELP qa_model_ok Всего успешных запросов к модели",
        "# TYPE qa_model_ok counter",
        f"qa_model_ok {m['model_ok']}",
        "",
        "# HELP qa_model_error Всего ошибок при запросах к модели",
        "# TYPE qa_model_error counter",
        f"qa_model_error {m['model_error']}",
        "",
        "# HELP qa_model_timeout Всего таймаутов при запросах к модели",
        "# TYPE qa_model_timeout counter",
        f"qa_model_timeout {m['model_timeout']}",
        "",
        "# HELP qa_retries_total Общее число ретраев",
        "# TYPE qa_retries_total counter",
        f"qa_retries_total {m['retries_total']}",
        "",
        "# HELP qa_fallback_total Общее число fallback-ответов",
        "# TYPE qa_fallback_total counter",
        f"qa_fallback_total {m['fallback_total']}",
        "",
        "# HELP qa_cache_hits Общее число хитов кэша",
        "# TYPE qa_cache_hits counter",
        f"qa_cache_hits {m['cache_hits']}",
        "",
        "# HELP qa_cache_misses Общее число промахов кэша",
        "# TYPE qa_cache_misses counter",
        f"qa_cache_misses {m['cache_misses']}",
        "",
        "# HELP qa_requests_total Общее число запросов к /process",
        "# TYPE qa_requests_total counter",
        f"qa_requests_total {m['requests_total']}",
        "",
        "# HELP qa_requests_duration_sum_ms Суммарная длительность запросов (мс)",
        "# TYPE qa_requests_duration_sum_ms counter",
        f"qa_requests_duration_sum_ms {m['requests_duration_sum_ms']}",
    ]
    return "\n".join(lines) + "\n"
