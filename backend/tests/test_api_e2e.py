from __future__ import annotations

import io
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import main
from app.models import TrackDraft, VideoContext
from app.services import downloader, tagger


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "output"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    main.TASKS.clear()
    main.TASK_ORDER.clear()
    main.COVER_CACHE.clear()

    client = TestClient(main.app)
    yield client, tmp_path, out_dir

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
            "0.3",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(dest),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"ffmpeg 生成测试 m4a 失败: {proc.stderr}"
    assert dest.is_file()
    return dest


def _make_sample_cover(dest: Path) -> Path:
    img = Image.new("RGB", (640, 360), color=(220, 80, 120))
    img.save(dest, format="JPEG")
    return dest


def test_health_and_settings_and_filename_preview(isolated_client) -> None:
    client, _, out_dir = isolated_client

    # 1. GET /api/health
    health_res = client.get("/api/health")
    assert health_res.status_code == 200
    health_data = health_res.json()
    assert health_data["status"] == "ok"
    assert health_data["binaries"]["yt_dlp"]["available"] is True
    assert health_data["binaries"]["ffmpeg"]["available"] is True

    # 2. GET & PUT /api/settings
    get_set_res = client.get("/api/settings")
    assert get_set_res.status_code == 200
    settings = get_set_res.json()
    assert settings["filename_template"] == "{title} - {artist}"
    assert settings["cover_mode"] == "crop_square"
    assert settings["audio_format"] == "original"
    assert settings["rule_memory_enabled"] is True

    settings["output_dir"] = str(out_dir)
    settings["filename_regex_pattern"] = r";\s+([^;]+)$"
    settings["filename_regex_replacement"] = r" (feat. \1)"
    put_ok = client.put("/api/settings", json=settings)
    assert put_ok.status_code == 200
    assert put_ok.json()["output_dir"] == str(out_dir)

    # 非法正则必须返回 400
    bad_settings = dict(settings)
    bad_settings["filename_regex_pattern"] = "[unclosed"
    put_bad = client.put("/api/settings", json=bad_settings)
    assert put_bad.status_code == 400

    # 还原无正则测试默认模板预览
    settings["filename_regex_pattern"] = ""
    settings["filename_regex_replacement"] = ""
    assert client.put("/api/settings", json=settings).status_code == 200

    # 3. POST /api/preview-filename
    prev_with_ver = client.post(
        "/api/preview-filename",
        json={
            "original_title": "晴天",
            "version_label": "温柔女声钢琴版",
            "arrangers": ["折原露露"],
            "original_artists": ["周杰伦"],
            "bvid": "BV1xx411c7mD",
            "uploader": "折原露露",
            "ext": "m4a",
        },
    )
    assert prev_with_ver.status_code == 200
    assert prev_with_ver.json()["filename"] == "晴天（温柔女声钢琴版） - 折原露露; 周杰伦.m4a"

    prev_no_ver = client.post(
        "/api/preview-filename",
        json={
            "original_title": "晴天",
            "version_label": "",
            "arrangers": ["折原露露"],
            "original_artists": ["周杰伦"],
            "bvid": "BV1xx411c7mD",
            "uploader": "折原露露",
            "ext": "m4a",
        },
    )
    assert prev_no_ver.status_code == 200
    assert prev_no_ver.json()["filename"] == "晴天 - 折原露露; 周杰伦.m4a"

    prev_regex = client.post(
        "/api/preview-filename",
        json={
            "original_title": "晴天",
            "version_label": "温柔女声钢琴版",
            "arrangers": ["折原露露"],
            "original_artists": ["周杰伦"],
            "bvid": "BV1xx411c7mD",
            "uploader": "折原露露",
            "ext": "m4a",
            "regex_pattern": r";\s+([^;]+)$",
            "regex_replacement": r" (feat. \1)",
        },
    )
    assert prev_regex.status_code == 200
    assert prev_regex.json()["filename"] == "晴天（温柔女声钢琴版） - 折原露露 (feat. 周杰伦).m4a"


