from pydantic_settings import BaseSettings
from pathlib import Path


class Settings(BaseSettings):
    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Whisper
    whisper_model_size: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"

    # Paths
    data_dir: Path = Path("data")
    upload_max_size_mb: int = 2048

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # Database
    database_url: str = "postgresql+asyncpg://localhost:5432/shorts_creator"

    # Google OAuth
    google_client_id: str = ""
    google_client_secret: str = ""

    # Session
    session_secret_key: str = "change-me-in-production"
    session_max_age_days: int = 7

    # Admin
    admin_email: str = ""

    model_config = {"env_file": ".env"}

    def ensure_dirs(self):
        (self.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "jobs").mkdir(parents=True, exist_ok=True)


settings = Settings()
