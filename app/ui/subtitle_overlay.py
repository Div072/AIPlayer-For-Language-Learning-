"""Interactive dual subtitle overlay with clickable German tokens and hover-unblur English."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsBlurEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    DEFAULT_SUBTITLE_FONT_SIZE,
    MAX_SUBTITLE_FONT_SIZE,
    MIN_SUBTITLE_FONT_SIZE,
)
from app.models.subtitle import SubtitleCue, VocabEntry
from app.services.subtitle_service import tokenize_german

_GENDER_COLORS = {
    "masculine": "#58a6ff",
    "feminine": "#ff7b72",
    "neuter": "#7ee787",
}


def _clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
        else:
            child_layout = item.layout()
            if child_layout is not None:
                _clear_layout(child_layout)
                child_layout.deleteLater()


class WordTokenLabel(QLabel):
    """Clickable German word token supporting normal click and Shift+Click phrase range."""

    word_clicked = Signal(int, bool)  # (word_index, shift_held)

    def __init__(
        self,
        display_text: str,
        clean_word: str,
        word_index: int = 0,
        parent: QWidget | None = None,
        status: str | None = None,
        gender: str | None = None,
        gender_highlight: bool = False,
        font_size: int = DEFAULT_SUBTITLE_FONT_SIZE,
        selected: bool = False,
    ) -> None:
        super().__init__(display_text, parent)
        self.clean_word = clean_word
        self.word_index = int(word_index)
        self.vocab_status = status
        self.gender = gender
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.apply_style(
            status=status,
            gender=gender,
            gender_highlight=gender_highlight,
            font_size=font_size,
            selected=selected,
        )

    def apply_style(
        self,
        status: str | None = None,
        gender: str | None = None,
        gender_highlight: bool = False,
        font_size: int = DEFAULT_SUBTITLE_FONT_SIZE,
        selected: bool = False,
    ) -> None:
        self.vocab_status = status
        self.gender = gender
        text_color = "#ffffff"
        border_bottom = "none"
        bg_color = "rgba(88, 166, 255, 0.42)" if selected else "transparent"

        if status == "new":
            text_color = "#f2cc60"
            border_bottom = "1px dotted rgba(242, 204, 96, 0.85)"
        elif status == "learning":
            border_bottom = "2px solid #58a6ff"

        if gender_highlight and gender in _GENDER_COLORS:
            text_color = _GENDER_COLORS[gender]

        self.setStyleSheet(
            f"""
            QLabel {{
                background-color: {bg_color};
                color: {text_color};
                font-size: {int(font_size)}px;
                font-weight: 600;
                border-radius: 4px;
                border-bottom: {border_bottom};
                padding: 1px 2px;
            }}
            QLabel:hover {{
                background-color: rgba(88, 166, 255, 0.34);
                color: #e6f3ff;
            }}
            """
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.word_clicked.emit(self.word_index, shift_held)
            event.accept()
            return
        super().mousePressEvent(event)


class EnglishSubtitleLabel(QLabel):
    """Secondary (English) subtitle line with toggleable blur that reveals on hover."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._blur_enabled: bool = True
        self._hovered: bool = False
        self._font_size: int = max(12, DEFAULT_SUBTITLE_FONT_SIZE - 6)

        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

        self._blur_effect = QGraphicsBlurEffect(self)
        self._blur_effect.setBlurRadius(12.0)
        self.setGraphicsEffect(self._blur_effect)
        self._update_blur_state()

    @property
    def is_blurred(self) -> bool:
        return self._blur_effect.isEnabled()

    def set_blur_enabled(self, enabled: bool) -> None:
        self._blur_enabled = bool(enabled)
        self._update_blur_state()

    def set_font_size(self, px: int) -> None:
        self._font_size = max(12, int(px))
        self._update_blur_state()

    def _update_blur_state(self) -> None:
        blurred = self._blur_enabled and not self._hovered
        self._blur_effect.setEnabled(blurred)
        color = "rgba(219, 227, 240, 140)" if blurred else "#dbe3f0"
        self.setStyleSheet(
            f"""
            QLabel {{
                background-color: transparent;
                color: {color};
                font-size: {self._font_size}px;
                font-weight: 500;
                padding: 2px 6px;
            }}
            """
        )

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hovered = True
        self._update_blur_state()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self._update_blur_state()
        super().leaveEvent(event)


