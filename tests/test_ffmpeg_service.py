"""Integration tests for FFmpeg/FFprobe MKV subtitle listing and extraction."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.services.ffmpeg_service import (
    extract_subtitle_track,
    is_ffmpeg_available,
    is_ffprobe_available,
    list_subtitle_tracks,
)
from app.services.subtitle_service import load_subtitles


@pytest.mark.skipif(not (is_ffmpeg_available() and is_ffprobe_available()), reason="ffmpeg/ffprobe unavailable")
def test_list_and_extract_embedded_srt_from_mkv(tmp_path: Path) -> None:
    srt_in = tmp_path / "sample.de.srt"
    srt_in.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\nGuten Tag, Welt!\n\n",
        encoding="utf-8",
    )
    mkv_path = tmp_path / "sample.mkv"
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=320x240:d=3",
        "-i",
        str(srt_in),
        "-c:v",
        "libx264",
        "-c:s",
        "srt",
        "-metadata:s:s:0",
        "language=ger",
        "-metadata:s:s:0",
        "title=German",
        str(mkv_path),
        "-loglevel",
        "error",
    ]
    subprocess.run(cmd, check=True)

    tracks = list_subtitle_tracks(mkv_path)
    assert len(tracks) == 1
    assert tracks[0].is_text is True
    assert tracks[0].language.lower() in {"ger", "deu", "de"}
    assert tracks[0].title == "German"

    out_srt = tmp_path / "extracted.srt"
    extract_subtitle_track(mkv_path, tracks[0].stream_index, out_srt)
    assert out_srt.is_file()

    cues = load_subtitles(out_srt, tokenize=True)
    assert len(cues) == 1
    assert cues[0].text == "Guten Tag, Welt!"
