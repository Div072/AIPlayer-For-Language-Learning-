"""Unit tests for ControlBar and ClickableSlider seeking behavior."""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from app.ui.control_bar import ControlBar


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _mouse_event(event_type: QMouseEvent.Type, x: float, y: float = 5.0, buttons=Qt.MouseButton.LeftButton) -> QMouseEvent:
    pos = QPointF(x, y)
    return QMouseEvent(event_type, pos, pos, Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)


def test_click_seeks_and_clears_seeking_state() -> None:
    app = _get_app()
    bar = ControlBar()
    bar.resize(420, 80)
    bar.show()
    app.processEvents()

    bar.set_duration(100.0)
    emitted: list[float] = []
    bar.seek_requested.connect(emitted.append)

    slider = bar.seek_slider
    mid_x = slider.width() / 2.0
    app.sendEvent(slider, _mouse_event(QMouseEvent.Type.MouseButtonPress, mid_x))
    app.sendEvent(slider, _mouse_event(QMouseEvent.Type.MouseButtonRelease, mid_x, buttons=Qt.MouseButton.NoButton))

    assert len(emitted) == 1
    assert abs(emitted[0] - 50.0) < 2.0
    assert bar._is_seeking is False

    # Stale update immediately after release is suppressed
    bar.set_time_pos(5.0)
    assert abs(bar._current_pos - emitted[0]) < 1e-3

    # After suppression window, normal time updates resume
    time.sleep(0.30)
    bar.set_time_pos(60.0)
    assert abs(bar._current_pos - 60.0) < 1e-3
    assert abs(slider.value() - 6000) < 5
    bar.close()


def test_drag_scrubs_and_seeks_on_release() -> None:
    app = _get_app()
    bar = ControlBar()
    bar.resize(420, 80)
    bar.show()
    app.processEvents()

    bar.set_duration(100.0)
    scrubs: list[float] = []
    seeks: list[float] = []
    bar.seek_scrub_requested.connect(scrubs.append)
    bar.seek_requested.connect(seeks.append)

    slider = bar.seek_slider
    margin = slider._HANDLE_MARGIN
    usable = slider.width() - 2 * margin
    x_25 = margin + usable * 0.25
    x_75 = margin + usable * 0.75

    app.sendEvent(slider, _mouse_event(QMouseEvent.Type.MouseButtonPress, x_25))
    assert bar._is_seeking is True
    app.sendEvent(slider, _mouse_event(QMouseEvent.Type.MouseMove, x_75))
    app.sendEvent(slider, _mouse_event(QMouseEvent.Type.MouseButtonRelease, x_75, buttons=Qt.MouseButton.NoButton))

    assert bar._is_seeking is False
    assert len(scrubs) >= 1
    assert len(seeks) == 1
    assert abs(seeks[0] - 75.0) < 1.5
    assert abs(slider.value() - 7500) < 150
    bar.close()


def test_set_duration_preserves_current_pos() -> None:
    _get_app()
    bar = ControlBar()
    bar.set_duration(100.0)
    bar.set_time_pos(32.0)
    bar.set_duration(120.0)
    assert bar.time_label.text() == "00:32 / 02:00"
    bar.close()


def test_mode_buttons_emit_boolean_signals() -> None:
    _get_app()
    bar = ControlBar()
    blur_events: list[bool] = []
    auto_pause_events: list[bool] = []
    loop_events: list[bool] = []

    bar.blur_toggled.connect(blur_events.append)
    bar.auto_pause_toggled.connect(auto_pause_events.append)
    bar.line_loop_toggled.connect(loop_events.append)

    bar.blur_btn.click()
    bar.blur_btn.click()
    bar.auto_pause_btn.click()
    bar.auto_pause_btn.click()
    bar.loop_btn.click()
    bar.loop_btn.click()

    assert blur_events == [False, True]
    assert auto_pause_events == [True, False]
    assert loop_events == [True, False]
    bar.close()


def test_auto_pause_catches_step_past_cue_end_into_gap() -> None:
    from unittest.mock import MagicMock

    from app.models.state import PlayerState
    from app.models.subtitle import SubtitleCue
    from app.services.subtitle_service import SubtitleTrack
    from app.ui.main_window import MainWindow

    _get_app()
    win = MainWindow.__new__(MainWindow)
    win.state = PlayerState()
    win.state.is_playing = True
    win.state.auto_pause_enabled = True
    win.mpv_service = MagicMock()
    win.subtitle_overlay = MagicMock()
    win.transcript_drawer = MagicMock()
    win._primary_track = SubtitleTrack(
        [
            SubtitleCue(index=0, start_time=0.5, end_time=2.0, text="Erste Zeile."),
            SubtitleCue(index=1, start_time=2.5, end_time=4.0, text="Zweite Zeile."),
        ]
    )
    win._secondary_track = SubtitleTrack()
    win._active_primary_idx = None
    win._last_auto_paused_idx = None
    win._loop_cue_index = None
    win._last_loop_seek_ts = 0.0

    # Tick inside cue 0 at 1.8s -> no pause yet
    win._sync_subtitles(1.8)
    win.mpv_service.pause.assert_not_called()

    # Next tick jumps past end_time (2.0s) directly into gap (2.1s) -> MUST pause and hold cue 0
    win._sync_subtitles(2.1)
    win.mpv_service.pause.assert_called_once()
    assert win._last_auto_paused_idx == 0
    shown_primary = win.subtitle_overlay.set_cues.call_args[0][0]
    assert shown_primary is not None and shown_primary.index == 0
