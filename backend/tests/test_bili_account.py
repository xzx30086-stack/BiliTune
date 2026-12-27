from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

import httpx
import pytest

from app.services import bili_account, bilibili


def _json_response(
    data: dict,
    *,
    status_code: int = 200,
    headers: list[tuple[str, str]] | None = None,
) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        headers=headers,
        content=json.dumps(data, ensure_ascii=False).encode("utf-8"),
    )


@pytest.fixture(autouse=True)
def isolated_bili_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    bilibili.clear_bili_caches()
    yield data_dir
    bilibili.clear_bili_caches()


@pytest.mark.asyncio
async def test_qr_login_four_states_and_cookie_persistence(isolated_bili_env: Path) -> None:
    poll_responses = iter(
        [
            _json_response({"code": 0, "data": {"code": 86101, "message": "未扫码"}}),
            _json_response({"code": 0, "data": {"code": 86090, "message": "待确认"}}),
            _json_response({"code": 0, "data": {"code": 86038, "message": "已过期"}}),
            # 模拟只返回 code=0 但缺少 Set-Cookie SESSDATA 的异常情况
            _json_response({"code": 0, "data": {"code": 0, "url": "https://www.bilibili.com?SESSDATA=fake"}}),
            # 正常通过 Set-Cookie 下发
            _json_response(
                {"code": 0, "data": {"code": 0, "refresh_token": "rt_123456"}},
                headers=[
                    ("set-cookie", "SESSDATA=sess_ok; Path=/; Domain=.bilibili.com"),
                    ("set-cookie", "bili_jct=csrf_ok; Path=/; Domain=.bilibili.com"),
                    ("set-cookie", "DedeUserID=88888; Path=/; Domain=.bilibili.com"),
                ],
            ),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/passport-login/web/qrcode/generate":
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "url": "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=qk_abc",
                        "qrcode_key": "qk_abc",
                    },
                }
            )
        if request.url.path == "/x/passport-login/web/qrcode/poll":
            return next(poll_responses)
        if request.url.path == "/x/frontend/finger/spi":
            return _json_response({"code": 0, "data": {"b_3": "buvid3_val", "b_4": "buvid4_val"}})
        raise AssertionError(f"Unexpected request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        qr = await bili_account.create_qr_login(client=client)
        assert qr.qrcode_key == "qk_abc"
        assert "qrcode_key=qk_abc" in qr.url

        assert (await bili_account.poll_qr_login("qk_abc", client=client)).status == "waiting_scan"
        assert (await bili_account.poll_qr_login("qk_abc", client=client)).status == "waiting_confirm"
        assert (await bili_account.poll_qr_login("qk_abc", client=client)).status == "expired"
        # 绝不从 URL 提取假 Cookie
        bad_res = await bili_account.poll_qr_login("qk_abc", client=client)
        assert bad_res.status == "error"

        ok_res = await bili_account.poll_qr_login("qk_abc", client=client)
        assert ok_res.status == "success"

    saved = bilibili.load_saved_cookies()
    assert saved["SESSDATA"] == "sess_ok"
    assert saved["bili_jct"] == "csrf_ok"
    assert saved["DedeUserID"] == "88888"
    assert saved["buvid3"] == "buvid3_val"
    assert saved["buvid4"] == "buvid4_val"
    assert saved["refresh_token"] == "rt_123456"


@pytest.mark.asyncio
async def test_account_status_and_logout(isolated_bili_env: Path) -> None:
    # 未登录时直接返回 logged_in=False
    status_none = await bili_account.get_account_status()
    assert status_none.logged_in is False

    # 写入 Cookie 后测试登录态与大会员识别
    (isolated_bili_env / "bili_cookies.json").write_text(
        json.dumps({"SESSDATA": "s1", "bili_jct": "c1", "DedeUserID": "1001"}),
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/web-interface/nav":
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "isLogin": True,
                        "mid": 1001,
                        "uname": "测试音乐人",
                        "face": "//i0.hdslb.com/bfs/face/abc.jpg",
                        "vipStatus": 1,
                        "vip_label": {"text": "年度大会员"},
                    },
                }
            )
        raise AssertionError(f"Unexpected: {request.url}")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=bilibili.load_saved_cookies(),
    ) as client:
        acc = await bili_account.get_account_status(client=client)
    assert acc.logged_in is True
    assert acc.mid == 1001
    assert acc.uname == "测试音乐人"
    assert acc.face == "https://i0.hdslb.com/bfs/face/abc.jpg"
    assert acc.vip_active is True
    assert acc.vip_label == "年度大会员"

    bili_account.logout()
    assert bilibili.load_saved_cookies() == {}


