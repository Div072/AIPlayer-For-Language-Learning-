"""FastAPI companion server exposing Jellyfin streaming, dual subtitles, Ollama lookup, vocab, and Anki export for Android browsers."""

from __future__ import annotations

import re
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import DB_PATH
from app.models.subtitle import LookupResult
from app.services.anki_service import (
    DEFAULT_ANKI_BACK_FIELD,
    DEFAULT_ANKI_DECK,
    DEFAULT_ANKI_FRONT_FIELD,
    DEFAULT_ANKI_NOTE_TYPE,
    DEFAULT_ANKI_URL,
    export_flashcard,
    load_anki_config,
    sync_anki,
)
from app.services.db_service import DBService
from app.services.ffmpeg_service import clip_audio, is_ffmpeg_available
from app.services.jellyfin_service import (
    JellyfinConfig,
    authenticate,
    build_direct_stream_url,
    build_hls_path,
    fetch_subtitle_srt,
    find_dual_subtitle_streams,
    get_audio_streams,
    get_item_details,
    get_items,
    get_libraries,
    load_jellyfin_config,
    report_progress,
    save_jellyfin_config,
)
from app.services.llm_service import (
    DEFAULT_PROVIDER,
    load_llm_config,
    query_llm,
    warmup_ollama,
)
from app.services.subtitle_service import parse_srt, tokenize_german

_STATIC_DIR = Path(__file__).resolve().parent / "static"


class JellyfinLoginRequest(BaseModel):
    server_url: str
    username: str
    password: str = ""


class ProgressRequest(BaseModel):
    position_seconds: float
    is_paused: bool = False
    stopped: bool = False


class LookupRequest(BaseModel):
    word: str
    german_sentence: str
    english_sentence: str = ""
    force_refresh: bool = False


class VocabUpsertRequest(BaseModel):
    lemma: str
    status: str
    part_of_speech: str | None = None
    gender: str | None = None


class AnkiExportRequest(BaseModel):
    result: dict[str, Any]
    german_sentence: str
    english_sentence: str = ""
    item_id: str | None = None
    media_source_id: str | None = None
    cue_start: float | None = None
    cue_end: float | None = None


class SettingsUpdateRequest(BaseModel):
    llm_provider: str | None = None
    llm_model: str | None = None
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    gender_highlight_enabled: bool | None = None
    auto_resume_on_lookup_close: bool | None = None
    anki_url: str | None = None
    anki_deck: str | None = None
    anki_note_type: str | None = None
    anki_front_field: str | None = None
    anki_back_field: str | None = None


def _rewrite_m3u8(playlist_text: str, base_proxy_dir: str) -> str:
    """Rewrite relative/absolute HLS segment & playlist lines to route through /api/jellyfin/proxy/."""
    lines: list[str] = []
    for raw_line in playlist_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            lines.append(raw_line)
            continue
        if line.startswith("/api/jellyfin/proxy/"):
            lines.append(line)
        elif line.startswith(("http://", "https://")):
            # Leave external absolute URLs untouched if any
            lines.append(line)
        elif line.startswith("/"):
            lines.append(f"/api/jellyfin/proxy/{line.lstrip('/')}")
        else:
            lines.append(f"{base_proxy_dir}{line}")
    return "\n".join(lines) + "\n"


def _serialize_cues(srt_text: str, tokenize: bool) -> list[dict[str, Any]]:
    cues = parse_srt(srt_text, tokenize=False)
    output: list[dict[str, Any]] = []
    for cue in cues:
        entry: dict[str, Any] = {
            "index": cue.index,
            "start_time": round(cue.start_time, 3),
            "end_time": round(cue.end_time, 3),
            "text": cue.text,
        }
        if tokenize:
            entry["tokens"] = [
                {"text": t.text, "is_word": t.is_word, "clean_word": t.clean_word}
                for t in tokenize_german(cue.text)
            ]
        output.append(entry)
    return output


