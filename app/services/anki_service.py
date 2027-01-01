"""AnkiConnect HTTP client and background worker for one-click multimedia flashcard export."""

from __future__ import annotations

import base64
import html
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from PySide6.QtCore import QThread, Signal

from app.models.subtitle import LookupResult
from app.services.db_service import DBService
from app.services.ffmpeg_service import clip_audio, is_ffmpeg_available

DEFAULT_ANKI_URL = "http://127.0.0.1:8765"
DEFAULT_ANKI_DECK = "movies_german"
DEFAULT_ANKI_NOTE_TYPE = "Basic"
DEFAULT_ANKI_FRONT_FIELD = "Front"
DEFAULT_ANKI_BACK_FIELD = "Back"


@dataclass(frozen=True)
class AnkiConfig:
    """AnkiConnect endpoint and deck/note-type mapping."""

    url: str = DEFAULT_ANKI_URL
    deck_name: str = DEFAULT_ANKI_DECK
    model_name: str = DEFAULT_ANKI_NOTE_TYPE
    front_field: str = DEFAULT_ANKI_FRONT_FIELD
    back_field: str = DEFAULT_ANKI_BACK_FIELD


def load_anki_config(db_service: DBService) -> AnkiConfig:
    return AnkiConfig(
        url=(db_service.get_setting("anki_url", DEFAULT_ANKI_URL) or DEFAULT_ANKI_URL).strip().rstrip("/"),
        deck_name=(db_service.get_setting("anki_deck", DEFAULT_ANKI_DECK) or DEFAULT_ANKI_DECK).strip(),
        model_name=(db_service.get_setting("anki_note_type", DEFAULT_ANKI_NOTE_TYPE) or DEFAULT_ANKI_NOTE_TYPE).strip(),
        front_field=(db_service.get_setting("anki_front_field", DEFAULT_ANKI_FRONT_FIELD) or DEFAULT_ANKI_FRONT_FIELD).strip(),
        back_field=(db_service.get_setting("anki_back_field", DEFAULT_ANKI_BACK_FIELD) or DEFAULT_ANKI_BACK_FIELD).strip(),
    )


def _safe_filename_slug(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", text.strip())[:32].strip("_")
    return slug or "card"


def build_flashcard_html(
    result: LookupResult,
    german_sentence: str,
    english_sentence: str = "",
) -> tuple[str, str]:
    """Build clean HTML-escaped (front, back) strings for an Anki flashcard."""
    target = html.escape(result.lemma or result.word)
    front_parts = [f"<b>{target}</b>"]
    if german_sentence.strip():
        front_parts.append(f"<div>{html.escape(german_sentence.strip())}</div>")
    front = "<br>".join(front_parts)

    back_parts = [f"<b>{html.escape(result.contextual_meaning)}</b>"]
    if result.plural:
        back_parts.append(f"<div><i>Plural:</i> {html.escape(result.plural)}</div>")
    if result.irregular_forms:
        back_parts.append(f"<div><i>Forms:</i> {html.escape(result.irregular_forms)}</div>")
    if english_sentence.strip():
        back_parts.append(f"<div><i>{html.escape(english_sentence.strip())}</i></div>")
    back = "<br>".join(back_parts)

    return front, back


def export_flashcard(
    config: AnkiConfig,
    result: LookupResult,
    german_sentence: str,
    english_sentence: str = "",
    audio_path: Path | None = None,
    client: httpx.Client | None = None,
) -> int:
    """Send an addNote request to AnkiConnect (with optional base64 mp3 audio clip)."""
    front_html, back_html = build_flashcard_html(result, german_sentence, english_sentence)
    slug = _safe_filename_slug(result.lemma or result.word)
    stamp = int(time.time() * 1000)

    note: dict = {
        "deckName": config.deck_name,
        "modelName": config.model_name,
        "fields": {
            config.front_field: front_html,
            config.back_field: back_html,
        },
        "options": {"allowDuplicate": True},
        "tags": ["german_player"],
    }

    if audio_path is not None and Path(audio_path).is_file():
        audio_b64 = base64.b64encode(Path(audio_path).read_bytes()).decode("ascii")
        note["audio"] = [
            {
                "data": audio_b64,
                "filename": f"gp_{slug}_{stamp}.mp3",
                "fields": [config.front_field],
            }
        ]

    payload = {
        "action": "addNote",
        "version": 6,
        "params": {"note": note},
    }

    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=15.0)
    try:
        # Ensure the target deck exists so export never fails with "deck was not found".
        create_resp = http_client.post(
            config.url,
            json={"action": "createDeck", "version": 6, "params": {"deck": config.deck_name}},
        )
        if create_resp.status_code >= 400:
            raise RuntimeError(
                f"AnkiConnect HTTP error ({create_resp.status_code}): {create_resp.text[:200]}"
            )
        create_body = create_resp.json()
        if create_body.get("error"):
            raise RuntimeError(f"AnkiConnect error: {create_body['error']}")

        response = http_client.post(config.url, json=payload)
    except httpx.ConnectError as exc:
        raise RuntimeError(
            f"Anki is not running or AnkiConnect ({config.url}) is unreachable."
        ) from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError("Request to AnkiConnect timed out.") from exc
    finally:
        if owns_client:
            http_client.close()

    if response.status_code >= 400:
        raise RuntimeError(f"AnkiConnect HTTP error ({response.status_code}): {response.text[:200]}")

    body = response.json()
    if body.get("error"):
        raise RuntimeError(f"AnkiConnect error: {body['error']}")
    return int(body.get("result") or 0)


