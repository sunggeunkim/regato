from pydantic_settings import BaseSettings
from pathlib import Path


class Settings(BaseSettings):
    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-5.4-nano"

    # Whisper
    whisper_model_size: str = "large-v3-turbo"
    whisper_device: str = "cuda"
    whisper_compute_type: str = "int8"

    # Paths
    data_dir: Path = Path("data")
    upload_max_size_mb: int = 1024  # 1 GB max for uploads and downloads

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # Database
    database_url: str = "postgresql+asyncpg://localhost:5432/regato"
    # How many database connections this process keeps open, and how many more
    # it may open in a burst. See `database.py` for why the first number has to
    # cover a page's fan-out rather than its average.
    db_pool_size: int = 20
    db_max_overflow: int = 10

    # Google OAuth
    google_client_id: str = ""
    google_client_secret: str = ""

    # Session
    session_secret_key: str = "change-me-in-production"
    session_max_age_days: int = 7
    session_cookie_secure: bool = False  # Set True when behind HTTPS

    # Admin
    admin_email: str = ""

    # Storage
    storage_backend: str = "local"  # local | s3
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_endpoint_url: str = ""  # Required for R2: https://<account_id>.r2.cloudflarestorage.com

    # TTS
    tts_provider: str = "openai"  # openai

    # CORS
    cors_origins: str = "http://localhost:5173"  # Comma-separated allowed origins

    # FFmpeg hardware acceleration
    ffmpeg_hwaccel: str = "auto"  # none | cuda | auto

    # yt-dlp cookies
    ytdlp_cookies_from_browser: str = ""  # e.g. "chrome", "firefox", "edge", "brave"
    ytdlp_cookies_file: str = ""  # path to a Netscape-format cookies.txt file

    model_config = {"env_file": ".env"}

    def ensure_dirs(self):
        (self.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "jobs").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "projects").mkdir(parents=True, exist_ok=True)


settings = Settings()
