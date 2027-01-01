"""Unit and integration tests for FFmpeg clipping/frame/WAV helpers and AnkiConnect export."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import httpx
import pytest

from app.models.subtitle import LookupResult
from app.services.anki_service import AnkiConfig, export_flashcard, sync_anki
from app.services.ffmpeg_service import (
    capture_frame,
    clip_audio,
    extract_audio_wav,
    is_ffmpeg_available,
)


@pytest.mark.skipif(not is_ffmpeg_available(), reason="ffmpeg unavailable")
def test_ffmpeg_clip_audio_frame_and_wav(tmp_path: Path) -> None:
    video = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3:size=640x360:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(video),
            "-loglevel",
            "error",
        ],
        check=True,
    )

    mp3_path = clip_audio(video, 0.5, 2.0, tmp_path / "clip.mp3")
    assert mp3_path.is_file() and mp3_path.stat().st_size > 100

    jpg_path = capture_frame(video, 1.25, tmp_path / "frame.jpg")
    assert jpg_path.is_file() and jpg_path.stat().st_size > 100

    wav_path = extract_audio_wav(video, tmp_path / "audio.wav")
    assert wav_path.is_file() and wav_path.stat().st_size > 1000


def test_export_flashcard_payload_no_screenshot(tmp_path: Path) -> None:
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3-fake-audio")

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        if body["action"] == "createDeck":
            return httpx.Response(200, json={"result": 1, "error": None})
        return httpx.Response(200, json={"result": 123456, "error": None})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    verb_result = LookupResult(
        word="trage",
        lemma="tragen",
        part_of_speech="verb",
        gender=None,
        contextual_meaning="to wear",
        grammar_note="1st person singular present.",
        verb_type="irregular",
        irregular_forms="trägt · trug · hat getragen",
    )
    note_id = export_flashcard(
        AnkiConfig(deck_name="movies_german"),
        verb_result,
        "Ich trage ein Kostüm.",
        "I am wearing a costume.",
        audio_path=audio,
        client=client,
    )

    assert note_id == 123456
    assert len(captured) == 2
    assert captured[0]["action"] == "createDeck"
    assert captured[0]["params"]["deck"] == "movies_german"
    note = captured[1]["params"]["note"]
    assert note["deckName"] == "movies_german"
    assert "picture" not in note
    assert "tragen" in note["fields"]["Front"]
    assert "Ich trage ein Kostüm." in note["fields"]["Front"]
    assert "to wear" in note["fields"]["Back"]
    assert "trägt · trug · hat getragen" in note["fields"]["Back"]
    assert "I am wearing a costume." in note["fields"]["Back"]
    assert base64.b64decode(note["audio"][0]["data"]) == b"ID3-fake-audio"

    # Noun card includes article (der/die/das) and plural form
    captured.clear()
    noun_result = LookupResult(
        word="Tisch",
        lemma="der Tisch",
        part_of_speech="noun",
        gender="masculine",
        plural="die Tische",
        contextual_meaning="table",
        grammar_note="",
    )
    export_flashcard(
        AnkiConfig(deck_name="movies_german"),
        noun_result,
        "Das Buch liegt auf dem Tisch.",
        "The book is on the table.",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    noun_note = captured[1]["params"]["note"]
    assert "picture" not in noun_note
    assert "der Tisch" in noun_note["fields"]["Front"]
    assert "Plural:</i> die Tische" in noun_note["fields"]["Back"]
    assert "The book is on the table." in noun_note["fields"]["Back"]


def test_export_flashcard_offline_and_api_error() -> None:
    result = LookupResult("Tisch", "der Tisch", "noun", "masculine", "table", "")

    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(RuntimeError, match="Anki is not running"):
        export_flashcard(
            AnkiConfig(),
            result,
            "Auf dem Tisch.",
            client=httpx.Client(transport=httpx.MockTransport(offline_handler)),
        )

    def error_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body["action"] == "createDeck":
            return httpx.Response(200, json={"result": 1, "error": None})
        return httpx.Response(200, json={"result": None, "error": "model was not found"})

    with pytest.raises(RuntimeError, match="model was not found"):
        export_flashcard(
            AnkiConfig(),
            result,
            "Auf dem Tisch.",
            client=httpx.Client(transport=httpx.MockTransport(error_handler)),
        )


def test_sync_anki_success_and_offline() -> None:
    captured: list[dict] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"result": None, "error": None})

    sync_anki(AnkiConfig(), client=httpx.Client(transport=httpx.MockTransport(ok_handler)))
    assert captured == [{"action": "sync", "version": 6}]

    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(RuntimeError, match="Anki is not running"):
        sync_anki(AnkiConfig(), client=httpx.Client(transport=httpx.MockTransport(offline_handler)))

    def api_error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": None, "error": "auth failed"})

    with pytest.raises(RuntimeError, match="auth failed"):
        sync_anki(AnkiConfig(), client=httpx.Client(transport=httpx.MockTransport(api_error_handler)))