def sync_anki(config: AnkiConfig, client: httpx.Client | None = None) -> None:
    """Trigger AnkiWeb collection sync via AnkiConnect."""
    payload = {"action": "sync", "version": 6}
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=60.0)
    try:
        response = http_client.post(config.url, json=payload)
    except httpx.ConnectError as exc:
        raise RuntimeError(
            f"Anki is not running or AnkiConnect ({config.url}) is unreachable."
        ) from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError("Anki sync timed out.") from exc
    finally:
        if owns_client:
            http_client.close()

    if response.status_code >= 400:
        raise RuntimeError(f"AnkiConnect HTTP error ({response.status_code}): {response.text[:200]}")

    body = response.json()
    if body.get("error"):
        raise RuntimeError(f"AnkiConnect error: {body['error']}")


class AnkiSyncWorker(QThread):
    """Background worker that triggers AnkiWeb sync via AnkiConnect."""

    synced = Signal()
    error_occurred = Signal(str)

    def __init__(self, config: AnkiConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config

    def run(self) -> None:
        try:
            sync_anki(self.config)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            return
        self.synced.emit()


class AnkiExportWorker(QThread):
    """Background worker that clips audio/frame via ffmpeg and exports a card to AnkiConnect."""

    exported = Signal(int, str)  # (note_id, lemma)
    error_occurred = Signal(str)

    def __init__(
        self,
        config: AnkiConfig,
        result: LookupResult,
        german_sentence: str,
        english_sentence: str = "",
        video_path: str | None = None,
        cue_start: float | None = None,
        cue_end: float | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.result = result
        self.german_sentence = german_sentence
        self.english_sentence = english_sentence
        self.video_path = video_path
        self.cue_start = cue_start
        self.cue_end = cue_end

    def run(self) -> None:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_dir = Path(tmp)
                audio_path: Path | None = None

                if (
                    self.video_path
                    and Path(self.video_path).is_file()
                    and self.cue_start is not None
                    and self.cue_end is not None
                    and is_ffmpeg_available()
                ):
                    audio_path = clip_audio(
                        self.video_path,
                        self.cue_start,
                        self.cue_end,
                        tmp_dir / "clip.mp3",
                    )

                note_id = export_flashcard(
                    self.config,
                    self.result,
                    self.german_sentence,
                    self.english_sentence,
                    audio_path=audio_path,
                )
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            return

        self.exported.emit(note_id, self.result.lemma or self.result.word)
