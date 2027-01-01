"""Main application window wiring VideoWidget, SubtitleOverlay, ControlBar, MpvService, and DBService."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QMainWindow,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    APP_NAME,
    AUTOSAVE_INTERVAL_MS,
    EXTRACTED_SUBS_DIR,
    SEEK_STEP_SECONDS,
    SPEED_PRESETS,
    SUBTITLE_OFFSET_STEP_MS,
    SUPPORTED_SUBTITLE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    VOLUME_STEP,
)
from app.models.state import PlayerState
from app.models.subtitle import EmbeddedSubtitleTrack, LookupResult
from app.services.db_service import DBService
from app.services.ffmpeg_service import (
    SubTrackExtractWorker,
    SubTrackListWorker,
    is_ffmpeg_available,
    is_ffprobe_available,
)
from app.services.llm_service import LookupWorker, load_llm_config
from app.services.mpv_service import MpvService
from app.services.subtitle_service import (
    SubtitleTrack,
    discover_sidecar_subtitles,
    load_subtitles,
)
from app.ui.control_bar import ControlBar
from app.ui.lookup_popup import LookupPopup
from app.ui.settings_dialog import SettingsDialog
from app.ui.subtitle_overlay import SubtitleOverlay
from app.ui.video_widget import VideoWidget


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #111318;
    color: #e6e9ef;
    font-family: "Segoe UI", system-ui, sans-serif;
    font-size: 13px;
}
QMenuBar {
    background-color: #181b22;
    color: #e6e9ef;
    border-bottom: 1px solid #262b36;
}
QMenuBar::item:selected, QMenu::item:selected {
    background-color: #2d4b7a;
}
QMenu {
    background-color: #181b22;
    border: 1px solid #2d3340;
}
#controlBar {
    background-color: #181b22;
    border-top: 1px solid #262b36;
}
QPushButton {
    background-color: #232833;
    border: 1px solid #303746;
    border-radius: 5px;
    padding: 5px 10px;
    color: #e6e9ef;
}
QPushButton:hover {
    background-color: #2d3444;
    border-color: #465169;
}
QPushButton:pressed {
    background-color: #1d222c;
}
QPushButton#speedButton:checked, QPushButton#modeButton:checked {
    background-color: #2f6feb;
    border-color: #58a6ff;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#iconButton {
    padding: 5px 6px;
}
#timeLabel {
    color: #b7c0cf;
    font-family: "Consolas", "Segoe UI", monospace;
    font-size: 12px;
}
#offsetLabel {
    color: #f2cc60;
    font-family: "Consolas", "Segoe UI", monospace;
    font-size: 12px;
    padding: 0 4px;
}
#statusLabel {
    color: #7ee787;
    font-size: 12px;
    padding: 0 6px;
}
QSlider::groove:horizontal {
    height: 5px;
    background: #2c3340;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #2f6feb;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
    background: #e6e9ef;
}
QSlider::handle:horizontal:hover {
    background: #58a6ff;
}
QComboBox {
    background-color: #232833;
    border: 1px solid #303746;
    border-radius: 5px;
    padding: 4px 8px;
    min-width: 120px;
}
"""

_CUE_END_EPSILON = 0.04


