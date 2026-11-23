"""Application configuration."""

import os
from pathlib import Path


DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def get_data_dir() -> Path:
    """Return the configured instance data directory."""
    return Path(os.environ.get("CODEX_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
