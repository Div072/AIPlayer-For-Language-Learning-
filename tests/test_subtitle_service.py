"""Unit tests for subtitle parsing, German tokenization, binary search, and sidecar discovery."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services.subtitle_service import (
    SubtitleTrack,
    discover_sidecar_subtitles,
    load_subtitles,
    parse_srt,
    parse_timestamp,
    parse_vtt,
    strip_subtitle_tags,
    tokenize_german,
)

SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,500
<i>Hallo, Welt!</i>

2
00:00:05,200 --> 00:00:08,000
Nein, ich trage ein
Faschings-Kostüm.

3
00:00:10,000 --> 00:00:12,000
{\\an8}Sehr schön, oder?
"""

SAMPLE_VTT = """WEBVTT

NOTE comment block

00:01.250 --> 00:03.750 align:start
Hello world!

00:05.000 --> 00:07.500
How are you?
"""

REAL_DE_SRT = Path(
    r"E:\jellyfin\data\media\tv\Fool me Once\Season 1"
    r"\In.ewiger.Schuld.S01E01.German.AC3.DL.1080p.Web.x265-FuN.v3turbo.de.srt"
)
REAL_EN_SRT = Path(
    r"E:\jellyfin\data\media\tv\Fool me Once\Season 1"
    r"\In.ewiger.Schuld.S01E01.German.AC3.DL.1080p.Web.x265-FuN.v3turbo.en.srt"
)


def test_parse_timestamp_formats() -> None:
    assert abs(parse_timestamp("00:02:44,840") - 164.84) < 1e-6
    assert abs(parse_timestamp("01:02:03.500") - 3723.5) < 1e-6
    assert abs(parse_timestamp("01:05.250") - 65.25) < 1e-6


def test_strip_subtitle_tags() -> None:
    assert strip_subtitle_tags("<i>{\\an8}Hallo</i>\r\n  <b>Welt</b>  ") == "Hallo\nWelt"


def test_tokenize_german_preserves_punctuation_and_umlauts() -> None:
    tokens = tokenize_german("Nein, ich trage ein Faschings-Kostüm! Weißt du?")
    words = [t.clean_word for t in tokens if t.is_word]
    assert words == ["Nein", "ich", "trage", "ein", "Faschings-Kostüm", "Weißt", "du"]
    reconstructed = "".join(t.text for t in tokens)
    assert reconstructed == "Nein, ich trage ein Faschings-Kostüm! Weißt du?"


def test_parse_srt_and_multiline_cues() -> None:
    cues = parse_srt(SAMPLE_SRT, tokenize=True)
    assert len(cues) == 3
    assert [c.index for c in cues] == [0, 1, 2]
    assert cues[0].text == "Hallo, Welt!"
    assert cues[1].text == "Nein, ich trage ein\nFaschings-Kostüm."
    assert cues[2].text == "Sehr schön, oder?"
    assert any(t.is_word and t.clean_word == "Faschings-Kostüm" for t in cues[1].tokens)


def test_parse_vtt_skips_header_and_notes() -> None:
    cues = parse_vtt(SAMPLE_VTT)
    assert len(cues) == 2
    assert cues[0].start_time == 1.25
    assert cues[0].end_time == 3.75
    assert cues[0].text == "Hello world!"
    assert cues[1].start_time == 5.0


def test_subtitle_track_binary_search_and_navigation() -> None:
    track = SubtitleTrack(parse_srt(SAMPLE_SRT))

    # Before first cue
    assert track.get_cue_at(0.5) is None
    assert track.get_previous_cue(0.5).index == 0
    assert track.get_current_or_previous_cue(0.5).index == 0
    assert track.get_next_cue(0.5).index == 0

    # Inside cue 0
    assert track.get_cue_at(2.0).index == 0
    assert track.get_previous_cue(2.0).index == 0
    assert track.get_current_or_previous_cue(2.0).index == 0
    assert track.get_next_cue(2.0).index == 1

    # Gap between cue 0 and cue 1
    assert track.get_cue_at(4.0) is None
    assert track.get_previous_cue(4.0).index == 0
    assert track.get_current_or_previous_cue(4.0).index == 0
    assert track.get_next_cue(4.0).index == 1

    # Inside cue 1
    assert track.get_cue_at(6.0).index == 1
    assert track.get_previous_cue(6.0).index == 0
    assert track.get_next_cue(6.0).index == 2

    # After last cue
    assert track.get_cue_at(20.0) is None
    assert track.get_previous_cue(20.0).index == 2
    assert track.get_next_cue(20.0).index == 2


def test_discover_sidecar_subtitles(tmp_path: Path) -> None:
    video = tmp_path / "In.ewiger.Schuld.S01E01.German.AC3.DL.1080p.Web.x265-FuN.mkv"
    de_sub = tmp_path / "In.ewiger.Schuld.S01E01.German.AC3.DL.1080p.Web.x265-FuN.v3turbo.de.srt"
    en_sub = tmp_path / "In.ewiger.Schuld.S01E01.German.AC3.DL.1080p.Web.x265-FuN.v3turbo.en.srt"
    other = tmp_path / "In.ewiger.Schuld.S01E02.de.srt"

    video.touch()
    de_sub.touch()
    en_sub.touch()
    other.touch()

    primary, secondary = discover_sidecar_subtitles(video)
    assert primary == de_sub
    assert secondary == en_sub


def test_real_season1_subtitles_parse_cleanly() -> None:
    if not (os.path.exists(REAL_DE_SRT) and os.path.exists(REAL_EN_SRT)):
        pytest.skip("Season 1 sample subtitles not present")
    try:
        de_cues = load_subtitles(REAL_DE_SRT, tokenize=True)
        en_cues = load_subtitles(REAL_EN_SRT, tokenize=False)
    except PermissionError:
        pytest.skip("Season 1 sample subtitles not readable in sandbox")
    assert len(de_cues) > 100
    assert len(en_cues) > 100

    track = SubtitleTrack(de_cues)
    cue = track.get_cue_at(165.5)  # ~00:02:45.5 -> "Nein, ich trage ein Faschings-Kostüm."
    assert cue is not None
    assert "Faschings-Kostüm" in cue.text
