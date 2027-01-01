"""Playback control bar with clickable timeline scrubber, speed presets, and volume."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from app.config import DEFAULT_VOLUME, SPEED_PRESETS


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class ClickableSlider(QSlider):
    """QSlider supporting both click-to-jump and smooth click-and-drag."""

    _HANDLE_MARGIN = 6

    def __init__(self, orientation: Qt.Orientation, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._dragging = False

    def _value_from_x(self, x: float) -> int:
        span = self.maximum() - self.minimum()
        if span <= 0 or self.width() <= 0:
            return self.minimum()
        usable = max(1.0, float(self.width() - 2 * self._HANDLE_MARGIN))
        ratio = max(0.0, min(1.0, (x - self._HANDLE_MARGIN) / usable))
        return self.minimum() + round(ratio * span)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.orientation() == Qt.Orientation.Horizontal:
            self._dragging = True
            self.setSliderDown(True)
            value = self._value_from_x(event.position().x())
            self.setValue(value)
            self.sliderMoved.emit(value)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            value = self._value_from_x(event.position().x())
            self.setValue(value)
            self.sliderMoved.emit(value)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            value = self._value_from_x(event.position().x())
            self.setValue(value)
            self.setSliderDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ControlBar(QWidget):
    """Bottom media control bar communicating actions via Qt signals."""

    play_pause_clicked = Signal()
    seek_requested = Signal(float)
    seek_scrub_requested = Signal(float)
    speed_selected = Signal(float)
    volume_changed = Signal(int)
    mute_toggled = Signal()
    audio_track_selected = Signal(int)
    fullscreen_toggled = Signal()
    blur_toggled = Signal(bool)
    auto_pause_toggled = Signal(bool)
    line_loop_toggled = Signal(bool)
    vocab_toggled = Signal()
    transcript_toggled = Signal()
    anki_sync_clicked = Signal()

    _SLIDER_RESOLUTION = 10000
    _SCRUB_THROTTLE_SECONDS = 0.08
    _POST_SEEK_SUPPRESS_SECONDS = 0.25

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("controlBar")
        self._duration: float = 0.0
        self._current_pos: float = 0.0
        self._is_seeking: bool = False
        self._last_scrub_emit: float = 0.0
        self._ignore_time_until: float = 0.0
        self._is_playing: bool = False
        self._is_muted: bool = False
        self._speed_buttons: dict[float, QPushButton] = {}

        self._build_ui()

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._clear_status)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 6, 12, 10)
        root.setSpacing(6)

        # Timeline row
        self.seek_slider = ClickableSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, self._SLIDER_RESOLUTION)
        self.seek_slider.setValue(0)
        self.seek_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.seek_slider.sliderPressed.connect(self._on_slider_pressed)
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)
        self.seek_slider.sliderReleased.connect(self._on_slider_released)
        root.addWidget(self.seek_slider)

        # Buttons row
        row = QHBoxLayout()
        row.setSpacing(8)

        self.play_btn = QPushButton()
        self.play_btn.setObjectName("iconButton")
        self.play_btn.setToolTip("Play / Pause (Space)")
        self.play_btn.setFixedWidth(40)
        self.play_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.play_btn.clicked.connect(self.play_pause_clicked.emit)
        row.addWidget(self.play_btn)

        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setObjectName("timeLabel")
        self.time_label.setMinimumWidth(105)
        row.addWidget(self.time_label)

        row.addSpacing(8)

        # Speed presets
        for preset in SPEED_PRESETS:
            label = f"{preset:g}x"
            btn = QPushButton(label)
            btn.setObjectName("speedButton")
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(f"Playback speed {label}")
            btn.clicked.connect(lambda _checked, s=preset: self.speed_selected.emit(s))
            self._speed_buttons[preset] = btn
            row.addWidget(btn)

        row.addStretch(1)

        # Compact status / subtitle offset indicators
        self.status_label = QLabel("")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setVisible(False)
        row.addWidget(self.status_label)

        self.offset_label = QLabel("")
        self.offset_label.setObjectName("offsetLabel")
        self.offset_label.setVisible(False)
        row.addWidget(self.offset_label)

        # Subtitle learning mode toggles
        self.blur_btn = QPushButton("Blur")
        self.blur_btn.setObjectName("modeButton")
        self.blur_btn.setCheckable(True)
        self.blur_btn.setChecked(True)
        self.blur_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.blur_btn.setToolTip("Toggle English subtitle blur (B)")
        self.blur_btn.clicked.connect(lambda checked: self.blur_toggled.emit(bool(checked)))
        row.addWidget(self.blur_btn)

        self.auto_pause_btn = QPushButton("Auto-Pause")
        self.auto_pause_btn.setObjectName("modeButton")
        self.auto_pause_btn.setCheckable(True)
        self.auto_pause_btn.setChecked(False)
        self.auto_pause_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.auto_pause_btn.setToolTip("Pause at the end of every German subtitle cue (P)")
        self.auto_pause_btn.clicked.connect(lambda checked: self.auto_pause_toggled.emit(bool(checked)))
        row.addWidget(self.auto_pause_btn)

        self.loop_btn = QPushButton("Loop")
        self.loop_btn.setObjectName("modeButton")
        self.loop_btn.setCheckable(True)
        self.loop_btn.setChecked(False)
        self.loop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.loop_btn.setToolTip("Loop the current German subtitle line (L)")
        self.loop_btn.clicked.connect(lambda checked: self.line_loop_toggled.emit(bool(checked)))
        row.addWidget(self.loop_btn)

        self.vocab_btn = QPushButton("Vocab")
        self.vocab_btn.setObjectName("modeButton")
        self.vocab_btn.setCheckable(True)
        self.vocab_btn.setChecked(False)
        self.vocab_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.vocab_btn.setToolTip("Toggle Vocabulary Drawer (V)")
        self.vocab_btn.clicked.connect(lambda _checked: self.vocab_toggled.emit())
        row.addWidget(self.vocab_btn)

        self.transcript_btn = QPushButton("Transcript")
        self.transcript_btn.setObjectName("modeButton")
        self.transcript_btn.setCheckable(True)
        self.transcript_btn.setChecked(False)
        self.transcript_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.transcript_btn.setToolTip("Toggle Subtitle Transcript Sidebar (T)")
        self.transcript_btn.clicked.connect(lambda _checked: self.transcript_toggled.emit())
        row.addWidget(self.transcript_btn)

        self.anki_sync_btn = QPushButton("Anki Sync")
        self.anki_sync_btn.setObjectName("modeButton")
        self.anki_sync_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.anki_sync_btn.setToolTip("Sync Anki collection with AnkiWeb")
        self.anki_sync_btn.clicked.connect(lambda _checked: self.anki_sync_clicked.emit())
        row.addWidget(self.anki_sync_btn)

        # Audio track selector
        self.audio_combo = QComboBox()
        self.audio_combo.setObjectName("audioCombo")
        self.audio_combo.setToolTip("Audio track")
        self.audio_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.audio_combo.setVisible(False)
        self.audio_combo.currentIndexChanged.connect(self._on_audio_combo_changed)
        row.addWidget(self.audio_combo)

        # Volume controls
        self.mute_btn = QPushButton()
        self.mute_btn.setObjectName("iconButton")
        self.mute_btn.setToolTip("Mute / Unmute (M)")
        self.mute_btn.setFixedWidth(36)
        self.mute_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mute_btn.clicked.connect(self.mute_toggled.emit)
        row.addWidget(self.mute_btn)

        self.volume_slider = ClickableSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(DEFAULT_VOLUME)
        self.volume_slider.setFixedWidth(96)
        self.volume_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume_slider.setToolTip("Volume")
        self.volume_slider.valueChanged.connect(self.volume_changed.emit)
        row.addWidget(self.volume_slider)

        self.fullscreen_btn = QPushButton("⛶")
        self.fullscreen_btn.setObjectName("iconButton")
        self.fullscreen_btn.setToolTip("Fullscreen (F)")
        self.fullscreen_btn.setFixedWidth(36)
        self.fullscreen_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fullscreen_btn.clicked.connect(self.fullscreen_toggled.emit)
        row.addWidget(self.fullscreen_btn)

        root.addLayout(row)

        self.set_playing(False)
        self.set_muted(False)
        self.set_speed(1.0)

    def _on_slider_pressed(self) -> None:
        self._is_seeking = True
        self._last_scrub_emit = 0.0

    def _on_slider_moved(self, value: int) -> None:
        if self._duration > 0.0:
            preview = (value / self._SLIDER_RESOLUTION) * self._duration
            self.time_label.setText(f"{format_timestamp(preview)} / {format_timestamp(self._duration)}")
            if self._is_seeking:
                now = time.monotonic()
                if now - self._last_scrub_emit >= self._SCRUB_THROTTLE_SECONDS:
                    self._last_scrub_emit = now
                    self.seek_scrub_requested.emit(preview)

    def _on_slider_released(self) -> None:
        self._is_seeking = False
        self._ignore_time_until = time.monotonic() + self._POST_SEEK_SUPPRESS_SECONDS
        if self._duration > 0.0:
            target = (self.seek_slider.value() / self._SLIDER_RESOLUTION) * self._duration
            self._current_pos = target
            self.time_label.setText(f"{format_timestamp(target)} / {format_timestamp(self._duration)}")
            self.seek_requested.emit(target)

    def _on_audio_combo_changed(self, index: int) -> None:
        if index < 0:
            return
        track_id = self.audio_combo.itemData(index)
        if track_id is not None:
            self.audio_track_selected.emit(int(track_id))

    def set_playing(self, playing: bool) -> None:
        self._is_playing = playing
        icon_type = QStyle.StandardPixmap.SP_MediaPause if playing else QStyle.StandardPixmap.SP_MediaPlay
        self.play_btn.setIcon(self.style().standardIcon(icon_type))

    def set_muted(self, muted: bool) -> None:
        self._is_muted = muted
        icon_type = QStyle.StandardPixmap.SP_MediaVolumeMuted if muted else QStyle.StandardPixmap.SP_MediaVolume
        self.mute_btn.setIcon(self.style().standardIcon(icon_type))

    def set_volume(self, volume: int) -> None:
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(max(0, min(100, int(volume))))
        self.volume_slider.blockSignals(False)

    def set_speed(self, speed: float) -> None:
        for preset, btn in self._speed_buttons.items():
            btn.setChecked(abs(preset - speed) < 1e-3)

    def set_duration(self, duration: float) -> None:
        self._duration = max(0.0, float(duration))
        self.time_label.setText(f"{format_timestamp(self._current_pos)} / {format_timestamp(self._duration)}")

    def set_time_pos(self, pos: float) -> None:
        if self._is_seeking or time.monotonic() < self._ignore_time_until:
            return
        pos = max(0.0, float(pos))
        self._current_pos = pos
        self.time_label.setText(f"{format_timestamp(pos)} / {format_timestamp(self._duration)}")
        if self._duration > 0.0:
            ratio = max(0.0, min(1.0, pos / self._duration))
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(round(ratio * self._SLIDER_RESOLUTION))
            self.seek_slider.blockSignals(False)

    def set_audio_tracks(self, tracks: list[dict]) -> None:
        self.audio_combo.blockSignals(True)
        self.audio_combo.clear()
        selected_index = 0
        for idx, track in enumerate(tracks):
            parts = [f"Track {track['id']}"]
            if track.get("lang"):
                parts.append(track["lang"].upper())
            if track.get("title"):
                parts.append(track["title"])
            self.audio_combo.addItem(" — ".join(parts), track["id"])
            if track.get("selected"):
                selected_index = idx
        if tracks:
            self.audio_combo.setCurrentIndex(selected_index)
        self.audio_combo.setVisible(len(tracks) > 1)
        self.audio_combo.blockSignals(False)

    def set_blur_enabled(self, enabled: bool) -> None:
        self.blur_btn.blockSignals(True)
        self.blur_btn.setChecked(bool(enabled))
        self.blur_btn.blockSignals(False)

    def set_auto_pause_enabled(self, enabled: bool) -> None:
        self.auto_pause_btn.blockSignals(True)
        self.auto_pause_btn.setChecked(bool(enabled))
        self.auto_pause_btn.blockSignals(False)

    def set_line_loop_enabled(self, enabled: bool) -> None:
        self.loop_btn.blockSignals(True)
        self.loop_btn.setChecked(bool(enabled))
        self.loop_btn.blockSignals(False)

    def set_vocab_open(self, is_open: bool) -> None:
        self.vocab_btn.blockSignals(True)
        self.vocab_btn.setChecked(bool(is_open))
        self.vocab_btn.blockSignals(False)

    def set_transcript_open(self, is_open: bool) -> None:
        self.transcript_btn.blockSignals(True)
        self.transcript_btn.setChecked(bool(is_open))
        self.transcript_btn.blockSignals(False)

    def set_anki_sync_busy(self, busy: bool) -> None:
        self.anki_sync_btn.setEnabled(not busy)
        self.anki_sync_btn.setText("Syncing..." if busy else "Anki Sync")

    def set_sub_offset_ms(self, offset_ms: int) -> None:
        if offset_ms == 0:
            self.offset_label.setText("")
            self.offset_label.setVisible(False)
        else:
            sign = "+" if offset_ms > 0 else ""
            self.offset_label.setText(f"Sub: {sign}{offset_ms}ms")
            self.offset_label.setVisible(True)

    def show_status(self, message: str, timeout_ms: int = 2500) -> None:
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        if timeout_ms > 0 and message:
            self._status_timer.start(timeout_ms)
        else:
            self._status_timer.stop()

    def _clear_status(self) -> None:
        self.status_label.setText("")
        self.status_label.setVisible(False)
