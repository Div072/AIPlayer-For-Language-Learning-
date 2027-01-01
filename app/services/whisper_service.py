"""Local German ASR subtitle generation via faster-whisper stored strictly on the project disk."""

from __future__ import annotations

import importlib.util
import os
import tempfile
from collections.abc import Iterable
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from app.config import EXTRACTED_SUBS_DIR, WHISPER_MODELS_DIR
from app.services.ffmpeg_service import extract_audio_wav

WHISPER_MODELS = ("tiny", "base", "small", "medium", "large-v3-turbo")
DEFAULT_WHISPER_MODEL = "small"


def is_whisper_available() -> bool:
    """Return True if faster-whisper is installed in the current Python environment."""
    return importlib.util.find_spec("faster_whisper") is not None


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds into SRT timestamp HH:MM:SS,mmm."""
    total_ms = max(0, int(round(float(seconds) * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def segments_to_srt(segments: Iterable[tuple[float, float, str]]) -> str:
    """Convert (start_sec, end_sec, text) tuples into valid SRT content."""
    blocks: list[str] = []
    idx = 1
    for start, end, text in segments:
        clean = text.strip()
        if not clean:
            continue
        blocks.append(
            f"{idx}\n{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}\n{clean}\n"
        )
        idx += 1
    return "\n".join(blocks)


def _create_whisper_model(model_size: str):
    """Instantiate WhisperModel downloading weights strictly under WHISPER_MODELS_DIR."""
    WHISPER_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(WHISPER_MODELS_DIR)
    os.environ["HF_HUB_CACHE"] = str(WHISPER_MODELS_DIR)
    from faster_whisper import WhisperModel

    try:
        return WhisperModel(
            model_size,
            device="auto",
            compute_type="auto",
            download_root=str(WHISPER_MODELS_DIR),
        )
    except Exception:
        return WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            download_root=str(WHISPER_MODELS_DIR),
        )


class WhisperWorker(QThread):
    """Background worker extracting audio via ffmpeg and transcribing German subtitles locally."""

    progress_changed = Signal(int, str)  # (percent 0..100, status_message)
    finished_srt = Signal(str)  # output .srt path
    error_occurred = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        video_path: str | Path,
        model_size: str = DEFAULT_WHISPER_MODEL,
        output_path: str | Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.video_path = Path(video_path)
        self.model_size = model_size or DEFAULT_WHISPER_MODEL
        self.output_path = Path(output_path) if output_path is not None else None

    def _resolve_output_path(self) -> Path:
        if self.output_path is not None:
            return self.output_path
        beside_video = self.video_path.with_name(f"{self.video_path.stem}.whisper.de.srt")
        if os.access(str(self.video_path.parent), os.W_OK):
            return beside_video
        EXTRACTED_SUBS_DIR.mkdir(parents=True, exist_ok=True)
        return EXTRACTED_SUBS_DIR / beside_video.name

    def run(self) -> None:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                wav_path = Path(tmp) / "audio_16k.wav"
                self.progress_changed.emit(5, "Extracting 16kHz audio track...")
                extract_audio_wav(self.video_path, wav_path)

                if self.isInterruptionRequested():
                    self.cancelled.emit()
                    return

                self.progress_changed.emit(
                    15,
                    f"Loading Whisper '{self.model_size}' from {WHISPER_MODELS_DIR}...",
                )
                model = _create_whisper_model(self.model_size)

                if self.isInterruptionRequested():
                    self.cancelled.emit()
                    return

                self.progress_changed.emit(25, "Transcribing German audio...")
                segments_iter, info = model.transcribe(
                    str(wav_path),
                    language="de",
                    vad_filter=True,
                )
                total_dur = float(getattr(info, "duration", 0.0) or 0.0)

                collected: list[tuple[float, float, str]] = []
                for seg in segments_iter:
                    if self.isInterruptionRequested():
                        self.cancelled.emit()
                        return
                    collected.append((float(seg.start), float(seg.end), str(seg.text)))
                    if total_dur > 0.0:
                        pct = min(98, 25 + int(73.0 * (float(seg.end) / total_dur)))
                        self.progress_changed.emit(pct, f"Transcribing... ({pct}%)")

                if not collected:
                    raise RuntimeError("No German speech segments were detected.")

                srt_text = segments_to_srt(collected)
                out_path = self._resolve_output_path()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(srt_text, encoding="utf-8")

                self.progress_changed.emit(100, "Done!")
                self.finished_srt.emit(str(out_path))
        except Exception as exc:
            if self.isInterruptionRequested():
                self.cancelled.emit()
            else:
                self.error_occurred.emit(str(exc))
