from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import TASKS, VIDEO_STREAM_CACHE, app
from app.models import TrackDraft, VideoContext
from app.services import bilibili


def test_select_best_avc_dash_video_prefers_720p_avc() -> None:
    playurl_data = {
        "dash": {
            "video": [
                # 1080P AVC (exceeds target_qn=64)
                {"id": 80, "codecid": 7, "codecs": "avc1.640028", "bandwidth": 3000000, "baseUrl": "https://cdn/1080_avc.m4s"},
                # 720P HEVC (codecid=12, should be skipped in favor of AVC)
                {"id": 64, "codecid": 12, "codecs": "hev1.1.6", "bandwidth": 1500000, "baseUrl": "https://cdn/720_hevc.m4s"},
                # 720P AV1 (codecid=13, should be skipped)
                {"id": 64, "codecid": 13, "codecs": "av01.0.04M.08", "bandwidth": 1200000, "baseUrl": "https://cdn/720_av1.m4s"},
                # 720P AVC (target winner!)
                {
                    "id": 64,
                    "codecid": 7,
                    "codecs": "avc1.64001f",
                    "bandwidth": 1800000,
                    "baseUrl": "https://cdn/720_avc.m4s",
                    "backupUrl": ["https://cdn-bak/720_avc.m4s"],
                },
                # 480P AVC
                {"id": 32, "codecid": 7, "codecs": "avc1.64001e", "bandwidth": 900000, "baseUrl": "https://cdn/480_avc.m4s"},
            ]
        }
    }
    res = bilibili.select_best_avc_dash_video(playurl_data, target_qn=64)
    assert res["qn"] == 64
    assert res["codecid"] == 7
    assert res["urls"] == ["https://cdn/720_avc.m4s", "https://cdn-bak/720_avc.m4s"]

    res_1080 = bilibili.select_best_avc_dash_video(playurl_data, target_qn=80)
    assert res_1080["qn"] == 80
    assert res_1080["codecid"] == 7
    assert res_1080["urls"] == ["https://cdn/1080_avc.m4s"]


def test_select_best_avc_dash_video_falls_back_to_480p_and_durl() -> None:
    only_480 = {
        "dash": {
            "video": [
                {"id": 32, "codecid": 7, "codecs": "avc1.64001e", "baseUrl": "https://cdn/480.m4s"},
            ]
        }
    }
    res480 = bilibili.select_best_avc_dash_video(only_480, target_qn=64)
    assert res480["qn"] == 32
    assert res480["urls"] == ["https://cdn/480.m4s"]

    durl_only = {
        "quality": 64,
        "durl": [{"url": "https://cdn/legacy.mp4", "backup_url": ["https://cdn-bak/legacy.mp4"]}],
    }
    res_durl = bilibili.select_best_avc_dash_video(durl_only, target_qn=64)
    assert res_durl["urls"] == ["https://cdn/legacy.mp4", "https://cdn-bak/legacy.mp4"]


@pytest.mark.asyncio
async def test_resolve_bilibili_video_stream_url_end_to_end() -> None:
    bilibili.clear_bili_caches()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/frontend/finger/spi":
            return httpx.Response(200, json={"code": 0, "data": {"b_3": "b3_vid", "b_4": "b4_vid"}})
        if request.url.path == "/x/web-interface/nav":
            return httpx.Response(
                200,
                json={
                    "code": -101,
                    "data": {
                        "wbi_img": {
                            "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                            "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
                        }
                    },
                },
            )
        if request.url.path == "/x/player/wbi/playurl":
            assert "w_rid" in request.url.params
            assert "wts" in request.url.params
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "dash": {
                            "video": [
                                {"id": 80, "codecid": 7, "codecs": "avc1.640028", "baseUrl": "https://cdn/1080.m4s"},
                                {"id": 64, "codecid": 7, "codecs": "avc1.64001f", "baseUrl": "https://cdn/720.m4s"},
                            ]
                        }
                    },
                },
            )
        raise AssertionError(f"Unexpected URL: {request.url}")

    res = await bilibili.resolve_bilibili_video_stream_url(
        "BV1TESTVIDEO",
        123456,
        target_qn=80,
        transport=httpx.MockTransport(handler),
    )
    assert res["qn"] == 80
    assert res["urls"] == ["https://cdn/1080.m4s"]


