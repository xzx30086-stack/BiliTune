from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import TASKS, app
from app.models import AppSettings, TrackDraft, VideoContext
from app.services import cloud_asr, lyrics, phonetic_aligner


def test_phonetic_alignment_handles_homophones_and_intro_noise() -> None:
    """即使识别把“曼波”听成“慢拨”、把“反方向的钟”听成“泛方想的众”，读音对齐依然精准定位时间轴。"""
    lines = [
        "迷迷蒙蒙你给的梦",
        "出现裂缝隐隐作痛",
        "陕北曼波说书开唱",
    ]
    words = [
        # 前奏误识别的杂音，半全局对齐应自由跳过
        {"word": "嗯啊哈", "start": 1.2, "end": 2.0},
        {"word": "米米梦梦你给得萌", "start": 12.5, "end": 16.0},
        {"word": "初现列风音音做通", "start": 16.8, "end": 20.5},
        {"word": "闪北慢拨说舒开长", "start": 22.0, "end": 25.5},
    ]

    meta = phonetic_aligner.align_lines_to_word_timestamps(lines, words, language="zh")
    assert len(meta) == 3
    assert 12000 <= meta[0]["start_ms"] <= 13200
    assert 16300 <= meta[1]["start_ms"] <= 17500
    assert 21500 <= meta[2]["start_ms"] <= 22800
    assert meta[0]["confidence"] in ("high", "medium")
    assert meta[2]["confidence"] in ("high", "medium")
    assert not any(m["interpolated"] for m in meta)


def test_phonetic_alignment_japanese_kana_and_missing_line_interpolation() -> None:
    lines = [
        "あの子が言った",
        "完全未唱到的插值行",
        "世界が終わる",
    ]
    words = [
        {"word": "あのこがいった", "start": 5.0, "end": 7.0},
        {"word": "せかいがおわる", "start": 15.0, "end": 17.5},
    ]
    meta = phonetic_aligner.align_lines_to_word_timestamps(lines, words, language="ja")
    assert len(meta) == 3
    assert 4800 <= meta[0]["start_ms"] <= 5500
    assert 14500 <= meta[2]["start_ms"] <= 15500
    # 中间行严格单调位于两者之间，且低把握度标为 low
    assert meta[0]["start_ms"] <= meta[1]["start_ms"] <= meta[2]["start_ms"]
    assert meta[1]["confidence"] == "low"


def test_extract_bilingual_pairs_inline_and_alternating_formats() -> None:
    inline_text = "Hello world ｜ 你好世界\nGoodbye moon | 再见月亮"
    pairs_inline = lyrics.extract_bilingual_pairs(inline_text, bilingual_mode="auto")
    assert len(pairs_inline) == 2
    assert pairs_inline[0] == {"orig": "Hello world", "trans": "你好世界"}
    assert pairs_inline[1] == {"orig": "Goodbye moon", "trans": "再见月亮"}

    alt_text = (
        "君の前前前世から\n"
        "从你的前前前世起\n"
        "君を探しはじめたよ\n"
        "我便开始寻觅你\n"
    )
    pairs_alt = lyrics.extract_bilingual_pairs(alt_text, bilingual_mode="auto")
    assert len(pairs_alt) == 2
    assert pairs_alt[0] == {"orig": "君の前前前世から", "trans": "从你的前前前世起"}
    assert pairs_alt[1] == {"orig": "君を探しはじめたよ", "trans": "我便开始寻觅你"}

    pairs_none = lyrics.extract_bilingual_pairs(alt_text, bilingual_mode="none")
    assert len(pairs_none) == 4
    assert all(p["trans"] == "" for p in pairs_none)


@pytest.mark.asyncio
async def test_cloud_asr_alignment_produces_bilingual_lrc_and_line_meta(tmp_path: Path) -> None:
    fake_mp3 = tmp_path / "vocal.mp3"
    fake_mp3.write_bytes(b"ID3FAKE")
    settings = AppSettings(
        cloud_asr_enabled=True,
        cloud_asr_base_url="https://api.example.com/v1",
        cloud_asr_api_key="sk-test-key",
        cloud_asr_model="whisper-large-v3-turbo",
        lyrics_with_translation=True,
    )
    pairs = [
        {"orig": "Hello world", "trans": "你好世界"},
        {"orig": "See you again", "trans": "再次相见"},
    ]
    fake_api_resp = {
        "language": "en",
        "words": [
            {"word": "hello", "start": 3.2, "end": 3.6},
            {"word": "world", "start": 3.6, "end": 4.1},
            {"word": "see", "start": 8.0, "end": 8.3},
            {"word": "you", "start": 8.3, "end": 8.6},
            {"word": "again", "start": 8.6, "end": 9.1},
        ],
    }

    with patch(
        "app.services.cloud_asr._call_openai_transcriptions",
        new=AsyncMock(return_value=fake_api_resp),
    ):
        res = await cloud_asr.run_cloud_alignment(
            audio_path=fake_mp3,
            settings=settings,
            pairs=pairs,
            reference_source="LRCLIB",
            language="en",
            work_dir=tmp_path,
            vocal_already_compressed=True,
        )

    assert res.has_translation is True
    assert res.aligned_lines == 2
    assert len(res.line_meta) == 2
    assert "[00:03.20]Hello world" in res.lrc_text
    assert "[00:03.20]你好世界" in res.lrc_text
    assert "[00:08.00]See you again" in res.lrc_text
    assert "[00:08.00]再次相见" in res.lrc_text


