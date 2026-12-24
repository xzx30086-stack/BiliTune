from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest

from app.models import AppSettings, VideoContext
from app.services import bilibili, lyrics


def _json_response(data: object, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        content=json.dumps(data, ensure_ascii=False).encode("utf-8"),
    )


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    bilibili.clear_bili_caches()
    yield data_dir
    bilibili.clear_bili_caches()


def test_lrc_parsing_and_bilingual_merge_and_shift() -> None:
    # 多时间戳展开 & 元信息过滤
    raw_orig = (
        "[ti:前前前世]\n"
        "[ar:RADWIMPS]\n"
        "[00:12.340][01:20.00]君の前前前世から\n"
        "[00:17.80]探しはじめたよ\n"
    )
    # 翻译毫秒有 20ms 偏差且缺第二句（严禁按行号拉链错位）
    raw_trans = (
        "[00:12.36]从你的前前前世起\n"
        "[00:17.82]我就开始寻觅了\n"
    )

    merged, has_trans = lyrics.merge_bilingual_lrc(raw_orig, raw_trans, include_translation=True)
    assert has_trans is True
    lines = merged.splitlines()
    assert lines == [
        "[00:12.34]君の前前前世から",
        "[00:12.34]从你的前前前世起",
        "[00:17.80]探しはじめたよ",
        "[00:17.80]我就开始寻觅了",
        "[01:20.00]君の前前前世から",
    ]

    # 关闭翻译时只保留原文
    mono, has_mono_trans = lyrics.merge_bilingual_lrc(raw_orig, raw_trans, include_translation=False)
    assert has_mono_trans is False
    assert "从你的前前前世起" not in mono

    # 整体平移 +500ms 与 -15000ms（最小钳位 00:00.00）
    shifted_fwd = lyrics.shift_lrc_timestamps("[00:12.34]第一句", 500)
    assert shifted_fwd == "[00:12.84]第一句"
    shifted_clamp = lyrics.shift_lrc_timestamps("[00:02.00]第一句", -5000)
    assert shifted_clamp == "[00:00.00]第一句"


def test_bili_subtitle_body_to_lrc_bilingual() -> None:
    ja_body = [
        {"from": 10.2, "to": 13.0, "content": "君の名は"},
        {"from": 15.0, "to": 18.0, "content": "希望の光"},
    ]
    zh_body = [
        {"from": 10.25, "to": 13.0, "content": "你的名字"},
        {"from": 15.05, "to": 18.0, "content": "希望之光"},
    ]
    lrc, has_trans = lyrics.bili_subtitle_body_to_lrc(ja_body, zh_body, include_translation=True)
    assert has_trans is True
    assert lrc == (
        "[00:10.20]君の名は\n"
        "[00:10.20]你的名字\n"
        "[00:15.00]希望の光\n"
        "[00:15.00]希望之光"
    )


