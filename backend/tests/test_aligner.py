from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import config, main
from app.models import (
    AppSettings,
    FieldPredictionList,
    FieldPredictionStr,
    LLMRecognitionResult,
    LyricsCandidate,
    TaskLyricsAlignResult,
    TrackDraft,
    VideoContext,
)
from app.services import aligner_host, bilibili, downloader, llm_identifier, lyrics


def _load_worker_module():
    worker_path = config.get_project_root() / "plugins" / "aligner_worker" / "worker.py"
    spec = importlib.util.spec_from_file_location("bilitune_aligner_worker_test", worker_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def m4_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "output"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("BILITUNE_DATA_DIR", str(data_dir))
    aligner_host.reset_state_for_tests()
    main.QUEUE.reset_for_tests()
    main.TASKS.clear()
    main.TASK_ORDER.clear()
    main.COVER_CACHE.clear()
    main.TASK_ALIGN_PROGRESS.clear()

    client = TestClient(main.app)
    yield client, tmp_path, data_dir, out_dir

    aligner_host.reset_state_for_tests()
    main.QUEUE.reset_for_tests()
    main.TASKS.clear()
    main.TASK_ORDER.clear()
    main.COVER_CACHE.clear()
    main.TASK_ALIGN_PROGRESS.clear()


def _create_fake_installed_aligner(
    data_dir: Path,
    *,
    variant: str = "cpu",
    whisper_model: str = "small",
    python_exe: Path | None = None,
) -> Path:
    aligner_dir = data_dir / "plugins" / "aligner"
    runtime_dir = aligner_dir / "runtime" / "python"
    models_dir = aligner_dir / "models"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    if python_exe is not None:
        py_path = python_exe
    else:
        py_path = runtime_dir / ("python.exe" if sys.platform == "win32" else "bin/python3")
        py_path.parent.mkdir(parents=True, exist_ok=True)
        py_path.write_bytes(b"fake-python-runtime-" * 100)

    (models_dir / "dummy_model.onnx").write_bytes(b"onnx-weights-" * 200)

    manifest = {
        "version": aligner_host.ALIGNER_PLUGIN_VERSION,
        "variant": variant,
        "whisper_model": whisper_model,
        "python_executable": str(py_path),
        "installed_at": "2026-12-17T12:00:00",
    }
    (aligner_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (aligner_dir / "worker.py").write_text("# placeholder", encoding="utf-8")
    return aligner_dir


# ==================== 1. 双语 LRC 拆解与重挂载纯函数 ====================


def test_extract_and_rebuild_bilingual_lrc_interpolation_and_monotonic() -> None:
    src_lrc = (
        "[ti:前前前世]\n"
        "[00:10.00]君の前前前世から僕は\n"
        "[00:10.02]从你的前前前世起我便\n"
        "[00:14.50]君を探しはじめたよ\n"
        "[00:14.50]开始寻觅你的踪迹了啊\n"
        "[00:20.00]//\n"
        "[00:22.00]やっと目を覚ましたかい\n"
    )
    pairs = lyrics.extract_bilingual_pairs(src_lrc)
    assert pairs == [
        {"orig": "君の前前前世から僕は", "trans": "从你的前前前世起我便"},
        {"orig": "君を探しはじめたよ", "trans": "开始寻觅你的踪迹了啊"},
        {"orig": "やっと目を覚ましたかい", "trans": ""},
    ]

    # 第 2 行对齐缺失 (None)，且第 3 行时间戳故意略小于第 1 行，验证线性插值与单调钳位
    rebuilt, has_trans = lyrics.rebuild_bilingual_lrc(
        pairs,
        [12340, None, 16340],
        include_translation=True,
    )
    assert has_trans is True
    assert rebuilt.splitlines() == [
        "[00:12.34]君の前前前世から僕は",
        "[00:12.34]从你的前前前世起我便",
        "[00:14.34]君を探しはじめたよ",
        "[00:14.34]开始寻觅你的踪迹了啊",
        "[00:16.34]やっと目を覚ましたかい",
    ]

    # 验证单调非递减钳位 + 无时间戳纯文本输入
    plain_pairs = lyrics.extract_bilingual_pairs("第一句歌词\n第二句歌词\n第三句歌词")
    assert len(plain_pairs) == 3
    rebuilt_mono, has_trans_mono = lyrics.rebuild_bilingual_lrc(
        plain_pairs,
        [5000, 3000, None],
        include_translation=False,
    )
    assert has_trans_mono is False
    assert rebuilt_mono.splitlines() == [
        "[00:05.00]第一句歌词",
        "[00:05.00]第二句歌词",
        "[00:07.00]第三句歌词",
    ]


# ==================== 2. Worker 纯逻辑与真实子进程协议 ====================


def test_worker_mapping_and_segments_logic() -> None:
    worker = _load_worker_module()

    lines = ["君の前前前世から僕は", "君を探しはじめたよ", "やっと目を覚ましたかい"]
    words = [
        {"word": "君の", "start": 12.34},
        {"word": "前前前世", "start": 12.90},
        {"word": "から僕は", "start": 13.50},
        {"word": "君を", "start": 16.00},
        {"word": "探しはじめたよ", "start": 16.60},
        {"word": "やっと目を", "start": 21.15},
        {"word": "覚ましたかい", "start": 21.80},
    ]
    ts = worker.map_words_to_line_timestamps(lines, words)
    assert ts == [12340, 16000, 21150]

    pairs = [
        {"orig": lines[0], "trans": "从你的前前前世起我便"},
        {"orig": lines[1], "trans": "开始寻觅你的踪迹了啊"},
        {"orig": lines[2], "trans": ""},
    ]
    lrc, has_trans = worker.rebuild_aligned_lrc(pairs, ts, include_translation=True)
    assert has_trans is True
    assert "[00:12.34]君の前前前世から僕は\n[00:12.34]从你的前前前世起我便" in lrc
    assert "[00:21.15]やっと目を覚ましたかい" in lrc

    # 测试纯识别幻觉重复句过滤
    segs = [
        {"start": 1.2, "text": "晴天 钢琴前奏"},
        {"start": 3.0, "text": "啦啦啦"},
        {"start": 4.0, "text": "啦啦啦"},
        {"start": 5.0, "text": "啦啦啦"},
        {"start": 6.0, "text": "故事的小黄花"},
    ]
    trans_lrc = worker.segments_to_lrc(segs)
    assert trans_lrc.splitlines() == [
        "[00:01.20]晴天 钢琴前奏",
        "[00:03.00]啦啦啦",
        "[00:04.00]啦啦啦",
        "[00:06.00]故事的小黄花",
    ]


@pytest.mark.asyncio
async def test_run_align_job_real_subprocess_protocol(m4_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, data_dir, _ = m4_env
    # 指向当前真实的 Python 解释器，验证 aligner_host.run_align_job 通过子进程跑通真实 worker.py
    _create_fake_installed_aligner(
        data_dir,
        variant="cpu",
        python_exe=Path(sys.executable),
    )

    # 通过临时 sitecustomize / 假包目录为子进程提供轻量桩库 audio_separator 与 stable_whisper
    stub_pkg_dir = tmp_path / "stub_pkgs"
    (stub_pkg_dir / "audio_separator").mkdir(parents=True)
    (stub_pkg_dir / "audio_separator" / "__init__.py").write_text("", encoding="utf-8")
    (stub_pkg_dir / "audio_separator" / "separator.py").write_text(
        "from pathlib import Path\n"
        "class Separator:\n"
        "    def __init__(self, output_dir, **kwargs):\n"
        "        self.output_dir = Path(output_dir)\n"
        "    def load_model(self, model_filename=''):\n"
        "        pass\n"
        "    def separate(self, audio_path):\n"
        "        out = self.output_dir / 'vocals.wav'\n"
        "        out.write_bytes(b'RIFF0000WAVE')\n"
        "        return [str(out)]\n",
        encoding="utf-8",
    )
    (stub_pkg_dir / "stable_whisper.py").write_text(
        "class _Result:\n"
        "    def __init__(self, words):\n"
        "        self._words = words\n"
        "    def all_words(self):\n"
        "        return self._words\n"
        "class _Model:\n"
        "    device = 'cpu'\n"
        "    def align(self, audio, text, language='ja'):\n"
        "        return _Result([\n"
        "            {'word': '君の前前前世から', 'start': 8.5},\n"
        "            {'word': '君を探しはじめたよ', 'start': 13.25},\n"
        "        ])\n"
        "def load_model(name, device='cpu', download_root=None):\n"
        "    return _Model()\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(stub_pkg_dir))

    audio_file = tmp_path / "sample.m4a"
    audio_file.write_bytes(b"fake-audio-bytes")

    progress_events: list[tuple[str, int, str]] = []
    settings = AppSettings(lyrics_with_translation=True, aligner_use_mirror=True)

    res = await aligner_host.run_align_job(
        mode="align",
        audio_path=str(audio_file),
        settings=settings,
        reference_lrc="[00:12.00]君の前前前世から\n[00:12.00]从你的前前前世起\n[00:17.00]君を探しはじめたよ\n[00:17.00]开始寻觅你",
        reference_source="网易云音乐（双语）",
        language="ja",
        on_progress=lambda st, pct, msg: progress_events.append((st, pct, msg)),
    )

    assert res.mode == "align"
    assert res.aligned_lines == 2
    assert res.has_translation is True
    assert res.detected_language == "ja"
    assert res.source_label == "网易云音乐（双语） · 本地强制对齐"
    assert res.lrc_text.splitlines() == [
        "[00:08.50]君の前前前世から",
        "[00:08.50]从你的前前前世起",
        "[00:13.25]君を探しはじめたよ",
        "[00:13.25]开始寻觅你",
    ]
    assert len(progress_events) >= 3
    assert progress_events[-1][1] == 100
    # 验证临时干声工作目录已清理，且活跃任务已注销
    assert not list((data_dir / "temp").glob("align_*"))
    assert len(aligner_host._ACTIVE_JOBS) == 0


# ==================== 3. 硬件检测、空间统计与无锁卸载 ====================


def test_detect_hardware_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run_cuda(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout="NVIDIA GeForce RTX 4060 Laptop GPU, 8188, 560.94\n")

    monkeypatch.setattr(subprocess, "run", fake_run_cuda)
    hw_cuda = aligner_host.detect_hardware()
    assert hw_cuda.has_nvidia_gpu is True
    assert hw_cuda.vram_mb == 8188
    assert hw_cuda.recommended_variant == "cuda"

    def fake_run_low_vram(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout="NVIDIA GeForce MX450, 2048, 535.10\n")

    monkeypatch.setattr(subprocess, "run", fake_run_low_vram)
    hw_low = aligner_host.detect_hardware()
    assert hw_low.has_nvidia_gpu is True
    assert hw_low.recommended_variant == "cpu"

    def fake_run_missing(*args, **kwargs):
        raise FileNotFoundError("nvidia-smi not found")

    monkeypatch.setattr(subprocess, "run", fake_run_missing)
    hw_cpu = aligner_host.detect_hardware()
    assert hw_cpu.has_nvidia_gpu is False
    assert hw_cpu.recommended_variant == "cpu"


def test_aligner_status_disk_usage_and_uninstall_endpoints(
    m4_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, data_dir, _ = m4_env
    monkeypatch.setattr(
        aligner_host,
        "detect_hardware",
        lambda: aligner_host.HardwareInfo(recommended_variant="cpu", recommend_reason="CPU 测试"),
    )

    # 初始未安装状态
    st0 = client.get("/api/aligner/status")
    assert st0.status_code == 200
    assert st0.json()["installed"] is False
    assert st0.json()["total_size_bytes"] == 0
    assert client.get("/api/health").json()["aligner_installed"] is False

    # 构造已安装插件目录
    aligner_dir = _create_fake_installed_aligner(data_dir, variant="cpu")
    st1 = client.get("/api/aligner/status").json()
    assert st1["installed"] is True
    assert st1["variant"] == "cpu"
    assert st1["runtime_size_bytes"] > 0
    assert st1["models_size_bytes"] > 0
    assert st1["total_size_bytes"] >= st1["runtime_size_bytes"] + st1["models_size_bytes"]
    assert client.get("/api/health").json()["aligner_installed"] is True

    # 活跃任务存在时拒绝卸载 (409)
    aligner_host._ACTIVE_JOBS.add("busy_job")
    busy_del = client.delete("/api/aligner")
    assert busy_del.status_code == 409
    aligner_host._ACTIVE_JOBS.clear()

    # 仅清理模型缓存
    clear_models = client.delete("/api/aligner?models_only=true")
    assert clear_models.status_code == 200
    assert clear_models.json()["installed"] is True
    assert clear_models.json()["models_size_bytes"] == 0
    assert clear_models.json()["runtime_size_bytes"] > 0

    # 一键彻底卸载
    full_del = client.delete("/api/aligner")
    assert full_del.status_code == 200
    assert full_del.json()["installed"] is False
    assert full_del.json()["total_size_bytes"] == 0
    assert not aligner_dir.exists()


# ==================== 4. 任务按需对齐 API 与入库流水线自动化 ====================


def test_task_lyrics_align_endpoint(m4_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, data_dir, _ = m4_env
    audio = tmp_path / "song.m4a"
    audio.write_bytes(b"fake-audio")

    main.TASKS["t_align_1"] = TrackDraft(
        task_id="t_align_1",
        status="ready_for_review",
        video=VideoContext(bvid="BV1aln111111", video_title="测试翻唱"),
        raw_audio_path=str(audio),
        raw_audio_ext=".m4a",
        original_lyrics_candidate="[00:10.00]Hello\n[00:10.00]你好",
        original_lyrics_source="网易云音乐（双语）",
    )
    main.TASK_ORDER.insert(0, "t_align_1")

    # 未安装组件时返回 400
    uninstalled_res = client.post(
        "/api/tasks/t_align_1/lyrics/align",
        json={"mode": "align"},
    )
    assert uninstalled_res.status_code == 400
    assert "尚未安装" in uninstalled_res.json()["detail"]

    _create_fake_installed_aligner(data_dir, variant="cuda")

    async def fake_run_align_job(**kwargs):
        if kwargs["mode"] == "transcribe":
            return TaskLyricsAlignResult(
                lrc_text="[00:05.00]识别出的一句歌词",
                source_label="本地语音识别（干声分离 + Whisper）",
                mode="transcribe",
                aligned_lines=1,
                has_translation=False,
                detected_language="zh",
                elapsed_sec=1.2,
            )
        return TaskLyricsAlignResult(
            lrc_text="[00:07.50]Hello\n[00:07.50]你好",
            source_label="网易云音乐（双语） · 本地强制对齐",
            mode="align",
            aligned_lines=1,
            has_translation=True,
            detected_language="en",
            elapsed_sec=2.5,
        )

    monkeypatch.setattr(aligner_host, "run_align_job", fake_run_align_job)

    align_res = client.post(
        "/api/tasks/t_align_1/lyrics/align",
        json={"mode": "align"},
    )
    assert align_res.status_code == 200
    body = align_res.json()
    assert body["lrc_text"] == "[00:07.50]Hello\n[00:07.50]你好"
    assert body["source_label"] == "网易云音乐（双语） · 本地强制对齐"
    # 验证已同步回写至任务草稿
    assert main.TASKS["t_align_1"].lyrics_text == "[00:07.50]Hello\n[00:07.50]你好"
    assert main.TASKS["t_align_1"].lyrics_source == "网易云音乐（双语） · 本地强制对齐"

    trans_res = client.post(
        "/api/tasks/t_align_1/lyrics/align",
        json={"mode": "transcribe"},
    )
    assert trans_res.status_code == 200
    assert trans_res.json()["lrc_text"] == "[00:05.00]识别出的一句歌词"
    assert main.TASKS["t_align_1"].lyrics_text == "[00:05.00]识别出的一句歌词"


@pytest.mark.asyncio
async def test_ingest_pipeline_auto_aligns_and_gracefully_degrades_on_error(
    m4_env,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, data_dir, _ = m4_env
    settings = client.get("/api/settings").json()
    settings["llm_api_key"] = "sk-test-key"
    settings["aligner_auto_run"] = True
    assert client.put("/api/settings", json=settings).status_code == 200

    _create_fake_installed_aligner(data_dir, variant="cpu")

    fake_audio = tmp_path / "dl.m4a"
    fake_audio.write_bytes(b"fake-audio-content")

    async def fake_fetch_ctx(url_or_bv: str):
        return VideoContext(
            bvid="BV1pip111111",
            aid=1001,
            cid=2002,
            page=1,
            video_title="前前前世 翻唱",
            uploader_name="测试UP",
            uploader_mid=999,
            publish_date="2026-12-01",
            webpage_url="https://www.bilibili.com/video/BV1pip111111",
        )

    def fake_dl(video_ctx, task_dir, **kwargs):
        return fake_audio, "30280", "192k AAC"

    async def fake_identify(video_ctx, s, up_rule=None):
        return LLMRecognitionResult(
            track_type=FieldPredictionStr(value="arrangement", confidence="high"),
            original_title=FieldPredictionStr(value="前前前世", confidence="high"),
            version_label=FieldPredictionStr(value="", confidence="high"),
            arrangers=FieldPredictionList(value=["测试UP"], confidence="high"),
            original_artists=FieldPredictionList(value=["RADWIMPS"], confidence="high"),
        )

    async def fake_resolve_lyrics(*args, **kwargs):
        return {
            "lyrics_text": "",
            "lyrics_source": "已找到原曲歌词（网易云音乐（双语）），改编曲未装对齐组件默认不写入",
            "lyrics_has_candidate": True,
            "original_lyrics_candidate": "[00:12.00]君の前前前世から\n[00:12.00]从你的前前前世起",
            "original_lyrics_source": "网易云音乐（双语）",
            "bili_subtitles": [],
        }

    monkeypatch.setattr(bilibili, "fetch_video_context", fake_fetch_ctx)
    monkeypatch.setattr(downloader, "download_bilibili_audio", fake_dl)
    monkeypatch.setattr(llm_identifier, "identify_track_metadata", fake_identify)
    monkeypatch.setattr(lyrics, "resolve_lyrics_for_track", fake_resolve_lyrics)

    # 场景 A：自动强制对齐成功
    async def fake_align_ok(**kwargs):
        return TaskLyricsAlignResult(
            lrc_text="[00:09.10]君の前前前世から\n[00:09.10]从你的前前前世起",
            source_label="网易云音乐（双语） · 本地强制对齐",
            mode="align",
            aligned_lines=1,
            has_translation=True,
        )

    monkeypatch.setattr(aligner_host, "run_align_job", fake_align_ok)

    main.TASKS["t_pipe_ok"] = TrackDraft(
        task_id="t_pipe_ok",
        video=VideoContext(bvid="BV1pip111111"),
    )
    await main._run_ingest_pipeline("t_pipe_ok", "BV1pip111111")
    d_ok = main.TASKS["t_pipe_ok"]
    assert d_ok.status == "ready_for_review"
    assert d_ok.lyrics_text == "[00:09.10]君の前前前世から\n[00:09.10]从你的前前前世起"
    assert d_ok.lyrics_source == "网易云音乐（双语） · 本地强制对齐"

    # 场景 B：对齐异常时优雅降级，不阻断入库
    async def fake_align_err(**kwargs):
        raise RuntimeError("CUDA 显存不足")

    monkeypatch.setattr(aligner_host, "run_align_job", fake_align_err)

    main.TASKS["t_pipe_err"] = TrackDraft(
        task_id="t_pipe_err",
        video=VideoContext(bvid="BV1pip111111"),
    )
    await main._run_ingest_pipeline("t_pipe_err", "BV1pip111111")
    d_err = main.TASKS["t_pipe_err"]
    assert d_err.status == "ready_for_review"
    assert d_err.lyrics_text == ""
    assert "自动对齐失败" in d_err.lyrics_source
    assert d_err.original_lyrics_candidate != ""


def test_build_standalone_python_urls_encoding_and_mirrors() -> None:
    asset = "cpython-3.12.8+20241219-x86_64-pc-windows-msvc-install_only.tar.gz"
    mirror_urls = aligner_host._build_standalone_python_urls(asset, use_mirror=True)
    assert len(mirror_urls) == 3
    assert mirror_urls[0].startswith("https://registry.npmmirror.com/-/binary/python-build-standalone/20241219/")
    assert "%2B" in mirror_urls[0]
    assert "+" not in mirror_urls[0]
    assert "mirror.nju.edu.cn" in mirror_urls[1]
    assert "github.com/astral-sh/python-build-standalone" in mirror_urls[2]

    direct_urls = aligner_host._build_standalone_python_urls(asset, use_mirror=False)
    assert direct_urls[0].startswith("https://github.com/astral-sh/python-build-standalone/")
    assert "%2B" in direct_urls[0]
    assert direct_urls[1].startswith("https://registry.npmmirror.com/")


def test_expand_separator_mirror_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _load_worker_module()
    raw_url = "https://raw.githubusercontent.com/TRvlvr/application_data/main/filelists/download_checks.json"
    raw_mirrors = worker._expand_separator_mirror_urls(raw_url, use_mirror=True)
    assert raw_mirrors == [
        "https://cdn.jsdelivr.net/gh/TRvlvr/application_data@main/filelists/download_checks.json",
        "https://fastly.jsdelivr.net/gh/TRvlvr/application_data@main/filelists/download_checks.json",
        raw_url,
    ]
    assert worker._expand_separator_mirror_urls(raw_url, use_mirror=False) == [raw_url]

    monkeypatch.setenv("HF_ENDPOINT", "https://hf-mirror.com")
    model_url = "https://github.com/nomadkaraoke/python-audio-separator/releases/download/model-configs/Kim_Vocal_2.onnx"
    model_mirrors = worker._expand_separator_mirror_urls(model_url, use_mirror=True)
    assert model_mirrors == [
        "https://hf-mirror.com/seanghay/uvr_models/resolve/main/Kim_Vocal_2.onnx",
        "https://hf-mirror.com/Derur/UVR-models/resolve/main/Kim_Vocal_2.onnx",
        model_url,
    ]

    roformer_ckpt = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    roformer_mirrors = worker._expand_separator_mirror_urls(roformer_ckpt, use_mirror=True)
    assert roformer_mirrors == [
        "https://hf-mirror.com/Eddycrack864/Music-Source-Separation-Training/resolve/main/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        "https://hf-mirror.com/KitsuneX07/Music_Source_Sepetration_Models/resolve/main/model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        roformer_ckpt,
    ]

    roformer_yaml = "https://github.com/nomadkaraoke/python-audio-separator/releases/download/model-configs/model_bs_roformer_ep_317_sdr_12.9755.yaml"
    yaml_mirrors = worker._expand_separator_mirror_urls(roformer_yaml, use_mirror=True)
    assert yaml_mirrors == [
        "https://cdn.jsdelivr.net/gh/TRvlvr/application_data@main/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml",
        "https://fastly.jsdelivr.net/gh/TRvlvr/application_data@main/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml",
        roformer_yaml,
    ]


def test_sensevoice_cleaning_and_vad_merge() -> None:
    worker = _load_worker_module()
    assert worker.clean_sensevoice_text("<|zh|><|NEUTRAL|><|Speech|><|woitn|>  陕北 的 天 空  ") == "陕北 的 天 空"

    merged = worker.merge_vad_segments([
        [100, 220],       # 过短过滤
        [1000, 3000],
        [3200, 5500],     # 间隔 200ms <= 350ms 且总长 4500ms <= 12000ms，合并
        [8000, 14000],    # 间隔 2500ms，不合并
    ])
    assert merged == [(1000, 5500), (8000, 14000)]


@pytest.mark.asyncio
async def test_proofread_and_extract_context_endpoints_and_locking(
    m4_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _, _ = m4_env

    settings = client.get("/api/settings").json()
    settings["llm_api_key"] = "sk-test-proofread"
    assert client.put("/api/settings", json=settings).status_code == 200

    video = VideoContext(
        bvid="BV1pr111111",
        video_title="陕北曼波说书（翻唱）",
        uploader_name="测试UP",
        description="歌词如下：\n一首曼波说书\n唱尽陕北黄土情",
        top_comments=["[置顶] 曼波不是慢拨哈哈"],
    )
    main.TASKS["t_pr_1"] = TrackDraft(task_id="t_pr_1", status="ready_for_review", video=video)
    main.TASK_ORDER.insert(0, "t_pr_1")

    async def fake_call_llm(messages, s, **kwargs):
        sys_msg = messages[0]["content"]
        if "校对" in sys_msg:
            return {
                "edits": {
                    "0": "[99:99.99]一首曼波说书",  # 故意带假时间戳测试清洗锁轴
                    "1": "唱尽陕北黄土情",
                },
                "summary": "修正繁体与同音空耳",
            }
        return {
            "found": True,
            "lyrics_text": "一首曼波说书\n唱尽陕北黄土情",
            "message": "已从简介提取完整歌词",
        }

    monkeypatch.setattr(llm_identifier, "_call_json_llm", fake_call_llm)

    src_lrc = "[00:05.12]一首慢波説書\n[00:09.80]唱盡陝北黃土情\n[00:14.00]保持不变行"
    pr_res = client.post("/api/tasks/t_pr_1/lyrics/proofread", json={"lrc_text": src_lrc})
    assert pr_res.status_code == 200
    pr_body = pr_res.json()
    assert pr_body["changed_lines"] == 2
    assert pr_body["summary"] == "修正繁体与同音空耳"
    # 严格锁死原始时间戳，不被模型返回时间戳污染
    assert pr_body["lrc_text"].splitlines() == [
        "[00:05.12]一首曼波说书",
        "[00:09.80]唱尽陕北黄土情",
        "[00:14.00]保持不变行",
    ]

    ext_res = client.post("/api/tasks/t_pr_1/lyrics/extract-context")
    assert ext_res.status_code == 200
    ext_body = ext_res.json()
    assert ext_body["found"] is True
    assert ext_body["lyrics_text"] == "一首曼波说书\n唱尽陕北黄土情"


def test_align_progress_and_onboarding_settings(
    m4_env,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, data_dir, _ = m4_env

    # 1. onboarding_completed 默认 False，可持久化更新为 True
    s0 = client.get("/api/settings").json()
    assert s0["onboarding_completed"] is False
    s0["onboarding_completed"] = True
    s1 = client.put("/api/settings", json=s0).json()
    assert s1["onboarding_completed"] is True
    assert client.get("/api/settings").json()["onboarding_completed"] is True

    # 2. 对齐进度空闲态返回 running=False, percent=0
    idle = client.get("/api/tasks/t_prog_none/lyrics/align-progress")
    assert idle.status_code == 200
    assert idle.json()["running"] is False
    assert idle.json()["percent"] == 0

    # 3. 执行对齐任务期间通过 on_progress 更新进度，完成后回到 running=False, percent=100
    audio = tmp_path / "prog.m4a"
    audio.write_bytes(b"audio")
    main.TASKS["t_prog_1"] = TrackDraft(
        task_id="t_prog_1",
        status="ready_for_review",
        video=VideoContext(bvid="BV1prg111111", video_title="进度测试"),
        raw_audio_path=str(audio),
    )
    _create_fake_installed_aligner(data_dir, variant="cuda")

    observed_mid_progress: list[dict] = []

    async def fake_run_with_progress(**kwargs):
        cb = kwargs.get("on_progress")
        assert cb is not None
        cb("separating", 30, "正在提取干声…")
        mid = client.get("/api/tasks/t_prog_1/lyrics/align-progress").json()
        observed_mid_progress.append(mid)
        cb("transcribing", 78, "SenseVoice 正在识别…")
        return TaskLyricsAlignResult(
            lrc_text="[00:02.00]进度测试歌词",
            source_label="本地语音识别（SenseVoice 中文专项）",
            mode="transcribe",
            aligned_lines=1,
        )

    monkeypatch.setattr(aligner_host, "run_align_job", fake_run_with_progress)
    res = client.post("/api/tasks/t_prog_1/lyrics/align", json={"mode": "transcribe"})
    assert res.status_code == 200
    assert len(observed_mid_progress) == 1
    assert observed_mid_progress[0]["running"] is True
    assert observed_mid_progress[0]["percent"] == 30
    assert observed_mid_progress[0]["stage"] == "separating"

    done_prog = client.get("/api/tasks/t_prog_1/lyrics/align-progress").json()
    assert done_prog["running"] is False
    assert done_prog["percent"] == 100
    assert done_prog["stage"] == "done"
