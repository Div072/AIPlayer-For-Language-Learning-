"""Unit tests for LookupPopup, SubtitleOverlay highlighting, and SettingsDialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.models.subtitle import LookupResult, SubtitleCue, VocabEntry
from app.services.db_service import DBService
from app.ui.lookup_popup import LookupPopup
from app.ui.settings_dialog import SettingsDialog
from app.ui.subtitle_overlay import SubtitleOverlay, WordTokenLabel


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_lookup_popup_states_and_status_signal() -> None:
    _get_app()
    popup = LookupPopup()
    emitted: list[tuple[str, str]] = []
    popup.status_selected.connect(lambda res, st: emitted.append((res.lemma, st)))

    popup.show_loading("Tisch", "Auf dem Tisch.")
    assert popup.status_message.isHidden() is False
    assert popup.status_row.isHidden() is True

    result = LookupResult(
        word="Tisch",
        lemma="der Tisch",
        part_of_speech="noun",
        gender="masculine",
        plural="die Tische",
        contextual_meaning="table",
        grammar_note="Dative singular.",
        compound_breakdown=None,
        from_cache=True,
    )
    popup.show_result(result, current_status="new")
    assert popup.lemma_label.text() == "der Tisch"
    assert popup.plural_label.isHidden() is False
    assert popup.plural_label.text() == "Plural: die Tische"
    assert popup.cache_badge.isHidden() is False
    assert popup.status_row.isHidden() is False
    assert popup._status_buttons["new"].isChecked() is True

    popup._status_buttons["learning"].click()
    assert emitted == [("der Tisch", "learning")]

    popup.show_error("Tisch", "Missing API key")
    assert popup.error_label.isHidden() is False
    assert popup.settings_btn.isHidden() is False
    assert popup.verb_forms_label.isHidden() is True

    irr_verb = LookupResult(
        word="trage",
        lemma="tragen",
        part_of_speech="verb",
        gender=None,
        contextual_meaning="to wear",
        grammar_note="",
        verb_type="irregular",
        irregular_forms="trägt · trug · hat getragen",
    )
    popup.show_result(irr_verb)
    assert popup.pos_badge.text() == "verb · irregular"
    assert popup.verb_forms_label.isHidden() is False
    assert popup.verb_forms_label.text() == "Forms: trägt · trug · hat getragen"

    reg_verb = LookupResult(
        word="versucht",
        lemma="versuchen",
        part_of_speech="verb",
        gender=None,
        contextual_meaning="tried",
        grammar_note="",
        verb_type="regular",
        irregular_forms=None,
    )
    popup.show_result(reg_verb)
    assert popup.pos_badge.text() == "verb · regular"
    assert popup.verb_forms_label.isHidden() is True
    assert popup.anki_btn.isHidden() is False

    anki_emitted: list[str] = []
    popup.export_anki_requested.connect(lambda res: anki_emitted.append(res.lemma))
    popup.anki_btn.click()
    assert anki_emitted == ["versuchen"]
    popup.close()


def test_lookup_popup_expands_dynamically_for_long_phrase_and_note() -> None:
    _get_app()
    popup = LookupPopup()
    long_result = LookupResult(
        word="die Krankenversicherungsnummer",
        lemma="die Krankenversicherungsnummer",
        part_of_speech="noun",
        gender="feminine",
        contextual_meaning="health insurance number (used on official German forms)",
        grammar_note=(
            "Compound feminine noun taking the article 'die' because the final element "
            "'Nummer' determines the gender of the entire compound."
        ),
        compound_breakdown="Kranken + Versicherung + Nummer",
    )
    popup.show_result(long_result)
    assert popup.width() >= 430
    assert popup.height() >= popup.layout().totalHeightForWidth(popup.width())
    assert popup.badge_row.isHidden() is False
    popup.close()


def test_subtitle_overlay_familiarity_and_gender_styles() -> None:
    _get_app()
    overlay = SubtitleOverlay()
    cue = SubtitleCue(index=0, start_time=0.0, end_time=2.0, text="Der Tisch ist groß.")
    overlay.set_cues(cue, None)

    vmap = {
        "tisch": VocabEntry(lemma="der Tisch", part_of_speech="noun", gender="masculine", status="learning"),
        "groß": VocabEntry(lemma="groß", part_of_speech="adjective", gender=None, status="new"),
    }
    overlay.set_vocabulary_map(vmap)

    tokens = {w.clean_word.lower(): w for w in overlay.primary_container.findChildren(WordTokenLabel)}
    assert "border-bottom: 2px solid #58a6ff" in tokens["tisch"].styleSheet()
    assert "#f2cc60" in tokens["groß"].styleSheet()

    overlay.set_gender_highlight_enabled(True)
    assert "color: #58a6ff" in tokens["tisch"].styleSheet()

    overlay.set_gender_highlight_enabled(False)
    assert "color: #ffffff" in tokens["tisch"].styleSheet()
    overlay.close()


def test_settings_dialog_round_trip(tmp_path: Path) -> None:
    _get_app()
    db = DBService(tmp_path / "settings.db")
    try:
        dlg = SettingsDialog(db)
        assert dlg.provider_combo.currentData() == "ollama"
        assert dlg.model_edit.text() == "qwen2.5:3b"

        idx = dlg.provider_combo.findData("ollama")
        dlg.provider_combo.setCurrentIndex(idx)
        dlg.model_edit.setText("qwen2.5:3b")
        dlg.base_url_edit.setText("http://127.0.0.1:11434")
        dlg.gender_highlight_cb.setChecked(True)
        dlg.anki_deck_edit.setText("German Immersion")
        dlg.whisper_model_combo.setCurrentIndex(dlg.whisper_model_combo.findData("base"))
        dlg._save_and_accept()

        assert db.get_setting("llm_provider") == "ollama"
        assert db.get_setting("llm_model") == "qwen2.5:3b"
        assert db.get_setting("llm_base_url") == "http://127.0.0.1:11434"
        assert db.get_setting("gender_highlight_enabled") == "1"
        assert db.get_setting("anki_deck") == "German Immersion"
        assert db.get_setting("whisper_model") == "base"
    finally:
        db.close()
