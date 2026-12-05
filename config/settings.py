import os


def get_llm_api_key() -> str:
    return os.environ.get("LLM_API_KEY", "")


def get_llm_base_url() -> str:
    return os.environ.get("LLM_BASE_URL", "")


def get_llm_timeout_seconds() -> float:
    return float(os.environ.get("LLM_TIMEOUT_SECONDS", "15"))


def get_log_level() -> str:
    return os.environ.get("LOG_LEVEL", "INFO")


def get_cache_ttl_seconds() -> int:
    return int(os.environ.get("CACHE_TTL_SECONDS", "3600"))


def get_openai_project() -> str:
    return os.environ.get("LLM_OPENAI_PROJECT", "")