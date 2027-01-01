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


def test_lookup_cache_round_trip(tmp_path: Path) -> None:
    from app.models.subtitle import LookupResult

    db = DBService(tmp_path / "player.db")
    try:
        sentence = "Ich trage ein Faschings-Kostüm."
        assert db.get_cached_lookup("trage", sentence) is None

        result = LookupResult(
            word="trage",
            lemma="tragen",
            part_of_speech="verb",
            gender=None,
            contextual_meaning="to wear",
            grammar_note="1st person singular",
            compound_breakdown=None,
        )
        db.save_cached_lookup("trage", sentence, result)

        cached = db.get_cached_lookup("Trage", sentence)
        assert cached is not None
        assert cached.from_cache is True
        assert cached.lemma == "tragen"
        assert cached.contextual_meaning == "to wear"

        # Different sentence is a cache miss
        assert db.get_cached_lookup("trage", "Anderer Satz.") is None

        # Stale unversioned cache entry is treated as a cache miss
        import json
        from app.services.db_service import hash_sentence

        db._conn.execute(
            "INSERT INTO lookup_cache (word, sentence_hash, response_json) VALUES (?, ?, ?)",
            ("unterwegs", hash_sentence("Das fünfte ist unterwegs."), json.dumps({"lemma": "sein", "part_of_speech": "verb"})),
        )
        db._conn.commit()
        assert db.get_cached_lookup("unterwegs", "Das fünfte ist unterwegs.") is None

        # Deleting a cached lookup removes it cleanly
        db.delete_cached_lookup("trage", sentence)
        assert db.get_cached_lookup("trage", sentence) is None
    finally:
        db.close()


def test_vocabulary_crud_and_lookup_map(tmp_path: Path) -> None:
    from app.models.subtitle import LookupResult

    db = DBService(tmp_path / "player.db")
    try:
        entry = db.upsert_vocab("die Kostümierung", status="new", part_of_speech="noun", gender="feminine")
        assert entry.times_seen == 1
        assert entry.status == "new"

        updated = db.upsert_vocab("die Kostümierung", status="learning")
        assert updated.times_seen == 2
        assert updated.status == "learning"
        assert updated.gender == "feminine"

        # Cached surface form links back to saved lemma
        db.upsert_vocab("tragen", status="known", part_of_speech="verb")
        db.save_cached_lookup(
            "trage",
            "Ich trage ein Kostüm.",
            LookupResult("trage", "tragen", "verb", None, "to wear", ""),
        )

        vmap = db.get_vocab_lookup_map()
        assert vmap["die kostümierung"].status == "learning"
        assert vmap["kostümierung"].gender == "feminine"  # article-stripped key
        assert vmap["trage"].status == "known"  # surface form from cache

        assert len(db.list_vocab(status="learning")) == 1
        assert len(db.list_vocab(query="trag")) == 1

        db.delete_vocab("tragen")
        assert db.get_vocab_by_lemma("tragen") is None
    finally:
        db.close()
