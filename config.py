import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

UPLOAD_FOLDER = BASE_DIR / "uploads"
MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10 MB


class Config:
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "").strip()
    SUPABASE_KEY: str = os.getenv("SUPABASE_KEY", "").strip()
    UPLOAD_FOLDER: Path = UPLOAD_FOLDER
    MAX_CONTENT_LENGTH: int = MAX_CONTENT_LENGTH