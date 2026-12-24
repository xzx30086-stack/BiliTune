from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.models import AccountStatus, ExpandItem, ExpandResult, FavFolder, QrLoginPoll, QrLoginStart, TrackDraft, VideoContext
from app.services import bili_account, downloader, ingest_registry


@pytest.fixture()
def m2_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "output"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    main.QUEUE.reset_for_tests()
    monkeypatch.setattr(main.QUEUE, "min_interval_sec", 0.0)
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


def test_account_qr_favorites_and_settings_validation(m2_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = m2_client

    # 未登录访问收藏夹应返回 401
    assert client.get("/api/favorites").status_code == 401

    async def fake_get_account():
        return AccountStatus(logged_in=True, mid=1234, uname="Tester", vip_active=True, vip_label="大会员")

    async def fake_create_qr():
        return QrLoginStart(qrcode_key="k123", url="https://passport.bilibili.com/scan?key=k123")

    async def fake_poll_qr(key: str):
        return QrLoginPoll(status="waiting_scan", message="请扫码")

    async def fake_favs():
        return [FavFolder(media_id=10, title="待入库", media_count=2), FavFolder(media_id=20, title="出库", media_count=5)]

    monkeypatch.setattr(bili_account, "get_account_status", fake_get_account)
    monkeypatch.setattr(bili_account, "create_qr_login", fake_create_qr)
    monkeypatch.setattr(bili_account, "poll_qr_login", fake_poll_qr)
    monkeypatch.setattr(bili_account, "list_my_fav_folders", fake_favs)

    acc_res = client.get("/api/account")
    assert acc_res.status_code == 200
    assert acc_res.json()["uname"] == "Tester"

    qr_res = client.post("/api/account/qr")
    assert qr_res.status_code == 200
    assert qr_res.json()["qr_image_data_url"].startswith("data:image/svg+xml")

    assert client.get("/api/account/qr/k123").json()["status"] == "waiting_scan"
    assert client.get("/api/favorites").json()[0]["media_id"] == 10
    assert client.post("/api/account/logout").json()["ok"] is True

    # 设置页切换为模式B时，待入库 == 出库必须 400 拦截
    settings = client.get("/api/settings").json()
    assert settings["ingest_dedupe_mode"] == "local_record"
    settings["ingest_dedupe_mode"] = "fav_move"
    settings["fav_inbox_media_id"] = 10
    settings["fav_outbox_media_id"] = 10
    assert client.put("/api/settings", json=settings).status_code == 400


def test_expand_batch_dedupe_queue_and_ingested_crud(m2_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = m2_client

    ingest_registry.mark_ingested("BV1done11111", 1, title="老歌", artist="UP1; 原唱", output_path="D:/music/老歌.m4a")

    async def fake_expand(text: str):
        return ExpandResult(
            kind="favorite",
            title="我的待入库",
            source_fav_media_id=10,
            items=[
                ExpandItem(bvid="BV1done11111", aid=1, page=1, title="老歌", duration_sec=100),
                ExpandItem(bvid="BV1new222222", aid=2, page=1, title="新歌", duration_sec=120),
            ],
        )

    monkeypatch.setattr(bili_account, "expand_input", fake_expand)

    exp_res = client.post("/api/expand", json={"url_or_bv": "https://space.bilibili.com/1/favlist?fid=10"})
    assert exp_res.status_code == 200
    items = exp_res.json()["items"]
    assert items[0]["ingested"] is True
    assert items[0]["ingested_path"] == "D:/music/老歌.m4a"
    assert items[1]["ingested"] is False

    # 暂停队列以便断言排队行为不立即跑失败
    assert client.post("/api/queue/pause").json()["paused"] is True

    batch_res = client.post(
        "/api/tasks/batch",
        json={
            "items": [
                {"bvid": "BV1done11111", "page": 1},
                {"bvid": "BV1new222222", "page": 1},
            ],
            "source_fav_media_id": 10,
            "batch_label": "我的待入库",
            "force": False,
        },
    )
    assert batch_res.status_code == 200
    body = batch_res.json()
    assert len(body["created"]) == 1
    assert body["created"][0]["video"]["bvid"] == "BV1new222222"
    assert body["created"][0]["batch_label"] == "我的待入库"
    assert len(body["skipped"]) == 1
    assert body["skipped"][0]["bvid"] == "BV1done11111"

    q_status = client.get("/api/queue").json()
    assert q_status["paused"] is True
    assert q_status["queued"] == 1

    # force=True 应强制放行已入库曲目
    force_res = client.post(
        "/api/tasks/batch",
        json={
            "items": [{"bvid": "BV1done11111", "page": 1}],
            "source_fav_media_id": 10,
            "batch_label": "我的待入库",
            "force": True,
        },
    )
    assert force_res.status_code == 200
    assert len(force_res.json()["created"]) == 1

    # 查询与删除已入库记录
    ingested_list = client.get("/api/ingested").json()
    assert len(ingested_list) == 1
    assert ingested_list[0]["key"] == "BV1done11111:p1"
    assert client.delete("/api/ingested/BV1done11111:p1").json()["deleted"] is True
    assert client.get("/api/ingested").json() == []


def test_confirm_mutually_exclusive_modes_a_and_b(m2_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, tmp_path, out_dir = m2_client

    # --- 1. 默认模式 A (local_record)：登记本地去重且不触发收藏夹移动 ---
    settings = client.get("/api/settings").json()
    settings["output_dir"] = str(out_dir)
    settings["ingest_dedupe_mode"] = "local_record"
    settings["fav_inbox_media_id"] = 100
    settings["fav_outbox_media_id"] = 200
    put_a = client.put("/api/settings", json=settings)
    assert put_a.status_code == 200
    assert put_a.json()["dedupe_skip_ingested"] is True
    assert put_a.json()["fav_move_enabled"] is False

    moved_calls: list[tuple[int, int, list[int]]] = []

    async def fake_move_ok(src: int, tar: int, aids: list[int]):
        moved_calls.append((src, tar, aids))

    monkeypatch.setattr(bili_account, "move_fav_resources", fake_move_ok)

    audio0 = _make_sample_m4a(tmp_path / "a0.m4a")
    main.TASKS["t_mode_a"] = TrackDraft(
        task_id="t_mode_a",
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1mod000000",
            aid=7770,
            page=1,
            video_title="模式A测试歌",
            uploader_name="UP0",
            publish_date="2026-10-01",
            webpage_url="https://www.bilibili.com/video/BV1mod000000",
        ),
        raw_audio_path=str(audio0),
        raw_audio_ext=".m4a",
        source_fav_media_id=100,
    )
    main.TASK_ORDER.insert(0, "t_mode_a")

    res_a = client.post(
        "/api/tasks/t_mode_a/confirm",
        json={
            "original_title": "模式A测试歌",
            "version_label": "",
            "arrangers": ["UP0"],
            "original_artists": ["原唱0"],
        },
    )
    assert res_a.status_code == 200
    assert res_a.json()["fav_move_status"] == ""
    assert moved_calls == []
    assert ingest_registry.is_ingested("BV1mod000000", 1) is True

    # --- 2. 切换模式 B (fav_move)：不因本地旧记录跳过，且确认后触发收藏夹移动 ---
    settings["ingest_dedupe_mode"] = "fav_move"
    put_b = client.put("/api/settings", json=settings)
    assert put_b.status_code == 200
    assert put_b.json()["dedupe_skip_ingested"] is False
    assert put_b.json()["fav_move_enabled"] is True

    # 验证模式 B 下即使有旧记录，expand 也不标灰，batch 也不跳过
    async def fake_expand_b(text: str):
        return ExpandResult(
            kind="favorite",
            title="待入库",
            source_fav_media_id=100,
            items=[ExpandItem(bvid="BV1mod000000", aid=7770, page=1, title="模式A测试歌")],
        )

    monkeypatch.setattr(bili_account, "expand_input", fake_expand_b)
    exp_b = client.post("/api/expand", json={"url_or_bv": "https://space.bilibili.com/1/favlist?fid=100"})
    assert exp_b.status_code == 200
    assert exp_b.json()["items"][0]["ingested"] is False

    client.post("/api/queue/pause")
    batch_b = client.post(
        "/api/tasks/batch",
        json={
            "items": [{"bvid": "BV1mod000000", "page": 1}],
            "source_fav_media_id": 100,
            "batch_label": "待入库",
            "force": False,
        },
    )
    assert batch_b.status_code == 200
    assert len(batch_b.json()["created"]) == 1
    assert batch_b.json()["skipped"] == []
    client.post("/api/queue/resume")

    audio1 = _make_sample_m4a(tmp_path / "a1.m4a")
    main.TASKS["t_move_ok"] = TrackDraft(
        task_id="t_move_ok",
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1mov111111",
            aid=7771,
            page=1,
            video_title="测试歌1",
            uploader_name="UP1",
            publish_date="2026-10-01",
            webpage_url="https://www.bilibili.com/video/BV1mov111111",
        ),
        raw_audio_path=str(audio1),
        raw_audio_ext=".m4a",
        source_fav_media_id=100,
    )
    main.TASK_ORDER.insert(0, "t_move_ok")

    res_ok = client.post(
        "/api/tasks/t_move_ok/confirm",
        json={
            "original_title": "测试歌1",
            "version_label": "",
            "arrangers": ["UP1"],
            "original_artists": ["原唱1"],
        },
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["status"] == "completed"
    assert res_ok.json()["fav_move_status"] == "moved"
    assert moved_calls == [(100, 200, [7771])]
    # 模式 B 下不应写入本地去重表
    assert ingest_registry.is_ingested("BV1mov111111", 1) is False

    # 模拟移出收藏夹失败：仍必须入库成功且 fav_move_status 记为 failed: ...
    async def fake_move_fail(src: int, tar: int, aids: list[int]):
        raise RuntimeError("权限不足")

    monkeypatch.setattr(bili_account, "move_fav_resources", fake_move_fail)

    audio2 = _make_sample_m4a(tmp_path / "a2.m4a")
    main.TASKS["t_move_fail"] = TrackDraft(
        task_id="t_move_fail",
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1mov222222",
            aid=7772,
            page=1,
            video_title="测试歌2",
            uploader_name="UP2",
            publish_date="2026-10-02",
            webpage_url="https://www.bilibili.com/video/BV1mov222222",
        ),
        raw_audio_path=str(audio2),
        raw_audio_ext=".m4a",
        source_fav_media_id=100,
    )
    main.TASK_ORDER.insert(0, "t_move_fail")

    res_fail = client.post(
        "/api/tasks/t_move_fail/confirm",
        json={
            "original_title": "测试歌2",
            "version_label": "钢琴版",
            "arrangers": ["UP2"],
            "original_artists": ["原唱2"],
        },
    )
    assert res_fail.status_code == 200
    assert res_fail.json()["status"] == "completed"
    assert res_fail.json()["fav_move_status"].startswith("failed:")
    assert Path(res_fail.json()["saved_output_path"]).is_file()
    assert ingest_registry.is_ingested("BV1mov222222", 1) is False
