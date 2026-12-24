from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.models import AppSettings, LLMRecognitionResult, UpRule, VideoContext
from app.services.bilibili import (
    clear_bili_caches,
    download_cover_bytes,
    enc_wbi,
    export_netscape_cookie_file,
    fetch_video_context,
    get_mixin_key,
    parse_bilibili_input,
    resolve_bilibili_target,
)
from app.services.downloader import (
    download_bilibili_audio,
    prepare_target_audio,
    resolve_binary,
)
from app.services.llm_identifier import (
    build_llm_context_payload,
    generate_filename_regex_rule,
    identify_track_metadata,
    parse_llm_recognition_response,
)


# ==============================================================================
# 1. B站 输入解析（裸 BV / av / ?p= 分P / 追踪参数 / b23.tv 短链重定向）测试
# ==============================================================================


class TestBilibiliInputParsing:
    def test_bare_bvid_and_case_prefix(self) -> None:
        bvid, aid, page, short = parse_bilibili_input("BV1xx411c7mD")
        assert bvid == "BV1xx411c7mD"
        assert aid is None
        assert page == 1
        assert short is None

        bvid2, aid2, page2, short2 = parse_bilibili_input("  bv1GJ411x7h7  ")
        assert bvid2 == "BV1GJ411x7h7"
        assert aid2 is None
        assert page2 == 1
        assert short2 is None

    def test_bare_avid(self) -> None:
        bvid, aid, page, short = parse_bilibili_input("av170001")
        assert bvid is None
        assert aid == 170001
        assert page == 1
        assert short is None

    def test_desktop_url_with_page_and_tracking_params(self) -> None:
        url = (
            "https://www.bilibili.com/video/BV1GJ411x7h7/"
            "?spm_id_from=333.999.0.0&vd_source=abcdef1234567890&p=3&share_source=copy_web"
        )
        bvid, aid, page, short = parse_bilibili_input(url)
        assert bvid == "BV1GJ411x7h7"
        assert aid is None
        assert page == 3
        assert short is None

    def test_mobile_share_text_with_url(self) -> None:
        share_text = "【折原露露】晴天（温柔女声钢琴版） https://m.bilibili.com/video/BV1xx411c7mD?p=2 快来看看吧"
        bvid, aid, page, short = parse_bilibili_input(share_text)
        assert bvid == "BV1xx411c7mD"
        assert aid is None
        assert page == 2
        assert short is None

    @pytest.mark.asyncio
    async def test_short_link_b23_redirect_resolution(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "b23.tv":
                return httpx.Response(
                    status_code=302,
                    headers={
                        "Location": "https://www.bilibili.com/video/BV1GJ411x7h7?p=4&share_medium=android"
                    },
                )
            return httpx.Response(status_code=404)

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            bvid, aid, page = await resolve_bilibili_target(
                "【好听的翻唱合集】 b23.tv/xYz123A",
                client=client,
            )
        assert bvid == "BV1GJ411x7h7"
        assert aid is None
        assert page == 4

    def test_invalid_input_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="无法从输入中识别"):
            parse_bilibili_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        with pytest.raises(ValueError, match="请输入有效的"):
            parse_bilibili_input("   ")


# ==============================================================================
# 2. WBI 签名官方标准测试向量 & 单视频采集/评论降级/Cookie 导出测试
# ==============================================================================


