"""Configurable LLM service for context-aware German word lookups."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

import httpx
from PySide6.QtCore import QThread, Signal

from app.models.subtitle import LookupResult
from app.services.db_service import DBService

DEFAULT_PROVIDER = "ollama"

DEFAULT_MODELS = {
    "ollama": "qwen2.5:3b",
    "gemini": "gemini-2.5-flash",
    "openai": "gpt-4o-mini",
}

DEFAULT_BASE_URLS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openai": "https://api.openai.com/v1",
    "ollama": "http://127.0.0.1:11434",
}

_ENV_API_KEYS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
}

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", flags=re.IGNORECASE | re.DOTALL)

_SYSTEM_PROMPT = """You are a concise German-to-English language tutor helping a learner watching German TV and movies.
Analyze ONLY the exact target German word (never another word in the sentence) in the context of the given sentence.
Respond with ONLY a valid JSON object (no markdown fences, no extra prose) containing exactly these keys:
- "lemma": string (dictionary base form of the target word; include the definite article for nouns, e.g. "der Tisch", "die Katze", "das Haus"; infinitive for verbs, e.g. "versuchen")
- "part_of_speech": string (e.g. "noun", "verb", "separable verb", "adjective", "modal particle", "pronoun")
- "gender": "masculine" | "feminine" | "neuter" | null (only for German nouns; null otherwise)
- "contextual_meaning": string (concise English meaning of the target word in this specific sentence)
- "grammar_note": string (brief 1-sentence note on tense, case, conjugation, separable prefix, idiom, or modal particle; empty string if none)
- "compound_breakdown": string | null (e.g. "Kranken + Versicherung" if the target word is a compound word; null otherwise)"""


@dataclass(frozen=True)
class LLMConfig:
    """Provider configuration for word lookups."""

    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODELS[DEFAULT_PROVIDER]
    api_key: str = ""
    base_url: str = DEFAULT_BASE_URLS[DEFAULT_PROVIDER]


def load_llm_config(db_service: DBService) -> LLMConfig:
    """Load LLM configuration from SQLite settings with environment variable fallbacks."""
    provider = (db_service.get_setting("llm_provider", DEFAULT_PROVIDER) or DEFAULT_PROVIDER).strip().lower()
    if provider not in DEFAULT_MODELS:
        provider = DEFAULT_PROVIDER

    model = (db_service.get_setting("llm_model", "") or "").strip() or DEFAULT_MODELS[provider]
    base_url = (db_service.get_setting("llm_base_url", "") or "").strip() or DEFAULT_BASE_URLS[provider]

    api_key = (db_service.get_setting("llm_api_key", "") or "").strip()
    if not api_key and provider in _ENV_API_KEYS:
        api_key = os.environ.get(_ENV_API_KEYS[provider], "").strip()

    return LLMConfig(
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url.rstrip("/"),
    )


def build_lookup_prompt(
    word: str,
    german_sentence: str,
    english_sentence: str = "",
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) for a contextual German word lookup."""
    target = word.strip()
    parts = [
        f'Analyze ONLY this German word: "{target}"',
        f'In German sentence: "{german_sentence.strip()}"',
    ]
    if english_sentence.strip():
        parts.append(f'English subtitle: "{english_sentence.strip()}"')
    parts.append(f'Return ONLY the JSON object describing "{target}".')
    return _SYSTEM_PROMPT, "\n".join(parts)


def parse_llm_json(raw_text: str, word: str) -> LookupResult:
    """Parse JSON (tolerating optional markdown fences) into a LookupResult."""
    cleaned = raw_text.strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"LLM did not return valid JSON: {raw_text[:200]}")
        data = json.loads(cleaned[start : end + 1])

    if not isinstance(data, dict):
        raise ValueError("LLM JSON response must be an object.")
    return LookupResult.from_dict(data, word=word, from_cache=False)