class MainWindow(QMainWindow):
    """Primary desktop window for the German AI Media Player."""

    def __init__(
        self,
        db_service: DBService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 700)
        self.setAcceptDrops(True)
        self.setStyleSheet(DARK_STYLESHEET)

        self.db_service = db_service if db_service is not None else DBService()
        self.state = PlayerState(self)
        self.mpv_service = MpvService(self.state, self)

        self._speed_actions: dict[float, QAction] = {}
        self._audio_track_menu: QMenu | None = None
        self._extract_sub_menu: QMenu | None = None
        self._blur_action: QAction | None = None
        self._auto_pause_action: QAction | None = None
        self._line_loop_action: QAction | None = None
        self._gender_highlight_action: QAction | None = None

        self._primary_track: SubtitleTrack = SubtitleTrack()
        self._secondary_track: SubtitleTrack = SubtitleTrack()
        self._active_primary_idx: int | None = None
        self._last_auto_paused_idx: int | None = None
        self._loop_cue_index: int | None = None
        self._last_loop_seek_ts: float = 0.0

        self._list_worker: SubTrackListWorker | None = None
        self._extract_workers: list[SubTrackExtractWorker] = []
        self._lookup_worker: LookupWorker | None = None
        self._lookup_request_id: int = 0
        self._pending_lookup_context: tuple[str, str] | None = None
        self._closed = False

        self.lookup_popup = LookupPopup(self)

        self._build_ui()
        self._build_menus()
        self._build_shortcuts()
        self._connect_signals()

        gender_enabled = (self.db_service.get_setting("gender_highlight_enabled", "0") or "0") == "1"
        self.state.set_gender_highlight_enabled(gender_enabled)
        self.subtitle_overlay.set_gender_highlight_enabled(gender_enabled)
        if self._gender_highlight_action is not None:
            self._gender_highlight_action.setChecked(gender_enabled)
        self._refresh_vocabulary_highlighting()

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(AUTOSAVE_INTERVAL_MS)
        self._autosave_timer.timeout.connect(self._save_current_position)
        self._autosave_timer.start()

    def _build_ui(self) -> None:
        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.video_widget = VideoWidget(self.mpv_service.mpv, central)
        self.subtitle_overlay = SubtitleOverlay(self.video_widget)
        self.video_widget.overlay_layout.addWidget(
            self.subtitle_overlay,
            alignment=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
        )
        layout.addWidget(self.video_widget, stretch=1)

        self.control_bar = ControlBar(central)
        layout.addWidget(self.control_bar)

        self.setCentralWidget(central)

    def _build_menus(self) -> None:
        menu_bar = self.menuBar()

        # File menu
        file_menu = menu_bar.addMenu("&File")
        open_action = QAction("&Open Video...", self)
        open_action.setShortcut(QKeySequence("Ctrl+O"))
        open_action.triggered.connect(self._prompt_open_file)
        file_menu.addAction(open_action)

        file_menu.addSeparator()

        settings_action = QAction("&Settings...", self)
        settings_action.setShortcut(QKeySequence("Ctrl+,"))
        settings_action.triggered.connect(self.open_settings_dialog)
        file_menu.addAction(settings_action)

        file_menu.addSeparator()

        quit_action = QAction("&Quit", self)
        quit_action.setShortcut(QKeySequence("Ctrl+Q"))
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        # Playback menu
        playback_menu = menu_bar.addMenu("&Playback")
        play_pause_action = QAction("&Play / Pause", self)
        play_pause_action.triggered.connect(self.mpv_service.toggle_pause)
        playback_menu.addAction(play_pause_action)

        speed_menu = playback_menu.addMenu("&Speed")
        for preset in SPEED_PRESETS:
            action = QAction(f"{preset:g}x", self, checkable=True)
            action.setChecked(abs(preset - 1.0) < 1e-3)
            action.triggered.connect(lambda _checked, s=preset: self.mpv_service.set_speed(s))
            speed_menu.addAction(action)
            self._speed_actions[preset] = action

        self._audio_track_menu = playback_menu.addMenu("&Audio Track")
        self._audio_track_menu.setEnabled(False)

        # Subtitles menu
        sub_menu = menu_bar.addMenu("&Subtitles")

        load_primary_action = QAction("Load &German Subtitle (Primary)...", self)
        load_primary_action.setShortcut(QKeySequence("Ctrl+1"))
        load_primary_action.triggered.connect(lambda: self._prompt_open_subtitle("primary"))
        sub_menu.addAction(load_primary_action)

        load_secondary_action = QAction("Load &English Subtitle (Secondary)...", self)
        load_secondary_action.setShortcut(QKeySequence("Ctrl+2"))
        load_secondary_action.triggered.connect(lambda: self._prompt_open_subtitle("secondary"))
        sub_menu.addAction(load_secondary_action)

        self._extract_sub_menu = sub_menu.addMenu("E&xtract Embedded Subtitle (MKV)")
        self._extract_sub_menu.setEnabled(False)

        sub_menu.addSeparator()

        self._blur_action = QAction("Toggle English &Blur (B)", self, checkable=True)
        self._blur_action.setChecked(self.state.blur_enabled)
        self._blur_action.triggered.connect(lambda checked: self.state.set_blur_enabled(bool(checked)))
        sub_menu.addAction(self._blur_action)

        self._auto_pause_action = QAction("&Auto-Pause Mode (P)", self, checkable=True)
        self._auto_pause_action.setChecked(self.state.auto_pause_enabled)
        self._auto_pause_action.triggered.connect(lambda checked: self.state.set_auto_pause_enabled(bool(checked)))
        sub_menu.addAction(self._auto_pause_action)

        self._line_loop_action = QAction("Line &Loop Mode (L)", self, checkable=True)
        self._line_loop_action.setChecked(self.state.line_loop_enabled)
        self._line_loop_action.triggered.connect(lambda checked: self.state.set_line_loop_enabled(bool(checked)))
        sub_menu.addAction(self._line_loop_action)

        self._gender_highlight_action = QAction("Noun &Gender Colors", self, checkable=True)
        self._gender_highlight_action.setChecked(self.state.gender_highlight_enabled)
        self._gender_highlight_action.triggered.connect(
            lambda checked: self._toggle_gender_highlight(bool(checked))
        )
        sub_menu.addAction(self._gender_highlight_action)

        sub_menu.addSeparator()

        shift_earlier = QAction("Shift Subtitles Earlier (-100ms) [Z]", self)
        shift_earlier.triggered.connect(lambda: self.shift_subtitle_offset(-SUBTITLE_OFFSET_STEP_MS))
        sub_menu.addAction(shift_earlier)

        shift_later = QAction("Shift Subtitles Later (+100ms) [X]", self)
        shift_later.triggered.connect(lambda: self.shift_subtitle_offset(SUBTITLE_OFFSET_STEP_MS))
        sub_menu.addAction(shift_later)

        reset_offset = QAction("Reset Subtitle Offset (0ms)", self)
        reset_offset.triggered.connect(self.reset_subtitle_offset)
        sub_menu.addAction(reset_offset)

        # View menu
        view_menu = menu_bar.addMenu("&View")
        fullscreen_action = QAction("&Fullscreen", self)
        fullscreen_action.triggered.connect(self.toggle_fullscreen)
        view_menu.addAction(fullscreen_action)

    def _build_shortcuts(self) -> None:
        shortcuts = [
            (Qt.Key.Key_Space, self.mpv_service.toggle_pause),
            (Qt.Key.Key_F, self.toggle_fullscreen),
            (Qt.Key.Key_Escape, self._exit_fullscreen),
            (Qt.Key.Key_M, self.mpv_service.toggle_mute),
            (Qt.Key.Key_Up, lambda: self._adjust_volume(VOLUME_STEP)),
            (Qt.Key.Key_Down, lambda: self._adjust_volume(-VOLUME_STEP)),
            (Qt.Key.Key_BracketLeft, lambda: self._step_speed(-1)),
            (Qt.Key.Key_BracketRight, lambda: self._step_speed(1)),
            # Subtitle navigation & learning modes
            (Qt.Key.Key_A, self.jump_previous_cue),
            (Qt.Key.Key_S, self.repeat_current_cue),
            (Qt.Key.Key_D, self.jump_next_cue),
            (Qt.Key.Key_Left, self._on_left_key),
            (Qt.Key.Key_Right, self._on_right_key),
            ("Shift+Left", lambda: self.mpv_service.seek_relative(-SEEK_STEP_SECONDS)),
            ("Shift+Right", lambda: self.mpv_service.seek_relative(SEEK_STEP_SECONDS)),
            (Qt.Key.Key_P, lambda: self.state.set_auto_pause_enabled(not self.state.auto_pause_enabled)),
            (Qt.Key.Key_L, lambda: self.state.set_line_loop_enabled(not self.state.line_loop_enabled)),
            (Qt.Key.Key_B, lambda: self.state.set_blur_enabled(not self.state.blur_enabled)),
            (Qt.Key.Key_Z, lambda: self.shift_subtitle_offset(-SUBTITLE_OFFSET_STEP_MS)),
            (Qt.Key.Key_X, lambda: self.shift_subtitle_offset(SUBTITLE_OFFSET_STEP_MS)),
        ]
        for key, handler in shortcuts:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(handler)

    def _connect_signals(self) -> None:
        # UI -> mpv / state
        self.control_bar.play_pause_clicked.connect(self.mpv_service.toggle_pause)
        self.control_bar.seek_requested.connect(self.mpv_service.seek)
        self.control_bar.seek_scrub_requested.connect(lambda pos: self.mpv_service.seek(pos, exact=False))
        self.control_bar.speed_selected.connect(self.mpv_service.set_speed)
        self.control_bar.volume_changed.connect(self.mpv_service.set_volume)
        self.control_bar.mute_toggled.connect(self.mpv_service.toggle_mute)
        self.control_bar.audio_track_selected.connect(self.mpv_service.set_audio_track)
        self.control_bar.fullscreen_toggled.connect(self.toggle_fullscreen)
        self.control_bar.blur_toggled.connect(self.state.set_blur_enabled)
        self.control_bar.auto_pause_toggled.connect(self.state.set_auto_pause_enabled)
        self.control_bar.line_loop_toggled.connect(self.state.set_line_loop_enabled)

        self.subtitle_overlay.word_clicked.connect(self._on_subtitle_word_clicked)
        self.lookup_popup.status_selected.connect(self._on_vocab_status_selected)
        self.lookup_popup.open_settings_requested.connect(self.open_settings_dialog)

        # State -> UI / sync engine
        self.state.file_loaded.connect(self._on_file_loaded)
        self.state.playback_state_changed.connect(self._on_playback_state_changed)
        self.state.time_pos_changed.connect(self._on_time_pos_changed)
        self.state.duration_changed.connect(self.control_bar.set_duration)
        self.state.volume_changed.connect(self.control_bar.set_volume)
        self.state.mute_changed.connect(self.control_bar.set_muted)
        self.state.speed_changed.connect(self._on_speed_changed)
        self.state.audio_tracks_changed.connect(self._on_audio_tracks_changed)
        self.state.blur_mode_changed.connect(self._on_blur_mode_changed)
        self.state.auto_pause_changed.connect(self._on_auto_pause_changed)
        self.state.line_loop_changed.connect(self._on_line_loop_changed)
        self.state.sub_offset_changed.connect(self._on_sub_offset_changed)
        self.state.gender_highlight_changed.connect(self._on_gender_highlight_changed)
        self.state.vocabulary_changed.connect(self._refresh_vocabulary_highlighting)

    def _prompt_open_file(self) -> None:
        patterns = " ".join(f"*{ext}" for ext in SUPPORTED_VIDEO_EXTENSIONS)
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Video File",
            "",
            f"Video Files ({patterns});;All Files (*)",
        )
        if file_path:
            self.open_file(file_path)

    def _prompt_open_subtitle(self, role: str) -> None:
        label = "German (Primary)" if role == "primary" else "English (Secondary)"
        start_dir = str(Path(self.state.current_file).parent) if self.state.current_file else ""
        patterns = " ".join(f"*{ext}" for ext in SUPPORTED_SUBTITLE_EXTENSIONS)
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            f"Open {label} Subtitle",
            start_dir,
            f"Subtitle Files ({patterns});;All Files (*)",
        )
        if file_path:
            self.load_subtitle_file(file_path, role=role, persist=True)

    def open_file(self, path: str | Path) -> None:
        resolved = os.path.abspath(os.path.normpath(str(path)))
        if not os.path.isfile(resolved):
            return
        self._save_current_position()
        saved_pos = self.db_service.get_last_position(resolved)
        self.mpv_service.load_file(resolved, start_pos=saved_pos)
        self._load_subtitles_for_video(resolved)
        self._probe_embedded_subtitles(resolved)

    def _load_subtitles_for_video(self, video_path: str) -> None:
        self._primary_track = SubtitleTrack()
        self._secondary_track = SubtitleTrack()
        self._active_primary_idx = None
        self._last_auto_paused_idx = None
        self._loop_cue_index = None
        self.subtitle_overlay.clear()

        sub_settings = self.db_service.get_subtitle_settings(video_path)
        self.state.set_sub_offset_ms(sub_settings["sub_offset_ms"])
        self.control_bar.set_sub_offset_ms(sub_settings["sub_offset_ms"])

        primary_path = sub_settings["primary_sub_path"]
        secondary_path = sub_settings["secondary_sub_path"]

        if not primary_path or not os.path.isfile(primary_path) or not secondary_path or not os.path.isfile(secondary_path):
            auto_primary, auto_secondary = discover_sidecar_subtitles(video_path)
            if (not primary_path or not os.path.isfile(primary_path)) and auto_primary is not None:
                primary_path = str(auto_primary)
            if (not secondary_path or not os.path.isfile(secondary_path)) and auto_secondary is not None:
                secondary_path = str(auto_secondary)

        loaded_msgs: list[str] = []
        if primary_path and os.path.isfile(primary_path):
            if self.load_subtitle_file(primary_path, role="primary", persist=False):
                loaded_msgs.append("DE")
        if secondary_path and os.path.isfile(secondary_path):
            if self.load_subtitle_file(secondary_path, role="secondary", persist=False):
                loaded_msgs.append("EN")

        if loaded_msgs:
            self.control_bar.show_status(f"Loaded subtitles: {' + '.join(loaded_msgs)}")

    def load_subtitle_file(self, path: str | Path, role: str = "primary", persist: bool = True) -> bool:
        resolved = os.path.abspath(os.path.normpath(str(path)))
        if not os.path.isfile(resolved):
            return False
        try:
            cues = load_subtitles(resolved, tokenize=(role == "primary"))
        except Exception as exc:
            self.control_bar.show_status(f"Subtitle error: {exc}", timeout_ms=4000)
            return False

        track = SubtitleTrack(cues)
        if role == "primary":
            self._primary_track = track
            self._active_primary_idx = None
            self._last_auto_paused_idx = None
            self._loop_cue_index = None
            self.state.set_primary_sub(resolved, len(track))
            if persist and self.state.current_file:
                self.db_service.save_subtitle_settings(self.state.current_file, primary_sub_path=resolved)
        else:
            self._secondary_track = track
            self.state.set_secondary_sub(resolved, len(track))
            if persist and self.state.current_file:
                self.db_service.save_subtitle_settings(self.state.current_file, secondary_sub_path=resolved)

        self._sync_subtitles(self.mpv_service.get_time_pos())
        return True

    def _probe_embedded_subtitles(self, video_path: str) -> None:
        if self._extract_sub_menu is None:
            return
        self._extract_sub_menu.clear()
        self._extract_sub_menu.setEnabled(False)

        if not video_path.lower().endswith(".mkv") or not is_ffprobe_available():
            return

        if self._list_worker is not None and self._list_worker.isRunning():
            self._list_worker.quit()
            self._list_worker.wait(500)

        self._list_worker = SubTrackListWorker(video_path, self)
        self._list_worker.tracks_ready.connect(self._on_embedded_tracks_ready)
        self._list_worker.error_occurred.connect(
            lambda msg: self.control_bar.show_status(f"Probe failed: {msg}", timeout_ms=3500)
        )
        self._list_worker.start()

    def _on_embedded_tracks_ready(self, video_path: str, tracks: list[EmbeddedSubtitleTrack]) -> None:
        if self._extract_sub_menu is None:
            return
        if self.state.current_file and os.path.normcase(video_path) != os.path.normcase(self.state.current_file):
            return

        self._extract_sub_menu.clear()
        text_tracks = [t for t in tracks if t.is_text]
        if not text_tracks:
            self._extract_sub_menu.setEnabled(False)
            return

        self._extract_sub_menu.setEnabled(is_ffmpeg_available())
        for track in text_tracks:
            parts = [f"Stream {track.stream_index}"]
            if track.language:
                parts.append(track.language.upper())
            if track.title:
                parts.append(track.title)
            parts.append(f"({track.codec_name})")
            track_menu = self._extract_sub_menu.addMenu(" — ".join(parts))

            as_primary = QAction("Load as German (Primary)", self)
            as_primary.triggered.connect(
                lambda _checked, vp=video_path, idx=track.stream_index: self._extract_embedded_track(vp, idx, "primary")
            )
            track_menu.addAction(as_primary)

            as_secondary = QAction("Load as English (Secondary)", self)
            as_secondary.triggered.connect(
                lambda _checked, vp=video_path, idx=track.stream_index: self._extract_embedded_track(vp, idx, "secondary")
            )
            track_menu.addAction(as_secondary)

    def _extract_embedded_track(self, video_path: str, stream_index: int, role: str) -> None:
        if not is_ffmpeg_available():
            self.control_bar.show_status("ffmpeg not found on PATH", timeout_ms=3500)
            return
        EXTRACTED_SUBS_DIR.mkdir(parents=True, exist_ok=True)
        safe_stem = Path(video_path).stem
        out_path = EXTRACTED_SUBS_DIR / f"{safe_stem}.stream{stream_index}.{role}.srt"
        self.control_bar.show_status(f"Extracting subtitle stream {stream_index}...", timeout_ms=0)

        worker = SubTrackExtractWorker(video_path, stream_index, out_path, role, self)
        worker.extracted.connect(self._on_embedded_track_extracted)
        worker.error_occurred.connect(
            lambda msg: self.control_bar.show_status(f"Extract failed: {msg}", timeout_ms=4000)
        )
        worker.finished.connect(lambda w=worker: self._extract_workers.remove(w) if w in self._extract_workers else None)
        self._extract_workers.append(worker)
        worker.start()

    def _on_embedded_track_extracted(self, role: str, out_path: str) -> None:
        if self.load_subtitle_file(out_path, role=role, persist=True):
            label = "German" if role == "primary" else "English"
            self.control_bar.show_status(f"Extracted & loaded {label} subtitles")

    def _effective_sub_time(self, time_pos: float) -> float:
        return time_pos - (self.state.sub_offset_ms / 1000.0)

    def _cue_to_media_time(self, cue_time: float) -> float:
        return max(0.0, cue_time + (self.state.sub_offset_ms / 1000.0))

    def _on_time_pos_changed(self, pos: float) -> None:
        self.control_bar.set_time_pos(pos)
        self._sync_subtitles(pos)

    def _sync_subtitles(self, time_pos: float) -> None:
        eff_time = self._effective_sub_time(time_pos)
        primary_cue = self._primary_track.get_cue_at(eff_time)
        secondary_cue = self._secondary_track.get_cue_at(eff_time)
        prev_idx = self._active_primary_idx
        new_idx = primary_cue.index if primary_cue is not None else None

        if self.state.is_playing and self._primary_track:
            # Line Loop takes priority over Auto-Pause
            if self.state.line_loop_enabled and self._loop_cue_index is not None:
                if 0 <= self._loop_cue_index < len(self._primary_track):
                    loop_cue = self._primary_track.cues[self._loop_cue_index]
                    now = time.monotonic()
                    if (
                        eff_time >= loop_cue.end_time - _CUE_END_EPSILON
                        and now - self._last_loop_seek_ts >= 0.15
                    ):
                        self._last_loop_seek_ts = now
                        self.mpv_service.seek(self._cue_to_media_time(loop_cue.start_time))
                self.subtitle_overlay.set_cues(primary_cue, secondary_cue)
                self._active_primary_idx = new_idx
                return

            # Auto-Pause: catch stepping past previous cue end (into a gap or next cue) between ticks
            if (
                self.state.auto_pause_enabled
                and prev_idx is not None
                and prev_idx != new_idx
                and prev_idx != self._last_auto_paused_idx
                and 0 <= prev_idx < len(self._primary_track)
            ):
                prev_cue = self._primary_track.cues[prev_idx]
                if eff_time >= prev_cue.end_time - _CUE_END_EPSILON:
                    self._last_auto_paused_idx = prev_idx
                    prev_secondary = self._secondary_track.get_cue_at(prev_cue.end_time - 0.05)
                    self.subtitle_overlay.set_cues(prev_cue, prev_secondary)
                    self.mpv_service.pause()
                    return

            # Auto-Pause: catch nearing the end of the currently active cue
            if (
                self.state.auto_pause_enabled
                and primary_cue is not None
                and eff_time >= primary_cue.end_time - _CUE_END_EPSILON
                and primary_cue.index != self._last_auto_paused_idx
            ):
                self._last_auto_paused_idx = primary_cue.index
                self.subtitle_overlay.set_cues(primary_cue, secondary_cue)
                self._active_primary_idx = new_idx
                self.mpv_service.pause()
                return

        self.subtitle_overlay.set_cues(primary_cue, secondary_cue)
        if new_idx != prev_idx:
            # Leaving a cue resets auto-pause guard once we advance to a different cue
            if new_idx is not None:
                self._last_auto_paused_idx = None
            self._active_primary_idx = new_idx

    def _jump_to_cue(self, cue) -> None:
        if cue is None:
            return
        self._last_auto_paused_idx = None
        if self.state.line_loop_enabled:
            self._loop_cue_index = cue.index
        target = self._cue_to_media_time(cue.start_time)
        self.mpv_service.seek(target)
        self._sync_subtitles(target)

    def jump_previous_cue(self) -> None:
        if not self._primary_track:
            return
        eff_time = self._effective_sub_time(self.mpv_service.get_time_pos())
        self._jump_to_cue(self._primary_track.get_previous_cue(eff_time))

    def repeat_current_cue(self) -> None:
        if not self._primary_track:
            return
        eff_time = self._effective_sub_time(self.mpv_service.get_time_pos())
        self._jump_to_cue(self._primary_track.get_current_or_previous_cue(eff_time))

    def jump_next_cue(self) -> None:
        if not self._primary_track:
            return
        eff_time = self._effective_sub_time(self.mpv_service.get_time_pos())
        self._jump_to_cue(self._primary_track.get_next_cue(eff_time))

    def _on_left_key(self) -> None:
        if self._primary_track:
            self.jump_previous_cue()
        else:
            self.mpv_service.seek_relative(-SEEK_STEP_SECONDS)

    def _on_right_key(self) -> None:
        if self._primary_track:
            self.jump_next_cue()
        else:
            self.mpv_service.seek_relative(SEEK_STEP_SECONDS)

    def shift_subtitle_offset(self, delta_ms: int) -> None:
        new_offset = self.state.sub_offset_ms + int(delta_ms)
        self.state.set_sub_offset_ms(new_offset)
        if self.state.current_file:
            self.db_service.save_subtitle_settings(self.state.current_file, sub_offset_ms=new_offset)
        self._sync_subtitles(self.mpv_service.get_time_pos())
        sign = "+" if new_offset > 0 else ""
        self.control_bar.show_status(f"Subtitle offset: {sign}{new_offset}ms", timeout_ms=2000)

    def reset_subtitle_offset(self) -> None:
        self.state.set_sub_offset_ms(0)
        if self.state.current_file:
            self.db_service.save_subtitle_settings(self.state.current_file, sub_offset_ms=0)
        self._sync_subtitles(self.mpv_service.get_time_pos())
        self.control_bar.show_status("Subtitle offset reset (0ms)", timeout_ms=2000)

    def _on_blur_mode_changed(self, enabled: bool) -> None:
        self.subtitle_overlay.set_blur_enabled(enabled)
        self.control_bar.set_blur_enabled(enabled)
        if self._blur_action is not None:
            self._blur_action.setChecked(enabled)

    def _on_auto_pause_changed(self, enabled: bool) -> None:
        self.control_bar.set_auto_pause_enabled(enabled)
        if self._auto_pause_action is not None:
            self._auto_pause_action.setChecked(enabled)
        self._last_auto_paused_idx = None
        self.control_bar.show_status(f"Auto-Pause: {'ON' if enabled else 'OFF'}", timeout_ms=1800)

    def _on_line_loop_changed(self, enabled: bool) -> None:
        self.control_bar.set_line_loop_enabled(enabled)
        if self._line_loop_action is not None:
            self._line_loop_action.setChecked(enabled)
        if enabled and self._primary_track:
            eff_time = self._effective_sub_time(self.mpv_service.get_time_pos())
            cue = self._primary_track.get_current_or_previous_cue(eff_time)
            self._loop_cue_index = cue.index if cue is not None else None
        else:
            self._loop_cue_index = None
        self.control_bar.show_status(f"Line Loop: {'ON' if enabled else 'OFF'}", timeout_ms=1800)

    def _on_sub_offset_changed(self, offset_ms: int) -> None:
        self.control_bar.set_sub_offset_ms(offset_ms)

    def _on_subtitle_word_clicked(self, word: str, german: str, english: str) -> None:
        self.mpv_service.pause()
        self._lookup_request_id += 1
        req_id = self._lookup_request_id
        self._pending_lookup_context = (word, german)

        anchor_widget = self.subtitle_overlay.container
        anchor_pos = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() // 2, 0))
        bounds = self.geometry()

        cached = self.db_service.get_cached_lookup(word, german)
        if cached is not None:
            vocab = self.db_service.get_vocab_by_lemma(cached.lemma)
            self.lookup_popup.show_result(cached, vocab.status if vocab is not None else None)
            self.lookup_popup.position_near(anchor_pos, bounds)
            self.lookup_popup.show()
            return

        self.lookup_popup.show_loading(word, german)
        self.lookup_popup.position_near(anchor_pos, bounds)
        self.lookup_popup.show()

        config = load_llm_config(self.db_service)
        worker = LookupWorker(req_id, config, word, german, english, self)
        worker.result_ready.connect(self._on_lookup_result_ready)
        worker.error_occurred.connect(self._on_lookup_error)
        self._lookup_worker = worker
        worker.start()

    def _on_lookup_result_ready(self, request_id: int, result: LookupResult) -> None:
        if request_id != self._lookup_request_id or self._closed:
            return
        if self._pending_lookup_context is not None:
            word, german = self._pending_lookup_context
            self.db_service.save_cached_lookup(word, german, result)
        vocab = self.db_service.get_vocab_by_lemma(result.lemma)
        self.lookup_popup.show_result(result, vocab.status if vocab is not None else None)
        anchor_widget = self.subtitle_overlay.container
        anchor_pos = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() // 2, 0))
        self.lookup_popup.position_near(anchor_pos, self.geometry())
        self._refresh_vocabulary_highlighting()

    def _on_lookup_error(self, request_id: int, error_message: str) -> None:
        if request_id != self._lookup_request_id or self._closed:
            return
        word = self._pending_lookup_context[0] if self._pending_lookup_context else ""
        self.lookup_popup.show_error(word, error_message)
        anchor_widget = self.subtitle_overlay.container
        anchor_pos = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() // 2, 0))
        self.lookup_popup.position_near(anchor_pos, self.geometry())

    def _on_vocab_status_selected(self, result: LookupResult, status: str) -> None:
        entry = self.db_service.upsert_vocab(
            lemma=result.lemma or result.word,
            status=status,
            part_of_speech=result.part_of_speech or None,
            gender=result.gender,
        )
        self.state.notify_vocabulary_changed()
        self.control_bar.show_status(f'Saved "{entry.lemma}" as {entry.status}', timeout_ms=2200)

    def _refresh_vocabulary_highlighting(self) -> None:
        self.subtitle_overlay.set_vocabulary_map(self.db_service.get_vocab_lookup_map())

    def _toggle_gender_highlight(self, enabled: bool) -> None:
        self.db_service.set_setting("gender_highlight_enabled", "1" if enabled else "0")
        self.state.set_gender_highlight_enabled(enabled)

    def _on_gender_highlight_changed(self, enabled: bool) -> None:
        self.subtitle_overlay.set_gender_highlight_enabled(enabled)
        if self._gender_highlight_action is not None:
            self._gender_highlight_action.setChecked(enabled)
        self.control_bar.show_status(f"Noun gender colors: {'ON' if enabled else 'OFF'}", timeout_ms=1800)

    def open_settings_dialog(self) -> None:
        dialog = SettingsDialog(self.db_service, self)
        if dialog.exec():
            gender_enabled = (self.db_service.get_setting("gender_highlight_enabled", "0") or "0") == "1"
            self.state.set_gender_highlight_enabled(gender_enabled)
            self.control_bar.show_status("Settings saved", timeout_ms=1800)

    def _save_current_position(self) -> None:
        if not self.state.current_file:
            return
        pos = self.mpv_service.get_time_pos()
        self.db_service.save_playback_position(self.state.current_file, pos)

    def _on_file_loaded(self, path: str) -> None:
        self.setWindowTitle(f"{os.path.basename(path)} — {APP_NAME}")

    def _on_playback_state_changed(self, playing: bool) -> None:
        self.control_bar.set_playing(playing)
        if not playing:
            self._save_current_position()

    def _on_speed_changed(self, speed: float) -> None:
        self.control_bar.set_speed(speed)
        for preset, action in self._speed_actions.items():
            action.setChecked(abs(preset - speed) < 1e-3)

    def _on_audio_tracks_changed(self, tracks: list[dict]) -> None:
        self.control_bar.set_audio_tracks(tracks)
        if self._audio_track_menu is None:
            return
        self._audio_track_menu.clear()
        self._audio_track_menu.setEnabled(bool(tracks))
        for track in tracks:
            parts = [f"Track {track['id']}"]
            if track.get("lang"):
                parts.append(track["lang"].upper())
            if track.get("title"):
                parts.append(track["title"])
            action = QAction(" — ".join(parts), self, checkable=True)
            action.setChecked(bool(track.get("selected", False)))
            tid = int(track["id"])
            action.triggered.connect(lambda _checked, track_id=tid: self.mpv_service.set_audio_track(track_id))
            self._audio_track_menu.addAction(action)

    def _adjust_volume(self, delta: int) -> None:
        self.mpv_service.set_volume(self.state.volume + delta)

    def _step_speed(self, direction: int) -> None:
        current = self.state.speed
        closest_idx = min(
            range(len(SPEED_PRESETS)),
            key=lambda i: abs(SPEED_PRESETS[i] - current),
        )
        next_idx = max(0, min(len(SPEED_PRESETS) - 1, closest_idx + direction))
        self.mpv_service.set_speed(SPEED_PRESETS[next_idx])

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self.menuBar().setVisible(False)
            self.showFullScreen()

    def _exit_fullscreen(self) -> None:
        if self.isFullScreen():
            self.menuBar().setVisible(True)
            self.showNormal()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(SUPPORTED_VIDEO_EXTENSIONS):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                local_path = url.toLocalFile()
                if local_path.lower().endswith(SUPPORTED_VIDEO_EXTENSIONS):
                    self.open_file(local_path)
                    event.acceptProposedAction()
                    return
        event.ignore()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._closed:
            self._closed = True
            self._autosave_timer.stop()
            if self._lookup_worker is not None and self._lookup_worker.isRunning():
                self._lookup_worker.quit()
                self._lookup_worker.wait(500)
            if self._list_worker is not None and self._list_worker.isRunning():
                self._list_worker.quit()
                self._list_worker.wait(500)
            for worker in list(self._extract_workers):
                if worker.isRunning():
                    worker.quit()
                    worker.wait(500)
            self._save_current_position()
            self.video_widget.shutdown()
            self.mpv_service.shutdown()
            self.db_service.close()
        super().closeEvent(event)
