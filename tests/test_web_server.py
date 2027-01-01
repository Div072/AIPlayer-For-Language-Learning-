"""Tests for the FastAPI Android/Mobile Jellyfin Companion Web Server."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.models.subtitle import LookupResult
from app.web.server import create_app


def test_static_pages_and_jellyfin_status(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "web.db")
    client = TestClient(app)

    res_idx = client.get("/")
    assert res_idx.status_code == 200
    assert "AIPlayer" in res_idx.text

    res_manifest = client.get("/manifest.json")
    assert res_manifest.status_code == 200
    assert res_manifest.json()["display"] == "standalone"

    st = client.get("/api/jellyfin/status")
    assert st.status_code == 200
    assert st.json()["connected"] is False


def test_lookup_cache_phrase_and_vocab_crud(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "web.db")
    client = TestClient(app)
    calls = [0]

    def fake_llm(_cfg, word, _de, _en=""):
        calls[0] += 1
        return LookupResult(
            word=word,
            lemma="der Tisch",
            part_of_speech="noun",
            gender="masculine",
            plural="die Tische",
            contextual_meaning="table",
            grammar_note="Dative singular.",
        )

    with patch("app.web.server.query_llm", side_effect=fake_llm):
        # First lookup -> LLM call
        r1 = client.post(
            "/api/lookup",
            json={"word": "Tisch", "german_sentence": "Auf dem Tisch.", "english_sentence": "On the table."},
        )
        assert r1.status_code == 200
        assert r1.json()["lemma"] == "der Tisch"
        assert r1.json()["plural"] == "die Tische"
        assert r1.json()["from_cache"] is False
        assert calls[0] == 1

        # Second lookup -> SQLite cache hit
        r2 = client.post(
            "/api/lookup",
            json={"word": "Tisch", "german_sentence": "Auf dem Tisch.", "english_sentence": "On the table."},
        )
        assert r2.status_code == 200
        assert r2.json()["from_cache"] is True
        assert calls[0] == 1

    # Vocab upsert / list / delete
    v1 = client.post(
        "/api/vocab",
        json={"lemma": "der Tisch", "status": "learning", "part_of_speech": "noun", "gender": "masculine"},
    )
    assert v1.status_code == 200
    assert v1.json()["vocab_map"]["tisch"]["status"] == "learning"

    v_list = client.get("/api/vocab?status=learning&q=Tisch")
    assert v_list.status_code == 200
    assert len(v_list.json()["items"]) == 1

    v_del = client.delete("/api/vocab/der%20Tisch")
    assert v_del.status_code == 200
    assert client.get("/api/vocab").json()["items"] == []


def test_settings_and_anki_export(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "web.db")
    client = TestClient(app)

    s_post = client.post(
        "/api/settings",
        json={
            "llm_provider": "ollama",
            "anki_deck": "movies_german",
            "gender_highlight_enabled": True,
            "auto_resume_on_lookup_close": True,
        },
    )
    assert s_post.status_code == 200
    s_get = client.get("/api/settings").json()
    assert s_get["anki_deck"] == "movies_german"
    assert s_get["gender_highlight_enabled"] is True
    assert s_get["auto_resume_on_lookup_close"] is True

    with patch("app.web.server.export_flashcard", return_value=999) as mock_export:
        exp = client.post(
            "/api/anki/export",
            json={
                "result": {
                    "word": "Tisch",
                    "lemma": "der Tisch",
                    "part_of_speech": "noun",
                    "gender": "masculine",
                    "plural": "die Tische",
                    "contextual_meaning": "table",
                    "grammar_note": "",
                },
                "german_sentence": "Auf dem Tisch.",
                "english_sentence": "On the table.",
            },
        )
        assert exp.status_code == 200
        assert exp.json() == {"ok": True, "note_id": 999, "deck": "movies_german"}
        mock_export.assert_called_once()


def test_anki_sync_endpoint(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "web.db")
    client = TestClient(app)

    with patch("app.web.server.sync_anki", return_value=None) as mock_sync:
        res = client.post("/api/anki/sync")
        assert res.status_code == 200
        assert res.json() == {"ok": True}
        mock_sync.assert_called_once()

    with patch("app.web.server.sync_anki", side_effect=RuntimeError("Anki is not running")):
        err = client.post("/api/anki/sync")
        assert err.status_code == 502
        assert "Anki is not running" in err.json()["detail"]