def _query_gemini(
    client: httpx.Client,
    config: LLMConfig,
    system_prompt: str,
    user_prompt: str,
) -> str:
    if not config.api_key:
        raise ValueError("Gemini API key is not configured. Open File → Settings to add your key.")
    url = f"{config.base_url}/models/{config.model}:generateContent"
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    response = client.post(
        url,
        params={"key": config.api_key},
        json=payload,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"Gemini API error ({response.status_code}): {response.text[:240]}")
    body = response.json()
    try:
        return body["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Unexpected Gemini response format: {exc}") from exc


def _query_openai(
    client: httpx.Client,
    config: LLMConfig,
    system_prompt: str,
    user_prompt: str,
) -> str:
    if not config.api_key:
        raise ValueError("OpenAI API key is not configured. Open File → Settings to add your key.")
    url = f"{config.base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {config.api_key}"}
    payload = {
        "model": config.model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    response = client.post(url, headers=headers, json=payload)
    if response.status_code >= 400:
        raise RuntimeError(f"OpenAI API error ({response.status_code}): {response.text[:240]}")
    body = response.json()
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"Unexpected OpenAI response format: {exc}") from exc


def _query_ollama(
    client: httpx.Client,
    config: LLMConfig,
    system_prompt: str,
    user_prompt: str,
) -> str:
    url = f"{config.base_url}/api/chat"
    payload = {
        "model": config.model,
        "stream": False,
        "format": "json",
        "keep_alive": "15m",
        "options": {
            "temperature": 0.2,
            "num_predict": 220,
        },
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    response = client.post(url, json=payload)
    if response.status_code == 404:
        raise RuntimeError(
            f"Local Ollama model '{config.model}' is not installed. Run: ollama pull {config.model}"
        )
    if response.status_code >= 400:
        raise RuntimeError(f"Ollama API error ({response.status_code}): {response.text[:240]}")
    body = response.json()
    try:
        return body["message"]["content"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(f"Unexpected Ollama response format: {exc}") from exc


def query_llm(
    config: LLMConfig,
    word: str,
    german_sentence: str,
    english_sentence: str = "",
    client: httpx.Client | None = None,
) -> LookupResult:
    """Execute a synchronous word lookup request against the configured LLM provider."""
    provider = config.provider.strip().lower()
    system_prompt, user_prompt = build_lookup_prompt(word, german_sentence, english_sentence)

    owns_client = client is None
    timeout_sec = 180.0 if provider == "ollama" else 30.0
    http_client = client if client is not None else httpx.Client(timeout=timeout_sec)
    try:
        if provider == "gemini":
            raw_text = _query_gemini(http_client, config, system_prompt, user_prompt)
        elif provider == "openai":
            raw_text = _query_openai(http_client, config, system_prompt, user_prompt)
        elif provider == "ollama":
            raw_text = _query_ollama(http_client, config, system_prompt, user_prompt)
        else:
            raise ValueError(f"Unsupported LLM provider: {config.provider!r}")
    except httpx.ConnectError as exc:
        if provider == "ollama":
            raise RuntimeError(
                f"Could not connect to local Ollama at {config.base_url}. "
                f"Start Ollama and run: ollama pull {config.model} (or switch provider in Settings)."
            ) from exc
        raise RuntimeError(f"Could not connect to {provider} endpoint ({config.base_url}).") from exc
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"Request to {provider} timed out.") from exc
    finally:
        if owns_client:
            http_client.close()

    return parse_llm_json(raw_text, word=word)


class LookupWorker(QThread):
    """Background QThread worker performing LLM lookups without blocking the Qt GUI."""

    result_ready = Signal(int, object)  # (request_id, LookupResult)
    error_occurred = Signal(int, str)  # (request_id, error_message)

    def __init__(
        self,
        request_id: int,
        config: LLMConfig,
        word: str,
        german_sentence: str,
        english_sentence: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.request_id = int(request_id)
        self.config = config
        self.word = word
        self.german_sentence = german_sentence
        self.english_sentence = english_sentence

    def run(self) -> None:
        try:
            result = query_llm(
                self.config,
                self.word,
                self.german_sentence,
                self.english_sentence,
            )
        except Exception as exc:
            self.error_occurred.emit(self.request_id, str(exc))
            return
        self.result_ready.emit(self.request_id, result)
