from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.models import BiliSubtitleTrack, LyricsCandidate, TrackDraft, VideoContext
from app.services import downloader, lyrics, tagger


@pytest.fixture()
def m3_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "output"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    main.QUEUE.reset_for_tests()
    main.TASKS.clear()
    main.TASK_ORDER.clear()
    main.COVER_CACHE.clear()

    client = TestClient(main.app)
    yield client, tmp_path, out_dir

    main.QUEUE.reset_for_tests()
    main.TASKS.clear()
    main.TASK_ORDER.clear()
    main.COVER_CACHE.clear()


def _make_sample_m4a(dest: Path) -> Path:
    ffmpeg_bin = downloader.resolve_binary("ffmpeg")
    proc = subprocess.run(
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
            "-b:a",
            "128k",
            str(dest),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    return dest


def test_lyrics_search_and_bili_subtitle_endpoints(m3_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = m3_client

    async def fake_search(title: str, artist: str = "", *, include_translation: bool = True, **kwargs):
        return [
            LyricsCandidate(
                id="netease:1",
                provider="netease",
                title=title,
                artist=artist or "RADWIMPS",
                has_translation=include_translation,
                lrc_text="[00:12.34]君の前前前世から\n[00:12.34]从你的前前前世起",
                source_label="网易云音乐（双语）",
            )
        ]

    async def fake_fetch_sub(url: str, *, include_translation: bool = False, **kwargs):
        return "[00:02.00]AI字幕测试行", False

    monkeypatch.setattr(lyrics, "search_original_lyrics", fake_search)
    monkeypatch.setattr(lyrics, "fetch_bili_subtitle_lrc", fake_fetch_sub)

    search_res = client.post(
        "/api/lyrics/search",
        json={"title": "前前前世", "artist": "RADWIMPS"},
    )
    assert search_res.status_code == 200
    items = search_res.json()
    assert len(items) == 1
    assert items[0]["has_translation"] is True
    assert "从你的前前前世起" in items[0]["lrc_text"]

    main.TASKS["t_sub_1"] = TrackDraft(
        task_id="t_sub_1",
        status="ready_for_review",
        video=VideoContext(bvid="BV1sub111111", video_title="测试"),
    )
    main.TASK_ORDER.insert(0, "t_sub_1")

    sub_res = client.post(
        "/api/tasks/t_sub_1/lyrics/bili-subtitle",
        json={
            "subtitle_url": "https://i0.hdslb.com/bfs/ai_subtitle/prod/test.json",
            "lan_doc": "中文（自动识别）",
            "is_ai": True,
        },
    )
    assert sub_res.status_code == 200
    assert sub_res.json()["lrc_text"] == "[00:02.00]AI字幕测试行"
    assert "仅供参考" in sub_res.json()["source_label"]


def test_confirm_embeds_and_exports_bilingual_lrc(m3_client) -> None:
    client, tmp_path, out_dir = m3_client

    settings = client.get("/api/settings").json()
    settings["output_dir"] = str(out_dir)
    settings["lyrics_embed"] = True
    settings["lyrics_export_lrc"] = True
    assert client.put("/api/settings", json=settings).status_code == 200

    audio = _make_sample_m4a(tmp_path / "lyr.m4a")
    main.TASKS["t_lyr_ok"] = TrackDraft(
        task_id="t_lyr_ok",
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1lyr999999",
            aid=555,
            cid=666,
            page=1,
            video_title="前前前世 钢琴弹唱",
            uploader_name="测试UP",
            publish_date="2026-11-11",
            webpage_url="https://www.bilibili.com/video/BV1lyr999999",
        ),
        raw_audio_path=str(audio),
        raw_audio_ext=".m4a",
    )
    main.TASK_ORDER.insert(0, "t_lyr_ok")

    bilingual_lrc = "[00:12.34]君の前前前世から\n[00:12.34]从你的前前前世起"
    confirm_res = client.post(
        "/api/tasks/t_lyr_ok/confirm",
        json={
            "track_type": "arrangement",
            "original_title": "前前前世",
            "version_label": "钢琴弹唱版",
            "arrangers": ["测试UP"],
            "original_artists": ["RADWIMPS"],
            "publish_date": "2026-11-11",
            "lyrics_text": bilingual_lrc,
            "lyrics_source": "B站 UP主 CC 字幕（日语 + 中文）",
        },
    )
    assert confirm_res.status_code == 200
    body = confirm_res.json()
    assert body["lyrics_source"] == "B站 UP主 CC 字幕（日语 + 中文）"

    out_audio = Path(body["saved_output_path"])
    out_lrc = Path(body["saved_lrc_path"])
    assert out_audio.is_file()
    assert out_lrc.is_file()
    assert out_lrc.read_text(encoding="utf-8").strip() == bilingual_lrc

    summary = tagger.read_audio_tags_summary(out_audio)
    assert summary["lyrics"] == bilingual_lrc


def test_bili_subtitle_403_refreshes_signed_url_and_retries(
    m3_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _ = m3_client
    expired_url = "https://aisubtitle.hdslb.com/bfs/ai_subtitle/prod/test?auth_key=expired"
    fresh_url = "https://aisubtitle.hdslb.com/bfs/ai_subtitle/prod/test?auth_key=fresh_ok"

    main.TASKS["t_sub_refresh"] = TrackDraft(
        task_id="t_sub_refresh",
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1subref1111",
            aid=888,
            cid=999,
            video_title="测试刷新字幕",
        ),
        bili_subtitles=[
            BiliSubtitleTrack(
                lan="ai-zh",
                lan_doc="中文（自动翻译）",
                is_ai=True,
                subtitle_url=expired_url,
            )
        ],
    )
    main.TASK_ORDER.insert(0, "t_sub_refresh")

    async def fake_list_subtitles(aid: int, cid: int, *, bvid: str = "", **kwargs):
        assert aid == 888
        assert cid == 999
        return [
            BiliSubtitleTrack(
                lan="ai-zh",
                lan_doc="中文（自动翻译）",
                is_ai=True,
                subtitle_url=fresh_url,
            )
        ]

    async def fake_fetch_sub(url: str, *, include_translation: bool = False, **kwargs):
        if url == expired_url:
            raise RuntimeError("Client error '403 Forbidden'")
        assert url == fresh_url
        return "[00:03.50]刷新签名后成功拉取的字幕", False

    monkeypatch.setattr(lyrics, "list_bili_subtitles", fake_list_subtitles)
    monkeypatch.setattr(lyrics, "fetch_bili_subtitle_lrc", fake_fetch_sub)

    res = client.post(
        "/api/tasks/t_sub_refresh/lyrics/bili-subtitle",
        json={
            "subtitle_url": expired_url,
            "lan": "ai-zh",
            "lan_doc": "中文（自动翻译）",
            "is_ai": True,
        },
    )
    assert res.status_code == 200
    assert res.json()["lrc_text"] == "[00:03.50]刷新签名后成功拉取的字幕"
    assert main.TASKS["t_sub_refresh"].bili_subtitles[0].subtitle_url == fresh_url
