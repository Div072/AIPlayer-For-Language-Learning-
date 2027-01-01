"""FFmpeg / FFprobe helpers and background QThread workers for MKV subtitle extraction."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from app.models.subtitle import EmbeddedSubtitleTrack

TEXT_SUBTITLE_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}


def is_ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def is_ffprobe_available() -> bool:
    return shutil.which("ffprobe") is not None


def list_subtitle_tracks(video_path: str | Path) -> list[EmbeddedSubtitleTrack]:
    """List embedded subtitle streams in a video container using ffprobe."""
    if not is_ffprobe_available():
        raise RuntimeError("ffprobe is not installed or not found on PATH.")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "s",
        "-show_entries",
        "stream=index,codec_name:stream_tags=language,title",
        "-of",
        "json",
        str(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"ffprobe failed with exit code {result.returncode}")

    payload = json.loads(result.stdout or "{}")
    tracks: list[EmbeddedSubtitleTrack] = []
    for stream in payload.get("streams", []):
        codec = str(stream.get("codec_name") or "").lower()
        tags = stream.get("tags") or {}
        tracks.append(
            EmbeddedSubtitleTrack(
                stream_index=int(stream["index"]),
                codec_name=codec,
                language=str(tags.get("language") or ""),
                title=str(tags.get("title") or ""),
                is_text=codec in TEXT_SUBTITLE_CODECS,
            )
        )
    return tracks


def extract_subtitle_track(
    video_path: str | Path,
    stream_index: int,
    output_path: str | Path,
) -> Path:
    """Extract an embedded text subtitle stream to an SRT file using ffmpeg."""
    if not is_ffmpeg_available():
        raise RuntimeError("ffmpeg is not installed or not found on PATH.")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-map",
        f"0:{int(stream_index)}",
        "-c:s",
        "srt",
        str(out),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"ffmpeg failed with exit code {result.returncode}")
    return out


def clip_audio(
    video_path: str | Path,
    start_time: float,
    end_time: float,
    output_path: str | Path,
    pad_seconds: float = 0.2,
) -> Path:
    """Clip a subtitle segment's audio (with padding) to an .mp3 file via ffmpeg."""
    if not is_ffmpeg_available():
        raise RuntimeError("ffmpeg is not installed or not found on PATH.")

    clip_start = max(0.0, float(start_time) - float(pad_seconds))
    clip_end = max(clip_start + 0.2, float(end_time) + float(pad_seconds))
    clip_duration = clip_end - clip_start

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{clip_start:.3f}",
        "-t",
        f"{clip_duration:.3f}",
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "libmp3lame",
        "-q:a",
        "4",
        str(out),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"ffmpeg audio clip failed ({result.returncode})")
    return out


def capture_frame(
    video_path: str | Path,
    timestamp: float,
    output_path: str | Path,
) -> Path:
    """Capture a single JPEG frame (scaled to max width 640px) at timestamp via ffmpeg."""
    if not is_ffmpeg_available():
        raise RuntimeError("ffmpeg is not installed or not found on PATH.")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{max(0.0, float(timestamp)):.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-vf",
        "scale='min(640,iw)':-2",
        "-q:v",
        "3",
        str(out),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"ffmpeg frame capture failed ({result.returncode})")
    return out


def extract_audio_wav(
    video_path: str | Path,
    output_path: str | Path,
) -> Path:
    """Extract the full audio track to 16kHz mono PCM WAV for Whisper ASR."""
    if not is_ffmpeg_available():
        raise RuntimeError("ffmpeg is not installed or not found on PATH.")

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(out),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"ffmpeg WAV extraction failed ({result.returncode})")
    return out


class SubTrackListWorker(QThread):
    """Background worker that probes embedded subtitle tracks via ffprobe."""

    tracks_ready = Signal(str, list)  # (video_path, list[EmbeddedSubtitleTrack])
    error_occurred = Signal(str)

    def __init__(self, video_path: str | Path, parent=None) -> None:
        super().__init__(parent)
        self.video_path = str(video_path)

    def run(self) -> None:
        try:
            tracks = list_subtitle_tracks(self.video_path)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            return
        self.tracks_ready.emit(self.video_path, tracks)


class SubTrackExtractWorker(QThread):
    """Background worker that extracts an embedded subtitle track to SRT via ffmpeg."""

    extracted = Signal(str, str)  # (role: "primary"|"secondary", output_path)
    error_occurred = Signal(str)

    def __init__(
        self,
        video_path: str | Path,
        stream_index: int,
        output_path: str | Path,
        role: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.video_path = str(video_path)
        self.stream_index = int(stream_index)
        self.output_path = str(output_path)
        self.role = role

    def run(self) -> None:
        try:
            out_path = extract_subtitle_track(self.video_path, self.stream_index, self.output_path)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            return
        self.extracted.emit(self.role, str(out_path))