class _SubtitlePill(QFrame):
    """Subtitle pill container that swallows clicks so they never toggle play/pause behind it."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class SubtitleOverlay(QWidget):
    """Dual subtitle overlay sitting cleanly on top of VideoWidget."""

    word_clicked = Signal(str, str, str)  # (clean_word_or_phrase, german_sentence, english_sentence)
    phrase_started = Signal(str)  # emitted on first Shift+Click anchor word

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("background-color: transparent;")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._current_primary: SubtitleCue | None = None
        self._current_secondary: SubtitleCue | None = None
        self._last_primary_key: tuple[int, str] | None = None
        self._last_secondary_key: tuple[int, str] | None = None
        self._vocab_map: dict[str, VocabEntry] = {}
        self._gender_highlight_enabled: bool = False
        self._font_size: int = DEFAULT_SUBTITLE_FONT_SIZE
        self._word_labels: list[WordTokenLabel] = []
        self._punct_labels: list[QLabel] = []
        self._anchor_word_idx: int | None = None
        self._selected_indices: set[int] = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)

        self.container = _SubtitlePill(self)
        self.container.setObjectName("subtitlePill")
        self.container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.container.setStyleSheet(
            """
            QFrame#subtitlePill {
                background-color: rgba(12, 14, 18, 195);
                border: 1px solid rgba(255, 255, 255, 28);
                border-radius: 10px;
            }
            """
        )
        self.container.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        self.container.setVisible(False)

        pill_layout = QVBoxLayout(self.container)
        pill_layout.setContentsMargins(18, 10, 18, 10)
        pill_layout.setSpacing(6)
        pill_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.primary_container = QWidget(self.container)
        self.primary_container.setStyleSheet("background-color: transparent;")
        self.primary_layout = QVBoxLayout(self.primary_container)
        self.primary_layout.setContentsMargins(0, 0, 0, 0)
        self.primary_layout.setSpacing(2)
        self.primary_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pill_layout.addWidget(self.primary_container)

        self.english_label = EnglishSubtitleLabel(self.container)
        self.english_label.setVisible(False)
        pill_layout.addWidget(self.english_label)

        outer.addWidget(self.container, alignment=Qt.AlignmentFlag.AlignHCenter)

    def _rebuild_primary(self, cue: SubtitleCue | None) -> None:
        _clear_layout(self.primary_layout)
        self._word_labels = []
        self._punct_labels = []
        self._anchor_word_idx = None
        self._selected_indices.clear()

        if cue is None or not cue.text:
            self.primary_container.setVisible(False)
            return

        word_idx = 0
        for line in cue.text.splitlines():
            row_layout = QHBoxLayout()
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(0)
            row_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            for token in tokenize_german(line):
                if token.is_word:
                    entry = self._vocab_map.get(token.clean_word.lower())
                    lbl = WordTokenLabel(
                        token.text,
                        token.clean_word,
                        word_index=word_idx,
                        parent=self.primary_container,
                        status=entry.status if entry is not None else None,
                        gender=entry.gender if entry is not None else None,
                        gender_highlight=self._gender_highlight_enabled,
                        font_size=self._font_size,
                        selected=False,
                    )
                    lbl.word_clicked.connect(self._on_token_clicked)
                    self._word_labels.append(lbl)
                    word_idx += 1
                    row_layout.addWidget(lbl)
                else:
                    punct = QLabel(token.text, self.primary_container)
                    punct.setStyleSheet(
                        f"""
                        QLabel {{
                            background-color: transparent;
                            color: #ffffff;
                            font-size: {self._font_size}px;
                            font-weight: 600;
                        }}
                        """
                    )
                    punct.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
                    self._punct_labels.append(punct)
                    row_layout.addWidget(punct)

            self.primary_layout.addLayout(row_layout)

        self.primary_container.setVisible(True)

    def _on_token_clicked(self, word_idx: int, shift_held: bool) -> None:
        if not (0 <= word_idx < len(self._word_labels)):
            return
        if shift_held:
            if self._anchor_word_idx is None:
                self._anchor_word_idx = word_idx
                self._selected_indices = {word_idx}
                self.refresh_primary()
                self.phrase_started.emit(self._word_labels[word_idx].clean_word)
                return
            lo = min(self._anchor_word_idx, word_idx)
            hi = max(self._anchor_word_idx, word_idx)
            self._selected_indices = set(range(lo, hi + 1))
            phrase = " ".join(self._word_labels[i].clean_word for i in range(lo, hi + 1))
            self._anchor_word_idx = None
        else:
            self._anchor_word_idx = None
            self._selected_indices = {word_idx}
            phrase = self._word_labels[word_idx].clean_word

        self.refresh_primary()
        german = self._current_primary.text if self._current_primary else ""
        english = self._current_secondary.text if self._current_secondary else ""
        self.word_clicked.emit(phrase, german, english)

    def set_cues(self, primary: SubtitleCue | None, secondary: SubtitleCue | None) -> None:
        """Update displayed primary (German) and secondary (English) cues if changed."""
        primary_key = (primary.index, primary.text) if primary is not None else None
        secondary_key = (secondary.index, secondary.text) if secondary is not None else None

        if primary_key != self._last_primary_key:
            self._current_primary = primary
            self._last_primary_key = primary_key
            self._rebuild_primary(primary)

        if secondary_key != self._last_secondary_key:
            self._current_secondary = secondary
            self._last_secondary_key = secondary_key
            if secondary is not None and secondary.text:
                self.english_label.setText(secondary.text)
                self.english_label.setVisible(True)
            else:
                self.english_label.setText("")
                self.english_label.setVisible(False)

        self.container.setVisible(primary_key is not None or secondary_key is not None)

    def set_blur_enabled(self, enabled: bool) -> None:
        self.english_label.set_blur_enabled(enabled)

    def set_vocabulary_map(self, vocab_map: dict[str, VocabEntry]) -> None:
        self._vocab_map = dict(vocab_map)
        self.refresh_primary()

    def set_gender_highlight_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._gender_highlight_enabled != enabled:
            self._gender_highlight_enabled = enabled
            self.refresh_primary()

    def set_font_size(self, px: int) -> int:
        clamped = max(MIN_SUBTITLE_FONT_SIZE, min(MAX_SUBTITLE_FONT_SIZE, int(px)))
        self._font_size = clamped
        self.english_label.set_font_size(max(12, clamped - 6))
        for punct in self._punct_labels:
            punct.setStyleSheet(
                f"""
                QLabel {{
                    background-color: transparent;
                    color: #ffffff;
                    font-size: {clamped}px;
                    font-weight: 600;
                }}
                """
            )
        self.refresh_primary()
        return clamped

    def refresh_primary(self) -> None:
        """Re-apply familiarity, gender, font-size, and phrase-selection styles."""
        for lbl in self._word_labels:
            entry = self._vocab_map.get(lbl.clean_word.lower())
            lbl.apply_style(
                status=entry.status if entry is not None else None,
                gender=entry.gender if entry is not None else None,
                gender_highlight=self._gender_highlight_enabled,
                font_size=self._font_size,
                selected=lbl.word_index in self._selected_indices,
            )

    def clear_selection(self) -> None:
        if self._selected_indices or self._anchor_word_idx is not None:
            self._selected_indices.clear()
            self._anchor_word_idx = None
            self.refresh_primary()

    def clear(self) -> None:
        self.set_cues(None, None)