def test_video_stream_proxy_range_auth_and_403_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILITUNE_AUTH_TOKEN", "secret-video-token")
    task_id = "video_stream_test_1"
    TASKS[task_id] = TrackDraft(
        task_id=task_id,
        video=VideoContext(bvid="BV1VIDEO720P", aid=111, cid=222, video_title="测试视频"),
    )
    VIDEO_STREAM_CACHE.pop(task_id, None)

    resolve_calls = 0

    async def fake_resolve(*args, **kwargs):
        nonlocal resolve_calls
        resolve_calls += 1
        req_qn = kwargs.get("target_qn", 64)
        if req_qn == 80:
            return {"urls": ["https://cdn.example/fresh_1080.m4s"], "qn": 80, "mime": "video/mp4"}
        if resolve_calls == 1:
            return {"urls": ["https://cdn.example/expired.m4s"], "qn": 64, "mime": "video/mp4"}
        return {"urls": ["https://cdn.example/fresh.m4s"], "qn": 64, "mime": "video/mp4"}

    raw_video_bytes = b"0123456789ABCDEF"

    def fake_handler(request: httpx.Request) -> httpx.Response:
        if "expired.m4s" in str(request.url):
            return httpx.Response(403, content=b"Forbidden")
        rng = request.headers.get("range", "")
        assert rng == "bytes=0-4"
        assert request.headers.get("referer") == bilibili.BILIBILI_REFERER
        return httpx.Response(
            206,
            content=raw_video_bytes[:5],
            headers={
                "Content-Type": "video/mp4",
                "Content-Range": f"bytes 0-4/{len(raw_video_bytes)}",
                "Content-Length": "5",
                "Accept-Ranges": "bytes",
            },
        )

    mock_transport = httpx.MockTransport(fake_handler)
    real_async_client = httpx.AsyncClient

    def patched_async_client(*args, **kwargs):
        kwargs["transport"] = mock_transport
        kwargs.pop("proxy", None)
        return real_async_client(*args, **kwargs)

    try:
        client = TestClient(app)

        # 1. 无 token 时应被本地鉴权中间件拦截返回 401
        r_unauth = client.get(f"/api/tasks/{task_id}/video-stream")
        assert r_unauth.status_code == 401

        # 2. 带 ?token= 放行，首次命中 403 后自动刷新直链并透传 206 Range 字节流
        with (
            patch("app.services.bilibili.resolve_bilibili_video_stream_url", new=AsyncMock(side_effect=fake_resolve)),
            patch("app.main.httpx.AsyncClient", side_effect=patched_async_client),
        ):
            r_ok = client.get(
                f"/api/tasks/{task_id}/video-stream?token=secret-video-token",
                headers={"Range": "bytes=0-4"},
            )
            assert r_ok.status_code == 206
            assert r_ok.content == b"01234"
            assert r_ok.headers["content-range"] == f"bytes 0-4/{len(raw_video_bytes)}"
            assert r_ok.headers["accept-ranges"] == "bytes"
            assert r_ok.headers["x-bilitune-video-qn"] == "64"
            assert resolve_calls == 2

            # 3. 切换至 1080P (?qn=80) 使用独立缓存键并透传 1080P 流
            r_1080 = client.get(
                f"/api/tasks/{task_id}/video-stream?qn=80&token=secret-video-token",
                headers={"Range": "bytes=0-4"},
            )
            assert r_1080.status_code == 206
            assert r_1080.headers["x-bilitune-video-qn"] == "80"
            assert resolve_calls == 3
    finally:
        TASKS.pop(task_id, None)
        for k in [k for k in VIDEO_STREAM_CACHE if k.startswith(task_id)]:
            VIDEO_STREAM_CACHE.pop(k, None)
