"""SQLite persistence service for playback positions, vocabulary, cache, and settings."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from app.config import DB_PATH
from app.models.subtitle import LookupResult, VALID_VOCAB_STATUSES, VocabEntry

_UNSET: Any = object()
_ARTICLE_PREFIX_RE = re.compile(r"^(?:der|die|das)\s+", flags=re.IGNORECASE)
LOOKUP_CACHE_VERSION = 5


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


def hash_sentence(sentence: str) -> str:
    """Return a stable SHA-256 hex digest for a subtitle sentence."""
    return hashlib.sha256(sentence.strip().encode("utf-8")).hexdigest()


def _strip_article(lemma: str) -> str:
    return _ARTICLE_PREFIX_RE.sub("", lemma.strip()).strip()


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

    def get_cached_lookup(self, word: str, sentence: str) -> LookupResult | None:
        key_word = word.strip().lower()
        sent_hash = hash_sentence(sentence)
        row = self._conn.execute(
            "SELECT response_json FROM lookup_cache WHERE word = ? AND sentence_hash = ?",
            (key_word, sent_hash),
        ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["response_json"])
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("_cache_version") != LOOKUP_CACHE_VERSION:
            return None
        return LookupResult.from_dict(data, word=word.strip(), from_cache=True)

    def save_cached_lookup(self, word: str, sentence: str, result: LookupResult) -> None:
        key_word = word.strip().lower()
        sent_hash = hash_sentence(sentence)
        stored = result.to_dict()
        stored["_cache_version"] = LOOKUP_CACHE_VERSION
        payload = json.dumps(stored, ensure_ascii=False)
        self._conn.execute(
            """
            INSERT INTO lookup_cache (word, sentence_hash, response_json)
            VALUES (?, ?, ?)
            ON CONFLICT(word, sentence_hash) DO UPDATE SET
                response_json = excluded.response_json,
                created_at = CURRENT_TIMESTAMP
            """,
            (key_word, sent_hash, payload),
        )
        self._conn.commit()

    def delete_cached_lookup(self, word: str, sentence: str) -> None:
        key_word = word.strip().lower()
        sent_hash = hash_sentence(sentence)
        self._conn.execute(
            "DELETE FROM lookup_cache WHERE word = ? AND sentence_hash = ?",
            (key_word, sent_hash),
        )
        self._conn.commit()

    def get_vocab_by_lemma(self, lemma: str) -> VocabEntry | None:
        row = self._conn.execute(
            "SELECT lemma, part_of_speech, gender, status, times_seen FROM vocabulary WHERE LOWER(lemma) = LOWER(?)",
            (lemma.strip(),),
        ).fetchone()
        if row is None:
            return None
        return VocabEntry(
            lemma=str(row["lemma"]),
            part_of_speech=row["part_of_speech"],
            gender=row["gender"],
            status=str(row["status"]),
            times_seen=int(row["times_seen"] or 1),
        )

    def upsert_vocab(
        self,
        lemma: str,
        status: str,
        part_of_speech: str | None = None,
        gender: str | None = None,
    ) -> VocabEntry:
        clean_lemma = lemma.strip()
        clean_status = status.strip().lower()
        if clean_status not in VALID_VOCAB_STATUSES:
            raise ValueError(f"Invalid vocabulary status: {status!r}")
        if not clean_lemma:
            raise ValueError("Lemma cannot be empty.")

        existing = self.get_vocab_by_lemma(clean_lemma)
        if existing is None:
            self._conn.execute(
                """
                INSERT INTO vocabulary (lemma, part_of_speech, gender, status, times_seen, updated_at)
                VALUES (?, ?, ?, ?, 1, CURRENT_TIMESTAMP)
                """,
                (clean_lemma, part_of_speech, gender, clean_status),
            )
        else:
            self._conn.execute(
                """
                UPDATE vocabulary
                SET status = ?,
                    part_of_speech = COALESCE(?, part_of_speech),
                    gender = COALESCE(?, gender),
                    times_seen = times_seen + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE LOWER(lemma) = LOWER(?)
                """,
                (clean_status, part_of_speech, gender, existing.lemma),
            )
        self._conn.commit()
        updated = self.get_vocab_by_lemma(clean_lemma)
        assert updated is not None
        return updated

    def list_vocab(self, status: str | None = None, query: str = "") -> list[VocabEntry]:
        sql = "SELECT lemma, part_of_speech, gender, status, times_seen FROM vocabulary WHERE 1=1"
        params: list[Any] = []
        if status and status.strip().lower() in VALID_VOCAB_STATUSES:
            sql += " AND status = ?"
            params.append(status.strip().lower())
        if query.strip():
            sql += " AND LOWER(lemma) LIKE ?"
            params.append(f"%{query.strip().lower()}%")
        sql += " ORDER BY updated_at DESC, lemma ASC"
        rows = self._conn.execute(sql, params).fetchall()
        return [
            VocabEntry(
                lemma=str(row["lemma"]),
                part_of_speech=row["part_of_speech"],
                gender=row["gender"],
                status=str(row["status"]),
                times_seen=int(row["times_seen"] or 1),
            )
            for row in rows
        ]

    def delete_vocab(self, lemma: str) -> None:
        self._conn.execute(
            "DELETE FROM vocabulary WHERE LOWER(lemma) = LOWER(?)",
            (lemma.strip(),),
        )
        self._conn.commit()

    def get_vocab_lookup_map(self) -> dict[str, VocabEntry]:
        """Build a lowercase map indexing vocabulary by lemma, article-stripped lemma, and cached surface forms."""
        entries = self.list_vocab()
        lookup: dict[str, VocabEntry] = {}
        by_lemma_lower: dict[str, VocabEntry] = {}

        for entry in entries:
            lemma_lower = entry.lemma.strip().lower()
            lookup[lemma_lower] = entry
            by_lemma_lower[lemma_lower] = entry
            stripped = _strip_article(entry.lemma).lower()
            if stripped and stripped not in lookup:
                lookup[stripped] = entry

        if by_lemma_lower:
            rows = self._conn.execute("SELECT word, response_json FROM lookup_cache").fetchall()
            for row in rows:
                surface = str(row["word"]).strip().lower()
                if not surface or surface in lookup:
                    continue
                try:
                    data = json.loads(row["response_json"])
                except (TypeError, json.JSONDecodeError):
                    continue
                cached_lemma = str(data.get("lemma") or "").strip().lower()
                if cached_lemma in by_lemma_lower:
                    lookup[surface] = by_lemma_lower[cached_lemma]
                else:
                    stripped_cached = _strip_article(cached_lemma).lower()
                    if stripped_cached in by_lemma_lower:
                        lookup[surface] = by_lemma_lower[stripped_cached]

        return lookup

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]
