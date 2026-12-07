import os
import re
from dataclasses import dataclass


def _app_env() -> str:
    """Возвращает текущий профиль: 'dev' или 'prod'."""
    env = os.environ.get("APP_ENV", "dev").lower()
    if env not in ("dev", "prod"):
        return "dev"
    return env


@dataclass(frozen=True)
class LlmProfile:
    """Наборы настроек для разных профилей окружения."""

    max_retries: int
    retry_delay: float
    log_level: str
    timeout_seconds: float
    cache_ttl_seconds: int
    allow_test_provider: bool
    request_budget_seconds: float


# Профили — immutable, создаются один раз при импорте
_PROFILES: dict[str, LlmProfile] = {
    "dev": LlmProfile(
        max_retries=3,
        retry_delay=1.0,
        log_level="DEBUG",
        timeout_seconds=15.0,
        cache_ttl_seconds=3600,
        allow_test_provider=True,
        request_budget_seconds=35.0,
    ),
    "prod": LlmProfile(
        max_retries=2,
        retry_delay=0.5,
        log_level="WARNING",
        timeout_seconds=10.0,
        cache_ttl_seconds=7200,
        allow_test_provider=False,
        request_budget_seconds=35.0,
    ),
}


def get_profile() -> LlmProfile:
    """Возвращает набор настроек для текущего профиля (dev / prod)."""
    return _profiles_cache()


def _profiles_cache() -> LlmProfile:
    env = _app_env()
    return _PROFILES[env]


def get_llm_api_key() -> str:
    return os.environ.get("LLM_API_KEY", "")


def get_llm_base_url() -> str:
    url = os.environ.get("LLM_BASE_URL", "")
    if not url:
        return ""
    # Разрешаем только http/https и корректные host:port
    if not re.match(r"^https?://[a-zA-Z0-9][\w.\-]*(?::\d+)?(/.*)?$", url):
        return ""
    return url


def get_llm_timeout_seconds() -> float:
    env = os.environ.get("LLM_TIMEOUT_SECONDS")
    if env is not None:
        try:
            return float(env)
        except (ValueError, TypeError):
            pass
    return get_profile().timeout_seconds


def get_log_level() -> str:
    env = os.environ.get("LOG_LEVEL")
    if env is not None:
        return env
    return get_profile().log_level


def get_cache_ttl_seconds() -> int:
    env = os.environ.get("CACHE_TTL_SECONDS")
    if env is not None:
        try:
            return int(env)
        except (ValueError, TypeError):
            pass
    return get_profile().cache_ttl_seconds


def get_openai_project() -> str:
    return os.environ.get("LLM_OPENAI_PROJECT", "")


def get_max_retries() -> int:
    env = os.environ.get("LLM_MAX_RETRIES")
    if env is not None:
        try:
            return int(env)
        except (ValueError, TypeError):
            pass
    return get_profile().max_retries


def get_retry_delay() -> float:
    env = os.environ.get("LLM_RETRY_DELAY")
    if env is not None:
        try:
            return float(env)
        except (ValueError, TypeError):
            pass
    return get_profile().retry_delay


def allow_test_provider() -> bool:
    return get_profile().allow_test_provider


def get_request_budget_seconds() -> float:
    env = os.environ.get("REQUEST_BUDGET_SECONDS")
    if env is not None:
        try:
            return float(env)
        except (ValueError, TypeError):
            pass
    return get_profile().request_budget_seconds


def get_log_file_max_bytes() -> int:
    """Возвращает максимальный размер файла логов перед ротацией (по умолчанию 10 MB)."""
    env = os.environ.get("LOG_FILE_MAX_BYTES")
    if env is not None:
        try:
            return int(env)
        except (ValueError, TypeError):
            pass
    return 10 * 1024 * 1024  # 10 MB


def get_log_file_backup_count() -> int:
    """Возвращает число ротированных бэкапов (по умолчанию 5)."""
    env = os.environ.get("LOG_FILE_BACKUP_COUNT")
    if env is not None:
        try:
            return int(env)
        except (ValueError, TypeError):
            pass
    return 5


