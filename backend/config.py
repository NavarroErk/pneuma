from pathlib import Path

BASE_DIR = Path(__file__).parent
UPLOADS_DIR = BASE_DIR / "uploads"
LOGS_DIR = BASE_DIR / "logs"
DB_DIR = BASE_DIR / "db"
FRONTEND_DIR = BASE_DIR / "static"
if not FRONTEND_DIR.exists():
    FRONTEND_DIR = BASE_DIR.parent / "frontend"

DB_PATH = DB_DIR / "pneuma.db"


# key: (min, max) allowed values
APP_SETTINGS_LIMITS: dict[str, tuple[int, int]] = {
    "signups_enabled": (0, 1),
    "max_file_size_mb": (1, 51200),
    "max_text_length": (1, 1000000),
    "default_ttl_minutes": (1, 43200),
    "max_ttl_minutes": (1, 43200),
}

def init_directories() -> None:
    """Create the uploads, logs and db folders if they don't already exist."""
    UPLOADS_DIR.mkdir(exist_ok=True)
    LOGS_DIR.mkdir(exist_ok=True)
    DB_DIR.mkdir(exist_ok=True)