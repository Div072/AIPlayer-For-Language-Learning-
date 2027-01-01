"""Reactive playback and learning state backed by Qt signals."""

from PySide6.QtCore import QObject, Signal

from app.config import DEFAULT_VOLUME


class PlayerState(QObject):
    """Holds current playback state and notifies listeners via Qt signals."""

    file_loaded = Signal(str)
    playback_state_changed = Signal(bool)  # True = playing, False = paused
    time_pos_changed = Signal(float)
    duration_changed = Signal(float)
    volume_changed = Signal(int)
    mute_changed = Signal(bool)
    speed_changed = Signal(float)
    audio_tracks_changed = Signal(list)  # list[dict]
    primary_sub_loaded = Signal(str, int)  # (path, cue_count)
    secondary_sub_loaded = Signal(str, int)  # (path, cue_count)
    sub_offset_changed = Signal(int)  # milliseconds
    blur_mode_changed = Signal(bool)
    auto_pause_changed = Signal(bool)
    line_loop_changed = Signal(bool)
    gender_highlight_changed = Signal(bool)
    vocabulary_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.current_file: str | None = None
        self.is_playing: bool = False
        self.time_pos: float = 0.0
        self.duration: float = 0.0
        self.volume: int = DEFAULT_VOLUME
        self.is_muted: bool = False
        self.speed: float = 1.0
        self.audio_tracks: list[dict] = []
        self.primary_sub_path: str | None = None
        self.secondary_sub_path: str | None = None
        self.sub_offset_ms: int = 0
        self.blur_enabled: bool = True
        self.auto_pause_enabled: bool = False
        self.line_loop_enabled: bool = False
        self.gender_highlight_enabled: bool = False

    def set_current_file(self, path: str) -> None:
        self.current_file = path
        self.file_loaded.emit(path)

    def set_playing(self, playing: bool) -> None:
        if self.is_playing != playing:
            self.is_playing = playing
            self.playback_state_changed.emit(playing)

    def set_time_pos(self, pos: float) -> None:
        pos = max(0.0, float(pos))
        self.time_pos = pos
        self.time_pos_changed.emit(pos)

    def set_duration(self, duration: float) -> None:
        duration = max(0.0, float(duration))
        self.duration = duration
        self.duration_changed.emit(duration)

    def set_volume(self, volume: int) -> None:
        volume = max(0, min(100, int(volume)))
        if self.volume != volume:
            self.volume = volume
            self.volume_changed.emit(volume)

    def set_muted(self, muted: bool) -> None:
        muted = bool(muted)
        if self.is_muted != muted:
            self.is_muted = muted
            self.mute_changed.emit(muted)

    def set_speed(self, speed: float) -> None:
        speed = float(speed)
        if abs(self.speed - speed) > 1e-4:
            self.speed = speed
            self.speed_changed.emit(speed)

    def set_audio_tracks(self, tracks: list[dict]) -> None:
        if self.audio_tracks != tracks:
            self.audio_tracks = tracks
            self.audio_tracks_changed.emit(tracks)

    def set_primary_sub(self, path: str | None, cue_count: int) -> None:
        self.primary_sub_path = path
        self.primary_sub_loaded.emit(path or "", int(cue_count))

    def set_secondary_sub(self, path: str | None, cue_count: int) -> None:
        self.secondary_sub_path = path
        self.secondary_sub_loaded.emit(path or "", int(cue_count))

    def set_sub_offset_ms(self, offset_ms: int) -> None:
        offset_ms = int(offset_ms)
        if self.sub_offset_ms != offset_ms:
            self.sub_offset_ms = offset_ms
            self.sub_offset_changed.emit(offset_ms)

    def set_blur_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.blur_enabled != enabled:
            self.blur_enabled = enabled
            self.blur_mode_changed.emit(enabled)

    def set_auto_pause_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.auto_pause_enabled != enabled:
            self.auto_pause_enabled = enabled
            self.auto_pause_changed.emit(enabled)

    def set_line_loop_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.line_loop_enabled != enabled:
            self.line_loop_enabled = enabled
            self.line_loop_changed.emit(enabled)

    def set_gender_highlight_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.gender_highlight_enabled != enabled:
            self.gender_highlight_enabled = enabled
            self.gender_highlight_changed.emit(enabled)

    def notify_vocabulary_changed(self) -> None:
        self.vocabulary_changed.emit()