def test_stream_task_audio_endpoint(tmp_path: Path) -> None:
    audio_file = tmp_path / "test_song.m4a"
    audio_file.write_bytes(b"\x00\x00\x00\x18ftypM4A ")

    task_id = "audio_stream_test_1"
    TASKS[task_id] = TrackDraft(
        task_id=task_id,
        video=VideoContext(bvid="BV1TEST00001", video_title="测试曲目"),
        raw_audio_path=str(audio_file),
    )
    try:
        client = TestClient(app)
        resp = client.get(f"/api/tasks/{task_id}/audio")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("audio/mp4")
        assert resp.content == b"\x00\x00\x00\x18ftypM4A "

        resp_missing = client.get("/api/tasks/nonexistent_task/audio")
        assert resp_missing.status_code == 404
    finally:
        TASKS.pop(task_id, None)


def test_worker_split_long_vad_segments_by_energy() -> None:
    worker_path = Path(__file__).resolve().parents[2] / "plugins" / "aligner_worker" / "worker.py"
    spec = importlib.util.spec_from_file_location("bilitune_worker_test", worker_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    np = pytest.importorskip("numpy")
    sr = 16000
    # 构造 10 秒音频：前 4.5s 有声，4.5s~5.5s 近静音换气，5.5s~10s 有声
    audio = np.ones(sr * 10, dtype=np.float32) * 0.5
    audio[int(sr * 4.5) : int(sr * 5.5)] = 0.001

    pieces = mod.split_long_vad_segments_by_energy(
        audio, sr, [(0, 10000)], max_phrase_ms=6500, min_piece_ms=1600
    )
    assert len(pieces) == 2
    # 切分点应落在 4.5s ~ 5.5s 换气静音谷值附近
    assert 4300 <= pieces[0][1] <= 5700
    assert pieces[0][1] == pieces[1][0]


def test_ai_correct_and_global_up_rule_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
    assert AppSettings().aligner_auto_run is False

    task_id = "ai_correct_test_1"
    TASKS[task_id] = TrackDraft(
        task_id=task_id,
        video=VideoContext(
            bvid="BV1CORRECT1",
            video_title="反方向的钟 | 司凤版",
            uploader_name="茶茶茶先森",
            uploader_mid=522067092,
        ),
        original_title="反方向的钟",
        version_label="",
        arrangers=["司凤"],
        original_artists=["周杰伦"],
    )

    from app.models import FieldPredictionList, FieldPredictionStr, LLMRecognitionResult

    fake_llm_res = LLMRecognitionResult(
        track_type=FieldPredictionStr(value="arrangement", confidence="high", evidence="改编翻唱"),
        original_title=FieldPredictionStr(value="反方向的钟", confidence="high", evidence="标题提取"),
        version_label=FieldPredictionStr(value="司凤版", confidence="high", evidence="按用户规则归入版本"),
        arrangers=FieldPredictionList(value=["茶茶茶先森"], confidence="high", evidence="AI翻唱歌手写UP主"),
        original_artists=FieldPredictionList(value=["周杰伦"], confidence="high", evidence="原唱"),
        source_work=FieldPredictionStr(value="", confidence="high", evidence="流行歌"),
    )

    try:
        client = TestClient(app)
        with patch(
            "app.services.llm_identifier.identify_track_metadata",
            new=AsyncMock(return_value=fake_llm_res),
        ):
            resp_global = client.post(
                f"/api/tasks/{task_id}/ai-correct",
                json={
                    "field": "arrangers",
                    "instruction": "AI模型翻唱歌手写UP主",
                    "scope": "global",
                    "current_values": {"arrangers": ["司凤"]},
                },
            )
            assert resp_global.status_code == 200
            body = resp_global.json()
            assert body["task"]["arrangers"] == ["茶茶茶先森"]
            assert body["task"]["version_label"] == "司凤版"
            assert "全局规则" in body["saved_memory"]

            g_list = client.get("/api/global-rules").json()
            assert len(g_list) == 1
            assert g_list[0]["rule_note"] == "AI模型翻唱歌手写UP主"

            resp_up = client.post(
                f"/api/tasks/{task_id}/ai-correct",
                json={
                    "field": "version_label",
                    "instruction": "司凤版保留在版本字段",
                    "scope": "up",
                    "current_values": {},
                },
            )
            assert resp_up.status_code == 200
            up_list = client.get("/api/up-rules").json()
            assert any(r["uploader_mid"] == 522067092 and "司凤版" in r["rule_note"] for r in up_list)
    finally:
        TASKS.pop(task_id, None)


def test_update_lyrics_on_completed_task_updates_saved_mp3_and_lrc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from app.services import downloader, tagger
    from app.models import TagPayload

    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
    ffmpeg_bin = downloader.resolve_binary("ffmpeg")
    saved_mp3 = tmp_path / "demo_saved.mp3"
    subprocess.run(
        [
            str(ffmpeg_bin), "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "1", "-q:a", "9", str(saved_mp3),
        ],
        check=True,
        capture_output=True,
    )
    tagger.write_audio_tags(
        saved_mp3,
        TagPayload(title="测试曲", artist="UP主; 原唱", lyrics="[00:01.00]旧歌词"),
    )
    saved_lrc = saved_mp3.with_suffix(".lrc")
    saved_lrc.write_text("[00:01.00]旧歌词\n", encoding="utf-8")

    task_id = "completed_lyrics_edit_1"
    TASKS[task_id] = TrackDraft(
        task_id=task_id,
        status="completed",
        video=VideoContext(bvid="BV1COMP12345", video_title="测试曲"),
        saved_output_path=str(saved_mp3),
        saved_lrc_path=str(saved_lrc),
        lyrics_text="[00:01.00]旧歌词",
    )
    try:
        client = TestClient(app)
        resp = client.put(
            f"/api/tasks/{task_id}/lyrics",
            json={
                "lyrics_text": "[00:02.50]新校对歌词",
                "lyrics_source": "手动校对",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["updated_file"] is True
        assert body["updated_lrc"] is True

        summary = tagger.read_audio_tags_summary(saved_mp3)
        assert summary["title"] == "测试曲"
        assert summary["artist"] == "UP主; 原唱"
        assert summary["lyrics"] == "[00:02.50]新校对歌词"
        assert saved_lrc.read_text(encoding="utf-8").strip() == "[00:02.50]新校对歌词"

        # 模拟用户将音频移动至新目录并重新定位
        moved_dir = tmp_path / "moved_music"
        moved_dir.mkdir()
        moved_mp3 = moved_dir / "demo_moved.mp3"
        saved_mp3.replace(moved_mp3)

        # 旧路径已失效，应返回 404 提示
        resp_missing = client.put(
            f"/api/tasks/{task_id}/lyrics",
            json={"lyrics_text": "[00:03.00]再次修改", "lyrics_source": "手动校对"},
        )
        assert resp_missing.status_code == 404

        # 重新定位新路径后，再次保存歌词应成功原地更新新文件
        resp_reloc = client.put(
            f"/api/tasks/{task_id}/output-path",
            json={"path": str(moved_mp3)},
        )
        assert resp_reloc.status_code == 200
        assert Path(resp_reloc.json()["task"]["saved_output_path"]) == moved_mp3.resolve()

        resp_again = client.put(
            f"/api/tasks/{task_id}/lyrics",
            json={"lyrics_text": "[00:03.00]再次修改", "lyrics_source": "手动校对"},
        )
        assert resp_again.status_code == 200
        assert tagger.read_audio_tags_summary(moved_mp3)["lyrics"] == "[00:03.00]再次修改"

        # 测试已入库后原地更新全部歌曲信息（标题/版本/改编者/原作者/专辑）并同步重命名文件
        resp_meta = client.put(
            f"/api/tasks/{task_id}/metadata",
            json={
                "track_type": "arrangement",
                "original_title": "反方向的钟",
                "version_label": "司凤版",
                "arrangers": ["茶茶茶先森"],
                "original_artists": ["周杰伦"],
                "source_work": "",
                "album": "",
                "publish_date": "2025-10-08",
                "cover_mode": "crop_square",
                "audio_format": "original",
                "lyrics_text": "[00:03.00]再次修改",
                "lyrics_source": "手动校对",
                "remember_up_rule": False,
                "up_rule_track_type": "auto",
                "up_rule_note": "",
            },
        )
        assert resp_meta.status_code == 200
        updated_task = resp_meta.json()
        renamed_path = Path(updated_task["saved_output_path"])
        assert renamed_path.is_file()
        assert renamed_path.name == "反方向的钟（司凤版） - 茶茶茶先森; 周杰伦.mp3"
        assert not moved_mp3.exists()
        meta_summary = tagger.read_audio_tags_summary(renamed_path)
        assert meta_summary["title"] == "反方向的钟（司凤版）"
        assert meta_summary["artist"] == "茶茶茶先森; 周杰伦"
        assert meta_summary["lyrics"] == "[00:03.00]再次修改"
    finally:
        TASKS.pop(task_id, None)
