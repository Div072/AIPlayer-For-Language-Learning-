"""Unit tests for deterministic German irregular verb lookup and enrichment."""

from __future__ import annotations

from app.models.subtitle import LookupResult
from app.services.verb_service import (
    enrich_verb_result,
    get_all_irregular_verbs,
    lookup_irregular_verb,
)


def test_dataset_loaded_cleanly() -> None:
    verbs = get_all_irregular_verbs()
    assert len(verbs) >= 190
    for verb in verbs:
        assert "*" not in verb.infinitive
        assert "*" not in verb.present_3sg
        assert "*" not in verb.praeteritum
        assert "*" not in verb.perfekt
        assert verb.level in {"A1", "A2", "B1", "B2", "C1", "C2"}


def test_base_infinitive_lookup() -> None:
    tragen = lookup_irregular_verb("tragen")
    assert tragen is not None
    assert tragen.infinitive == "tragen"
    assert tragen.forms_display == "trägt · trug · hat getragen"


def test_inflected_praeteritum_and_participle_lookup() -> None:
    gingen = lookup_irregular_verb("gingen")
    assert gingen is not None
    assert gingen.infinitive == "gehen"
    assert gingen.forms_display == "geht · ging · ist gegangen"

    geblieben = lookup_irregular_verb("geblieben")
    assert geblieben is not None
    assert geblieben.infinitive == "bleiben"
    assert geblieben.forms_display == "bleibt · blieb · ist geblieben"


def test_inseparable_prefix_synthesis() -> None:
    zerbrechen = lookup_irregular_verb("zerbrechen")
    assert zerbrechen is not None
    assert zerbrechen.infinitive == "zerbrechen"
    assert zerbrechen.forms_display == "zerbricht · zerbrach · hat/ist zerbrochen"


def test_separable_prefix_synthesis() -> None:
    zurueckkommen = lookup_irregular_verb("zurückkommen")
    assert zurueckkommen is not None
    assert zurueckkommen.infinitive == "zurückkommen"
    assert zurueckkommen.forms_display == "kommt zurück · kam zurück · ist zurückgekommen"


def test_enrich_verb_result_overrides_hallucinated_llm_output() -> None:
    bad_llm = LookupResult(
        word="gingen",
        lemma="gingen",
        part_of_speech="verb",
        gender=None,
        contextual_meaning="went",
        grammar_note="3rd person plural past tense.",
        verb_type="regular",
        irregular_forms="ging · gingen · gingen",
    )
    fixed = enrich_verb_result(bad_llm)
    assert fixed.lemma == "gehen"
    assert fixed.verb_type == "irregular"
    assert fixed.irregular_forms == "geht · ging · ist gegangen"


def test_enrich_verb_result_leaves_non_verbs_untouched() -> None:
    adverb = LookupResult(
        word="unterwegs",
        lemma="unterwegs",
        part_of_speech="adverb",
        gender=None,
        contextual_meaning="on the way",
        grammar_note="",
    )
    res = enrich_verb_result(adverb)
    assert res.lemma == "unterwegs"
    assert res.verb_type is None
    assert res.irregular_forms is None


def test_enrich_verb_result_defaults_unknown_verb_to_regular() -> None:
    reg = LookupResult(
        word="machte",
        lemma="machen",
        part_of_speech="verb",
        gender=None,
        contextual_meaning="made",
        grammar_note="",
        verb_type=None,
        irregular_forms=None,
    )
    res = enrich_verb_result(reg)
    assert res.verb_type == "regular"
    assert res.irregular_forms is None
