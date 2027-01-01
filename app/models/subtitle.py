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


VALID_VOCAB_STATUSES = ("new", "learning", "known")
VALID_GENDERS = ("masculine", "feminine", "neuter")
_GENDER_TO_ARTICLE = {
    "masculine": "der",
    "feminine": "die",
    "neuter": "das",
}
_ARTICLE_TO_GENDER = {
    "der": "masculine",
    "die": "feminine",
    "das": "neuter",
}


@dataclass
class LookupResult:
    """Structured contextual AI breakdown for a clicked German word."""

    word: str
    lemma: str
    part_of_speech: str
    gender: str | None
    contextual_meaning: str
    grammar_note: str
    compound_breakdown: str | None = None
    plural: str | None = None
    verb_type: str | None = None
    irregular_forms: str | None = None
    from_cache: bool = False

    def to_dict(self) -> dict:
        return {
            "word": self.word,
            "lemma": self.lemma,
            "part_of_speech": self.part_of_speech,
            "gender": self.gender,
            "contextual_meaning": self.contextual_meaning,
            "grammar_note": self.grammar_note,
            "compound_breakdown": self.compound_breakdown,
            "plural": self.plural,
            "verb_type": self.verb_type,
            "irregular_forms": self.irregular_forms,
        }

    @classmethod
    def from_dict(cls, data: dict, word: str = "", from_cache: bool = False) -> LookupResult:
        raw_gender = data.get("gender")
        gender: str | None = None
        if isinstance(raw_gender, str):
            norm = raw_gender.strip().lower()
            if norm in VALID_GENDERS:
                gender = norm

        raw_breakdown = data.get("compound_breakdown")
        breakdown: str | None = None
        if isinstance(raw_breakdown, str) and raw_breakdown.strip():
            breakdown = raw_breakdown.strip()

        raw_verb_type = data.get("verb_type")
        verb_type: str | None = None
        if isinstance(raw_verb_type, str):
            vnorm = raw_verb_type.strip().lower()
            if any(tok in vnorm for tok in ("irreg", "strong", "stark")):
                verb_type = "irregular"
            elif any(tok in vnorm for tok in ("reg", "weak", "schwach")):
                verb_type = "regular"

        raw_forms = data.get("irregular_forms")
        irregular_forms: str | None = None
        if verb_type != "regular" and isinstance(raw_forms, str) and raw_forms.strip():
            irregular_forms = raw_forms.strip()

        resolved_word = str(word or data.get("word") or "").strip()
        lemma = str(data.get("lemma") or resolved_word).strip()
        pos = str(data.get("part_of_speech") or "").strip()
        meaning = str(data.get("contextual_meaning") or "").strip()
        note = str(data.get("grammar_note") or "").strip()

        # Keep noun articles (der/die/das) and gender consistent
        if "noun" in pos.lower() and lemma:
            parts = lemma.split(None, 1)
            first_lower = parts[0].lower() if parts else ""
            if len(parts) == 2 and first_lower in _ARTICLE_TO_GENDER:
                gender = _ARTICLE_TO_GENDER[first_lower]
            elif gender in _GENDER_TO_ARTICLE:
                lemma = f"{_GENDER_TO_ARTICLE[gender]} {lemma}"

        raw_plural = data.get("plural")
        plural: str | None = None
        if "noun" in pos.lower() and isinstance(raw_plural, str) and raw_plural.strip():
            plural = raw_plural.strip()

        return cls(
            word=resolved_word,
            lemma=lemma,
            part_of_speech=pos,
            gender=gender,
            contextual_meaning=meaning,
            grammar_note=note,
            compound_breakdown=breakdown,
            plural=plural,
            verb_type=verb_type,
            irregular_forms=irregular_forms,
            from_cache=from_cache,
        )


@dataclass
class VocabEntry:
    """Saved vocabulary tracking record."""

    lemma: str
    part_of_speech: str | None
    gender: str | None
    status: str
    times_seen: int = 1