class TestWbiSignatureAndVideoFetch:
    # bilibili-API-collect 官方文档标准测试向量
    IMG_KEY = "7cd084941338484aae1ad9425b84077c"
    SUB_KEY = "4932caff0ff746eab6f01bf08b70ac45"
    EXPECTED_MIXIN_KEY = "ea1db124af3c7062474693fa704f4ff8"

    def test_mixin_key_matches_official_vector(self) -> None:
        mixin = get_mixin_key(self.IMG_KEY + self.SUB_KEY)
        assert mixin == self.EXPECTED_MIXIN_KEY

    def test_enc_wbi_matches_official_vector(self) -> None:
        # 标准测试向量：img_key + sub_key -> mixin_key == ea1db124af3c7062474693fa704f4ff8
        # bar=514&baz=1919810&foo=114&wts=1702204169 + mixin_key 的 MD5
        params = {
            "foo": "114",
            "bar": "514",
            "baz": 1919810,
            "wts": 1702204169,
        }
        signed = enc_wbi(params, self.IMG_KEY, self.SUB_KEY)
        assert signed["wts"] == "1702204169"
        assert signed["w_rid"] == "6149fdadf571698ca7e6a567265cd0ee"

        # 含中文与空格参数（验证按 RFC 3986 / encodeURIComponent 编码为 %20 与大写百分号编码）
        params_unicode = {
            "foo": "one one four",
            "bar": "五一四",
            "baz": 1919810,
            "wts": 1684746387,
        }
        signed_unicode = enc_wbi(params_unicode, self.IMG_KEY, self.SUB_KEY)
        assert signed_unicode["w_rid"] == "3eae3dce5f9fc4425ade92c9db8fadd6"

    def test_enc_wbi_strips_forbidden_chars(self) -> None:
        params_dirty = {"foo": "11!(4)*'", "bar": "514", "baz": 1919810, "wts": 1702204169}
        signed = enc_wbi(params_dirty, self.IMG_KEY, self.SUB_KEY)
        assert signed["foo"] == "114"
        assert signed["w_rid"] == "6149fdadf571698ca7e6a567265cd0ee"

    @pytest.mark.asyncio
    async def test_fetch_video_context_and_comments(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path))
        clear_bili_caches()

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/x/frontend/finger/spi":
                return httpx.Response(
                    200,
                    json={"code": 0, "data": {"b_3": "MOCK_BUVID3", "b_4": "MOCK_BUVID4"}},
                )
            if path == "/x/web-interface/nav":
                # 模拟未登录态 code=-101 但依然携带 wbi_img
                return httpx.Response(
                    200,
                    json={
                        "code": -101,
                        "message": "账号未登录",
                        "data": {
                            "isLogin": False,
                            "wbi_img": {
                                "img_url": f"https://i0.hdslb.com/bfs/wbi/{self.IMG_KEY}.png",
                                "sub_url": f"https://i0.hdslb.com/bfs/wbi/{self.SUB_KEY}.png",
                            },
                        },
                    },
                )
            if path == "/x/web-interface/wbi/view":
                assert "w_rid" in request.url.params
                cookie_header = request.headers.get("cookie", "")
                assert "buvid3=MOCK_BUVID3" in cookie_header
                assert "buvid4=MOCK_BUVID4" in cookie_header
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "bvid": "BV1xx411c7mD",
                            "aid": 123456,
                            "title": "【翻唱合集】经典日系流行改编",
                            "desc": "原曲信息见分P与置顶评论",
                            "pubdate": 1704067200,  # 2024-01-01 08:00:00 CST
                            "pic": "http://i0.hdslb.com/bfs/archive/cover123.jpg",
                            "owner": {"mid": 998877, "name": "折原露露"},
                            "ugc_season": {"title": "露露的年度翻唱精选"},
                            "pages": [
                                {"cid": 1001, "page": 1, "part": "第一首", "duration": 210},
                                {"cid": 1002, "page": 2, "part": "夜に駆ける（钢琴版）", "duration": 258},
                            ],
                        },
                    },
                )
            if path == "/x/web-interface/view/detail/tag":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": [
                            {"tag_name": "翻唱"},
                            {"tag_name": "YOASOBI"},
                            {"tag_name": "钢琴版"},
                        ],
                    },
                )
            if path == "/x/v2/reply/wbi/main":
                hot_replies = [
                    {"rpid": 200 + i, "content": {"message": f"热门评论内容{i}"}}
                    for i in range(1, 11)
                ]
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "upper": {
                                "top": {
                                    "rpid": 101,
                                    "content": {"message": "P2 原唱：YOASOBI，钢琴编曲：露露"},
                                }
                            },
                            "top_replies": [
                                {
                                    "rpid": 101,
                                    "content": {"message": "P2 原唱：YOASOBI，钢琴编曲：露露"},
                                }
                            ],
                            "replies": hot_replies,
                        },
                    },
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(handler)
        ctx = await fetch_video_context(
            "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
            transport=transport,
        )

        assert ctx.bvid == "BV1xx411c7mD"
        assert ctx.aid == 123456
        assert ctx.cid == 1002
        assert ctx.page == 2
        assert ctx.page_title == "夜に駆ける（钢琴版）"
        assert ctx.uploader_name == "折原露露"
        assert ctx.uploader_mid == 998877
        assert ctx.collection_title == "露露的年度翻唱精选"
        assert ctx.publish_date == "2024-01-01"
        assert ctx.duration_sec == 258
        assert ctx.cover_url == "https://i0.hdslb.com/bfs/archive/cover123.jpg"
        assert ctx.tags == ["翻唱", "YOASOBI", "钢琴版"]
        # 1 条去重后的置顶 + 前 8 条热评 = 共 9 条
        assert len(ctx.top_comments) == 9
        assert ctx.top_comments[0] == "[置顶] P2 原唱：YOASOBI，钢琴编曲：露露"
        assert ctx.top_comments[1] == "[热评1] 热门评论内容1"
        assert ctx.top_comments[-1] == "[热评8] 热门评论内容8"

    @pytest.mark.asyncio
    async def test_comment_risk_control_graceful_degradation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path))
        clear_bili_caches()

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/x/frontend/finger/spi":
                return httpx.Response(200, json={"code": 0, "data": {"b_3": "B3", "b_4": "B4"}})
            if path == "/x/web-interface/nav":
                return httpx.Response(
                    200,
                    json={
                        "code": -101,
                        "data": {
                            "wbi_img": {
                                "img_url": f"https://i0.hdslb.com/bfs/wbi/{self.IMG_KEY}.png",
                                "sub_url": f"https://i0.hdslb.com/bfs/wbi/{self.SUB_KEY}.png",
                            }
                        },
                    },
                )
            if path == "/x/web-interface/wbi/view":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "bvid": "BV1GJ411x7h7",
                            "aid": 654321,
                            "cid": 888,
                            "title": "晴天 - 周杰伦 Cover",
                            "desc": "-",
                            "pubdate": 1700000000,
                            "pic": "//i0.hdslb.com/bfs/archive/pic.jpg",
                            "owner": {"mid": 111, "name": "测试UP主"},
                            "pages": [{"cid": 888, "page": 1, "part": "晴天 - 周杰伦 Cover", "duration": 269}],
                        },
                    },
                )
            if path in ("/x/web-interface/view/detail/tag", "/x/tag/archive/tags"):
                return httpx.Response(500)
            if path == "/x/v2/reply/wbi/main":
                return httpx.Response(200, json={"code": -352, "message": "风控校验失败"})
            return httpx.Response(404)

        ctx = await fetch_video_context("BV1GJ411x7h7", transport=httpx.MockTransport(handler))
        assert ctx.bvid == "BV1GJ411x7h7"
        assert ctx.description == ""
        assert ctx.tags == []
        assert ctx.top_comments == []

    def test_export_netscape_cookie_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path))
        assert export_netscape_cookie_file() is None

        cookie_json = tmp_path / "bili_cookies.json"
        cookie_json.write_text(
            json.dumps({"SESSDATA": "sess_abc123", "bili_jct": "csrf_xyz"}, ensure_ascii=False),
            encoding="utf-8",
        )
        exported = export_netscape_cookie_file()
        assert exported is not None
        assert exported.is_file()
        content = exported.read_text(encoding="utf-8")
        assert "Netscape HTTP Cookie File" in content
        assert "SESSDATA" in content
        assert "sess_abc123" in content

    @pytest.mark.asyncio
    async def test_download_cover_bytes(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("Referer") == "https://www.bilibili.com/"
            return httpx.Response(200, content=b"\xff\xd8\xff\xe0MOCK_JPEG")

        raw = await download_cover_bytes(
            "http://i0.hdslb.com/bfs/archive/test.jpg",
            transport=httpx.MockTransport(handler),
        )
        assert raw == b"\xff\xd8\xff\xe0MOCK_JPEG"


# ==============================================================================
# 3. LLM JSON 响应解析（Markdown 代码块、空版本、多人改编者、置信度、无 Key 拦截）
# ==============================================================================


class TestLLMIdentifier:
    def test_parse_markdown_fenced_json_with_empty_version_and_multi_arrangers(self) -> None:
        raw_llm_output = """下面是为您提取的结构化歌曲信息：
```json
{
  "original_title": {
    "value": "夜に駆ける",
    "confidence": "high",
    "evidence": "照搬视频标题中的日文原名『夜に駆ける』，未做翻译"
  },
  "version_label": {
    "value": "",
    "confidence": "high",
    "evidence": "标题仅含『Cover』字样，无特定曲风或器乐版本说明，按规则留空"
  },
  "arrangers": {
    "value": ["折原露露", "某幻君"],
    "confidence": "high",
    "evidence": "视频标题【折原露露×某幻君】及简介明确标注双人合唱"
  },
  "original_artists": {
    "value": ["YOASOBI"],
    "confidence": "medium",
    "evidence": "热评1指出原唱为 YOASOBI"
  },
  "source_work": {
    "value": "",
    "confidence": "high",
    "evidence": "流行单曲无特定游戏/影视作品出处"
  }
}
```
希望以上结果对您有帮助！"""

        result = parse_llm_recognition_response(raw_llm_output)
        assert isinstance(result, LLMRecognitionResult)
        assert result.original_title.value == "夜に駆ける"
        assert result.original_title.confidence == "high"
        assert result.version_label.value == ""
        assert result.arrangers.value == ["折原露露", "某幻君"]
        assert result.original_artists.value == ["YOASOBI"]
        assert result.original_artists.confidence == "medium"
        assert result.source_work.value == ""

    def test_parse_strips_outer_brackets_and_generic_cover_version(self) -> None:
        raw_with_brackets = json.dumps(
            {
                "original_title": {"value": "晴天", "confidence": "high", "evidence": "标题"},
                "version_label": {"value": "（温柔女声钢琴版）", "confidence": "high", "evidence": "标题括号"},
                "arrangers": {"value": ["露露"], "confidence": "high", "evidence": "UP主"},
                "original_artists": {"value": ["周杰伦"], "confidence": "high", "evidence": "简介"},
                "source_work": {"value": "", "confidence": "high", "evidence": "无"},
            },
            ensure_ascii=False,
        )
        res1 = parse_llm_recognition_response(raw_with_brackets)
        assert res1.version_label.value == "温柔女声钢琴版"

        raw_generic_cover = json.dumps(
            {
                "original_title": {"value": "晴天", "confidence": "high", "evidence": "标题"},
                "version_label": {"value": "翻唱版", "confidence": "low", "evidence": "标题写了翻唱"},
                "arrangers": {"value": ["露露"], "confidence": "high", "evidence": "UP主"},
                "original_artists": {"value": ["周杰伦"], "confidence": "high", "evidence": "简介"},
                "source_work": {"value": "《原神》", "confidence": "low", "evidence": "测试去书名号"},
            },
            ensure_ascii=False,
        )
        res2 = parse_llm_recognition_response(raw_generic_cover)
        assert res2.version_label.value == ""
        assert res2.source_work.value == "原神"

    @pytest.mark.asyncio
    async def test_missing_api_key_raises_chinese_error(self) -> None:
        video = VideoContext(bvid="BV1xx411c7mD", video_title="测试标题")
        settings = AppSettings(llm_api_key="   ")
        with pytest.raises(ValueError, match="设置.*API Key"):
            await identify_track_metadata(video, settings)

    @pytest.mark.asyncio
    async def test_identify_track_metadata_injects_up_rule_and_parses(self) -> None:
        video = VideoContext(
            bvid="BV1xx411c7mD",
            video_title="【露露】Weight of the World（八音盒版）",
            uploader_name="露露",
            uploader_mid=998877,
            top_comments=["[置顶] 尼尔：机械纪元 ED，作曲：冈部启一，原唱：J'Nique Nicole"],
        )
        up_rule = UpRule(
            uploader_mid=998877,
            uploader_name="露露",
            rule_note="标题格式固定为【改编者】原曲名（版本）",
        )
        payload = build_llm_context_payload(video, up_rule)
        assert "up_memory_rule" in payload
        assert "标题格式固定为【改编者】原曲名（版本）" in payload["up_memory_rule"]

        mock_response_json = json.dumps(
            {
                "original_title": {
                    "value": "Weight of the World",
                    "confidence": "high",
                    "evidence": "照搬视频标题英文原文",
                },
                "version_label": {
                    "value": "八音盒版",
                    "confidence": "high",
                    "evidence": "标题括号注明八音盒版",
                },
                "arrangers": {
                    "value": ["露露"],
                    "confidence": "high",
                    "evidence": "UP主及标题前缀",
                },
                "original_artists": {
                    "value": ["J'Nique Nicole"],
                    "confidence": "high",
                    "evidence": "置顶评论注明原唱",
                },
                "source_work": {
                    "value": "尼尔：机械纪元",
                    "confidence": "high",
                    "evidence": "置顶评论注明尼尔：机械纪元 ED",
                },
            },
            ensure_ascii=False,
        )

        mock_client = MagicMock()
        mock_completion = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=mock_response_json))]
        )
        mock_client.chat.completions.create = AsyncMock(return_value=mock_completion)
        mock_client.close = AsyncMock()

        settings = AppSettings(llm_api_key="sk-test-123456", rule_memory_enabled=True)
        result = await identify_track_metadata(video, settings, up_rule=up_rule, client=mock_client)

        assert result.original_title.value == "Weight of the World"
        assert result.version_label.value == "八音盒版"
        assert result.source_work.value == "尼尔：机械纪元"
        called_kwargs = mock_client.chat.completions.create.call_args.kwargs
        user_prompt_sent = called_kwargs["messages"][1]["content"]
        assert "up_memory_rule" in user_prompt_sent

    def test_original_track_type_clears_arrangers_and_up_rule_default_type(self) -> None:
        raw_original = json.dumps(
            {
                "track_type": {"value": "original", "confidence": "high", "evidence": "官方MV投稿"},
                "original_title": {"value": "晴天", "confidence": "high", "evidence": "标题"},
                "version_label": {"value": "", "confidence": "high", "evidence": "无"},
                "arrangers": {"value": ["官方频道"], "confidence": "low", "evidence": "误填搬运号"},
                "original_artists": {"value": ["周杰伦"], "confidence": "high", "evidence": "原唱"},
                "source_work": {"value": "", "confidence": "high", "evidence": "无"},
            },
            ensure_ascii=False,
        )
        res = parse_llm_recognition_response(raw_original)
        assert res.track_type.value == "original"
        assert res.arrangers.value == []
        assert res.original_artists.value == ["周杰伦"]

        video = VideoContext(
            bvid="BV1orig00001",
            video_title="【官方MV】晴天 - 周杰伦",
            uploader_name="官方音乐搬运",
            uploader_mid=555666,
        )
        up_rule = UpRule(
            uploader_mid=555666,
            uploader_name="官方音乐搬运",
            default_track_type="original",
            rule_note="",
        )
        payload = build_llm_context_payload(video, up_rule)
        assert "up_memory_rule" in payload
        assert "原曲 (original)" in payload["up_memory_rule"]

    @pytest.mark.asyncio
    async def test_generate_filename_regex_rule_success_and_invalid_syntax(self) -> None:
        settings = AppSettings(llm_api_key="sk-test")

        ok_client = MagicMock()
        ok_client.chat.completions.create = AsyncMock(
            return_value=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "label": "删除纯享版后缀",
                                    "pattern": r"【纯享版】",
                                    "replacement": "",
                                    "example": "晴天【纯享版】 → 晴天",
                                },
                                ensure_ascii=False,
                            )
                        )
                    )
                ]
            )
        )
        ok_client.close = AsyncMock()

        res = await generate_filename_regex_rule("删掉【纯享版】", settings, client=ok_client)
        assert res["id"].startswith("ai_")
        assert res["label"] == "删除纯享版后缀"
        assert res["pattern"] == r"【纯享版】"

        bad_client = MagicMock()
        bad_client.chat.completions.create = AsyncMock(
            return_value=SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "label": "坏正则",
                                    "pattern": "[unclosed",
                                    "replacement": "",
                                },
                                ensure_ascii=False,
                            )
                        )
                    )
                ]
            )
        )
        bad_client.close = AsyncMock()

        with pytest.raises(ValueError, match="语法不合法"):
            await generate_filename_regex_rule("坏正则", settings, client=bad_client)