@pytest.mark.asyncio
async def test_fav_folders_pagination_filtering_and_move_fallback(isolated_bili_env: Path) -> None:
    (isolated_bili_env / "bili_cookies.json").write_text(
        json.dumps({"SESSDATA": "s1", "bili_jct": "csrf_token", "DedeUserID": "2002"}),
        encoding="utf-8",
    )
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/x/frontend/finger/spi":
            return _json_response({"code": 0, "data": {"b_3": "b3", "b_4": "b4"}})
        if request.url.path == "/x/v3/fav/folder/created/list-all":
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "list": [
                            {"id": 111, "title": "待入库", "media_count": 3},
                            {"id": 222, "title": "已出库", "media_count": 10},
                        ]
                    },
                }
            )
        if request.url.path == "/x/v3/fav/resource/list":
            pn = int(urllib.parse.parse_qs(request.url.query.decode())["pn"][0])
            if pn == 1:
                return _json_response(
                    {
                        "code": 0,
                        "data": {
                            "info": {"title": "待入库"},
                            "has_more": True,
                            "medias": [
                                {
                                    "id": 10001,
                                    "type": 2,
                                    "attr": 0,
                                    "bvid": "BV1aa411c7AA",
                                    "title": "晴天钢琴版",
                                    "cover": "//i0.hdslb.com/a.jpg",
                                    "duration": 210,
                                    "upper": {"name": "UP1"},
                                },
                                {
                                    "id": 10002,
                                    "type": 2,
                                    "attr": 9,
                                    "bvid": "BV1aa411c7BB",
                                    "title": "已失效视频",
                                    "duration": 0,
                                },
                                {
                                    "id": 10003,
                                    "type": 12,
                                    "attr": 0,
                                    "bvid": "BV1aa411c7CC",
                                    "title": "非视频音频专栏",
                                    "duration": 100,
                                },
                            ],
                        },
                    }
                )
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "has_more": False,
                        "medias": [
                            {
                                "id": 10004,
                                "type": 2,
                                "attr": 0,
                                "bvid": "BV1aa411c7DD",
                                "title": "第二页曲目",
                                "cover": "https://i0.hdslb.com/d.jpg",
                                "duration": 180,
                                "upper": {"name": "UP2"},
                            }
                        ],
                    },
                }
            )
        if request.url.path == "/x/v3/fav/resource/move":
            # 第一次直接 move 成功，第二次模拟 move 失败触发 copy + batch-del
            move_count = sum(1 for _, p in calls if p == "/x/v3/fav/resource/move")
            if move_count == 1:
                return _json_response({"code": 0, "message": "0"})
            return _json_response({"code": -400, "message": "move unsupported"})
        if request.url.path == "/x/v3/fav/resource/copy":
            return _json_response({"code": 0})
        if request.url.path == "/x/v3/fav/resource/batch-del":
            return _json_response({"code": 0})
        raise AssertionError(f"Unexpected: {request.url}")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        cookies=bilibili.load_saved_cookies(),
    ) as client:
        folders = await bili_account.list_my_fav_folders(client=client)
        assert [f.media_id for f in folders] == [111, 222]

        items = await bili_account.list_fav_folder_items(111, client=client)
        assert [it.bvid for it in items] == ["BV1aa411c7AA", "BV1aa411c7DD"]
        assert all(it.page == 1 for it in items)

        # 主路径成功
        await bili_account.move_fav_resources(111, 222, [10001], client=client)
        # 主路径失败 → 回退 copy + batch-del
        await bili_account.move_fav_resources(111, 222, [10004], client=client)

    paths = [p for _, p in calls]
    assert "/x/v3/fav/resource/copy" in paths
    assert "/x/v3/fav/resource/batch-del" in paths


