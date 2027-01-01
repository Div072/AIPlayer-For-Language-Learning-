"""Floating AI context-lookup card with familiarity buttons."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.models.subtitle import LookupResult

GENDER_COLORS = {
    "masculine": "#58a6ff",
    "feminine": "#ff7b72",
    "neuter": "#7ee787",
}

_POPUP_STYLESHEET = """
QFrame#lookupPopup {
    background-color: #161b22;
    border: 1px solid #30363d;
    border-radius: 10px;
}
QLabel {
    background-color: transparent;
    color: #e6edf3;
    font-family: "Segoe UI", system-ui, sans-serif;
}
#popupLemma {
    font-size: 20px;
    font-weight: 700;
}
#posBadge {
    background-color: #21262d;
    border: 1px solid #30363d;
    border-radius: 4px;
    color: #9fb1c8;
    font-size: 11px;
    padding: 2px 6px;
}
#cacheBadge {
    background-color: rgba(46, 160, 67, 0.18);
    border: 1px solid rgba(63, 185, 80, 0.45);
    border-radius: 4px;
    color: #7ee787;
    font-size: 11px;
    padding: 2px 6px;
}
#popupMeaning {
    font-size: 15px;
    font-weight: 600;
    color: #f0f6fc;
}
#popupCompound {
    font-size: 12px;
    color: #79c0ff;
}
#popupNote {
    font-size: 12px;
    color: #b1bac4;
}
#popupContext {
    font-size: 12px;
    color: #8b949e;
    font-style: italic;
}
#popupError {
    font-size: 13px;
    color: #ff7b72;
}
QPushButton#statusBtn {
    background-color: #21262d;
    border: 1px solid #30363d;
    border-radius: 5px;
    padding: 5px 12px;
    color: #c9d1d9;
    font-size: 12px;
}
QPushButton#statusBtn:hover {
    background-color: #30363d;
}
QPushButton#statusNew:checked {
    background-color: rgba(242, 204, 96, 0.25);
    border-color: #f2cc60;
    color: #f2cc60;
    font-weight: 600;
}
QPushButton#statusLearning:checked {
    background-color: rgba(88, 166, 255, 0.25);
    border-color: #58a6ff;
    color: #58a6ff;
    font-weight: 600;
}
QPushButton#statusKnown:checked {
    background-color: rgba(126, 231, 135, 0.22);
    border-color: #7ee787;
    color: #7ee787;
    font-weight: 600;
}
QPushButton#closeBtn {
    background-color: transparent;
    border: none;
    color: #8b949e;
    font-size: 14px;
    padding: 0 4px;
}
QPushButton#closeBtn:hover {
    color: #f0f6fc;
}
"""


class LookupPopup(QFrame):
    """Frameless floating card showing contextual AI word breakdown and familiarity toggles."""

    status_selected = Signal(object, str)  # (LookupResult, "new"|"learning"|"known")
    open_settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("lookupPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_POPUP_STYLESHEET)
        self.setFixedWidth(360)

        self._current_result: LookupResult | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Header row: lemma + badges + close button
        header = QHBoxLayout()
        header.setSpacing(6)

        self.lemma_label = QLabel("")
        self.lemma_label.setObjectName("popupLemma")
        self.lemma_label.setWordWrap(True)
        header.addWidget(self.lemma_label, stretch=1)

        self.pos_badge = QLabel("")
        self.pos_badge.setObjectName("posBadge")
        self.pos_badge.setVisible(False)
        header.addWidget(self.pos_badge)

        self.cache_badge = QLabel("Cached")
        self.cache_badge.setObjectName("cacheBadge")
        self.cache_badge.setVisible(False)
        header.addWidget(self.cache_badge)

        close_btn = QPushButton("×")
        close_btn.setObjectName("closeBtn")
        close_btn.setFixedWidth(22)
        close_btn.clicked.connect(self.hide)
        header.addWidget(close_btn)
        root.addLayout(header)

        # Body labels
        self.status_message = QLabel("")
        self.status_message.setObjectName("popupNote")
        self.status_message.setWordWrap(True)
        self.status_message.setVisible(False)
        root.addWidget(self.status_message)

        self.meaning_label = QLabel("")
        self.meaning_label.setObjectName("popupMeaning")
        self.meaning_label.setWordWrap(True)
        root.addWidget(self.meaning_label)

        self.compound_label = QLabel("")
        self.compound_label.setObjectName("popupCompound")
        self.compound_label.setWordWrap(True)
        self.compound_label.setVisible(False)
        root.addWidget(self.compound_label)

        self.note_label = QLabel("")
        self.note_label.setObjectName("popupNote")
        self.note_label.setWordWrap(True)
        self.note_label.setVisible(False)
        root.addWidget(self.note_label)

        self.context_label = QLabel("")
        self.context_label.setObjectName("popupContext")
        self.context_label.setWordWrap(True)
        self.context_label.setVisible(False)
        root.addWidget(self.context_label)

        self.error_label = QLabel("")
        self.error_label.setObjectName("popupError")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)

        # Settings button (shown on error)
        self.settings_btn = QPushButton("Open Settings")
        self.settings_btn.setObjectName("statusBtn")
        self.settings_btn.setVisible(False)
        self.settings_btn.clicked.connect(self._on_open_settings)
        root.addWidget(self.settings_btn)

        # Familiarity button row
        self.status_row = QWidget(self)
        status_layout = QHBoxLayout(self.status_row)
        status_layout.setContentsMargins(0, 4, 0, 0)
        status_layout.setSpacing(6)

        self._status_group = QButtonGroup(self)
        self._status_group.setExclusive(True)
        self._status_buttons: dict[str, QPushButton] = {}

        for key, label, obj_name in (
            ("new", "New", "statusNew"),
            ("learning", "Learning", "statusLearning"),
            ("known", "Known", "statusKnown"),
        ):
            btn = QPushButton(label)
            btn.setObjectName(obj_name)
            btn.setCheckable(True)
            btn.setStyleSheet(
                """
                QPushButton {
                    background-color: #21262d;
                    border: 1px solid #30363d;
                    border-radius: 5px;
                    padding: 5px 10px;
                    color: #c9d1d9;
                    font-size: 12px;
                }
                QPushButton:hover {
                    background-color: #30363d;
                }
                """
                + (
                    "QPushButton:checked { background-color: rgba(242,204,96,0.24); border-color: #f2cc60; color: #f2cc60; font-weight: 600; }"
                    if key == "new"
                    else "QPushButton:checked { background-color: rgba(88,166,255,0.24); border-color: #58a6ff; color: #58a6ff; font-weight: 600; }"
                    if key == "learning"
                    else "QPushButton:checked { background-color: rgba(126,231,135,0.22); border-color: #7ee787; color: #7ee787; font-weight: 600; }"
                )
            )
            btn.clicked.connect(lambda _checked, st=key: self._on_status_clicked(st))
            self._status_group.addButton(btn)
            self._status_buttons[key] = btn
            status_layout.addWidget(btn)

        root.addWidget(self.status_row)

    def _on_status_clicked(self, status: str) -> None:
        if self._current_result is not None:
            self.status_selected.emit(self._current_result, status)

    def _on_open_settings(self) -> None:
        self.hide()
        self.open_settings_requested.emit()

    def _set_checked_status(self, status: str | None) -> None:
        self._status_group.setExclusive(False)
        for key, btn in self._status_buttons.items():
            btn.setChecked(status == key)
        self._status_group.setExclusive(True)

    def show_loading(self, word: str, german_sentence: str = "") -> None:
        """Display loading state while the background LLM worker runs."""
        self._current_result = None
        self.lemma_label.setText(word)
        self.lemma_label.setStyleSheet("font-size: 20px; font-weight: 700; color: #e6edf3;")
        self.pos_badge.setVisible(False)
        self.cache_badge.setVisible(False)
        self.meaning_label.setVisible(False)
        self.compound_label.setVisible(False)
        self.note_label.setVisible(False)
        self.error_label.setVisible(False)
        self.settings_btn.setVisible(False)
        self.status_row.setVisible(False)

        self.status_message.setText("Looking up word in context...")
        self.status_message.setVisible(True)
        if german_sentence.strip():
            self.context_label.setText(f'“{german_sentence.strip()}”')
            self.context_label.setVisible(True)
        else:
            self.context_label.setVisible(False)

        self.adjustSize()

    def show_result(self, result: LookupResult, current_status: str | None = None) -> None:
        """Populate popup with a resolved LookupResult."""
        self._current_result = result
        self.lemma_label.setText(result.lemma or result.word)
        gender_color = GENDER_COLORS.get(result.gender or "", "#e6edf3")
        self.lemma_label.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {gender_color};")

        if result.part_of_speech:
            pos_text = result.part_of_speech
            if result.gender:
                pos_text = f"{pos_text} · {result.gender}"
            self.pos_badge.setText(pos_text)
            self.pos_badge.setVisible(True)
        else:
            self.pos_badge.setVisible(False)

        self.cache_badge.setVisible(bool(result.from_cache))
        self.status_message.setVisible(False)
        self.error_label.setVisible(False)
        self.settings_btn.setVisible(False)
        self.context_label.setVisible(False)

        self.meaning_label.setText(result.contextual_meaning or "(No meaning returned)")
        self.meaning_label.setVisible(True)

        if result.compound_breakdown:
            self.compound_label.setText(f"Breakdown: {result.compound_breakdown}")
            self.compound_label.setVisible(True)
        else:
            self.compound_label.setVisible(False)

        if result.grammar_note:
            self.note_label.setText(result.grammar_note)
            self.note_label.setVisible(True)
        else:
            self.note_label.setVisible(False)

        self._set_checked_status(current_status)
        self.status_row.setVisible(True)
        self.adjustSize()

    def show_error(self, word: str, message: str) -> None:
        """Show a friendly non-blocking error with a shortcut to Settings."""
        self._current_result = None
        self.lemma_label.setText(word)
        self.lemma_label.setStyleSheet("font-size: 20px; font-weight: 700; color: #e6edf3;")
        self.pos_badge.setVisible(False)
        self.cache_badge.setVisible(False)
        self.status_message.setVisible(False)
        self.meaning_label.setVisible(False)
        self.compound_label.setVisible(False)
        self.note_label.setVisible(False)
        self.context_label.setVisible(False)
        self.status_row.setVisible(False)

        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.settings_btn.setVisible(True)
        self.adjustSize()

    def position_near(self, anchor_global_pos: QPoint, bounds: QRect) -> None:
        """Place the popup centered above anchor_global_pos and clamped within bounds."""
        self.adjustSize()
        size = self.sizeHint()
        x = anchor_global_pos.x() - size.width() // 2
        y = anchor_global_pos.y() - size.height() - 12

        margin = 12
        x = max(bounds.left() + margin, min(x, bounds.right() - size.width() - margin))
        if y < bounds.top() + margin:
            y = min(bounds.bottom() - size.height() - margin, anchor_global_pos.y() + 18)
        self.move(x, y)