# ==============================================================================
# 4. 下载模块双槽二进制定位与零转码脱壳/准备逻辑测试
# ==============================================================================


class TestDownloaderBinaryAndZeroTranscode:
    def test_resolve_binary_dual_slot_priority(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        data_dir = tmp_path / "data"
        bundled_dir = tmp_path / "bundled_bin"
        bundled_dir.mkdir(parents=True)
        monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
        monkeypatch.setenv("BILITUNE_BUNDLED_BIN_DIR", str(bundled_dir))

        exe_name = "yt-dlp.exe" if Path("C:/").exists() and hasattr(Path, "drive") else "yt-dlp"
        bundled_exe = bundled_dir / exe_name
        bundled_exe.write_bytes(b"BUNDLED")

        assert resolve_binary("yt-dlp") == bundled_exe.resolve()

        # 用户更新槽放入新版后应优先命中用户槽
        user_exe = data_dir / "bin" / exe_name
        user_exe.parent.mkdir(parents=True, exist_ok=True)
        user_exe.write_bytes(b"USER_UPDATED")
        assert resolve_binary("yt-dlp") == user_exe.resolve()

    def test_download_bilibili_audio_hires_flac_zero_transcode(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
        task_dir = tmp_path / "task1"
        video = VideoContext(bvid="BV1xx411c7mD", page=1)

        fake_ytdlp = tmp_path / "yt-dlp.exe"
        fake_ffmpeg = tmp_path / "ffmpeg.exe"
        fake_ytdlp.write_bytes(b"0")
        fake_ffmpeg.write_bytes(b"0")

        recorded_cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs):  # type: ignore[no-untyped-def]
            recorded_cmds.append(cmd)
            if cmd[0] == str(fake_ytdlp):
                raw_m4a = task_dir / "ytdlp_raw.m4a"
                raw_m4a.write_bytes(b"FMP4_FLAC_STREAM")
                info_json = task_dir / "ytdlp_raw.info.json"
                info_json.write_text(
                    json.dumps({"format_id": "30251", "acodec": "flac"}),
                    encoding="utf-8",
                )
            elif cmd[0] == str(fake_ffmpeg):
                out_file = Path(cmd[-1])
                out_file.write_bytes(b"NATIVE_FLAC_BYTES")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with (
            patch(
                "app.services.downloader.resolve_binary",
                side_effect=lambda name: fake_ytdlp if "yt-dlp" in name else fake_ffmpeg,
            ),
            patch("app.services.downloader.subprocess.run", side_effect=fake_run),
        ):
            out_path, fmt_id, label = download_bilibili_audio(video, task_dir)

        assert fmt_id == "30251"
        assert label == "Hi-Res 无损 (FLAC)"
        assert out_path.suffix == ".flac"
        assert out_path.read_bytes() == b"NATIVE_FLAC_BYTES"
        # 验证 ffmpeg 使用了 -vn -c:a copy 零转码脱壳
        ffmpeg_cmd = recorded_cmds[1]
        assert "-vn" in ffmpeg_cmd
        assert "-c:a" in ffmpeg_cmd
        assert "copy" in ffmpeg_cmd

    def test_prepare_target_audio_original_copies_without_ffmpeg(self, tmp_path: Path) -> None:
        src = tmp_path / "raw_audio.flac"
        src.write_bytes(b"LOSSLESS_AUDIO")
        dest_temp = tmp_path / "out" / "temp_track"

        with patch("app.services.downloader.subprocess.run") as mock_run:
            prepared = prepare_target_audio(src, dest_temp, "original")
            mock_run.assert_not_called()

        assert prepared.suffix == ".flac"
        assert prepared.read_bytes() == b"LOSSLESS_AUDIO"
