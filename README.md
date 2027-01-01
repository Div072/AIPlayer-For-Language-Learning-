# AIPlayer — German-Learning Media Player

A local desktop media player built for learning German through movies and TV shows. It uses **decoupled playback**: `libmpv` handles universal video/audio decoding (`.mkv`, `.mp4`, `.webm`, `.avi`), while a custom **PySide6 (Qt6)** OpenGL overlay renders interactive dual subtitles directly on top with zero Z-order clipping.

---

## Features

### Playback & UX
- Open local videos via `Ctrl+O`, CLI argument, or drag-and-drop (also accepts dropped `.srt` / `.vtt` subtitle files).
- **Click video** to play/pause, **double-click** for fullscreen, **mouse wheel** for volume (`±5%`), with auto-hiding fullscreen controls/cursor and top-center OSD feedback.
- Pitch-corrected playback speed presets (`0.75x`, `0.85x`, `1.0x`, `1.25x`), audio track selector for dual-audio `.mkv` files, and persistent volume/resume position per file in SQLite.

### Interactive Dual Subtitles & Navigation
- Loads external `.srt` / `.vtt` files, auto-discovers sidecar German/English files (`*.de.srt`, `*.en.srt`, `*.v3turbo.de.srt`, etc.), or extracts embedded `.mkv` subtitle tracks via `ffmpeg`.
- Clickable German words + **`Shift+Click`** multi-word phrase lookup (click first word with `Shift`, then last word with `Shift`).
- English subtitle line is **blurred by default** and temporarily reveals on hover (or toggle via `B`).
- Binary-search (`bisect`) subtitle sync with `±100ms` offset (`Z` / `X`), **Auto-Pause** (`P`), **Line Loop** (`L`), font scaling (`Ctrl+=` / `Ctrl+-` / `Ctrl+0`), and a searchable **Transcript** sidebar (`T`).

### Context-Aware AI Lookup & Vocabulary Tracking
- Configurable provider in **File → Settings (`Ctrl+,`)**: **Ollama (Local)** preconfigured with laptop-friendly **`qwen2.5:3b`**, plus **Gemini** and **OpenAI**.
- Silent background Ollama pre-warm on video open + HDD-safe cold-load timeout (`10s` connect / `300s` read) and `keep_alive: "15m"` for sub-second warm lookups.
- Strict JSON breakdown cached in SQLite (`LOOKUP_CACHE_VERSION = 5`) with manual **`↻`** re-lookup button:
  - Nouns always include **`der` / `die` / `das`** articles, synced gender colors, and **plural forms** (`die ...`).
  - Verbs are deterministically verified against [app/data/irregular_verbs.json](app/data/irregular_verbs.json) (**194+ base and dynamically synthesized prefixed German verbs**), showing `regular` / `irregular` and exact `Präsens · Präteritum · Perfekt` forms.
  - Multi-word phrases translate the **entire expression** rather than a single word.
- Dynamic non-clipping lookup popup with **New / Learning / Known** buttons, live subtitle highlighting, optional noun gender colors, optional auto-resume on close, and a dockable **Vocabulary Drawer (`V`)** with search, status filter, inline edits, delete, and UTF-8-BOM CSV export.

### One-Click Anki Export & Local Whisper ASR
- **AnkiConnect Export:** Clicking **Export to Anki** clips the cue's audio (`.mp3`, `±0.2s` padding) via `ffmpeg` and pushes a streamlined card (target word with `der`/`die`/`das` + German sentence on Front; meaning, plural form / irregular verb forms, and English translation on Back—no bloated screenshots) to AnkiConnect (`http://127.0.0.1:8765`, default deck **`movies_german`**, auto-created if missing).
- **Local Whisper ASR:** **Subtitles → Generate German Subtitles (Whisper ASR)...** extracts 16kHz mono `.wav`, runs `faster-whisper` (`language="de"`, `vad_filter=True`) with progress & Cancel support, writes `<video>.whisper.de.srt`, and auto-loads it. **All Whisper model files are stored strictly inside `models/whisper/` on this disk.**

---

## Quick Start (Windows)

```powershell
# 1. Create virtualenv and install Python dependencies
uv venv .venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 2. Place libmpv-2.dll in libs\libmpv-2.dll
#    (e.g. from https://github.com/shinchiro/mpv-winbuild-cmake/releases)

# 3. Ensure ffmpeg & ffprobe are on PATH (for MKV extraction, Anki audio, Whisper)

# 4. (Optional) Local AI via Ollama
#    Install from https://ollama.com, optionally store models inside this folder:
setx OLLAMA_MODELS "F:\code\AIPlayer\models\ollama"
ollama pull qwen2.5:3b

# 5. (Optional) AnkiConnect
#    Install Anki Desktop -> Tools -> Add-ons -> Get Add-ons -> code: 2055492159

# 6. Run the player
.venv\Scripts\python.exe main.py
# Or open a file directly:
.venv\Scripts\python.exe main.py "path\to\episode.mkv"
```

Run tests:
```powershell
.venv\Scripts\python.exe -m pytest -v
```

---

## Android / Mobile Browser via Jellyfin

Use all AIPlayer features (dual subtitles, tappable German words & phrases, blurred English, homeserver Ollama `qwen2.5:3b` + `irregular_verbs.json`, shared vocabulary DB, and AnkiConnect export) from **Android Chrome** connected to your homeserver over home Wi-Fi or **Tailscale**:

```powershell
# Start the mobile companion server on your homeserver PC
.venv\Scripts\python.exe web_server.py
```

Open the printed URL (e.g. `http://192.168.x.x:8000` or your Tailscale IP) in Chrome on Android, connect your Jellyfin account, and optionally tap **⋮ → Add to Home screen** to launch it like a native app. Videos stream via Jellyfin HLS transcoding so `.mkv` / x265 / AC3 play smoothly in mobile browsers.

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| `Space` / Click video | Play / Pause |
| `F` / Double-click video | Toggle Fullscreen (`Esc` exits) |
| `M` / Scroll wheel | Mute / Adjust volume (`±5%`) |
| `Up` / `Down` | Volume `+5%` / `-5%` |
| `[` / `]` | Step playback speed presets |
| `A` / `Left` | Previous German subtitle line (`-5s` when no subtitles) |
| `S` | Repeat current German subtitle line |
| `D` / `Right` | Next German subtitle line (`+5s` when no subtitles) |
| `Shift+Left` / `Shift+Right` | Relative seek `-5s` / `+5s` |
| `P` | Toggle Auto-Pause mode |
| `L` | Toggle Line Loop mode |
| `B` | Toggle English subtitle blur |
| `Z` / `X` | Shift subtitle offset `-100ms` / `+100ms` |
| `V` / `T` | Toggle Vocabulary Drawer / Transcript Sidebar |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` | Larger / Smaller / Reset subtitle font size |
| `Ctrl+1` / `Ctrl+2` | Load external German / English subtitle file |
| `Shift+Click` (two words) | Look up a multi-word German phrase |
| `Ctrl+O` / `Ctrl+,` / `Ctrl+Q` | Open video / Settings / Quit |
