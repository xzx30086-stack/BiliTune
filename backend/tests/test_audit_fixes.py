"""针对项目深度审核中发现的 P0/P1/P2 修复项的专项回归测试。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, main
from app.models import TagPayload, TrackDraft, VideoContext
from app.services import aligner_host, downloader, lyrics, tagger


def test_default_output_dir_env_override_and_frozen_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))

    # 1. 显式环境变量覆盖
    custom_out = tmp_path / "music_lib"
    monkeypatch.setenv("BILITUNE_DEFAULT_OUTPUT_DIR", str(custom_out))
    assert config.get_default_output_dir() == custom_out
    assert custom_out.is_dir()

    # 2. 模拟 PyInstaller 打包态 (sys.frozen=True) 默认指向用户 Music/BiliTune
    monkeypatch.delenv("BILITUNE_DEFAULT_OUTPUT_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "fake_home")
    frozen_out = config.get_default_output_dir()
    assert frozen_out == tmp_path / "fake_home" / "Music" / "BiliTune"
    assert frozen_out.is_dir()


def test_auth_token_middleware_and_strict_cors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BILITUNE_AUTH_TOKEN", "secret-session-token-123")

    audio_file = tmp_path / "sample.m4a"
    audio_file.write_bytes(b"\x00\x00\x00\x18ftypM4A ")
    task_id = "auth_test_task"
    main.TASKS[task_id] = TrackDraft(
        task_id=task_id,
        video=VideoContext(bvid="BV1AUTH00001", video_title="鉴权测试"),
        raw_audio_path=str(audio_file),
    )

    try:
        client = TestClient(main.app)

        # /api/health 免鉴权且返回 bilitune 应用标识
        health_res = client.get("/api/health")
        assert health_res.status_code == 200
        assert health_res.json()["app"] == "bilitune"

        # 无 Token 访问敏感配置接口被拒
        assert client.get("/api/settings").status_code == 401
        assert (
            client.get("/api/settings", headers={"X-BiliTune-Token": "wrong"}).status_code
            == 401
        )
        assert (
            client.get(
                "/api/settings",
                headers={"X-BiliTune-Token": "secret-session-token-123"},
            ).status_code
            == 200
        )

        # 媒体流端点允许 query token（供 <audio src> / <img src> 使用）
        assert client.get(f"/api/tasks/{task_id}/audio").status_code == 401
        assert (
            client.get(f"/api/tasks/{task_id}/audio?token=secret-session-token-123").status_code
            == 200
        )

        # CORS 严禁反射第三方恶意站点 Origin，仅放行本地回环地址
        evil_res = client.get(
            "/api/health",
            headers={"Origin": "https://evil.example.com"},
        )
        assert "access-control-allow-origin" not in {
            k.lower(): v for k, v in evil_res.headers.items()
        }

        local_res = client.get(
            "/api/health",
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert local_res.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
    finally:
        main.TASKS.pop(task_id, None)


def test_bili_subtitle_ssrf_domain_whitelist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
    task_id = "ssrf_test_task"
    main.TASKS[task_id] = TrackDraft(
        task_id=task_id,
        video=VideoContext(bvid="BV1SSRF00001", video_title="SSRF 测试"),
    )

    try:
        client = TestClient(main.app)
        for bad_url in (
            "http://127.0.0.1:18765/api/settings",
            "https://evil.example.com/sub.json",
            "https://hdslb.com.evil.com/sub.json",
            "file:///etc/passwd",
        ):
            res = client.post(
                f"/api/tasks/{task_id}/lyrics/bili-subtitle",
                json={"subtitle_url": bad_url, "lan": "zh-CN", "lan_doc": "中文", "is_ai": False},
            )
            assert res.status_code == 400, f"应拒绝非法字幕地址：{bad_url}"

        assert (
            lyrics.validate_bili_subtitle_url("//aisubtitle.hdslb.com/bfs/ai_subtitle/test.json")
            == "https://aisubtitle.hdslb.com/bfs/ai_subtitle/test.json"
        )
    finally:
        main.TASKS.pop(task_id, None)


@pytest.mark.parametrize("ext,codec_args", [(".flac", ["-c:a", "flac"]), (".opus", ["-c:a", "libopus"])])
def test_update_audio_lyrics_syncs_dual_vorbis_tags(
    tmp_path: Path, ext: str, codec_args: list[str]
) -> None:
    ffmpeg_bin = downloader.resolve_binary("ffmpeg")
    sample = tmp_path / f"song{ext}"
    subprocess.run(
        [
            str(ffmpeg_bin),
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "0.2",
            *codec_args,
            str(sample),
        ],
        check=True,
        capture_output=True,
    )

    tagger.write_audio_tags(
        sample,
        TagPayload(title="晴天", artist="UP; 周杰伦", lyrics="[00:01.00]旧歌词"),
    )
    before = tagger.read_audio_tags_summary(sample)
    assert before["lyrics"] == "[00:01.00]旧歌词"
    assert before["unsynced_lyrics"] == "[00:01.00]旧歌词"

    # 原地更新歌词应同时同步 LYRICS 与 UNSYNCEDLYRICS
    tagger.update_audio_lyrics(sample, "[00:02.00]新校对歌词")
    updated = tagger.read_audio_tags_summary(sample)
    assert updated["lyrics"] == "[00:02.00]新校对歌词"
    assert updated["unsynced_lyrics"] == "[00:02.00]新校对歌词"

    # 清空歌词应同时删除两个字段
    tagger.update_audio_lyrics(sample, "")
    cleared = tagger.read_audio_tags_summary(sample)
    assert cleared["lyrics"] == ""
    assert cleared["unsynced_lyrics"] == ""


def test_confirm_cleans_temp_audio_and_stream_falls_back_to_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "output"
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("BILITUNE_DEFAULT_OUTPUT_DIR", str(out_dir))

    task_id = "cleanup_temp_1"
    task_temp_dir = config.get_temp_dir() / task_id
    task_temp_dir.mkdir(parents=True, exist_ok=True)
    raw_audio = task_temp_dir / "raw_audio.m4a"
    stale_info = task_temp_dir / "ytdlp_raw.info.json"
    stale_info.write_text("{}", encoding="utf-8")

    ffmpeg_bin = downloader.resolve_binary("ffmpeg")
    subprocess.run(
        [
            str(ffmpeg_bin),
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "0.2",
            "-c:a",
            "aac",
            str(raw_audio),
        ],
        check=True,
        capture_output=True,
    )

    main.TASKS[task_id] = TrackDraft(
        task_id=task_id,
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1CLEAN0001",
            video_title="清理测试",
            uploader_name="测试UP",
            publish_date="2026-12-25",
            webpage_url="https://www.bilibili.com/video/BV1CLEAN0001",
        ),
        raw_audio_path=str(raw_audio),
        raw_audio_ext=".m4a",
        original_title="清理测试",
        arrangers=["测试UP"],
        original_artists=["原唱"],
    )
    main.TASK_ORDER.insert(0, task_id)

    try:
        client = TestClient(main.app)
        res = client.post(
            f"/api/tasks/{task_id}/confirm",
            json={
                "original_title": "清理测试",
                "arrangers": ["测试UP"],
                "original_artists": ["原唱"],
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert Path(body["saved_output_path"]).is_file()
        assert body["raw_audio_path"] == ""
        assert not raw_audio.exists()
        assert not stale_info.exists()

        # 入库清理临时音频后，音频流播放端点仍自动回退读取 saved_output_path
        stream_res = client.get(f"/api/tasks/{task_id}/audio")
        assert stream_res.status_code == 200
        assert len(stream_res.content) > 0
    finally:
        main.TASKS.pop(task_id, None)
        if task_id in main.TASK_ORDER:
            main.TASK_ORDER.remove(task_id)


def test_aligner_syncs_phonetic_aligner_alongside_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
    worker_py = aligner_host._sync_worker_scripts()
    assert worker_py.is_file()
    synced_phonetic = aligner_host.get_aligner_dir() / "phonetic_aligner.py"
    assert synced_phonetic.is_file()
    assert "align_lines_to_word_timestamps" in synced_phonetic.read_text(encoding="utf-8")
