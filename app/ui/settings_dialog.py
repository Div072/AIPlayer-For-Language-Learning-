"""Settings dialog for configuring LLM provider, API key, endpoint, and highlighting."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from app.config import WHISPER_MODELS_DIR
from app.services.anki_service import (
    DEFAULT_ANKI_BACK_FIELD,
    DEFAULT_ANKI_DECK,
    DEFAULT_ANKI_FRONT_FIELD,
    DEFAULT_ANKI_NOTE_TYPE,
    DEFAULT_ANKI_URL,
)
from app.services.db_service import DBService
from app.services.llm_service import DEFAULT_BASE_URLS, DEFAULT_MODELS, DEFAULT_PROVIDER
from app.services.whisper_service import DEFAULT_WHISPER_MODEL, WHISPER_MODELS

_PROVIDER_OPTIONS = (
    ("ollama", "Ollama (Local)"),
    ("gemini", "Gemini (Google)"),
    ("openai", "OpenAI"),
)


class SettingsDialog(QDialog):
    """Persists LLM lookup and vocabulary highlighting settings in SQLite."""

    def __init__(self, db_service: DBService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db_service = db_service
        self.setWindowTitle("Settings")
        self.setMinimumWidth(440)
        self._last_provider = DEFAULT_PROVIDER

        self._build_ui()
        self._load_values()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)

        self.provider_combo = QComboBox(self)
        for key, label in _PROVIDER_OPTIONS:
            self.provider_combo.addItem(label, key)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        form.addRow("LLM Provider:", self.provider_combo)

        self.model_edit = QLineEdit(self)
        form.addRow("Model:", self.model_edit)

        key_row = QHBoxLayout()
        self.api_key_edit = QLineEdit(self)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("Required for Gemini / OpenAI (or set env var)")
        key_row.addWidget(self.api_key_edit, stretch=1)

        self.show_key_cb = QCheckBox("Show", self)
        self.show_key_cb.toggled.connect(
            lambda checked: self.api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        key_row.addWidget(self.show_key_cb)
        form.addRow("API Key:", key_row)

        self.base_url_edit = QLineEdit(self)
        form.addRow("Base URL:", self.base_url_edit)

        layout.addLayout(form)

        self.api_hint = QLabel(
            "Default local model: qwen2.5:3b (~1.9 GB, laptop-friendly). Install via: ollama pull qwen2.5:3b"
        )
        self.api_hint.setStyleSheet("color: #8b949e; font-size: 11px;")
        layout.addWidget(self.api_hint)

        self.gender_highlight_cb = QCheckBox(
            "Highlight German nouns by gender (der = blue, die = red, das = green)",
            self,
        )
        layout.addWidget(self.gender_highlight_cb)

        self.auto_resume_cb = QCheckBox(
            "Resume playback automatically when closing lookup popup",
            self,
        )
        layout.addWidget(self.auto_resume_cb)

        # AnkiConnect settings
        anki_form = QFormLayout()
        anki_form.setSpacing(6)
        self.anki_url_edit = QLineEdit(self)
        self.anki_url_edit.setPlaceholderText(DEFAULT_ANKI_URL)
        anki_form.addRow("AnkiConnect URL:", self.anki_url_edit)

        self.anki_deck_edit = QLineEdit(self)
        self.anki_deck_edit.setPlaceholderText(DEFAULT_ANKI_DECK)
        anki_form.addRow("Anki Deck:", self.anki_deck_edit)

        self.anki_note_type_edit = QLineEdit(self)
        self.anki_note_type_edit.setPlaceholderText(DEFAULT_ANKI_NOTE_TYPE)
        anki_form.addRow("Anki Note Type:", self.anki_note_type_edit)

        self.anki_front_edit = QLineEdit(self)
        self.anki_front_edit.setPlaceholderText(DEFAULT_ANKI_FRONT_FIELD)
        anki_form.addRow("Front Field:", self.anki_front_edit)

        self.anki_back_edit = QLineEdit(self)
        self.anki_back_edit.setPlaceholderText(DEFAULT_ANKI_BACK_FIELD)
        anki_form.addRow("Back Field:", self.anki_back_edit)

        self.whisper_model_combo = QComboBox(self)
        for model_name in WHISPER_MODELS:
            self.whisper_model_combo.addItem(model_name, model_name)
        anki_form.addRow("Whisper Model:", self.whisper_model_combo)
        layout.addLayout(anki_form)

        whisper_hint = QLabel(f"Whisper models are stored locally in: {WHISPER_MODELS_DIR}")
        whisper_hint.setStyleSheet("color: #8b949e; font-size: 11px;")
        whisper_hint.setWordWrap(True)
        layout.addWidget(whisper_hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _current_provider(self) -> str:
        return str(self.provider_combo.currentData() or "gemini")

    def _load_values(self) -> None:
        provider = (self.db_service.get_setting("llm_provider", DEFAULT_PROVIDER) or DEFAULT_PROVIDER).strip().lower()
        if provider not in DEFAULT_MODELS:
            provider = DEFAULT_PROVIDER
        self._last_provider = provider

        idx = self.provider_combo.findData(provider)
        self.provider_combo.blockSignals(True)
        self.provider_combo.setCurrentIndex(max(0, idx))
        self.provider_combo.blockSignals(False)

        self.model_edit.setText(self.db_service.get_setting("llm_model", "") or DEFAULT_MODELS[provider])
        self.api_key_edit.setText(self.db_service.get_setting("llm_api_key", "") or "")
        self.base_url_edit.setText(self.db_service.get_setting("llm_base_url", "") or "")
        self._update_provider_placeholders(provider)

        gender_flag = (self.db_service.get_setting("gender_highlight_enabled", "0") or "0") == "1"
        self.gender_highlight_cb.setChecked(gender_flag)

        resume_flag = (self.db_service.get_setting("auto_resume_on_lookup_close", "0") or "0") == "1"
        self.auto_resume_cb.setChecked(resume_flag)

        self.anki_url_edit.setText(self.db_service.get_setting("anki_url", DEFAULT_ANKI_URL) or DEFAULT_ANKI_URL)
        self.anki_deck_edit.setText(self.db_service.get_setting("anki_deck", DEFAULT_ANKI_DECK) or DEFAULT_ANKI_DECK)
        self.anki_note_type_edit.setText(
            self.db_service.get_setting("anki_note_type", DEFAULT_ANKI_NOTE_TYPE) or DEFAULT_ANKI_NOTE_TYPE
        )
        self.anki_front_edit.setText(
            self.db_service.get_setting("anki_front_field", DEFAULT_ANKI_FRONT_FIELD) or DEFAULT_ANKI_FRONT_FIELD
        )
        self.anki_back_edit.setText(
            self.db_service.get_setting("anki_back_field", DEFAULT_ANKI_BACK_FIELD) or DEFAULT_ANKI_BACK_FIELD
        )
        w_model = self.db_service.get_setting("whisper_model", DEFAULT_WHISPER_MODEL) or DEFAULT_WHISPER_MODEL
        w_idx = self.whisper_model_combo.findData(w_model)
        self.whisper_model_combo.setCurrentIndex(max(0, w_idx))

    def _update_provider_placeholders(self, provider: str) -> None:
        self.model_edit.setPlaceholderText(DEFAULT_MODELS.get(provider, ""))
        self.base_url_edit.setPlaceholderText(DEFAULT_BASE_URLS.get(provider, ""))
        if provider == "ollama":
            self.api_key_edit.setPlaceholderText("Not required for local Ollama")
        elif provider == "gemini":
            self.api_key_edit.setPlaceholderText("Or set GEMINI_API_KEY env var")
        else:
            self.api_key_edit.setPlaceholderText("Or set OPENAI_API_KEY env var")

    def _on_provider_changed(self) -> None:
        new_provider = self._current_provider()
        old_default_model = DEFAULT_MODELS.get(self._last_provider, "")
        old_default_url = DEFAULT_BASE_URLS.get(self._last_provider, "")

        if not self.model_edit.text().strip() or self.model_edit.text().strip() == old_default_model:
            self.model_edit.setText(DEFAULT_MODELS.get(new_provider, ""))
        if self.base_url_edit.text().strip() == old_default_url:
            self.base_url_edit.setText("")

        self._update_provider_placeholders(new_provider)
        self._last_provider = new_provider

    def _save_and_accept(self) -> None:
        provider = self._current_provider()
        self.db_service.set_setting("llm_provider", provider)
        self.db_service.set_setting("llm_model", self.model_edit.text().strip())
        self.db_service.set_setting("llm_api_key", self.api_key_edit.text().strip())
        self.db_service.set_setting("llm_base_url", self.base_url_edit.text().strip())
        self.db_service.set_setting(
            "gender_highlight_enabled",
            "1" if self.gender_highlight_cb.isChecked() else "0",
        )
        self.db_service.set_setting(
            "auto_resume_on_lookup_close",
            "1" if self.auto_resume_cb.isChecked() else "0",
        )
        self.db_service.set_setting("anki_url", self.anki_url_edit.text().strip() or DEFAULT_ANKI_URL)
        self.db_service.set_setting("anki_deck", self.anki_deck_edit.text().strip() or DEFAULT_ANKI_DECK)
        self.db_service.set_setting("anki_note_type", self.anki_note_type_edit.text().strip() or DEFAULT_ANKI_NOTE_TYPE)
        self.db_service.set_setting("anki_front_field", self.anki_front_edit.text().strip() or DEFAULT_ANKI_FRONT_FIELD)
        self.db_service.set_setting("anki_back_field", self.anki_back_edit.text().strip() or DEFAULT_ANKI_BACK_FIELD)
        self.db_service.set_setting(
            "whisper_model",
            str(self.whisper_model_combo.currentData() or DEFAULT_WHISPER_MODEL),
        )
        self.accept()
