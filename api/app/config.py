from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    database_url: str = "sqlite:///./resolveai.db"
    agent_mode: str = "fallback"
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_model: str = "llama-3.3-70b-versatile"
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    frontend_origin: str = "http://localhost:3000"
    extraction_prompt_version: str = "v1"
    line_price_tolerance_pct: float | None = None
    cumulative_overrun_tolerance_pct: float | None = None
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