def test_m1_confirm_and_output_pipeline(isolated_client) -> None:
    client, tmp_path, out_dir = isolated_client

    # 配置输出目录与同步导出 .lrc
    settings = client.get("/api/settings").json()
    settings["output_dir"] = str(out_dir)
    settings["lyrics_export_lrc"] = True
    assert client.put("/api/settings", json=settings).status_code == 200

    sample_audio = _make_sample_m4a(tmp_path / "raw_audio.m4a")
    sample_cover = _make_sample_cover(tmp_path / "cover_raw.jpg")

    task_id = "e2etask0001"
    draft = TrackDraft(
        task_id=task_id,
        status="ready_for_review",
        progress_message="待确认",
        video=VideoContext(
            bvid="BV1ab411c7EF",
            aid=123456,
            cid=654321,
            page=1,
            video_title="【折原露露】晴天（温柔女声钢琴版）周杰伦 Cover",
            uploader_name="折原露露",
            uploader_mid=998877,
            publish_date="2026-05-20",
            webpage_url="https://www.bilibili.com/video/BV1ab411c7EF",
        ),
        raw_audio_path=str(sample_audio),
        raw_audio_ext=".m4a",
        stream_format_id="30280",
        stream_quality_label="高品质 192K (AAC)",
        raw_cover_path=str(sample_cover),
        original_title="晴天",
        version_label="温柔女声钢琴版",
        arrangers=["折原露露"],
        original_artists=["周杰伦"],
        source_work="",
        publish_date="2026-05-20",
    )
    main.TASKS[task_id] = draft
    main.TASK_ORDER.insert(0, task_id)

    # 1. 验证封面 3 模式预览
    for mode, expected_square in (("crop_square", True), ("original", False), ("blur_square", True)):
        resp = client.get(f"/api/tasks/{task_id}/cover-preview?mode={mode}")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(resp.content)) as img:
            if expected_square:
                assert img.width == img.height
            else:
                assert img.width > img.height

    # 2. 验证确认写入（含双语 LRC 歌词、空专辑、记住 UP 主规律）
    bilingual_lrc = (
        "[00:00.50]Stories of old days\n"
        "[00:00.50]故事的小黄花\n"
        "[00:04.20]Born from that year\n"
        "[00:04.20]从出生那年就飘着"
    )
    confirm_res = client.post(
        f"/api/tasks/{task_id}/confirm",
        json={
            "original_title": "晴天",
            "version_label": "温柔女声钢琴版",
            "arrangers": ["折原露露"],
            "original_artists": ["周杰伦"],
            "source_work": "测试原曲出处",
            "album": "",
            "publish_date": "2026-05-20",
            "cover_mode": "crop_square",
            "audio_format": "original",
            "lyrics_text": bilingual_lrc,
            "remember_up_rule": True,
            "up_rule_note": "【UP主】原曲名（版本）原唱 Cover",
        },
    )
    assert confirm_res.status_code == 200, confirm_res.text
    confirmed = confirm_res.json()
    assert confirmed["status"] == "completed"

    expected_audio_path = out_dir / "晴天（温柔女声钢琴版） - 折原露露; 周杰伦.m4a"
    assert Path(confirmed["saved_output_path"]) == expected_audio_path
    assert expected_audio_path.is_file()

    expected_lrc_path = out_dir / "晴天（温柔女声钢琴版） - 折原露露; 周杰伦.lrc"
    assert Path(confirmed["saved_lrc_path"]) == expected_lrc_path
    assert expected_lrc_path.is_file()
    assert "故事的小黄花" in expected_lrc_path.read_text(encoding="utf-8")

    # 3. 回读标签验证
    summary = tagger.read_audio_tags_summary(expected_audio_path)
    assert summary["title"] == "晴天（温柔女声钢琴版）"
    assert summary["artist"] == "折原露露; 周杰伦"
    assert summary["album"] == ""
    assert summary["album_artist"] == ""
    assert summary["track_number"] == ""
    assert summary["date"] == "2026-05-20"
    assert "原曲出处：测试原曲出处" in summary["comment"]
    assert "BV号：BV1ab411c7EF" in summary["comment"]
    assert "https://www.bilibili.com/video/BV1ab411c7EF" in summary["comment"]
    assert summary["lyrics"] == bilingual_lrc
    assert summary["has_cover"] is True

    # 4. 验证规则记忆沉淀
    rules_res = client.get("/api/up-rules")
    assert rules_res.status_code == 200
    rules = rules_res.json()
    assert len(rules) == 1
    assert rules[0]["uploader_mid"] == 998877
    assert rules[0]["rule_note"] == "【UP主】原曲名（版本）原唱 Cover"


