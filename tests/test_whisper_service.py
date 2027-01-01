"""Unit tests for Whisper ASR timestamp formatting, SRT generation, local model path, and cancellation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from app.config import WHISPER_MODELS_DIR
from app.services.whisper_service import (
    WhisperWorker,
    format_srt_timestamp,
    segments_to_srt,
)


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_format_srt_timestamp_and_segments_to_srt() -> None:
    assert format_srt_timestamp(0.0) == "00:00:00,000"
    assert format_srt_timestamp(65.432) == "00:01:05,432"
    assert format_srt_timestamp(3723.5) == "01:02:03,500"

    srt = segments_to_srt(
        [
            (0.5, 2.0, "  Hallo Welt!  "),
            (2.5, 3.0, "   "),
            (3.0, 5.25, "Wie geht es?"),
        ]
    )
    assert "1\n00:00:00,500 --> 00:00:02,000\nHallo Welt!" in srt
    assert "2\n00:00:03,000 --> 00:00:05,250\nWie geht es?" in srt
    assert "3\n" not in srt


def test_whisper_worker_generates_srt_and_respects_project_disk(tmp_path: Path) -> None:
    _get_app()
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"fake-video")

    class FakeModel:
        def transcribe(self, _wav, language="de", vad_filter=True):
            assert language == "de"
            assert vad_filter is True
            segs = [
                SimpleNamespace(start=0.5, end=2.0, text="Erster Satz."),
                SimpleNamespace(start=2.5, end=4.0, text="Zweiter Satz."),
            ]
            return iter(segs), SimpleNamespace(duration=4.0)

    def fake_extract(_video, out_wav):
        Path(out_wav).write_bytes(b"RIFF-fake-wav")
        return Path(out_wav)

    progress: list[int] = []
    finished: list[str] = []
    errors: list[str] = []

    with (
        patch("app.services.whisper_service.extract_audio_wav", side_effect=fake_extract),
        patch("app.services.whisper_service._create_whisper_model", return_value=FakeModel()) as create_mock,
    ):
        worker = WhisperWorker(video, model_size="small")
        worker.progress_changed.connect(lambda pct, _msg: progress.append(pct))
        worker.finished_srt.connect(finished.append)
        worker.error_occurred.connect(errors.append)
        worker.run()

    create_mock.assert_called_once_with("small")
    assert errors == []
    assert progress and progress[-1] == 100
    assert len(finished) == 1
    out_srt = Path(finished[0])
    assert out_srt == tmp_path / "demo.whisper.de.srt"
    content = out_srt.read_text(encoding="utf-8")
    assert "Erster Satz." in content and "Zweiter Satz." in content


def test_create_whisper_model_uses_project_whisper_dir() -> None:
    import sys

    captured_kwargs: list[dict] = []

    class DummyWhisperModel:
        def __init__(self, model_size, **kwargs):
            captured_kwargs.append({"model_size": model_size, **kwargs})

    fake_module = SimpleNamespace(WhisperModel=DummyWhisperModel)
    with patch.dict(sys.modules, {"faster_whisper": fake_module}):
        from app.services.whisper_service import _create_whisper_model

        _create_whisper_model("small")

    assert len(captured_kwargs) == 1
    assert captured_kwargs[0]["model_size"] == "small"
    assert captured_kwargs[0]["download_root"] == str(WHISPER_MODELS_DIR)
