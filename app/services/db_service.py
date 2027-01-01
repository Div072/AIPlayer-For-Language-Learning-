"""SQLite persistence service for playback positions, vocabulary, cache, and settings."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

from app.config import DB_PATH

_UNSET: Any = object()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS media_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  file_path TEXT UNIQUE NOT NULL,
  last_position REAL DEFAULT 0.0,
  primary_sub_path TEXT,
  secondary_sub_path TEXT,
  sub_offset_ms INTEGER DEFAULT 0,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS vocabulary (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lemma TEXT UNIQUE NOT NULL,
  part_of_speech TEXT,
  gender TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  times_seen INTEGER DEFAULT 1,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS lookup_cache (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  word TEXT NOT NULL,
  sentence_hash TEXT NOT NULL,
  response_json TEXT NOT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(word, sentence_hash)
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def _normalize_path(path: str | Path) -> str:
    return os.path.abspath(os.path.normpath(str(path)))


class DBService:
    """Manages local SQLite storage for the media player."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self.init_schema()

    def init_schema(self) -> None:
        self._conn.executescript(SCHEMA_SQL)
        self._conn.commit()

    def get_media_file(self, file_path: str | Path) -> dict | None:
        normalized = _normalize_path(file_path)
        row = self._conn.execute(
            "SELECT * FROM media_files WHERE file_path = ?",
            (normalized,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_last_position(self, file_path: str | Path) -> float:
        record = self.get_media_file(file_path)
        if record is None or record["last_position"] is None:
            return 0.0
        return max(0.0, float(record["last_position"]))

    def save_playback_position(self, file_path: str | Path, position: float) -> None:
        normalized = _normalize_path(file_path)
        clamped = max(0.0, float(position))
        self._conn.execute(
            """
            INSERT INTO media_files (file_path, last_position, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(file_path) DO UPDATE SET
                last_position = excluded.last_position,
                updated_at = CURRENT_TIMESTAMP
            """,
            (normalized, clamped),
        )
        self._conn.commit()

    def get_subtitle_settings(self, file_path: str | Path) -> dict[str, Any]:
        record = self.get_media_file(file_path)
        if record is None:
            return {
                "primary_sub_path": None,
                "secondary_sub_path": None,
                "sub_offset_ms": 0,
            }
        return {
            "primary_sub_path": record.get("primary_sub_path"),
            "secondary_sub_path": record.get("secondary_sub_path"),
            "sub_offset_ms": int(record.get("sub_offset_ms") or 0),
        }

    def save_subtitle_settings(
        self,
        file_path: str | Path,
        primary_sub_path: Any = _UNSET,
        secondary_sub_path: Any = _UNSET,
        sub_offset_ms: Any = _UNSET,
    ) -> None:
        normalized = _normalize_path(file_path)
        existing = self.get_subtitle_settings(normalized)
        primary = existing["primary_sub_path"] if primary_sub_path is _UNSET else primary_sub_path
        secondary = existing["secondary_sub_path"] if secondary_sub_path is _UNSET else secondary_sub_path
        offset = existing["sub_offset_ms"] if sub_offset_ms is _UNSET else int(sub_offset_ms)

        self._conn.execute(
            """
            INSERT INTO media_files (file_path, primary_sub_path, secondary_sub_path, sub_offset_ms, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(file_path) DO UPDATE SET
                primary_sub_path = excluded.primary_sub_path,
                secondary_sub_path = excluded.secondary_sub_path,
                sub_offset_ms = excluded.sub_offset_ms,
                updated_at = CURRENT_TIMESTAMP
            """,
            (normalized, primary, secondary, offset),
        )
        self._conn.commit()

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            (key,),
        ).fetchone()
        return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        self._conn.execute(
            """
            INSERT INTO settings (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, str(value)),
        )
        self._conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]
