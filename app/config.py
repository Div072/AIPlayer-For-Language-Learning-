"""Application configuration and constants."""

from pathlib import Path

APP_NAME = "German AI Media Player"

ROOT_DIR = Path(__file__).resolve().parent.parent
LIBS_DIR = ROOT_DIR / "libs"
MODELS_DIR = ROOT_DIR / "models"
WHISPER_MODELS_DIR = MODELS_DIR / "whisper"
DATA_DIR = Path.home() / ".german_player"
DB_PATH = DATA_DIR / "player.db"

SUPPORTED_VIDEO_EXTENSIONS = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v")
SUPPORTED_SUBTITLE_EXTENSIONS = (".srt", ".vtt")
EXTRACTED_SUBS_DIR = DATA_DIR / "extracted_subs"
SUBTITLE_OFFSET_STEP_MS = 100
DEFAULT_SUBTITLE_FONT_SIZE = 22
MIN_SUBTITLE_FONT_SIZE = 14
MAX_SUBTITLE_FONT_SIZE = 40
SPEED_PRESETS = (0.75, 0.85, 1.0, 1.25)
DEFAULT_VOLUME = 80
AUTOSAVE_INTERVAL_MS = 5000
SEEK_STEP_SECONDS = 5.0
VOLUME_STEP = 5
