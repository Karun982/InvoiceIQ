import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.main import app  # noqa: E402
from src.database import init_db  # noqa: E402

# Ensure database tables exist even if the serverless adapter skips lifespan startup.
init_db()

__all__ = ["app"]
