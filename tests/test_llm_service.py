"""Unit tests for LLMService prompt building, JSON parsing, and mocked provider requests."""

from __future__ import annotations

import json

import httpx
import pytest

from app.services.llm_service import (
    LLMConfig,
    build_lookup_prompt,
    parse_llm_json,
    query_llm,
)


def test_build_lookup_prompt_includes_context() -> None:
    system, user = build_lookup_prompt(
        "Kostüm",
        "Nein, ich trage ein Faschings-Kostüm.",
        "No, I'm wearing a carnival costume.",
    )
    assert "JSON" in system
    assert "Kostüm" in user
    assert "Faschings-Kostüm" in user
    assert "carnival costume" in user


def test_parse_llm_json_handles_fences_and_normalizes_gender() -> None:
    raw = """```json
    {
      "lemma": "das Kostüm",
      "part_of_speech": "noun",
      "gender": "Neuter",
      "contextual_meaning": "costume",
      "grammar_note": "Compound noun used as direct object.",
      "compound_breakdown": "Faschings + Kostüm"
    }
    ```"""
    result = parse_llm_json(raw, word="Kostüm")
    assert result.word == "Kostüm"
    assert result.lemma == "das Kostüm"
    assert result.gender == "neuter"
    assert result.contextual_meaning == "costume"
    assert result.compound_breakdown == "Faschings + Kostüm"
    assert result.from_cache is False


def test_query_llm_gemini_mocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "generateContent" in str(request.url)
        assert request.url.params.get("key") == "test-key"
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "lemma": "der Tisch",
                                            "part_of_speech": "noun",
                                            "gender": "masculine",
                                            "contextual_meaning": "table",
                                            "grammar_note": "Dative singular here.",
                                            "compound_breakdown": None,
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig(provider="gemini", model="gemini-2.5-flash", api_key="test-key")
    res = query_llm(cfg, "Tisch", "Auf dem Tisch.", client=client)
    assert res.lemma == "der Tisch"
    assert res.gender == "masculine"
    assert res.contextual_meaning == "table"


def test_query_llm_openai_mocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/chat/completions")
        assert request.headers.get("Authorization") == "Bearer sk-test"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "lemma": "tragen",
                                    "part_of_speech": "verb",
                                    "gender": None,
                                    "contextual_meaning": "to wear",
                                    "grammar_note": "1st person singular present.",
                                    "compound_breakdown": None,
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig(provider="openai", model="gpt-4o-mini", api_key="sk-test")
    res = query_llm(cfg, "trage", "Ich trage ein Kostüm.", client=client)
    assert res.lemma == "tragen"
    assert res.gender is None
    assert res.contextual_meaning == "to wear"


def test_query_llm_ollama_mocked_no_key_required() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/api/chat")
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "lemma": "die Krankenversicherung",
                            "part_of_speech": "noun",
                            "gender": "feminine",
                            "contextual_meaning": "health insurance",
                            "grammar_note": "",
                            "compound_breakdown": "Kranken + Versicherung",
                        }
                    )
                }
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig(provider="ollama", model="llama3.2", api_key="")
    res = query_llm(cfg, "Krankenversicherung", "Meine Krankenversicherung.", client=client)
    assert res.lemma == "die Krankenversicherung"
    assert res.gender == "feminine"
    assert res.compound_breakdown == "Kranken + Versicherung"


def test_query_llm_missing_api_key_raises() -> None:
    cfg = LLMConfig(provider="gemini", api_key="")
    with pytest.raises(ValueError, match="Gemini API key"):
        query_llm(cfg, "Haus", "Das Haus.")

    cfg_openai = LLMConfig(provider="openai", api_key="")
    with pytest.raises(ValueError, match="OpenAI API key"):
        query_llm(cfg_openai, "Haus", "Das Haus.")


def test_default_llm_config_is_local_ollama_qwen25_3b(tmp_path) -> None:
    from app.services.db_service import DBService
    from app.services.llm_service import load_llm_config

    db = DBService(tmp_path / "defaults.db")
    try:
        cfg = load_llm_config(db)
        assert cfg.provider == "ollama"
        assert cfg.model == "qwen2.5:3b"
        assert cfg.base_url == "http://127.0.0.1:11434"
        assert cfg.api_key == ""
    finally:
        db.close()


def test_ollama_404_gives_pull_hint() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model 'qwen2.5:3b' not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMConfig()
    with pytest.raises(RuntimeError, match="ollama pull qwen2.5:3b"):
        query_llm(cfg, "Haus", "Das Haus.", client=client)