def create_app(db_path: Path | str | None = None) -> FastAPI:
    """Create the FastAPI companion web application."""
    resolved_db = Path(db_path) if db_path is not None else DB_PATH
    app = FastAPI(title="AIPlayer Mobile Companion")

    def _open_db() -> DBService:
        return DBService(resolved_db)

    def _require_jf(db: DBService) -> JellyfinConfig:
        cfg = load_jellyfin_config(db)
        if cfg is None:
            raise HTTPException(status_code=401, detail="Not connected to Jellyfin.")
        return cfg

    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(str(_STATIC_DIR / "index.html"))

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(str(_STATIC_DIR / "manifest.json"), media_type="application/manifest+json")

    @app.get("/api/jellyfin/status")
    def jf_status() -> dict[str, Any]:
        db = _open_db()
        try:
            cfg = load_jellyfin_config(db)
            if cfg is None:
                return {"connected": False, "server_url": "", "username": ""}
            return {
                "connected": True,
                "server_url": cfg.server_url,
                "username": cfg.username,
            }
        finally:
            db.close()

    @app.post("/api/jellyfin/login")
    def jf_login(req: JellyfinLoginRequest) -> dict[str, Any]:
        try:
            cfg = authenticate(req.server_url, req.username, req.password)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        db = _open_db()
        try:
            save_jellyfin_config(db, cfg)
            return {
                "connected": True,
                "server_url": cfg.server_url,
                "username": cfg.username,
            }
        finally:
            db.close()

    @app.get("/api/jellyfin/libraries")
    def jf_libraries() -> dict[str, Any]:
        db = _open_db()
        try:
            cfg = _require_jf(db)
            return {"items": get_libraries(cfg)}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        finally:
            db.close()

    @app.get("/api/jellyfin/items")
    def jf_items(parent_id: str = Query(...)) -> dict[str, Any]:
        db = _open_db()
        try:
            cfg = _require_jf(db)
            return {"items": get_items(cfg, parent_id)}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        finally:
            db.close()

    @app.get("/api/jellyfin/image/{item_id}")
    def jf_image(item_id: str) -> Response:
        db = _open_db()
        try:
            cfg = _require_jf(db)
            url = f"{cfg.server_url}/Items/{item_id}/Images/Primary"
            with httpx.Client(timeout=10.0) as client:
                r = client.get(
                    url,
                    params={"maxWidth": 360, "quality": 85},
                    headers={
                        "Authorization": f'MediaBrowser Client="AIPlayer", Device="WebCompanion", DeviceId="aiplayer-jellyfin-companion", Version="1.0.0", Token="{cfg.access_token}"',
                        "X-Emby-Token": cfg.access_token,
                    },
                )
            if r.status_code >= 400:
                raise HTTPException(status_code=404, detail="Image not found")
            return Response(content=r.content, media_type=r.headers.get("content-type", "image/jpeg"))
        finally:
            db.close()

    @app.get("/api/jellyfin/item/{item_id}/playback")
    def jf_playback(item_id: str, audio_stream_index: int | None = Query(None)) -> dict[str, Any]:
        db = _open_db()
        try:
            cfg = _require_jf(db)
            details = get_item_details(cfg, item_id)
            sources = details.get("MediaSources") or []
            if not sources:
                raise HTTPException(status_code=404, detail="No media source found for item.")
            media_source_id = str(sources[0]["Id"])

            primary_stream, secondary_stream = find_dual_subtitle_streams(details)
            de_cues: list[dict[str, Any]] = []
            en_cues: list[dict[str, Any]] = []

            if primary_stream is not None:
                try:
                    de_srt = fetch_subtitle_srt(cfg, item_id, media_source_id, int(primary_stream["Index"]))
                    de_cues = _serialize_cues(de_srt, tokenize=True)
                except Exception:
                    de_cues = []

            if secondary_stream is not None:
                try:
                    en_srt = fetch_subtitle_srt(cfg, item_id, media_source_id, int(secondary_stream["Index"]))
                    en_cues = _serialize_cues(en_srt, tokenize=False)
                except Exception:
                    en_cues = []

            user_data = details.get("UserData") or {}
            ticks = float(user_data.get("PlaybackPositionTicks") or 0.0)
            resume_sec = round(ticks / 10_000_000.0, 2) if ticks > 0 else 0.0

            hls_path = build_hls_path(item_id, media_source_id, audio_stream_index=audio_stream_index)
            vocab_map = {
                k: {"lemma": v.lemma, "status": v.status, "gender": v.gender}
                for k, v in db.get_vocab_lookup_map().items()
            }

            llm_cfg = load_llm_config(db)
            if llm_cfg.provider == "ollama" and llm_cfg.model:
                threading.Thread(target=warmup_ollama, args=(llm_cfg,), daemon=True).start()

            return {
                "item_id": item_id,
                "name": str(details.get("Name") or ""),
                "series_name": str(details.get("SeriesName") or ""),
                "media_source_id": media_source_id,
                "hls_url": f"/api/jellyfin/proxy/{hls_path}",
                "resume_seconds": resume_sec,
                "audio_streams": get_audio_streams(details),
                "german_cues": de_cues,
                "english_cues": en_cues,
                "vocab_map": vocab_map,
                "gender_highlight_enabled": (db.get_setting("gender_highlight_enabled", "0") or "0") == "1",
                "auto_resume_on_lookup_close": (db.get_setting("auto_resume_on_lookup_close", "0") or "0") == "1",
            }
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        finally:
            db.close()

    @app.get("/api/jellyfin/proxy/{path:path}")
    def jf_proxy(path: str, request: Request) -> Response:
        db = _open_db()
        try:
            cfg = _require_jf(db)
            upstream_url = f"{cfg.server_url}/{path}"
            if request.url.query:
                upstream_url = f"{upstream_url}?{request.url.query}"
            headers = {
                "Authorization": f'MediaBrowser Client="AIPlayer", Device="WebCompanion", DeviceId="aiplayer-jellyfin-companion", Version="1.0.0", Token="{cfg.access_token}"',
                "X-Emby-Token": cfg.access_token,
            }
            with httpx.Client(timeout=30.0) as client:
                r = client.get(upstream_url, headers=headers)
            if r.status_code >= 400:
                return Response(content=r.content, status_code=r.status_code)

            content_type = r.headers.get("content-type", "application/octet-stream")
            if path.lower().endswith(".m3u8") or "mpegurl" in content_type.lower():
                parent = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
                rewritten = _rewrite_m3u8(r.text, f"/api/jellyfin/proxy/{parent}")
                return Response(content=rewritten, media_type="application/vnd.apple.mpegurl")
            return Response(content=r.content, media_type=content_type)
        finally:
            db.close()

    @app.post("/api/jellyfin/item/{item_id}/progress")
    def jf_progress(item_id: str, req: ProgressRequest) -> dict[str, bool]:
        db = _open_db()
        try:
            cfg = _require_jf(db)
            report_progress(cfg, item_id, req.position_seconds, is_paused=req.is_paused, stopped=req.stopped)
            return {"ok": True}
        finally:
            db.close()

    @app.post("/api/lookup")
    def api_lookup(req: LookupRequest) -> dict[str, Any]:
        db = _open_db()
        try:
            if req.force_refresh:
                db.delete_cached_lookup(req.word, req.german_sentence)
            else:
                cached = db.get_cached_lookup(req.word, req.german_sentence)
                if cached is not None:
                    vocab = db.get_vocab_by_lemma(cached.lemma)
                    data = cached.to_dict()
                    data["from_cache"] = True
                    data["vocab_status"] = vocab.status if vocab is not None else None
                    return data

            llm_cfg = load_llm_config(db)
            result = query_llm(llm_cfg, req.word, req.german_sentence, req.english_sentence)
            db.save_cached_lookup(req.word, req.german_sentence, result)
            vocab = db.get_vocab_by_lemma(result.lemma)
            data = result.to_dict()
            data["from_cache"] = False
            data["vocab_status"] = vocab.status if vocab is not None else None
            return data
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        finally:
            db.close()

    @app.get("/api/vocab")
    def api_list_vocab(status: str | None = Query(None), q: str = Query("")) -> dict[str, Any]:
        db = _open_db()
        try:
            entries = db.list_vocab(status=status or None, query=q)
            return {
                "items": [
                    {
                        "lemma": e.lemma,
                        "part_of_speech": e.part_of_speech,
                        "gender": e.gender,
                        "status": e.status,
                        "times_seen": e.times_seen,
                    }
                    for e in entries
                ],
                "vocab_map": {
                    k: {"lemma": v.lemma, "status": v.status, "gender": v.gender}
                    for k, v in db.get_vocab_lookup_map().items()
                },
            }
        finally:
            db.close()

    @app.post("/api/vocab")
    def api_upsert_vocab(req: VocabUpsertRequest) -> dict[str, Any]:
        db = _open_db()
        try:
            entry = db.upsert_vocab(
                lemma=req.lemma,
                status=req.status,
                part_of_speech=req.part_of_speech,
                gender=req.gender,
            )
            return {
                "entry": {
                    "lemma": entry.lemma,
                    "part_of_speech": entry.part_of_speech,
                    "gender": entry.gender,
                    "status": entry.status,
                    "times_seen": entry.times_seen,
                },
                "vocab_map": {
                    k: {"lemma": v.lemma, "status": v.status, "gender": v.gender}
                    for k, v in db.get_vocab_lookup_map().items()
                },
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            db.close()

    @app.delete("/api/vocab/{lemma:path}")
    def api_delete_vocab(lemma: str) -> dict[str, Any]:
        db = _open_db()
        try:
            db.delete_vocab(unquote(lemma))
            return {
                "ok": True,
                "vocab_map": {
                    k: {"lemma": v.lemma, "status": v.status, "gender": v.gender}
                    for k, v in db.get_vocab_lookup_map().items()
                },
            }
        finally:
            db.close()

    @app.post("/api/anki/export")
    def api_anki_export(req: AnkiExportRequest) -> dict[str, Any]:
        db = _open_db()
        try:
            anki_cfg = load_anki_config(db)
            result = LookupResult.from_dict(req.result)
            jf_cfg = load_jellyfin_config(db)

            with tempfile.TemporaryDirectory() as tmp:
                audio_path: Path | None = None
                if (
                    jf_cfg is not None
                    and req.item_id
                    and req.media_source_id
                    and req.cue_start is not None
                    and req.cue_end is not None
                    and is_ffmpeg_available()
                ):
                    try:
                        stream_url = build_direct_stream_url(jf_cfg, req.item_id, req.media_source_id)
                        audio_path = clip_audio(
                            stream_url,
                            req.cue_start,
                            req.cue_end,
                            Path(tmp) / "clip.mp3",
                        )
                    except Exception:
                        audio_path = None

                note_id = export_flashcard(
                    anki_cfg,
                    result,
                    req.german_sentence,
                    req.english_sentence,
                    audio_path=audio_path,
                )
            return {"ok": True, "note_id": note_id, "deck": anki_cfg.deck_name}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        finally:
            db.close()

    @app.post("/api/anki/sync")
    def api_anki_sync() -> dict[str, bool]:
        db = _open_db()
        try:
            anki_cfg = load_anki_config(db)
            sync_anki(anki_cfg)
            return {"ok": True}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        finally:
            db.close()

    @app.get("/api/settings")
    def api_get_settings() -> dict[str, Any]:
        db = _open_db()
        try:
            return {
                "llm_provider": db.get_setting("llm_provider", DEFAULT_PROVIDER) or DEFAULT_PROVIDER,
                "llm_model": db.get_setting("llm_model", "") or "",
                "llm_api_key": db.get_setting("llm_api_key", "") or "",
                "llm_base_url": db.get_setting("llm_base_url", "") or "",
                "gender_highlight_enabled": (db.get_setting("gender_highlight_enabled", "0") or "0") == "1",
                "auto_resume_on_lookup_close": (db.get_setting("auto_resume_on_lookup_close", "0") or "0") == "1",
                "anki_url": db.get_setting("anki_url", DEFAULT_ANKI_URL) or DEFAULT_ANKI_URL,
                "anki_deck": db.get_setting("anki_deck", DEFAULT_ANKI_DECK) or DEFAULT_ANKI_DECK,
                "anki_note_type": db.get_setting("anki_note_type", DEFAULT_ANKI_NOTE_TYPE) or DEFAULT_ANKI_NOTE_TYPE,
                "anki_front_field": db.get_setting("anki_front_field", DEFAULT_ANKI_FRONT_FIELD) or DEFAULT_ANKI_FRONT_FIELD,
                "anki_back_field": db.get_setting("anki_back_field", DEFAULT_ANKI_BACK_FIELD) or DEFAULT_ANKI_BACK_FIELD,
            }
        finally:
            db.close()

    @app.post("/api/settings")
    def api_save_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
        db = _open_db()
        try:
            for field in (
                "llm_provider",
                "llm_model",
                "llm_api_key",
                "llm_base_url",
                "anki_url",
                "anki_deck",
                "anki_note_type",
                "anki_front_field",
                "anki_back_field",
            ):
                val = getattr(req, field)
                if val is not None:
                    db.set_setting(field, val.strip())
            if req.gender_highlight_enabled is not None:
                db.set_setting("gender_highlight_enabled", "1" if req.gender_highlight_enabled else "0")
            if req.auto_resume_on_lookup_close is not None:
                db.set_setting("auto_resume_on_lookup_close", "1" if req.auto_resume_on_lookup_close else "0")
            return {"ok": True}
        finally:
            db.close()

    return app
