"""Deterministic German irregular/strong verb lookup and enrichment service."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.models.subtitle import LookupResult

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "irregular_verbs.json"

_INSEPARABLE_PREFIXES = ("miss", "emp", "ent", "ver", "zer", "be", "er", "ge")
_SEPARABLE_PREFIXES = (
    "zusammen",
    "zurück",
    "weiter",
    "statt",
    "nach",
    "fest",
    "über",
    "auf",
    "aus",
    "bei",
    "ein",
    "her",
    "hin",
    "los",
    "mit",
    "vor",
    "weg",
    "ab",
    "an",
    "zu",
)
# Order longest prefix first so e.g. "zurück" matches before "zu".
_INSEPARABLE_PREFIXES = tuple(sorted(_INSEPARABLE_PREFIXES, key=len, reverse=True))
_SEPARABLE_PREFIXES = tuple(sorted(_SEPARABLE_PREFIXES, key=len, reverse=True))


@dataclass(frozen=True)
class IrregularVerb:
    """Canonical forms for a German irregular/strong verb."""

    infinitive: str
    present_3sg: str
    praeteritum: str
    perfekt: str
    level: str

    @property
    def forms_display(self) -> str:
        return f"{self.present_3sg} · {self.praeteritum} · {self.perfekt}"


def _praeteritum_variants(pret: str) -> set[str]:
    low = pret.strip().lower()
    if not low or " " in low:
        return set()
    forms = {low}
    if low.endswith("e"):
        forms.update({f"{low}st", f"{low}n", f"{low}t"})
    else:
        forms.update({f"{low}st", f"{low}en", f"{low}t"})
        if low.endswith(("d", "t", "s", "ß", "z")):
            forms.update({f"{low}est", f"{low}et"})
    return forms


@lru_cache(maxsize=1)
def _load_verb_indexes() -> tuple[dict[str, IrregularVerb], dict[str, IrregularVerb], tuple[IrregularVerb, ...]]:
    raw = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    all_verbs: list[IrregularVerb] = []
    by_infinitive: dict[str, IrregularVerb] = {}
    by_form: dict[str, IrregularVerb] = {}

    for item in raw:
        verb = IrregularVerb(
            infinitive=str(item["infinitive"]),
            present_3sg=str(item["present_3sg"]),
            praeteritum=str(item["praeteritum"]),
            perfekt=str(item["perfekt"]),
            level=str(item["level"]),
        )
        all_verbs.append(verb)
        inf_low = verb.infinitive.lower()
        by_infinitive[inf_low] = verb

        pres_low = verb.present_3sg.strip().lower()
        if pres_low and " " not in pres_low and pres_low not in by_form:
            by_form[pres_low] = verb

        for pform in _praeteritum_variants(verb.praeteritum):
            if pform not in by_form:
                by_form[pform] = verb

        perf_parts = verb.perfekt.strip().split()
        if len(perf_parts) >= 2:
            participle = perf_parts[-1].lower()
            if participle not in by_form:
                by_form[participle] = verb

    return by_infinitive, by_form, tuple(all_verbs)


def get_all_irregular_verbs() -> tuple[IrregularVerb, ...]:
    """Return all loaded irregular verbs."""
    return _load_verb_indexes()[2]


def _synthesize_inseparable(prefix: str, base: IrregularVerb) -> IrregularVerb | None:
    if " " in base.present_3sg or " " in base.praeteritum:
        return None
    perf_parts = base.perfekt.split(None, 1)
    if len(perf_parts) != 2:
        return None
    aux, part = perf_parts
    new_part = f"{prefix}{part[2:]}" if part.lower().startswith("ge") else f"{prefix}{part}"
    return IrregularVerb(
        infinitive=f"{prefix}{base.infinitive}",
        present_3sg=f"{prefix}{base.present_3sg}",
        praeteritum=f"{prefix}{base.praeteritum}",
        perfekt=f"{aux} {new_part}",
        level=base.level,
    )


def _synthesize_separable(prefix: str, base: IrregularVerb) -> IrregularVerb | None:
    if " " in base.present_3sg or " " in base.praeteritum:
        return None
    perf_parts = base.perfekt.split(None, 1)
    if len(perf_parts) != 2:
        return None
    aux, part = perf_parts
    return IrregularVerb(
        infinitive=f"{prefix}{base.infinitive}",
        present_3sg=f"{base.present_3sg} {prefix}",
        praeteritum=f"{base.praeteritum} {prefix}",
        perfekt=f"{aux} {prefix}{part}",
        level=base.level,
    )


def lookup_irregular_verb(word_or_lemma: str) -> IrregularVerb | None:
    """Look up an irregular verb by infinitive, inflected form, or prefixed form."""
    key = word_or_lemma.strip().lower()
    if not key:
        return None

    by_inf, by_form, _ = _load_verb_indexes()

    # 1. Exact infinitive match
    if key in by_inf:
        return by_inf[key]

    # 2. Inflected form match (present 3sg, Präteritum, past participle)
    if key in by_form:
        return by_form[key]

    # 3. Synthesize inseparable prefixed verbs (e.g. zerbrechen, begreifen)
    for prefix in _INSEPARABLE_PREFIXES:
        if key.startswith(prefix) and len(key) > len(prefix) + 2:
            remainder = key[len(prefix) :]
            if remainder in by_inf:
                return _synthesize_inseparable(prefix, by_inf[remainder])

    # 4. Synthesize separable prefixed verbs (e.g. zurückkommen, abfahren)
    for prefix in _SEPARABLE_PREFIXES:
        if key.startswith(prefix) and len(key) > len(prefix) + 2:
            remainder = key[len(prefix) :]
            if remainder in by_inf:
                return _synthesize_separable(prefix, by_inf[remainder])

    return None


_VERB_POS_RE = re.compile(r"\bverb\b", flags=re.IGNORECASE)


def enrich_verb_result(result: LookupResult) -> LookupResult:
    """Deterministically verify/fill verb lemma, regularity, and principal parts."""
    if not _VERB_POS_RE.search(result.part_of_speech):
        return result

    matched = lookup_irregular_verb(result.lemma) or lookup_irregular_verb(result.word)
    if matched is not None:
        result.lemma = matched.infinitive
        result.verb_type = "irregular"
        result.irregular_forms = matched.forms_display
    elif result.verb_type is None:
        result.verb_type = "regular"
        result.irregular_forms = None

    return result