def test_frontend_static_hosting_serves_index_and_assets(isolated_client) -> None:
    client, _, _ = isolated_client

    index_res = client.get("/")
    assert index_res.status_code == 200
    assert "text/html" in index_res.headers.get("content-type", "")
    html = index_res.text
    assert '<div id="root"></div>' in html

    asset_matches = re.findall(r'(?:\./)?(assets/[^"\']+?\.(?:js|css))', html)
    assert len(asset_matches) >= 2
    for asset_rel in asset_matches:
        asset_res = client.get(f"/{asset_rel}")
        assert asset_res.status_code == 200, f"静态资源加载失败: /{asset_rel}"


def test_original_track_type_and_regex_rules_pipeline(isolated_client) -> None:
    client, tmp_path, out_dir = isolated_client

    settings = client.get("/api/settings").json()
    settings["output_dir"] = str(out_dir)
    settings["filename_regex_rules"] = [
        {
            "id": "strip_brackets",
            "label": "去除书名号与方括号",
            "pattern": r"[《》【】\[\]]",
            "replacement": "",
            "enabled": True,
        }
    ]
    assert client.put("/api/settings", json=settings).status_code == 200

    # 预览接口验证原曲忽略改编者 + 应用预设正则链
    preview_res = client.post(
        "/api/preview-filename",
        json={
            "track_type": "original",
            "original_title": "《晴天》",
            "version_label": "",
            "arrangers": ["误填搬运号"],
            "original_artists": ["周杰伦"],
            "bvid": "BV1orig99999",
            "uploader": "官方搬运号",
            "ext": "m4a",
        },
    )
    assert preview_res.status_code == 200
    assert preview_res.json()["final_artist"] == "周杰伦"
    assert preview_res.json()["filename"] == "晴天 - 周杰伦.m4a"

    sample_audio = _make_sample_m4a(tmp_path / "orig_raw.m4a")
    sample_cover = _make_sample_cover(tmp_path / "orig_cover.jpg")
    main.TASKS["t_orig_1"] = TrackDraft(
        task_id="t_orig_1",
        status="ready_for_review",
        video=VideoContext(
            bvid="BV1orig99999",
            aid=888999,
            page=1,
            video_title="【官方MV】《晴天》- 周杰伦",
            uploader_name="官方搬运号",
            uploader_mid=776655,
            publish_date="2026-08-08",
            webpage_url="https://www.bilibili.com/video/BV1orig99999",
        ),
        raw_audio_path=str(sample_audio),
        raw_audio_ext=".m4a",
        raw_cover_path=str(sample_cover),
        track_type="original",
        original_title="《晴天》",
        original_artists=["周杰伦"],
        publish_date="2026-08-08",
    )
    main.TASK_ORDER.insert(0, "t_orig_1")

    confirm_res = client.post(
        "/api/tasks/t_orig_1/confirm",
        json={
            "track_type": "original",
            "original_title": "《晴天》",
            "version_label": "",
            "arrangers": ["应被忽略的改编者"],
            "original_artists": ["周杰伦"],
            "publish_date": "2026-08-08",
            "remember_up_rule": True,
            "up_rule_track_type": "original",
            "up_rule_note": "",
        },
    )
    assert confirm_res.status_code == 200
    expected_path = out_dir / "晴天 - 周杰伦.m4a"
    assert Path(confirm_res.json()["saved_output_path"]) == expected_path
    assert expected_path.is_file()

    summary = tagger.read_audio_tags_summary(expected_path)
    assert summary["artist"] == "周杰伦"

    rules = client.get("/api/up-rules").json()
    assert len(rules) == 1
    assert rules[0]["default_track_type"] == "original"
    assert "原曲" in rules[0]["rule_note"]


def test_generate_regex_rule_endpoint(isolated_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, _ = isolated_client

    async def fake_gen(requirement: str, settings):
        return {
            "id": "ai_deadbeef",
            "label": "去除书名号",
            "pattern": r"[《》]",
            "replacement": "",
            "enabled": True,
            "example": "《晴天》 → 晴天",
        }

    monkeypatch.setattr(main.llm_identifier, "generate_filename_regex_rule", fake_gen)

    res = client.post(
        "/api/regex-rules/generate",
        json={"requirement": "去除书名号"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["rule"]["id"] == "ai_deadbeef"
    assert body["rule"]["label"] == "去除书名号"
    assert body["preview_arrangement_after"] == "晴天（温柔女声钢琴版） - 折原露露; 周杰伦"
    assert body["preview_original_after"] == "晴天 - 周杰伦"
