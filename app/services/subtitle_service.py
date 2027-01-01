"""Subtitle parsing (.srt/.vtt), German tokenization, binary-search lookup, and sidecar discovery."""

from __future__ import annotations

import re
from bisect import bisect_right
from pathlib import Path

from app.config import SUPPORTED_SUBTITLE_EXTENSIONS
from app.models.subtitle import SubtitleCue, Token

_TIMESTAMP_RE = re.compile(
    r"^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*$"
)
_TIMING_LINE_RE = re.compile(
    r"^\s*((?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{1,2}:\d{2}[.,]\d{1,3})(?:\s.*)?$"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ASS_TAG_RE = re.compile(r"\{\\[^}]*\}")
_GERMAN_WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüß]+(?:[-'][A-Za-zÄÖÜäöüß]+)*")

_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
_GERMAN_LANG_TAGS = {"de", "deu", "ger", "german", "deutsch"}
_ENGLISH_LANG_TAGS = {"en", "eng", "english"}


def parse_timestamp(ts: str) -> float:
    """Parse SRT/VTT timestamp (HH:MM:SS,mmm, HH:MM:SS.mmm, or MM:SS.mmm) into seconds."""
    match = _TIMESTAMP_RE.match(ts)
    if not match:
        raise ValueError(f"Invalid subtitle timestamp: {ts!r}")
    hours_str, mins_str, secs_str, ms_str = match.groups()
    hours = int(hours_str) if hours_str else 0
    mins = int(mins_str)
    secs = int(secs_str)
    millis = int(ms_str.ljust(3, "0")[:3])
    return hours * 3600.0 + mins * 60.0 + secs + millis / 1000.0


def strip_subtitle_tags(text: str) -> str:
    """Remove HTML and ASS override tags and normalize line endings/whitespace."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _ASS_TAG_RE.sub("", cleaned)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    lines = [line.strip() for line in cleaned.split("\n")]
    return "\n".join(line for line in lines if line)


def tokenize_german(text: str) -> list[Token]:
    """Split text into clickable German word tokens while preserving punctuation and spaces."""
    tokens: list[Token] = []
    pos = 0
    for match in _GERMAN_WORD_RE.finditer(text):
        start, end = match.span()
        if start > pos:
            tokens.append(Token(text=text[pos:start], is_word=False, clean_word=""))
        word = match.group(0)
        tokens.append(Token(text=word, is_word=True, clean_word=word))
        pos = end
    if pos < len(text):
        tokens.append(Token(text=text[pos:], is_word=False, clean_word=""))
    return tokens


def _parse_blocks(content: str, tokenize: bool = False, skip_vtt_header: bool = False) -> list[SubtitleCue]:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n\s*\n", normalized.strip())
    cues: list[SubtitleCue] = []

    for block in blocks:
        lines = [line for line in block.split("\n") if line.strip() != ""]
        if not lines:
            continue

        if skip_vtt_header:
            first = lines[0].strip()
            if first.startswith("WEBVTT") or first.startswith("NOTE") or first.startswith("STYLE") or first.startswith("REGION"):
                continue

        timing_idx = -1
        timing_match = None
        for idx, line in enumerate(lines[:3]):
            m = _TIMING_LINE_RE.match(line)
            if m:
                timing_idx = idx
                timing_match = m
                break
        if timing_match is None:
            continue

        start = parse_timestamp(timing_match.group(1))
        end = parse_timestamp(timing_match.group(2))
        if end < start:
            end = start

        raw_text = "\n".join(lines[timing_idx + 1 :])
        text = strip_subtitle_tags(raw_text)
        if not text:
            continue

        tokens = tokenize_german(text) if tokenize else []
        cues.append(SubtitleCue(index=0, start_time=start, end_time=end, text=text, tokens=tokens))

    cues.sort(key=lambda c: (c.start_time, c.end_time))
    for i, cue in enumerate(cues):
        cue.index = i
    return cues


def parse_srt(content: str, tokenize: bool = False) -> list[SubtitleCue]:
    """Parse SRT subtitle text into sorted SubtitleCue objects."""
    return _parse_blocks(content, tokenize=tokenize, skip_vtt_header=False)


def parse_vtt(content: str, tokenize: bool = False) -> list[SubtitleCue]:
    """Parse WebVTT subtitle text into sorted SubtitleCue objects."""
    return _parse_blocks(content, tokenize=tokenize, skip_vtt_header=True)


def _read_subtitle_file(file_path: Path) -> str:
    data = file_path.read_bytes()
    for encoding in _ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def load_subtitles(file_path: str | Path, tokenize: bool = False) -> list[SubtitleCue]:
    """Load an .srt or .vtt subtitle file using fallback encodings."""
    path = Path(file_path)
    content = _read_subtitle_file(path)
    if path.suffix.lower() == ".vtt" or content.lstrip("\ufeff").startswith("WEBVTT"):
        return parse_vtt(content, tokenize=tokenize)
    return parse_srt(content, tokenize=tokenize)


class SubtitleTrack:
    """Sorted subtitle cue collection with bisect binary-search lookup."""

    def __init__(self, cues: list[SubtitleCue] | None = None) -> None:
        self.cues: list[SubtitleCue] = list(cues) if cues else []
        self._start_times: list[float] = [c.start_time for c in self.cues]

    def __len__(self) -> int:
        return len(self.cues)

    def __bool__(self) -> bool:
        return bool(self.cues)

    def get_cue_index_at(self, time_sec: float) -> int | None:
        """Return the index of the latest-starting active cue at time_sec, or None."""
        if not self.cues:
            return None
        pos = bisect_right(self._start_times, time_sec) - 1
        while pos >= 0:
            cue = self.cues[pos]
            if cue.start_time <= time_sec <= cue.end_time:
                return pos
            # Stop searching too far behind once start times are well past typical cue length
            if time_sec - cue.start_time > 60.0:
                break
            pos -= 1
        return None

    def get_cue_at(self, time_sec: float) -> SubtitleCue | None:
        idx = self.get_cue_index_at(time_sec)
        return self.cues[idx] if idx is not None else None

    def get_previous_cue(self, time_sec: float) -> SubtitleCue | None:
        """If inside cue i, return cue max(0, i-1); if in a gap after cue i, return cue i."""
        if not self.cues:
            return None
        active_idx = self.get_cue_index_at(time_sec)
        if active_idx is not None:
            return self.cues[max(0, active_idx - 1)]
        insert_idx = bisect_right(self._start_times, time_sec) - 1
        return self.cues[max(0, insert_idx)]

    def get_current_or_previous_cue(self, time_sec: float) -> SubtitleCue | None:
        """Return the active cue, or the most recent cue starting at/before time_sec (else cue 0)."""
        if not self.cues:
            return None
        active_idx = self.get_cue_index_at(time_sec)
        if active_idx is not None:
            return self.cues[active_idx]
        insert_idx = bisect_right(self._start_times, time_sec) - 1
        return self.cues[max(0, insert_idx)]

    def get_next_cue(self, time_sec: float) -> SubtitleCue | None:
        """Return the next cue after the active cue (or first cue starting after time_sec)."""
        if not self.cues:
            return None
        active_idx = self.get_cue_index_at(time_sec)
        if active_idx is not None:
            active_start = self.cues[active_idx].start_time
            for idx in range(active_idx + 1, len(self.cues)):
                if self.cues[idx].start_time > active_start:
                    return self.cues[idx]
            return self.cues[-1]
        insert_idx = bisect_right(self._start_times, time_sec)
        if insert_idx < len(self.cues):
            return self.cues[insert_idx]
        return self.cues[-1]


def discover_sidecar_subtitles(video_path: str | Path) -> tuple[Path | None, Path | None]:
    """Find matching sidecar German (primary) and English (secondary) subtitle files."""
    video = Path(video_path)
    parent = video.parent
    if not parent.is_dir():
        return None, None

    stem_lower = video.stem.lower()
    primary: Path | None = None
    secondary: Path | None = None

    candidates = sorted(
        (
            entry
            for entry in parent.iterdir()
            if entry.is_file() and entry.suffix.lower() in SUPPORTED_SUBTITLE_EXTENSIONS
        ),
        key=lambda p: p.name.lower(),
    )

    for entry in candidates:
        entry_stem_lower = entry.stem.lower()
        if not entry_stem_lower.startswith(stem_lower):
            continue
        remainder = entry_stem_lower[len(stem_lower) :]
        if remainder and remainder[0] not in "._- ":
            continue
        tags = {part for part in re.split(r"[._\-\s]+", remainder) if part}
        if primary is None and (tags & _GERMAN_LANG_TAGS):
            primary = entry
        elif secondary is None and (tags & _ENGLISH_LANG_TAGS):
            secondary = entry

    return primary, secondary
