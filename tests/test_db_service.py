"""Unit tests for DBService."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.services.db_service import DBService


def test_schema_initializes_all_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "player.db"
    db = DBService(db_path)
    try:
        conn = sqlite3.connect(str(db_path))
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        conn.close()
        assert {"media_files", "vocabulary", "lookup_cache", "settings"}.issubset(tables)
    finally:
        db.close()


def test_last_position_defaults_to_zero(tmp_path: Path) -> None:
    db = DBService(tmp_path / "player.db")
    try:
        assert db.get_last_position(tmp_path / "missing.mp4") == 0.0
    finally:
        db.close()


def test_save_and_update_playback_position(tmp_path: Path) -> None:
    db = DBService(tmp_path / "player.db")
    try:
        video = tmp_path / "videos" / ".." / "sample.mp4"
        canonical = tmp_path / "sample.mp4"

        db.save_playback_position(video, 42.5)
        assert db.get_last_position(canonical) == 42.5

        db.save_playback_position(canonical, 120.75)
        assert db.get_last_position(video) == 120.75

        db.save_playback_position(canonical, -10.0)
        assert db.get_last_position(canonical) == 0.0
    finally:
        db.close()


def test_settings_round_trip(tmp_path: Path) -> None:
    db = DBService(tmp_path / "player.db")
    try:
        assert db.get_setting("missing_key") is None
        assert db.get_setting("missing_key", "fallback") == "fallback"

        db.set_setting("provider", "gemini")
        assert db.get_setting("provider") == "gemini"

        db.set_setting("provider", "ollama")
        assert db.get_setting("provider") == "ollama"
    finally:
        db.close()


def test_subtitle_settings_do_not_clobber_last_position(tmp_path: Path) -> None:
    db = DBService(tmp_path / "player.db")
    try:
        video = tmp_path / "episode1.mkv"
        db.save_playback_position(video, 95.5)

        db.save_subtitle_settings(
            video,
            primary_sub_path=str(tmp_path / "de.srt"),
            secondary_sub_path=str(tmp_path / "en.srt"),
            sub_offset_ms=200,
        )
        assert db.get_last_position(video) == 95.5
        settings = db.get_subtitle_settings(video)
        assert settings["primary_sub_path"] == str(tmp_path / "de.srt")
        assert settings["secondary_sub_path"] == str(tmp_path / "en.srt")
        assert settings["sub_offset_ms"] == 200

        # Updating only offset keeps saved subtitle paths intact
        db.save_subtitle_settings(video, sub_offset_ms=-100)
        settings2 = db.get_subtitle_settings(video)
        assert settings2["primary_sub_path"] == str(tmp_path / "de.srt")
        assert settings2["secondary_sub_path"] == str(tmp_path / "en.srt")
        assert settings2["sub_offset_ms"] == -100
        assert db.get_last_position(video) == 95.5
    finally:
        db.close()
