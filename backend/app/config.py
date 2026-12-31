from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All secrets and tunables come from environment variables (.env locally)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # API keys (never sent to the browser)
    gemini_api_key: SecretStr
    gemini_judge_api_key: SecretStr  # second Google project, so judging doesn't eat agent quota
    groq_api_key: SecretStr
    usda_api_key: SecretStr
    mealdb_api_key: str = "1"  # TheMealDB test key; a supporter key replaces it

    # Models: change these to switch models without touching code
    agent_model: str = "gemini-3.5-flash"
    agent_fallback_model: str = "gemini-3.5-flash-lite"
    groq_fallback_model: str = "qwen/qwen3.8-27b"
    judge_gemini_model: str = "gemini-3.5-flash"
    judge_groq_model: str = "openai/gpt-oss-120b"
    embed_model: str = "models/gemini-embedding-001"
    embed_dims: int = 1536

    # Requests per minute per model (set just under your AI Studio / Groq console limits)
    gemini_rpm: float = 6
    groq_rpm: float = 10

    # Database (Neon connection string)
    database_url: SecretStr

    # Auth
    google_client_id: str
    session_secret: SecretStr
    session_days: int = 7
    cookie_secure: bool = True  # set false only for http://localhost in some browsers
    admin_google_id: str = ""  # your Google account's "sub" id, unlocks /api/admin routes

    # Only these origins may make state-changing requests (comma separated)
    allowed_origins: str = "http://localhost:5173"

    # Usage caps
    runs_per_user_per_day: int = 5
    runs_per_day: int = 40
    guest_runs: int = 2            # free runs per browser before sign-in, ever
    guest_runs_per_day: int = 2    # free runs all guests share per day
    max_upload_mb: int = 5
    max_lessons: int = 200

    @property
    def origins(self) -> set[str]:
        return {o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
