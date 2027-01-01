"""libmpv playback service wrapping python-mpv with Qt state signals."""

from __future__ import annotations

import locale
import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject

from app.config import DEFAULT_VOLUME, LIBS_DIR
from app.models.state import PlayerState


def configure_mpv_environment() -> None:
    """Configure locale and Windows DLL search path before importing mpv."""
    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
    except locale.Error:
        pass

    if sys.platform == "win32" and LIBS_DIR.exists():
        libs_str = str(LIBS_DIR)
        path_env = os.environ.get("PATH", "")
        if libs_str.lower() not in path_env.lower():
            os.environ["PATH"] = libs_str + os.pathsep + path_env
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(libs_str)


configure_mpv_environment()
import mpv  # noqa: E402


class MpvService(QObject):
    """Owns the libmpv instance and synchronizes state with PlayerState."""

    def __init__(self, state: PlayerState, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self._shutdown = False
        self._pending_seek: float | None = None
        self._loading_path: str | None = None

        self._mpv = mpv.MPV(
            vo="libmpv",
            keep_open="yes",
            audio_pitch_correction="yes",
            sid="no",
            sub_visibility=False,
            hr_seek="yes",
            hr_seek_framedrop="yes",
            video_sync="audio",
            osc=False,
            osd_level=0,
        )
        self._mpv.volume = DEFAULT_VOLUME

        self._register_observers()

    @property
    def mpv(self) -> mpv.MPV:
        return self._mpv

    def _register_observers(self) -> None:
        @self._mpv.event_callback("file-loaded")
        def _on_file_loaded(_event) -> None:
            if self._shutdown:
                return
            if self._loading_path is not None:
                self.state.set_current_file(self._loading_path)
            if self._pending_seek is not None and self._pending_seek > 0.0:
                target = self._pending_seek
                self._pending_seek = None
                try:
                    duration = self._mpv.duration
                    if duration is not None and duration > 0:
                        target = min(target, max(0.0, float(duration) - 0.1))
                    self._mpv.seek(target, reference="absolute", precision="exact")
                except Exception:
                    pass
            else:
                self._pending_seek = None

        @self._mpv.property_observer("time-pos")
        def _on_time_pos(_name, value) -> None:
            if not self._shutdown and value is not None:
                self.state.set_time_pos(float(value))

        @self._mpv.property_observer("duration")
        def _on_duration(_name, value) -> None:
            if not self._shutdown and value is not None:
                self.state.set_duration(float(value))

        @self._mpv.property_observer("pause")
        def _on_pause(_name, value) -> None:
            if not self._shutdown and value is not None:
                self.state.set_playing(not bool(value))

        @self._mpv.property_observer("volume")
        def _on_volume(_name, value) -> None:
            if not self._shutdown and value is not None:
                self.state.set_volume(int(round(float(value))))

        @self._mpv.property_observer("mute")
        def _on_mute(_name, value) -> None:
            if not self._shutdown and value is not None:
                self.state.set_muted(bool(value))

        @self._mpv.property_observer("speed")
        def _on_speed(_name, value) -> None:
            if not self._shutdown and value is not None:
                self.state.set_speed(float(value))

        @self._mpv.property_observer("track-list")
        def _on_track_list(_name, value) -> None:
            if self._shutdown or not value:
                return
            audio_tracks = []
            for track in value:
                if track.get("type") == "audio":
                    audio_tracks.append(
                        {
                            "id": int(track.get("id", 0)),
                            "title": str(track.get("title") or ""),
                            "lang": str(track.get("lang") or ""),
                            "selected": bool(track.get("selected", False)),
                        }
                    )
            self.state.set_audio_tracks(audio_tracks)

    def load_file(self, path: str | Path, start_pos: float = 0.0) -> None:
        if self._shutdown:
            return
        resolved = os.path.abspath(os.path.normpath(str(path)))
        self._loading_path = resolved
        self._pending_seek = float(start_pos) if start_pos > 0.0 else None
        self._mpv.loadfile(resolved)
        self._mpv.pause = False

    def play(self) -> None:
        if not self._shutdown:
            self._mpv.pause = False

    def pause(self) -> None:
        if not self._shutdown:
            self._mpv.pause = True

    def toggle_pause(self) -> None:
        if not self._shutdown:
            self._mpv.pause = not bool(self._mpv.pause)

    def seek(self, seconds: float, exact: bool = True) -> None:
        if self._shutdown:
            return
        target = max(0.0, float(seconds))
        if self.state.duration > 0.0:
            target = min(target, self.state.duration)
        precision = "exact" if exact else "keyframes"
        try:
            self._mpv.seek(target, reference="absolute", precision=precision)
        except Exception:
            pass

    def seek_relative(self, delta: float) -> None:
        if self._shutdown:
            return
        try:
            self._mpv.seek(float(delta), reference="relative", precision="exact")
        except Exception:
            pass

    def set_volume(self, volume: int) -> None:
        if not self._shutdown:
            clamped = max(0, min(100, int(volume)))
            self._mpv.volume = clamped

    def toggle_mute(self) -> None:
        if not self._shutdown:
            self._mpv.mute = not bool(self._mpv.mute)

    def set_speed(self, speed: float) -> None:
        if not self._shutdown:
            clamped = max(0.25, min(4.0, float(speed)))
            self._mpv.speed = clamped

    def set_audio_track(self, track_id: int) -> None:
        if not self._shutdown:
            self._mpv.aid = int(track_id)

    def get_time_pos(self) -> float:
        if self._shutdown:
            return 0.0
        try:
            pos = self._mpv.time_pos
            return max(0.0, float(pos)) if pos is not None else self.state.time_pos
        except Exception:
            return self.state.time_pos

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        try:
            self._mpv.terminate()
        except Exception:
            pass
