from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    OPENAI_API_KEY: SecretStr 
    TELEGRAM_BOT_TOKEN: SecretStr
    DATABASE_URL: SecretStr
    MAX_RETRIES: int = 3
    TIMEOUT_SECONDS: int = 30
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )

settings = Settings() # type: ignore