def test_noun_article_and_gender_consistency() -> None:
    prepended = parse_llm_json(
        json.dumps(
            {
                "lemma": "Kostüm",
                "part_of_speech": "noun",
                "gender": "neuter",
                "contextual_meaning": "costume",
                "grammar_note": "",
            }
        ),
        word="Kostüm",
    )
    assert prepended.lemma == "das Kostüm"
    assert prepended.gender == "neuter"

    inferred = parse_llm_json(
        json.dumps(
            {
                "lemma": "die Katze",
                "part_of_speech": "noun",
                "gender": None,
                "contextual_meaning": "cat",
                "grammar_note": "",
            }
        ),
        word="Katze",
    )
    assert inferred.lemma == "die Katze"
    assert inferred.gender == "feminine"

    synced = parse_llm_json(
        json.dumps(
            {
                "lemma": "der Tisch",
                "part_of_speech": "noun",
                "gender": "neuter",  # contradicts explicit 'der'
                "plural": "die Tische",
                "contextual_meaning": "table",
                "grammar_note": "",
            }
        ),
        word="Tisch",
    )
    assert synced.lemma == "der Tisch"
    assert synced.gender == "masculine"
    assert synced.plural == "die Tische"


def test_verb_regular_and_irregular_forms_parsing() -> None:
    irregular = parse_llm_json(
        json.dumps(
            {
                "lemma": "tragen",
                "part_of_speech": "verb",
                "gender": None,
                "verb_type": "strong (irregular)",
                "irregular_forms": "trägt · trug · hat getragen",
                "contextual_meaning": "to wear",
                "grammar_note": "",
            }
        ),
        word="trage",
    )
    assert irregular.verb_type == "irregular"
    assert irregular.irregular_forms == "trägt · trug · hat getragen"

    regular = parse_llm_json(
        json.dumps(
            {
                "lemma": "versuchen",
                "part_of_speech": "verb",
                "gender": None,
                "verb_type": "regular",
                "irregular_forms": "should be ignored",
                "contextual_meaning": "to try",
                "grammar_note": "",
            }
        ),
        word="versucht",
    )
    assert regular.verb_type == "regular"
    assert regular.irregular_forms is None


def test_warmup_ollama_sends_generate_and_handles_errors() -> None:
    from app.services.llm_service import warmup_ollama

    captured: list[dict] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/api/generate")
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"done": True})

    ok_client = httpx.Client(transport=httpx.MockTransport(ok_handler))
    assert warmup_ollama(LLMConfig(), client=ok_client) is True
    assert captured == [
        {
            "model": "qwen2.5:3b",
            "prompt": "",
            "keep_alive": "15m",
            "stream": False,
        }
    ]

    # Non-ollama provider skips HTTP completely
    non_ollama_called = [False]

    def fail_if_called(_request: httpx.Request) -> httpx.Response:
        non_ollama_called[0] = True
        return httpx.Response(500)

    gemini_client = httpx.Client(transport=httpx.MockTransport(fail_if_called))
    assert warmup_ollama(LLMConfig(provider="gemini", api_key="k"), client=gemini_client) is False
    assert non_ollama_called[0] is False

    # ConnectError degrades gracefully (returns False, no exception)
    def offline_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    offline_client = httpx.Client(transport=httpx.MockTransport(offline_handler))
    assert warmup_ollama(LLMConfig(), client=offline_client) is False


def test_ollama_timeout_allows_slow_hdd_cold_load() -> None:
    from app.services.llm_service import OLLAMA_HTTP_TIMEOUT

    assert OLLAMA_HTTP_TIMEOUT.connect == 10.0
    assert OLLAMA_HTTP_TIMEOUT.read == 300.0


def test_multi_word_phrase_prompt_and_guard() -> None:
    system, user = build_lookup_prompt(
        "auf jeden Fall",
        "Das gilt auf jeden Fall!",
        "That applies definitely!",
    )
    assert "ENTIRE German phrase" in system
    assert "ENTIRE German phrase" in user

    # If a small model collapses the lemma to only the first word, keep the full phrase.
    parsed = parse_llm_json(
        json.dumps(
            {
                "lemma": "auf",
                "part_of_speech": "preposition",
                "gender": None,
                "contextual_meaning": "definitely / in any case",
                "grammar_note": "Fixed accusative phrase.",
            }
        ),
        word="auf jeden Fall",
    )
    assert parsed.lemma == "auf jeden Fall"
    assert parsed.part_of_speech == "phrase"
    assert parsed.contextual_meaning == "definitely / in any case"
    assert parsed.verb_type is None
    assert parsed.irregular_forms is None