def get_service_api_key() -> str:
    """Возвращает ключ авторизации для внешних клиентов. Пустая строка — отключено."""
    return os.environ.get("SERVICE_API_KEY", "")


def get_llm_max_concurrent() -> int:
    """Максимальное число одновременных вызовов LLM (по умолчанию 10)."""
    env = os.environ.get("LLM_MAX_CONCURRENT")
    if env is not None:
        try:
            val = int(env)
            if val > 0:
                return val
        except (ValueError, TypeError):
            pass
    return 10


def get_rate_limit_requests() -> int:
    """Максимум запросов за окно для одного клиента (по умолчанию 60)."""
    env = os.environ.get("RATE_LIMIT_REQUESTS")
    if env is not None:
        try:
            val = int(env)
            if val > 0:
                return val
        except (ValueError, TypeError):
            pass
    return 60


def get_rate_limit_window_seconds() -> int:
    """Длительность окна rate-limit в секундах (по умолчанию 60)."""
    env = os.environ.get("RATE_LIMIT_WINDOW")
    if env is not None:
        try:
            val = int(env)
            if val > 0:
                return val
        except (ValueError, TypeError):
            pass
    return 60


def get_llm_model() -> str:
    """Возвращает имя модели LLM (по умолчанию gpt-4o-mini)."""
    return os.environ.get("LLM_MODEL", "gpt-4o-mini")


def get_redis_url() -> str:
    """Возвращает URL Redis (пустая строка если не задан)."""
    return os.environ.get("REDIS_URL", "")


def validate_settings() -> None:
    """Проверяет типы и диапазоны критичных настроек.

    Raises:
        ValueError: с точным именем переменной и допустимым диапазоном.
    """
    # LLM_TIMEOUT_SECONDS > 0
    raw = os.environ.get("LLM_TIMEOUT_SECONDS")
    if raw is not None:
        try:
            val = float(raw)
        except (ValueError, TypeError):
            raise ValueError(f"LLM_TIMEOUT_SECONDS должно быть числом > 0, получено: {raw!r}") from None
        if val <= 0:
            raise ValueError(f"LLM_TIMEOUT_SECONDS должно быть > 0, получено: {val}")

    # REQUEST_BUDGET_SECONDS > 0
    raw = os.environ.get("REQUEST_BUDGET_SECONDS")
    if raw is not None:
        try:
            val = float(raw)
        except (ValueError, TypeError):
            raise ValueError(f"REQUEST_BUDGET_SECONDS должно быть числом > 0, получено: {raw!r}") from None
        if val <= 0:
            raise ValueError(f"REQUEST_BUDGET_SECONDS должно быть > 0, получено: {val}")

    # LLM_MAX_RETRIES >= 0, целое
    raw = os.environ.get("LLM_MAX_RETRIES")
    if raw is not None:
        try:
            val = int(raw)
        except (ValueError, TypeError):
            raise ValueError(f"LLM_MAX_RETRIES должно быть целым числом >= 0, получено: {raw!r}") from None
        if val < 0:
            raise ValueError(f"LLM_MAX_RETRIES должно быть >= 0, получено: {val}")

    # LLM_RETRY_DELAY >= 0
    raw = os.environ.get("LLM_RETRY_DELAY")
    if raw is not None:
        try:
            val = float(raw)
        except (ValueError, TypeError):
            raise ValueError(f"LLM_RETRY_DELAY должно быть числом >= 0, получено: {raw!r}") from None
        if val < 0:
            raise ValueError(f"LLM_RETRY_DELAY должно быть >= 0, получено: {val}")

    # CACHE_TTL_SECONDS >= 0, целое
    raw = os.environ.get("CACHE_TTL_SECONDS")
    if raw is not None:
        try:
            val = int(raw)
        except (ValueError, TypeError):
            raise ValueError(f"CACHE_TTL_SECONDS должно быть целым числом >= 0, получено: {raw!r}") from None
        if val < 0:
            raise ValueError(f"CACHE_TTL_SECONDS должно быть >= 0, получено: {val}")
