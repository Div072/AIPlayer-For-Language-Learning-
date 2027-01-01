"""Jellyfin REST API client for browsing libraries, streaming media, subtitles, and progress sync."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.services.db_service import DBService

_GERMAN_TAGS = {"de", "deu", "ger", "german", "deutsch"}
_ENGLISH_TAGS = {"en", "eng", "english"}
_TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "vtt", "mov_text", "text"}
_TICKS_PER_SECOND = 10_000_000.0
_AUTH_HEADER_VALUE = (
    'MediaBrowser Client="AIPlayer", Device="WebCompanion", '
    'DeviceId="aiplayer-jellyfin-companion", Version="1.0.0"'
)


@dataclass(frozen=True)
class JellyfinConfig:
    """Stored Jellyfin connection settings."""

    server_url: str
    access_token: str
    user_id: str
    username: str = ""


def _auth_headers(token: str | None = None) -> dict[str, str]:
    auth = _AUTH_HEADER_VALUE
    if token:
        auth = f'{auth}, Token="{token}"'
    headers = {
        "Authorization": auth,
        "X-Emby-Authorization": auth,
    }
    if token:
        headers["X-Emby-Token"] = token
    return headers


def load_jellyfin_config(db_service: DBService) -> JellyfinConfig | None:
    url = (db_service.get_setting("jellyfin_url", "") or "").strip().rstrip("/")
    token = (db_service.get_setting("jellyfin_token", "") or "").strip()
    user_id = (db_service.get_setting("jellyfin_user_id", "") or "").strip()
    username = (db_service.get_setting("jellyfin_username", "") or "").strip()
    if not (url and token and user_id):
        return None
    return JellyfinConfig(server_url=url, access_token=token, user_id=user_id, username=username)


def save_jellyfin_config(db_service: DBService, config: JellyfinConfig) -> None:
    db_service.set_setting("jellyfin_url", config.server_url.rstrip("/"))
    db_service.set_setting("jellyfin_token", config.access_token)
    db_service.set_setting("jellyfin_user_id", config.user_id)
    db_service.set_setting("jellyfin_username", config.username)


def authenticate(
    server_url: str,
    username: str,
    password: str,
    client: httpx.Client | None = None,
) -> JellyfinConfig:
    """Authenticate with Jellyfin and return a JellyfinConfig containing AccessToken and UserId."""
    clean_url = server_url.strip().rstrip("/")
    if not clean_url.startswith(("http://", "https://")):
        clean_url = f"http://{clean_url}"

    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=15.0)
    try:
        response = http_client.post(
            f"{clean_url}/Users/AuthenticateByName",
            headers=_auth_headers(),
            json={"Username": username, "Pw": password},
        )
    except httpx.ConnectError as exc:
        raise RuntimeError(f"Could not connect to Jellyfin server at {clean_url}.") from exc
    finally:
        if owns_client:
            http_client.close()

    if response.status_code == 401:
        raise RuntimeError("Invalid Jellyfin username or password.")
    if response.status_code >= 400:
        raise RuntimeError(f"Jellyfin login error ({response.status_code}): {response.text[:200]}")

    body = response.json()
    token = str(body.get("AccessToken") or "")
    user_info = body.get("User") or {}
    user_id = str(user_info.get("Id") or "")
    resolved_name = str(user_info.get("Name") or username)
    if not token or not user_id:
        raise RuntimeError("Unexpected Jellyfin authentication response.")

    return JellyfinConfig(
        server_url=clean_url,
        access_token=token,
        user_id=user_id,
        username=resolved_name,
    )


def get_libraries(config: JellyfinConfig, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=15.0)
    try:
        response = http_client.get(
            f"{config.server_url}/Users/{config.user_id}/Views",
            headers=_auth_headers(config.access_token),
        )
    finally:
        if owns_client:
            http_client.close()

    if response.status_code >= 400:
        raise RuntimeError(f"Jellyfin error ({response.status_code}): {response.text[:200]}")
    items = response.json().get("Items") or []
    return [
        {
            "id": str(item["Id"]),
            "name": str(item.get("Name") or "Library"),
            "collection_type": str(item.get("CollectionType") or ""),
        }
        for item in items
    ]


def get_items(
    config: JellyfinConfig,
    parent_id: str,
    client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=15.0)
    try:
        response = http_client.get(
            f"{config.server_url}/Users/{config.user_id}/Items",
            headers=_auth_headers(config.access_token),
            params={
                "ParentId": parent_id,
                "SortBy": "IndexNumber,SortName",
                "SortOrder": "Ascending",
                "Fields": "MediaSources,UserData,Overview",
            },
        )
    finally:
        if owns_client:
            http_client.close()

    if response.status_code >= 400:
        raise RuntimeError(f"Jellyfin error ({response.status_code}): {response.text[:200]}")

    results: list[dict[str, Any]] = []
    for item in response.json().get("Items") or []:
        user_data = item.get("UserData") or {}
        ticks = float(user_data.get("PlaybackPositionTicks") or 0.0)
        dur_ticks = float(item.get("RunTimeTicks") or 0.0)
        image_tags = item.get("ImageTags") or {}
        results.append(
            {
                "id": str(item["Id"]),
                "name": str(item.get("Name") or ""),
                "type": str(item.get("Type") or ""),
                "index_number": item.get("IndexNumber"),
                "parent_index_number": item.get("ParentIndexNumber"),
                "resume_seconds": round(ticks / _TICKS_PER_SECOND, 2) if ticks > 0 else 0.0,
                "duration_seconds": round(dur_ticks / _TICKS_PER_SECOND, 2) if dur_ticks > 0 else 0.0,
                "played": bool(user_data.get("Played", False)),
                "has_image": "Primary" in image_tags,
            }
        )
    return results


def get_item_details(
    config: JellyfinConfig,
    item_id: str,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=15.0)
    try:
        response = http_client.get(
            f"{config.server_url}/Users/{config.user_id}/Items/{item_id}",
            headers=_auth_headers(config.access_token),
        )
    finally:
        if owns_client:
            http_client.close()

    if response.status_code >= 400:
        raise RuntimeError(f"Jellyfin item error ({response.status_code}): {response.text[:200]}")
    return response.json()


def _stream_matches_lang(stream: dict[str, Any], tags: set[str]) -> bool:
    lang = str(stream.get("Language") or "").strip().lower()
    if lang in tags:
        return True
    title = str(stream.get("DisplayTitle") or stream.get("Title") or "").lower()
    path = str(stream.get("Path") or "").lower()
    if any(f".{t}." in path or path.endswith(f".{t}.srt") or path.endswith(f".{t}.vtt") for t in tags):
        return True
    if any(tok in title.split() for tok in ("german", "deutsch")) and "de" in tags:
        return True
    if "english" in title and "en" in tags:
        return True
    return False


def find_dual_subtitle_streams(item_details: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Select primary (German) and secondary (English) text subtitle streams from Jellyfin item details."""
    sources = item_details.get("MediaSources") or []
    if not sources:
        return None, None
    streams = sources[0].get("MediaStreams") or []
    text_subs = [
        s
        for s in streams
        if s.get("Type") == "Subtitle"
        and (
            bool(s.get("IsTextSubtitleStream", False))
            or str(s.get("Codec") or "").lower() in _TEXT_SUB_CODECS
        )
    ]

    primary: dict[str, Any] | None = None
    secondary: dict[str, Any] | None = None
    for s in text_subs:
        if primary is None and _stream_matches_lang(s, _GERMAN_TAGS):
            primary = s
        elif secondary is None and _stream_matches_lang(s, _ENGLISH_TAGS):
            secondary = s
    return primary, secondary