@pytest.mark.asyncio
async def test_netease_qqmusic_lrclib_search_with_mock_transport() -> None:
    qq_orig_b64 = base64.b64encode("[00:05.00]Lemon &amp; Sugar\n".encode("utf-8")).decode("ascii")
    qq_trans_b64 = base64.b64encode("[00:05.00]柠檬与糖\n".encode("utf-8")).decode("ascii")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "music.163.com/api/search/get/web" in url:
            return _json_response(
                {
                    "code": 200,
                    "result": {
                        "songs": [
                            {
                                "id": 101,
                                "name": "Lemon",
                                "artists": [{"name": "米津玄師"}],
                                "album": {"name": "Lemon"},
                                "duration": 255000,
                            }
                        ]
                    },
                }
            )
        if "music.163.com/api/song/lyric" in url:
            return _json_response(
                {
                    "code": 200,
                    "lrc": {"lyric": "[00:01.00]夢ならばどれほどよかったでしょう"},
                    "tlyric": {"lyric": "[00:01.00]如果这一切都是梦境该有多好"},
                }
            )
        if "c.y.qq.com/soso/fcgi-bin/client_search_cp" in url:
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "song": {
                            "list": [
                                {
                                    "songmid": "qqm001",
                                    "songname": "Lemon",
                                    "singer": [{"name": "米津玄師"}],
                                    "albumname": "Lemon",
                                    "interval": 255,
                                }
                            ]
                        }
                    },
                }
            )
        if "c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg" in url:
            assert request.headers.get("Referer") == "https://y.qq.com/"
            return _json_response({"code": 0, "lyric": qq_orig_b64, "trans": qq_trans_b64})
        if "lrclib.net/api/search" in url:
            return _json_response(
                [
                    {
                        "id": 999,
                        "trackName": "Lemon",
                        "artistName": "Kenshi Yonezu",
                        "syncedLyrics": "[00:01.00]Yume naraba",
                        "duration": 255,
                    }
                ]
            )
        raise AssertionError(f"Unexpected URL: {url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        results = await lyrics.search_original_lyrics("Lemon", "米津玄師", include_translation=True, client=client)

    providers = {c.provider for c in results}
    assert providers == {"netease", "qqmusic", "lrclib"}
    ne = next(c for c in results if c.provider == "netease")
    assert ne.has_translation is True
    assert "如果这一切都是梦境该有多好" in ne.lrc_text

    qq = next(c for c in results if c.provider == "qqmusic")
    assert qq.has_translation is True
    assert "[00:05.00]Lemon & Sugar" in qq.lrc_text
    assert "[00:05.00]柠檬与糖" in qq.lrc_text


@pytest.mark.asyncio
async def test_resolve_lyrics_strategy_rules(isolated_env: Path) -> None:
    (isolated_env / "bili_cookies.json").write_text(
        json.dumps({"SESSDATA": "s1", "bili_jct": "c1"}),
        encoding="utf-8",
    )

    scenario = {"mode": "cc"}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/x/frontend/finger/spi":
            return _json_response({"code": 0, "data": {"b_3": "b3", "b_4": "b4"}})
        if path == "/x/web-interface/nav":
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "wbi_img": {
                            "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                            "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
                        }
                    },
                }
            )
        if path == "/x/player/wbi/v2":
            if scenario["mode"] == "cc":
                return _json_response(
                    {
                        "code": 0,
                        "data": {
                            "subtitle": {
                                "subtitles": [
                                    {
                                        "lan": "ja",
                                        "lan_doc": "日语",
                                        "ai_type": 0,
                                        "subtitle_url": "//i0.hdslb.com/sub/ja.json",
                                    },
                                    {
                                        "lan": "zh-CN",
                                        "lan_doc": "中文（简体）",
                                        "ai_type": 0,
                                        "subtitle_url": "//i0.hdslb.com/sub/zh.json",
                                    },
                                ]
                            }
                        },
                    }
                )
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "subtitle": {
                            "subtitles": [
                                {
                                    "lan": "ai-zh",
                                    "lan_doc": "中文（自动识别）",
                                    "ai_type": 1,
                                    "subtitle_url": "//i0.hdslb.com/bfs/ai_subtitle/prod/1.json",
                                }
                            ]
                        }
                    },
                }
            )
        if path == "/sub/ja.json":
            return _json_response({"body": [{"from": 1.0, "to": 3.0, "content": "さくら"}]})
        if path == "/sub/zh.json":
            return _json_response({"body": [{"from": 1.05, "to": 3.0, "content": "樱花"}]})
        if "music.163.com/api/search/get/web" in str(request.url):
            if scenario["mode"] == "only_ai":
                return _json_response({"code": 200, "result": {"songs": []}})
            return _json_response(
                {"code": 200, "result": {"songs": [{"id": 202, "name": "晴天", "artists": [{"name": "周杰伦"}], "duration": 269000}]}}
            )
        if "music.163.com/api/song/lyric" in str(request.url):
            return _json_response({"code": 200, "lrc": {"lyric": "[00:05.00]故事的小黄花"}, "tlyric": {"lyric": ""}})
        if "c.y.qq.com" in str(request.url):
            return _json_response({"code": 0, "data": {"song": {"list": []}}})
        if "lrclib.net" in str(request.url):
            return _json_response([])
        raise AssertionError(f"Unexpected: {request.url}")

    video = VideoContext(bvid="BV1lyr111111", aid=111, cid=222, video_title="测试")
    settings = AppSettings(lyrics_with_translation=True)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # 1. 有 UP 主双语人工 CC 字幕 → 直接合并写入
        scenario["mode"] = "cc"
        r1 = await lyrics.resolve_lyrics_for_track(
            video,
            track_type="arrangement",
            original_title="さくら",
            original_artists=["森山直太朗"],
            settings=settings,
            aligner_installed=False,
            client=client,
        )
        assert "[00:01.00]さくら\n[00:01.00]樱花" == r1["lyrics_text"]
        assert "CC 字幕" in r1["lyrics_source"]

        # 2. 无人工 CC、改编曲、未装对齐组件、找到原曲歌词 → 严禁写入 lyrics_text，保留在候选
        scenario["mode"] = "no_cc_found_orig"
        r2 = await lyrics.resolve_lyrics_for_track(
            video,
            track_type="arrangement",
            original_title="晴天",
            original_artists=["周杰伦"],
            settings=settings,
            aligner_installed=False,
            client=client,
        )
        assert r2["lyrics_text"] == ""
        assert r2["lyrics_has_candidate"] is True
        assert "[00:05.00]故事的小黄花" in r2["original_lyrics_candidate"]
        assert len(r2["bili_subtitles"]) == 1 and r2["bili_subtitles"][0].is_ai is True

        # 3. 同样条件但作品类型为原曲 → 自动写入 lyrics_text
        r3 = await lyrics.resolve_lyrics_for_track(
            video,
            track_type="original",
            original_title="晴天",
            original_artists=["周杰伦"],
            settings=settings,
            aligner_installed=False,
            client=client,
        )
        assert "[00:05.00]故事的小黄花" in r3["lyrics_text"]

        # 4. 无人工 CC 且无原曲歌词、仅有 B站 AI 字幕 → 绝不自动写入
        scenario["mode"] = "only_ai"
        r4 = await lyrics.resolve_lyrics_for_track(
            video,
            track_type="original",
            original_title="找不到的歌",
            original_artists=[],
            settings=settings,
            aligner_installed=False,
            client=client,
        )
        assert r4["lyrics_text"] == ""
        assert r4["lyrics_has_candidate"] is True
