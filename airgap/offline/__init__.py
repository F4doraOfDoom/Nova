"""Nova, the air-gapped Skyfall, Windows x64."""

from pathlib import Path

VERSION = "1.1.0"
RUNTIME = Path(__file__).resolve().parents[2]
ROOT = RUNTIME.parent
MODEL = "deepseek-v4.1-flash-1214"


class UserError(Exception):
    """Safe, actionable diagnostic that may be displayed by the launcher."""
