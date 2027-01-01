"""Dataclasses for subtitle cues, clickable word tokens, and embedded tracks."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Token:
    """A single token (word or punctuation/whitespace span) in a subtitle line."""

    text: str
    is_word: bool
    clean_word: str


@dataclass
class SubtitleCue:
    """A parsed subtitle cue with timing and optional pre-tokenized German words."""

    index: int
    start_time: float
    end_time: float
    text: str
    tokens: list[Token] = field(default_factory=list)


@dataclass(frozen=True)
class EmbeddedSubtitleTrack:
    """Metadata describing an embedded subtitle stream inside a container (e.g. MKV)."""

    stream_index: int
    codec_name: str
    language: str
    title: str
    is_text: bool
