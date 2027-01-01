"""Unit tests for Jellyfin REST service."""

from __future__ import annotations

import json

import httpx
import pytest

from app.services.jellyfin_service import (
    JellyfinConfig,
    authenticate,
    build_hls_path,
    fetch_subtitle_srt,
    find_dual_subtitle_streams,
    get_audio_streams,
    get_items,
    get_libraries,
    report_progress,
)


def test_authenticate_success_and_401() -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:8096/Users/AuthenticateByName"
        assert "X-Emby-Authorization" in request.headers
        body = json.loads(request.content.decode("utf-8"))
        assert body == {"Username": "div", "Pw": "secret"}
        return httpx.Response(
            200,
            json={"AccessToken": "tok-123", "User": {"Id": "uid-1", "Name": "div"}},
        )

    cfg = authenticate(
        "http://127.0.0.1:8096/",
        "div",
        "secret",
        client=httpx.Client(transport=httpx.MockTransport(ok_handler)),
    )
    assert cfg.server_url == "http://127.0.0.1:8096"
    assert cfg.access_token == "tok-123"
    assert cfg.user_id == "uid-1"

    def bad_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    with pytest.raises(RuntimeError, match="Invalid Jellyfin"):
        authenticate(
            "http://127.0.0.1:8096",
            "div",
            "wrong",
            client=httpx.Client(transport=httpx.MockTransport(bad_handler)),
        )


def test_libraries_items_and_progress() -> None:
    cfg = JellyfinConfig("http://127.0.0.1:8096", "tok", "uid")
    progress_calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/Users/uid/Views"):
            return httpx.Response(200, json={"Items": [{"Id": "lib1", "Name": "TV Shows", "CollectionType": "tvshows"}]})
        if "/Users/uid/Items" in url:
            return httpx.Response(
                200,
                json={
                    "Items": [
                        {
                            "Id": "ep1",
                            "Name": "Episode 1",
                            "Type": "Episode",
                            "IndexNumber": 1,
                            "RunTimeTicks": 600_000_000_0,
                            "UserData": {"PlaybackPositionTicks": 120_000_000_0, "Played": False},
                            "ImageTags": {"Primary": "abc"},
                        }
                    ]
                },
            )
        if url.endswith("/Sessions/Playing/Progress"):
            progress_calls.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(204)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    libs = get_libraries(cfg, client=client)
    assert libs == [{"id": "lib1", "name": "TV Shows", "collection_type": "tvshows"}]

    items = get_items(cfg, "lib1", client=client)
    assert len(items) == 1
    assert items[0]["resume_seconds"] == 120.0
    assert items[0]["duration_seconds"] == 600.0
    assert items[0]["has_image"] is True

    report_progress(cfg, "ep1", 45.5, is_paused=True, client=client)
    assert progress_calls == [{"ItemId": "ep1", "PositionTicks": 455_000_000, "IsPaused": True}]


def test_find_dual_subtitle_streams_and_audio_streams() -> None:
    details = {
        "MediaSources": [
            {
                "Id": "ms1",
                "MediaStreams": [
                    {"Type": "Audio", "Index": 1, "Language": "ger", "DisplayTitle": "German AC3", "Codec": "ac3", "IsDefault": True},
                    {"Type": "Audio", "Index": 2, "Language": "eng", "DisplayTitle": "English AC3", "Codec": "ac3", "IsDefault": False},
                    {"Type": "Subtitle", "Index": 3, "Language": "de", "Codec": "subrip", "IsTextSubtitleStream": True, "Path": "ep.v3turbo.de.srt"},
                    {"Type": "Subtitle", "Index": 4, "Language": "en", "Codec": "subrip", "IsTextSubtitleStream": True, "Path": "ep.v3turbo.en.srt"},
                    {"Type": "Subtitle", "Index": 5, "Language": "de", "Codec": "pgssub", "IsTextSubtitleStream": False},
                ],
            }
        ]
    }
    de_sub, en_sub = find_dual_subtitle_streams(details)
    assert de_sub is not None and de_sub["Index"] == 3
    assert en_sub is not None and en_sub["Index"] == 4

    audio = get_audio_streams(details)
    assert len(audio) == 2
    assert audio[0]["language"] == "ger"


def test_fetch_subtitle_srt_and_build_hls_path() -> None:
    cfg = JellyfinConfig("http://127.0.0.1:8096", "tok", "uid")

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://127.0.0.1:8096/Videos/ep1/ms1/Subtitles/3/Stream.srt"
        return httpx.Response(200, text="1\n00:00:01,000 --> 00:00:02,000\nHallo!\n")

    srt = fetch_subtitle_srt(cfg, "ep1", "ms1", 3, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert "Hallo!" in srt

    hls = build_hls_path("ep1", "ms1", audio_stream_index=2)
    assert hls.startswith("Videos/ep1/master.m3u8?")
    assert "AudioStreamIndex=2" in hls
    assert "VideoCodec=h264" in hls
    assert "AudioCodec=aac" in hls