def get_audio_streams(item_details: dict[str, Any]) -> list[dict[str, Any]]:
    sources = item_details.get("MediaSources") or []
    if not sources:
        return []
    streams = sources[0].get("MediaStreams") or []
    return [
        {
            "index": int(s["Index"]),
            "language": str(s.get("Language") or ""),
            "title": str(s.get("DisplayTitle") or s.get("Title") or f"Track {s['Index']}"),
            "codec": str(s.get("Codec") or ""),
            "is_default": bool(s.get("IsDefault", False)),
        }
        for s in streams
        if s.get("Type") == "Audio"
    ]


def fetch_subtitle_srt(
    config: JellyfinConfig,
    item_id: str,
    media_source_id: str,
    stream_index: int,
    client: httpx.Client | None = None,
) -> str:
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=20.0)
    try:
        response = http_client.get(
            f"{config.server_url}/Videos/{item_id}/{media_source_id}/Subtitles/{int(stream_index)}/Stream.srt",
            headers=_auth_headers(config.access_token),
        )
    finally:
        if owns_client:
            http_client.close()

    if response.status_code >= 400:
        raise RuntimeError(f"Failed to fetch subtitle stream {stream_index} ({response.status_code})")
    return response.text


def build_hls_path(
    item_id: str,
    media_source_id: str,
    audio_stream_index: int | None = None,
) -> str:
    """Build relative Jellyfin HLS master playlist path + query for Android browser playback."""
    params: dict[str, Any] = {
        "MediaSourceId": media_source_id,
        "VideoCodec": "h264",
        "AudioCodec": "aac",
        "MaxAudioChannels": 2,
        "TranscodingMaxAudioChannels": 2,
        "SegmentContainer": "ts",
        "BreakOnNonKeyFrames": "true",
        "PlaySessionId": f"aiplayer-{item_id[:12]}",
    }
    if audio_stream_index is not None:
        params["AudioStreamIndex"] = int(audio_stream_index)
    return f"Videos/{item_id}/master.m3u8?{urlencode(params)}"


def build_direct_stream_url(
    config: JellyfinConfig,
    item_id: str,
    media_source_id: str,
) -> str:
    """Build direct static stream URL for server-side ffmpeg audio clipping."""
    params = urlencode({"static": "true", "MediaSourceId": media_source_id, "api_key": config.access_token})
    return f"{config.server_url}/Videos/{item_id}/stream?{params}"


def report_progress(
    config: JellyfinConfig,
    item_id: str,
    position_sec: float,
    is_paused: bool = False,
    stopped: bool = False,
    client: httpx.Client | None = None,
) -> None:
    endpoint = "/Sessions/Playing/Stopped" if stopped else "/Sessions/Playing/Progress"
    payload = {
        "ItemId": item_id,
        "PositionTicks": max(0, int(float(position_sec) * _TICKS_PER_SECOND)),
        "IsPaused": bool(is_paused),
    }
    owns_client = client is None
    http_client = client if client is not None else httpx.Client(timeout=10.0)
    try:
        http_client.post(
            f"{config.server_url}{endpoint}",
            headers=_auth_headers(config.access_token),
            json=payload,
        )
    except Exception:
        pass
    finally:
        if owns_client:
            http_client.close()
