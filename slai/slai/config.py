"""Environment configuration; no third-party dotenv dependency."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path=None):
    path = Path(path or ROOT / ".env")
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip()
            if key and key.replace("_", "").isalnum():
                os.environ.setdefault(key, value.strip("\"'"))


def model_config():
    return {
        "api_key": os.getenv("SLAI_API_KEY", ""),
        "base_url": os.getenv("SLAI_BASE_URL", "https://api.openai.com/v1"),
        "model": os.getenv("SLAI_MODEL", ""),
    }