@pytest.mark.asyncio
async def test_expand_input_all_five_formats(isolated_bili_env: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/frontend/finger/spi":
            return _json_response({"code": 0, "data": {"b_3": "b3", "b_4": "b4"}})
        if request.url.path == "/x/web-interface/nav":
            return _json_response(
                {
                    "code": -101,
                    "data": {
                        "wbi_img": {
                            "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                            "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
                        }
                    },
                }
            )
        if request.url.path == "/x/v3/fav/resource/list":
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "info": {"title": "测试收藏夹"},
                        "has_more": False,
                        "medias": [
                            {
                                "id": 1,
                                "type": 2,
                                "attr": 0,
                                "bvid": "BV1fav411c701",
                                "title": "收藏夹曲目",
                                "duration": 150,
                                "upper": {"name": "UP_FAV"},
                            }
                        ],
                    },
                }
            )
        if request.url.path == "/x/polymer/web-space/seasons_archives_list":
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "meta": {"name": "测试翻唱合集"},
                        "page": {"total": 2},
                        "archives": [
                            {"aid": 10, "bvid": "BV1col411c701", "title": "合集曲1", "duration": 200},
                            {"aid": 11, "bvid": "BV1col411c702", "title": "合集曲2", "duration": 210},
                        ],
                    },
                }
            )
        if request.url.path == "/x/web-interface/wbi/view":
            qs = urllib.parse.parse_qs(request.url.query.decode())
            bvid = qs.get("bvid", [""])[0]
            if bvid == "BV1mul411c71":
                return _json_response(
                    {
                        "code": 0,
                        "data": {
                            "bvid": bvid,
                            "aid": 500,
                            "title": "多P精选集",
                            "owner": {"name": "多PUP"},
                            "duration": 400,
                            "pages": [
                                {"page": 1, "part": "第一首", "duration": 180},
                                {"page": 2, "part": "第二首", "duration": 220},
                            ],
                        },
                    }
                )
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "bvid": "BV1sgl411c71",
                        "aid": 600,
                        "title": "单P视频",
                        "owner": {"name": "单PUP"},
                        "duration": 190,
                        "pages": [{"page": 1, "part": "单P视频", "duration": 190}],
                    },
                }
            )
        raise AssertionError(f"Unexpected: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # 1. 收藏夹 3 种 URL
        for fav_url in (
            "https://space.bilibili.com/12345/favlist?fid=999111",
            "https://www.bilibili.com/medialist/detail/ml999111",
            "https://www.bilibili.com/list/ml999111",
        ):
            res_fav = await bili_account.expand_input(fav_url, client=client)
            assert res_fav.kind == "favorite"
            assert res_fav.source_fav_media_id == 999111
            assert len(res_fav.items) == 1

        # 2. 合集 2 种 URL
        for col_url in (
            "https://space.bilibili.com/12345/channel/collectiondetail?sid=888222",
            "https://space.bilibili.com/12345/lists/888222?type=season",
        ):
            res_col = await bili_account.expand_input(col_url, client=client)
            assert res_col.kind == "collection"
            assert res_col.title == "测试翻唱合集"
            assert len(res_col.items) == 2

        # 3. 带 ?p=2 的多P链接 → 仅返回该分P
        res_p2 = await bili_account.expand_input(
            "https://www.bilibili.com/video/BV1mul411c71?p=2", client=client
        )
        assert res_p2.kind == "video"
        assert len(res_p2.items) == 1
        assert res_p2.items[0].page == 2
        assert res_p2.items[0].part_title == "第二首"

        # 4. 不带 ?p= 的多P链接 → 展开全部分P
        res_multi = await bili_account.expand_input(
            "https://www.bilibili.com/video/BV1mul411c71", client=client
        )
        assert res_multi.kind == "multi_page"
        assert len(res_multi.items) == 2
        assert [i.page for i in res_multi.items] == [1, 2]

        # 5. 单P视频
        res_single = await bili_account.expand_input("BV1sgl411c71", client=client)
        assert res_single.kind == "video"
        assert len(res_single.items) == 1


@pytest.mark.asyncio
async def test_fav_folder_412_retry_and_recovery(
    isolated_bili_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bili_account, "_PAGE_PACE_DELAY_SEC", 0.0)
    monkeypatch.setattr(bili_account, "_RETRY_412_BASE_DELAY_SEC", 0.0)

    pn2_attempts = 0
    spi_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pn2_attempts, spi_calls
        if request.url.path == "/x/frontend/finger/spi":
            spi_calls += 1
            return _json_response({"code": 0, "data": {"b_3": f"b3_{spi_calls}", "b_4": f"b4_{spi_calls}"}})
        if request.url.path == "/x/v3/fav/resource/list":
            qs = urllib.parse.parse_qs(request.url.query.decode())
            pn = int(qs.get("pn", ["1"])[0])
            if pn == 1:
                return _json_response(
                    {
                        "code": 0,
                        "data": {
                            "info": {"title": "防412收藏夹"},
                            "has_more": True,
                            "medias": [
                                {
                                    "id": 1,
                                    "type": 2,
                                    "attr": 0,
                                    "bvid": "BV1page1test1",
                                    "title": "第一页曲目",
                                    "duration": 180,
                                    "upper": {"name": "UP1"},
                                }
                            ],
                        },
                    }
                )
            pn2_attempts += 1
            if pn2_attempts == 1:
                return httpx.Response(412, text="Precondition Failed")
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "has_more": False,
                        "medias": [
                            {
                                "id": 2,
                                "type": 2,
                                "attr": 0,
                                "bvid": "BV1page2test2",
                                "title": "第二页曲目",
                                "duration": 200,
                                "upper": {"name": "UP2"},
                            }
                        ],
                    },
                }
            )
        raise AssertionError(f"Unexpected: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await bili_account.fetch_fav_folder_detail(164063433, client=client)
        assert res.title == "防412收藏夹"
        assert [it.bvid for it in res.items] == ["BV1page1test1", "BV1page2test2"]
        assert pn2_attempts == 2
        assert spi_calls >= 2


@pytest.mark.asyncio
async def test_fetch_fav_folder_page_single_page(isolated_bili_env: Path) -> None:
    requested_pns: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/frontend/finger/spi":
            return _json_response({"code": 0, "data": {"b_3": "b3", "b_4": "b4"}})
        if request.url.path == "/x/v3/fav/resource/list":
            qs = urllib.parse.parse_qs(request.url.query.decode())
            pn = int(qs.get("pn", ["1"])[0])
            requested_pns.append(pn)
            return _json_response(
                {
                    "code": 0,
                    "data": {
                        "info": {"title": "超大收藏夹", "media_count": 120},
                        "has_more": pn == 1,
                        "medias": [
                            {
                                "id": pn,
                                "type": 2,
                                "attr": 0,
                                "bvid": f"BV1page{pn}only0",
                                "title": f"第{pn}页曲目",
                                "duration": 180,
                                "upper": {"name": "UP"},
                            }
                        ],
                    },
                }
            )
        raise AssertionError(f"Unexpected: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        p1 = await bili_account.fetch_fav_folder_page(164063433, page=1, page_size=20, client=client)
        assert p1.title == "超大收藏夹"
        assert p1.page == 1
        assert p1.has_more is True
        assert p1.total_count == 120
        assert [it.bvid for it in p1.items] == ["BV1page1only0"]
        assert requested_pns == [1]

        p2 = await bili_account.fetch_fav_folder_page(164063433, page=2, page_size=20, client=client)
        assert p2.page == 2
        assert p2.has_more is False
        assert [it.bvid for it in p2.items] == ["BV1page2only0"]
        assert requested_pns == [1, 2]
