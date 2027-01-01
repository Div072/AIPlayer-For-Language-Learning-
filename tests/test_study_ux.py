"""Unit tests for multi-word phrase lookup, font scaling, transcript sidebar, auto-resume setting, and Whisper path."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from app.config import MAX_SUBTITLE_FONT_SIZE, MIN_SUBTITLE_FONT_SIZE, ROOT_DIR, WHISPER_MODELS_DIR
from app.models.subtitle import SubtitleCue
from app.services.db_service import DBService
from app.ui.settings_dialog import SettingsDialog
from app.ui.subtitle_overlay import SubtitleOverlay
from app.ui.transcript_drawer import TranscriptDrawer


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _click_token(app: QApplication, widget, shift: bool = False) -> None:
    mods = Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier
    pos = QPointF(4.0, 4.0)
    ev = QMouseEvent(QMouseEvent.Type.MouseButtonPress, pos, pos, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, mods)
    app.sendEvent(widget, ev)


def test_whisper_models_dir_is_on_project_disk() -> None:
    assert WHISPER_MODELS_DIR == ROOT_DIR / "models" / "whisper"


def test_shift_click_phrase_selection_in_subtitle_overlay() -> None:
    app = _get_app()
    overlay = SubtitleOverlay()
    started: list[str] = []
    emitted: list[str] = []
    overlay.phrase_started.connect(started.append)
    overlay.word_clicked.connect(lambda phrase, _de, _en: emitted.append(phrase))

    cue = SubtitleCue(index=0, start_time=0.0, end_time=2.5, text="Das gilt auf jeden Fall!")
    overlay.set_cues(cue, None)

    by_word = {lbl.clean_word: lbl for lbl in overlay._word_labels}
    # First Shift+Click selects anchor without opening lookup popup
    _click_token(app, by_word["auf"], shift=True)
    assert started == ["auf"]
    assert emitted == []
    assert overlay._selected_indices == {2}

    # Second Shift+Click looks up the full contiguous phrase
    _click_token(app, by_word["Fall"], shift=True)
    assert emitted == ["auf jeden Fall"]
    assert overlay._selected_indices == {2, 3, 4}

    # Normal click still performs immediate single-word lookup
    _click_token(app, by_word["gilt"], shift=False)
    assert emitted == ["auf jeden Fall", "gilt"]

    overlay.clear_selection()
    assert overlay._selected_indices == set()
    overlay.close()


def test_subtitle_overlay_font_size_clamping_and_scaling() -> None:
    _get_app()
    overlay = SubtitleOverlay()
    cue = SubtitleCue(index=0, start_time=0.0, end_time=2.0, text="Hallo Welt!")
    overlay.set_cues(cue, SubtitleCue(index=0, start_time=0.0, end_time=2.0, text="Hello world!"))

    assert overlay.set_font_size(28) == 28
    assert "font-size: 28px" in overlay._word_labels[0].styleSheet()
    assert "font-size: 22px" in overlay.english_label.styleSheet()

    assert overlay.set_font_size(99) == MAX_SUBTITLE_FONT_SIZE
    assert overlay.set_font_size(5) == MIN_SUBTITLE_FONT_SIZE
    overlay.close()


def test_transcript_drawer_search_highlight_and_jump() -> None:
    _get_app()
    drawer = TranscriptDrawer()
    cues = [
        SubtitleCue(index=0, start_time=1.0, end_time=3.0, text="Guten Morgen!"),
        SubtitleCue(index=1, start_time=5.5, end_time=8.0, text="Ich bin unterwegs."),
        SubtitleCue(index=2, start_time=10.0, end_time=12.0, text="Bis später."),
    ]
    drawer.set_cues(cues)
    assert drawer.list_widget.count() == 3

    selected: list[float] = []
    drawer.cue_selected.connect(selected.append)

    drawer.set_active_cue_index(1)
    assert drawer.list_widget.currentRow() == 1

    drawer.search_edit.setText("unterwegs")
    assert drawer.list_widget.count() == 1
    item = drawer.list_widget.item(0)
    assert "00:05" in item.text()
    drawer._on_item_clicked(item)
    assert selected == [5.5]
    drawer.close()


def test_settings_dialog_persists_auto_resume_toggle(tmp_path: Path) -> None:
    _get_app()
    db = DBService(tmp_path / "settings.db")
    try:
        dlg = SettingsDialog(db)
        assert dlg.auto_resume_cb.isChecked() is False
        dlg.auto_resume_cb.setChecked(True)
        dlg._save_and_accept()
        assert db.get_setting("auto_resume_on_lookup_close") == "1"

        dlg2 = SettingsDialog(db)
        assert dlg2.auto_resume_cb.isChecked() is True
    finally:
        db.close()
