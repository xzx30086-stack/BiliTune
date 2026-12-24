"""
BiliTune 独立本地对齐 Worker 子进程脚本（运行在隔离的 Python 3.12 插件环境中）。

设计要求：
1. 顶层仅导入 Python 标准库，重型 AI 库（torch / audio_separator / stable_whisper）按需延迟导入，
   以便主程序测试环境可直接导入校验纯逻辑，且进程退出即 100% 释放显存与 DLL 句柄。
2. 通过 `--job <job.json>` 读取任务参数，通过 stdout 输出单行 JSON 进度事件，
   并将最终结果写入 `output_json_path`。
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Optional


def _emit_progress(stage: str, percent: int, message: str) -> None:
    payload = {
        "type": "progress",
        "stage": stage,
        "percent": max(0, min(100, int(percent))),
        "message": message,
    }
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def format_lrc_timestamp(ms: int) -> str:
    """将毫秒时间戳格式化为标准两位小数 LRC 标签 `[mm:ss.xx]`。"""
    total_cs = max(0, int(round(ms / 10.0)))
    minutes = total_cs // 6000
    seconds = (total_cs % 6000) // 100
    centis = total_cs % 100
    return f"[{minutes:02d}:{seconds:02d}.{centis:02d}]"


def _normalize_token(text: str) -> str:
    """保留字母、数字及中日韩文字符并转小写，剔除空白与标点。"""
    out: list[str] = []
    for ch in (text or "").lower():
        cat = unicodedata.category(ch)
        if cat.startswith(("L", "N")):
            out.append(ch)
    return "".join(out)


def map_words_to_line_timestamps(
    lines: list[str],
    words: list[dict[str, Any]],
) -> list[Optional[int]]:
    """
    将 `stable-ts` 返回的逐词列表 `[{"word": str, "start": float}, ...]`
    顺序映射回输入原文每一行 `lines` 的起始毫秒时间戳。
    """
    if not lines:
        return []
    if not words:
        return [None] * len(lines)

    # 展开并清洗有效词序列，保留每个词的起始毫秒和长度
    clean_words: list[tuple[str, int]] = []
    for w in words:
        if not isinstance(w, dict):
            continue
        token = _normalize_token(str(w.get("word") or w.get("text") or ""))
        if not token:
            continue
        try:
            start_sec = float(w.get("start") if w.get("start") is not None else 0.0)
        except (TypeError, ValueError):
            start_sec = 0.0
        clean_words.append((token, max(0, int(round(start_sec * 1000.0)))))

    if not clean_words:
        return [None] * len(lines)

    timestamps: list[Optional[int]] = [None] * len(lines)
    cursor = 0
    total_words = len(clean_words)

    for line_idx, raw_line in enumerate(lines):
        target = _normalize_token(raw_line)
        if not target or cursor >= total_words:
            continue

        # 先尝试在游标附近匹配行首锚点（兼容少数漏词/多词情况）
        anchor_found_idx: Optional[int] = None
        probe_limit = min(total_words, cursor + 12)
        for probe in range(cursor, probe_limit):
            w_tok = clean_words[probe][0]
            if target.startswith(w_tok) or w_tok.startswith(target[: min(len(target), len(w_tok))]):
                anchor_found_idx = probe
                break
            if len(target) >= 2 and w_tok in target[:6]:
                anchor_found_idx = probe
                break

        start_idx = anchor_found_idx if anchor_found_idx is not None else cursor
        timestamps[line_idx] = clean_words[start_idx][1]

        # 从 start_idx 开始消耗约等于本行长度的字符数，防止跳过下一行起拍
        consumed_chars = 0
        target_len = len(target)
        next_cursor = start_idx
        while next_cursor < total_words and consumed_chars < target_len:
            w_tok = clean_words[next_cursor][0]
            # 若单个词已经覆盖剩余字符且跨行，允许推进 1 步后交由下一行继续核对
            consumed_chars += len(w_tok)
            next_cursor += 1
            if consumed_chars >= target_len:
                break

        cursor = max(cursor + 1, next_cursor)

    return timestamps


def _interpolate_missing_timestamps(timestamps_ms: list[Optional[int]]) -> list[int]:
    n = len(timestamps_ms)
    if n == 0:
        return []

    valid_indices = [i for i, v in enumerate(timestamps_ms) if v is not None]
    if not valid_indices:
        return [i * 2000 for i in range(n)]

    resolved: list[int] = [0] * n
    for i, v in enumerate(timestamps_ms):
        if v is not None:
            resolved[i] = max(0, int(v))

    first_valid = valid_indices[0]
    for i in range(first_valid):
        resolved[i] = max(0, resolved[first_valid] - (first_valid - i) * 2000)

    for k in range(len(valid_indices) - 1):
        left = valid_indices[k]
        right = valid_indices[k + 1]
        span = right - left
        left_ms = resolved[left]
        if resolved[right] < left_ms:
            resolved[right] = left_ms
        if span <= 1:
            continue
        step = (resolved[right] - left_ms) / span
        for j in range(left + 1, right):
            resolved[j] = max(0, int(round(left_ms + step * (j - left))))

    last_valid = valid_indices[-1]
    for i in range(1, last_valid + 1):
        if resolved[i] < resolved[i - 1]:
            resolved[i] = resolved[i - 1]
    for i in range(last_valid + 1, n):
        resolved[i] = resolved[last_valid] + (i - last_valid) * 2000
    return resolved


def rebuild_aligned_lrc(
    pairs: list[dict[str, str]],
    timestamps_ms: list[Optional[int]],
    *,
    include_translation: bool = True,
) -> tuple[str, bool]:
    """将对齐结果重建为 Salt Player 原生紧邻双行 LRC，保障译文与原文时间戳完全一致。"""
    if not pairs:
        return "", False

    padded: list[Optional[int]] = list(timestamps_ms[: len(pairs)])
    if len(padded) < len(pairs):
        padded.extend([None] * (len(pairs) - len(padded)))

    resolved_ms = _interpolate_missing_timestamps(padded)
    out_lines: list[str] = []
    has_translation = False

    for pair, ms in zip(pairs, resolved_ms):
        orig = str(pair.get("orig") or "").strip()
        trans = str(pair.get("trans") or "").strip()
        if not orig:
            continue
        ts_str = format_lrc_timestamp(ms)
        out_lines.append(f"{ts_str}{orig}")
        if (
            include_translation
            and trans
            and trans not in ("//", "／", "-")
            and re.sub(r"\s+", "", trans).lower() != re.sub(r"\s+", "", orig).lower()
        ):
            out_lines.append(f"{ts_str}{trans}")
            has_translation = True

    return "\n".join(out_lines), has_translation


def segments_to_lrc(segments: list[dict[str, Any]]) -> str:
    """将语音识别分句结果转换为标准 LRC，过滤空行与连续重复幻觉短句。"""
    out: list[str] = []
    prev_norm = ""
    repeat_count = 0

    for seg in segments or []:
        if not isinstance(seg, dict):
            continue
        text = re.sub(r"\s+", " ", str(seg.get("text") or "")).strip()
        if not text:
            continue
        norm = re.sub(r"\s+", "", text).lower()
        if norm == prev_norm:
            repeat_count += 1
            if repeat_count >= 2:
                continue
        else:
            prev_norm = norm
            repeat_count = 0

        try:
            start_ms = max(0, int(round(float(seg.get("start") or 0.0) * 1000.0)))
        except (TypeError, ValueError):
            start_ms = 0
        out.append(f"{format_lrc_timestamp(start_ms)}{text}")

    return "\n".join(out)


def _guess_language_from_lines(lines: list[str]) -> str:
    sample = "\n".join(lines[:30])
    # 日文假名（平假名 / 片假名）
    if re.search(r"[\u3040-\u30ff]", sample):
        return "ja"
    # 韩文谚文
    if re.search(r"[\uac00-\ud7af]", sample):
        return "ko"
    # 汉字
    if re.search(r"[\u4e00-\u9fff]", sample):
        return "zh"
    return "en"


def _enable_system_truststore() -> None:
    """注入操作系统原生根证书存储，解决独立便携 Python 在系统代理/加速下校验 SSL 证书失败问题。"""
    try:
        import truststore

        truststore.inject_into_ssl()
    except Exception:
        pass


_RAW_GITHUB_RE = re.compile(
    r"^https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)$"
)


def _expand_separator_mirror_urls(url: str, *, use_mirror: bool) -> list[str]:
    """将 audio-separator 硬编码的 GitHub / raw 链接展开为支持国内直连镜像 + 原链回退列表。"""
    clean = (url or "").strip()
    if not clean:
        return []
    if not use_mirror:
        return [clean]

    candidates: list[str] = []
    m = _RAW_GITHUB_RE.match(clean)
    if m:
        owner, repo, branch, path = m.groups()
        candidates.append(f"https://cdn.jsdelivr.net/gh/{owner}/{repo}@{branch}/{path}")
        candidates.append(f"https://fastly.jsdelivr.net/gh/{owner}/{repo}@{branch}/{path}")
        candidates.append(clean)
    elif clean.endswith("/Kim_Vocal_2.onnx") or clean == "Kim_Vocal_2.onnx":
        hf_base = (os.environ.get("HF_ENDPOINT") or "https://hf-mirror.com").rstrip("/")
        candidates.append(f"{hf_base}/seanghay/uvr_models/resolve/main/Kim_Vocal_2.onnx")
        candidates.append(f"{hf_base}/Derur/UVR-models/resolve/main/Kim_Vocal_2.onnx")
        candidates.append(clean)
    elif (
        clean.endswith("/model_bs_roformer_ep_317_sdr_12.9755.ckpt")
        or clean == "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    ):
        hf_base = (os.environ.get("HF_ENDPOINT") or "https://hf-mirror.com").rstrip("/")
        candidates.append(
            f"{hf_base}/Eddycrack864/Music-Source-Separation-Training/resolve/main/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
        )
        candidates.append(
            f"{hf_base}/KitsuneX07/Music_Source_Sepetration_Models/resolve/main/model_bs_roformer_ep_317_sdr_12.9755.ckpt"
        )
        candidates.append(clean)
    elif (
        clean.endswith("/model_bs_roformer_ep_317_sdr_12.9755.yaml")
        or clean == "model_bs_roformer_ep_317_sdr_12.9755.yaml"
    ):
        candidates.append(
            "https://cdn.jsdelivr.net/gh/TRvlvr/application_data@main/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml"
        )
        candidates.append(
            "https://fastly.jsdelivr.net/gh/TRvlvr/application_data@main/mdx_model_data/mdx_c_configs/model_bs_roformer_ep_317_sdr_12.9755.yaml"
        )
        candidates.append(clean)
    else:
        candidates.append(clean)

    deduped: list[str] = []
    for item in candidates:
        if item and item not in deduped:
            deduped.append(item)
    return deduped


def _prepare_wav_for_separation(audio_path: str, work_dir: Path) -> str:
    """将非 WAV 音频（如 .m4a / .opus）用 ffmpeg 预先转为标准 WAV，避免 librosa 触发 audioread 回退失败。"""
    src = Path(audio_path)
    if src.suffix.lower() == ".wav":
        return audio_path

    wav_path = work_dir / "input_pcm.wav"
    _emit_progress("preparing", 10, "正在预处理音频格式…")
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "44100",
        "-ac",
        "2",
        str(wav_path),
    ]
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 120,
    }
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            kwargs["creationflags"] = flags
    try:
        proc = subprocess.run(cmd, **kwargs)
        if proc.returncode == 0 and wav_path.is_file() and wav_path.stat().st_size > 44:
            return str(wav_path)
    except Exception:
        pass
    return audio_path


def separate_vocals(
    audio_path: str,
    work_dir: Path,
    models_dir: Path,
    separator_model: str,
    device: str,
) -> str:
    """调用 `audio-separator` 提取纯人声干声（`.wav`）。"""
    _emit_progress("separating", 15, f"正在加载人声分离模型 ({separator_model})…")
    from audio_separator.separator import Separator

    sep_models_dir = models_dir / "separator"
    sep_models_dir.mkdir(parents=True, exist_ok=True)
    vocals_dir = work_dir / "separated"
    vocals_dir.mkdir(parents=True, exist_ok=True)

    prepared_input = _prepare_wav_for_separation(audio_path, work_dir)
    use_autocast = device == "cuda"
    separator = Separator(
        output_dir=str(vocals_dir),
        model_file_dir=str(sep_models_dir),
        output_single_stem="Vocals",
        output_format="WAV",
        use_autocast=use_autocast,
    )

    if bool(os.environ.get("HF_ENDPOINT")) and hasattr(separator, "download_file_if_not_exists"):
        orig_download = separator.download_file_if_not_exists

        def _mirrored_download(url: str, output_path: str, verify_checksum: bool = False) -> None:
            if os.path.isfile(output_path):
                orig_download(url, output_path, verify_checksum=verify_checksum)
                return
            _emit_progress("downloading_model", 20, f"首次使用，正在下载模型 {os.path.basename(output_path)}…")
            mirror_urls = _expand_separator_mirror_urls(url, use_mirror=True)
            last_exc: Optional[Exception] = None
            for cand_url in mirror_urls:
                try:
                    orig_download(cand_url, output_path, verify_checksum=verify_checksum)
                    return
                except Exception as exc:
                    last_exc = exc
            if last_exc is not None:
                raise last_exc

        separator.download_file_if_not_exists = _mirrored_download

    separator.load_model(model_filename=separator_model)
    _emit_progress("separating", 30, "正在从伴奏中提取人声干声…")
    output_files = separator.separate(prepared_input)

    for item in output_files:
        p = Path(item)
        if not p.is_absolute():
            p = vocals_dir / p
        if p.exists():
            _emit_progress("separating", 42, "人声干声分离完成")
            return str(p)

    # 兜底扫描 output 目录
    wavs = sorted(vocals_dir.glob("*.wav"))
    if wavs:
        _emit_progress("separating", 42, "人声干声分离完成")
        return str(wavs[0])
    raise RuntimeError("人声分离未产出干声文件")


def _detect_audio_language(model: Any, vocal_path: str) -> str:
    try:
        import whisper

        audio = whisper.load_audio(vocal_path)
        audio = whisper.pad_or_trim(audio)
        mel = whisper.log_mel_spectrogram(audio).to(model.device)
        _, probs = model.detect_language(mel)
        if isinstance(probs, dict) and probs:
            return str(max(probs, key=probs.get))
    except Exception:
        pass
    return ""


def _load_phonetic_aligner(phonetic_module_dir: str = "") -> Any:
    """加载通用读音序列对齐器（支持从主程序目录或同目录导入）。"""
    if phonetic_module_dir and phonetic_module_dir not in sys.path:
        sys.path.insert(0, phonetic_module_dir)
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import phonetic_aligner  # type: ignore[import-not-found]

    return phonetic_aligner


def split_long_vad_segments_by_energy(
    audio_data: Any,
    sr: int,
    segments: list[tuple[int, int]],
    *,
    max_phrase_ms: int = 6500,
    min_piece_ms: int = 1600,
) -> list[tuple[int, int]]:
    """
    对超过 `max_phrase_ms` 的长连唱乐句，按短时 RMS 能量谷值（换气/停顿处）递归切分，
    生成更贴近逐句唱歌节奏的时间轴骨架。
    """
    import numpy as np

    if sr <= 0 or len(audio_data) == 0:
        return segments

    hop = max(1, int(sr * 0.02))   # 20ms 步长
    win = max(hop, int(sr * 0.06)) # 60ms 窗长

    def _split_one(s_ms: int, e_ms: int) -> list[tuple[int, int]]:
        if e_ms - s_ms <= max_phrase_ms:
            return [(s_ms, e_ms)]
        # 在 [s_ms + min_piece_ms, e_ms - min_piece_ms] 区间内找最低 RMS 谷值点
        search_s_ms = s_ms + min_piece_ms
        search_e_ms = e_ms - min_piece_ms
        if search_e_ms <= search_s_ms + 200:
            return [(s_ms, e_ms)]

        s_idx = max(0, int(search_s_ms * sr / 1000))
        e_idx = min(len(audio_data), int(search_e_ms * sr / 1000))
        if e_idx - s_idx < win * 2:
            return [(s_ms, e_ms)]

        best_pos_ms = (s_ms + e_ms) // 2
        best_rms = float("inf")
        for pos in range(s_idx, e_idx - win, hop):
            frame = audio_data[pos : pos + win]
            rms = float(np.sqrt(np.mean(frame * frame) + 1e-12))
            if rms < best_rms:
                best_rms = rms
                best_pos_ms = int(round((pos + win / 2) * 1000.0 / sr))

        if best_pos_ms - s_ms < min_piece_ms or e_ms - best_pos_ms < min_piece_ms:
            mid = (s_ms + e_ms) // 2
            return _split_one(s_ms, mid) + _split_one(mid, e_ms)
        return _split_one(s_ms, best_pos_ms) + _split_one(best_pos_ms, e_ms)

    out: list[tuple[int, int]] = []
    for s_ms, e_ms in segments:
        out.extend(_split_one(s_ms, e_ms))
    return out


def run_timestamps_only(
    *,
    vocal_path: str,
    work_dir: Path,
    device: str,
) -> dict[str, Any]:
    """纯声音切轴模式：仅对干声做 FSMN-VAD + 能量谷值乐句切分，输出纯 `[mm:ss.xx]` 时间轴骨架。"""
    _emit_progress("loading_model", 48, f"正在加载 FSMN-VAD 乐句切分模型 ({device})…")
    import numpy as np
    import soundfile as sf
    from funasr import AutoModel

    wav_16k = _convert_to_16k_mono_wav(vocal_path, work_dir / "vocal_16k.wav")
    audio_data, sr = sf.read(str(wav_16k), dtype="float32")
    if getattr(audio_data, "ndim", 1) > 1:
        audio_data = audio_data.mean(axis=1)
    audio_data = np.asarray(audio_data, dtype=np.float32)

    device_str = "cuda:0" if device == "cuda" else "cpu"
    vad_model = AutoModel(
        model="fsmn-vad",
        vad_kwargs={"max_single_segment_time": 12000},
        device=device_str,
        disable_update=True,
    )
    _emit_progress("aligning", 70, "正在分析干声停顿并切分逐句时间轴…")
    vad_res = vad_model.generate(input=str(wav_16k))
    raw_vad_list: list[Any] = []
    if isinstance(vad_res, list) and vad_res and isinstance(vad_res[0], dict):
        raw_vad_list = vad_res[0].get("value") or []

    vad_segments = merge_vad_segments(
        raw_vad_list,
        max_seg_ms=10000,
        gap_merge_ms=320,
        min_seg_ms=300,
    )
    if not vad_segments and sr > 0:
        total_ms = int(len(audio_data) * 1000 / sr)
        vad_segments = [
            (s, min(s + 5000, total_ms))
            for s in range(0, total_ms, 5000)
            if total_ms - s >= 400
        ]

    phrase_segments = split_long_vad_segments_by_energy(
        audio_data,
        sr,
        vad_segments,
        max_phrase_ms=6500,
        min_piece_ms=1600,
    )

    _emit_progress("postprocess", 92, "正在生成空白时间轴骨架…")
    lrc_lines: list[str] = []
    line_meta: list[dict[str, Any]] = []
    for idx, (s_ms, e_ms) in enumerate(phrase_segments):
        lrc_lines.append(f"{format_lrc_timestamp(s_ms)}")
        line_meta.append(
            {
                "line_index": idx,
                "start_ms": s_ms,
                "end_ms": e_ms,
                "confidence": "medium",
                "score": 0.5,
                "interpolated": False,
            }
        )

    return {
        "lrc_text": "\n".join(lrc_lines),
        "aligned_lines": len(lrc_lines),
        "has_translation": False,
        "detected_language": "",
        "engine_used": "vad_timestamps_only",
        "line_meta": line_meta,
    }


def run_phonetic_whisper_alignment(
    *,
    vocal_path: str,
    pairs: list[dict[str, str]],
    whisper_model: str,
    device: str,
    models_dir: Path,
    language: str = "",
    include_translation: bool = True,
    phonetic_module_dir: str = "",
) -> dict[str, Any]:
    """Whisper 逐词时间戳 + 全局读音序列对齐（不依赖字面听对，容忍翻唱/方言/同音错字）。"""
    _emit_progress("loading_model", 48, f"正在加载 Whisper ({whisper_model}, {device}) 获取逐词时间…")
    import stable_whisper

    pa = _load_phonetic_aligner(phonetic_module_dir)
    whisper_cache = models_dir / "whisper"
    whisper_cache.mkdir(parents=True, exist_ok=True)
    model = stable_whisper.load_model(
        whisper_model,
        device=device,
        download_root=str(whisper_cache),
    )

    if not hasattr(model, "transcribe") and hasattr(model, "align"):
        return run_forced_alignment(
            vocal_path=vocal_path,
            pairs=pairs,
            whisper_model=whisper_model,
            device=device,
            models_dir=models_dir,
            language=language,
            include_translation=include_translation,
        )

    filtered_pairs = [p for p in pairs if str(p.get("orig") or "").strip()]
    orig_lines = [str(p.get("orig") or "").strip() for p in filtered_pairs]
    resolved_lang = language.strip() or _guess_language_from_lines(orig_lines)

    _emit_progress("aligning", 66, f"正在提取干声逐词时间戳（语种: {resolved_lang}）…")
    kwargs: dict[str, Any] = {
        "vad": True,
        "word_timestamps": True,
        "condition_on_previous_text": False,
        "no_speech_threshold": 0.65,
    }
    if resolved_lang:
        kwargs["language"] = resolved_lang

    try:
        sig = inspect.signature(model.transcribe)
        accepts_varkw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if not accepts_varkw:
            kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    except Exception:
        pass

    result = model.transcribe(vocal_path, **kwargs)
    words = _extract_words_from_result(result)

    _emit_progress("postprocess", 88, "正在执行全局读音序列对齐…")
    line_meta = pa.align_lines_to_word_timestamps(
        orig_lines,
        words,
        language=resolved_lang,
    )
    timestamps_ms = [item["start_ms"] for item in line_meta]
    lrc_text, has_translation = rebuild_aligned_lrc(
        filtered_pairs,
        timestamps_ms,
        include_translation=include_translation,
    )
    matched_count = sum(1 for item in line_meta if not item.get("interpolated"))
    return {
        "lrc_text": lrc_text,
        "aligned_lines": matched_count,
        "has_translation": has_translation,
        "detected_language": resolved_lang,
        "engine_used": f"phonetic_whisper ({whisper_model})",
        "line_meta": line_meta,
    }


def run_phonetic_funasr_alignment(
    *,
    vocal_path: str,
    work_dir: Path,
    pairs: list[dict[str, str]],
    device: str,
    language: str = "",
    include_translation: bool = True,
    phonetic_module_dir: str = "",
) -> dict[str, Any]:
    """FunASR (FSMN-VAD + SenseVoiceSmall) 识别片段时间戳 + 全局读音序列对齐（中文/方言/快嘴友好）。"""
    _emit_progress("loading_model", 46, f"正在加载 FunASR SenseVoice ({device}) 提取声音时间戳…")
    import numpy as np
    import soundfile as sf
    from funasr import AutoModel

    try:
        from funasr.utils.postprocess_utils import rich_transcription_postprocess
    except Exception:
        rich_transcription_postprocess = None  # type: ignore[assignment]

    pa = _load_phonetic_aligner(phonetic_module_dir)
    filtered_pairs = [p for p in pairs if str(p.get("orig") or "").strip()]
    orig_lines = [str(p.get("orig") or "").strip() for p in filtered_pairs]
    resolved_lang = language.strip() or _guess_language_from_lines(orig_lines)

    wav_16k = _convert_to_16k_mono_wav(vocal_path, work_dir / "vocal_16k.wav")
    audio_data, sr = sf.read(str(wav_16k), dtype="float32")
    if getattr(audio_data, "ndim", 1) > 1:
        audio_data = audio_data.mean(axis=1)
    audio_data = np.asarray(audio_data, dtype=np.float32)

    device_str = "cuda:0" if device == "cuda" else "cpu"
    vad_model = AutoModel(
        model="fsmn-vad",
        vad_kwargs={"max_single_segment_time": 8000},
        device=device_str,
        disable_update=True,
    )
    _emit_progress("aligning", 58, "正在用 FSMN-VAD 切分干声区间…")
    vad_res = vad_model.generate(input=str(wav_16k))
    raw_vad_list: list[Any] = []
    if isinstance(vad_res, list) and vad_res and isinstance(vad_res[0], dict):
        raw_vad_list = vad_res[0].get("value") or []

    vad_segments = merge_vad_segments(raw_vad_list, max_seg_ms=8000, gap_merge_ms=250, min_seg_ms=220)
    if not vad_segments and sr > 0:
        total_ms = int(len(audio_data) * 1000 / sr)
        vad_segments = [(s, min(s + 6000, total_ms)) for s in range(0, total_ms, 6000) if total_ms - s >= 300]

    sv_model = AutoModel(
        model="iic/SenseVoiceSmall",
        device=device_str,
        disable_update=True,
    )
    lang_map = {"zh": "zh", "ja": "ja", "en": "en", "ko": "ko", "yue": "yue"}
    sv_lang = lang_map.get(resolved_lang.lower(), "auto")

    words: list[dict[str, Any]] = []
    total_segs = max(1, len(vad_segments))
    for idx, (start_ms, end_ms) in enumerate(vad_segments):
        s_idx = max(0, int(round(start_ms * sr / 1000.0)))
        e_idx = min(len(audio_data), int(round(end_ms * sr / 1000.0)))
        if e_idx - s_idx < int(sr * 0.18):
            continue
        chunk = audio_data[s_idx:e_idx]
        pct = 62 + int(24 * (idx + 1) / total_segs)
        _emit_progress("aligning", pct, f"FunASR 正在扫描第 {idx + 1}/{total_segs} 段读音…")
        res = sv_model.generate(input=chunk, cache={}, language=sv_lang, use_itn=True)
        raw_text = ""
        if isinstance(res, list) and res and isinstance(res[0], dict):
            raw_text = str(res[0].get("text") or "")
        if rich_transcription_postprocess is not None and raw_text:
            try:
                text = clean_sensevoice_text(rich_transcription_postprocess(raw_text))
            except Exception:
                text = clean_sensevoice_text(raw_text)
        else:
            text = clean_sensevoice_text(raw_text)
        if text:
            words.append({"word": text, "start": start_ms / 1000.0, "end": end_ms / 1000.0})

    _emit_progress("postprocess", 90, "正在执行全局读音序列对齐…")
    line_meta = pa.align_lines_to_word_timestamps(
        orig_lines,
        words,
        language=resolved_lang,
    )
    timestamps_ms = [item["start_ms"] for item in line_meta]
    lrc_text, has_translation = rebuild_aligned_lrc(
        filtered_pairs,
        timestamps_ms,
        include_translation=include_translation,
    )
    matched_count = sum(1 for item in line_meta if not item.get("interpolated"))
    return {
        "lrc_text": lrc_text,
        "aligned_lines": matched_count,
        "has_translation": has_translation,
        "detected_language": resolved_lang,
        "engine_used": "phonetic_funasr (SenseVoice)",
        "line_meta": line_meta,
    }


def _extract_words_from_result(result: Any) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    if hasattr(result, "all_words"):
        raw_words = result.all_words()
        for w in raw_words or []:
            if isinstance(w, dict):
                words.append(w)
            else:
                words.append(
                    {
                        "word": getattr(w, "word", ""),
                        "start": getattr(w, "start", 0.0),
                        "end": getattr(w, "end", getattr(w, "start", 0.0)),
                    }
                )
        if words:
            return words

    # 回退从 segments 读取
    segments = getattr(result, "segments", None) or []
    for seg in segments:
        seg_words = getattr(seg, "words", None) or []
        for w in seg_words:
            words.append(
                {
                    "word": getattr(w, "word", ""),
                    "start": getattr(w, "start", getattr(seg, "start", 0.0)),
                    "end": getattr(w, "end", getattr(seg, "end", getattr(seg, "start", 0.0))),
                }
            )
    return words


def _extract_segments_from_result(result: Any) -> tuple[list[dict[str, Any]], str]:
    detected_lang = str(getattr(result, "language", "") or "")
    segments_out: list[dict[str, Any]] = []
    raw_segments = getattr(result, "segments", None) or []
    for seg in raw_segments:
        if isinstance(seg, dict):
            segments_out.append(seg)
        else:
            segments_out.append(
                {
                    "start": getattr(seg, "start", 0.0),
                    "text": getattr(seg, "text", ""),
                }
            )
    return segments_out, detected_lang


def run_forced_alignment(
    *,
    vocal_path: str,
    pairs: list[dict[str, str]],
    whisper_model: str,
    device: str,
    models_dir: Path,
    language: str = "",
    include_translation: bool = True,
) -> dict[str, Any]:
    _emit_progress("loading_model", 50, f"正在加载 Whisper ({whisper_model}, {device}) 模型…")
    import stable_whisper

    whisper_cache = models_dir / "whisper"
    whisper_cache.mkdir(parents=True, exist_ok=True)
    model = stable_whisper.load_model(
        whisper_model,
        device=device,
        download_root=str(whisper_cache),
    )

    orig_lines = [str(p.get("orig") or "").strip() for p in pairs if str(p.get("orig") or "").strip()]
    resolved_lang = language.strip()
    if not resolved_lang:
        detected = _detect_audio_language(model, vocal_path)
        resolved_lang = detected or _guess_language_from_lines(orig_lines)

    _emit_progress("aligning", 70, f"正在强制对齐歌词时间轴（语种: {resolved_lang}）…")
    text_block = "\n".join(orig_lines)
    result = model.align(vocal_path, text_block, language=resolved_lang)
    words = _extract_words_from_result(result)
    timestamps_ms = map_words_to_line_timestamps(orig_lines, words)

    _emit_progress("postprocess", 92, "正在整理时间轴与 LRC 格式…")
    filtered_pairs = [p for p in pairs if str(p.get("orig") or "").strip()]
    lrc_text, has_translation = rebuild_aligned_lrc(
        filtered_pairs,
        timestamps_ms,
        include_translation=include_translation,
    )
    resolved_ms = _interpolate_missing_timestamps(
        list(timestamps_ms[: len(filtered_pairs)])
        + [None] * max(0, len(filtered_pairs) - len(timestamps_ms))
    )
    line_meta = [
        {
            "line_index": idx,
            "start_ms": resolved_ms[idx],
            "end_ms": 0,
            "confidence": "low" if (idx >= len(timestamps_ms) or timestamps_ms[idx] is None) else "high",
            "score": 0.0 if (idx >= len(timestamps_ms) or timestamps_ms[idx] is None) else 0.85,
            "interpolated": idx >= len(timestamps_ms) or timestamps_ms[idx] is None,
        }
        for idx in range(len(filtered_pairs))
    ]
    matched_count = sum(1 for ts in timestamps_ms if ts is not None)
    return {
        "lrc_text": lrc_text,
        "aligned_lines": matched_count,
        "has_translation": has_translation,
        "detected_language": resolved_lang,
        "engine_used": f"stable_ts ({whisper_model})",
        "line_meta": line_meta,
    }


_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]+\|>")


def clean_sensevoice_text(raw: str) -> str:
    """剥离 SenseVoice 输出的语种/情感/事件标签（如 `<|zh|><|NEUTRAL|><|Speech|>`）并清洗空白。"""
    cleaned = _SENSEVOICE_TAG_RE.sub("", str(raw or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def merge_vad_segments(
    raw_segments: list[Any],
    *,
    max_seg_ms: int = 12000,
    gap_merge_ms: int = 350,
    min_seg_ms: int = 250,
) -> list[tuple[int, int]]:
    """
    规整 FSMN-VAD 输出的 `[start_ms, end_ms]` 列表：
    过滤过短噪声片段，并适度合并间隔极短的碎片以匹配逐句歌词展示。
    """
    parsed: list[tuple[int, int]] = []
    for seg in raw_segments or []:
        if not isinstance(seg, (list, tuple)) or len(seg) < 2:
            continue
        try:
            s_ms = max(0, int(round(float(seg[0]))))
            e_ms = max(s_ms, int(round(float(seg[1]))))
        except (TypeError, ValueError):
            continue
        if e_ms - s_ms < min_seg_ms:
            continue
        parsed.append((s_ms, e_ms))

    if not parsed:
        return []

    parsed.sort(key=lambda item: item[0])
    merged: list[tuple[int, int]] = [parsed[0]]
    for s_ms, e_ms in parsed[1:]:
        prev_s, prev_e = merged[-1]
        if s_ms - prev_e <= gap_merge_ms and (e_ms - prev_s) <= max_seg_ms:
            merged[-1] = (prev_s, max(prev_e, e_ms))
        else:
            merged.append((s_ms, e_ms))
    return merged


def run_transcription(
    *,
    vocal_path: str,
    whisper_model: str,
    device: str,
    models_dir: Path,
    language: str = "",
) -> dict[str, Any]:
    _emit_progress("loading_model", 50, f"正在加载 Whisper ({whisper_model}, {device}) 模型…")
    import stable_whisper

    whisper_cache = models_dir / "whisper"
    whisper_cache.mkdir(parents=True, exist_ok=True)
    model = stable_whisper.load_model(
        whisper_model,
        device=device,
        download_root=str(whisper_cache),
    )

    _emit_progress("transcribing", 72, "正在识别干声并生成时间轴歌词…")
    kwargs: dict[str, Any] = {
        "vad": True,
        "regroup": True,
        "condition_on_previous_text": False,
        "no_speech_threshold": 0.6,
        "compression_ratio_threshold": 2.2,
    }
    lang_clean = language.strip()
    if lang_clean:
        kwargs["language"] = lang_clean
    if lang_clean in ("", "zh"):
        kwargs["initial_prompt"] = "以下是普通话歌词，请使用简体中文输出。"

    try:
        sig = inspect.signature(model.transcribe)
        accepts_varkw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if not accepts_varkw:
            kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    except Exception:
        pass

    result = model.transcribe(vocal_path, **kwargs)
    _emit_progress("postprocess", 92, "正在整理时间轴与 LRC 格式…")
    segments, detected_lang = _extract_segments_from_result(result)
    lrc_text = segments_to_lrc(segments)
    line_count = len([ln for ln in lrc_text.splitlines() if ln.strip()])
    return {
        "lrc_text": lrc_text,
        "aligned_lines": line_count,
        "has_translation": False,
        "detected_language": detected_lang or lang_clean,
    }


def _convert_to_16k_mono_wav(audio_path: str, dest_wav: Path) -> Path:
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(audio_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(dest_wav),
    ]
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": 120,
    }
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            kwargs["creationflags"] = flags
    proc = subprocess.run(cmd, **kwargs)
    if proc.returncode != 0 or not dest_wav.is_file():
        raise RuntimeError(f"转换 16kHz 单声道 WAV 失败：{proc.stderr.strip()}")
    return dest_wav


def run_sensevoice_transcription(
    *,
    vocal_path: str,
    work_dir: Path,
    device: str,
    language: str = "",
) -> dict[str, Any]:
    """调用 FunASR (FSMN-VAD + iic/SenseVoiceSmall) 进行中文/方言/唱歌逐句语音识别。"""
    _emit_progress("loading_model", 45, f"正在加载 SenseVoice 中文专项模型 ({device})…")
    import numpy as np
    import soundfile as sf
    from funasr import AutoModel

    try:
        from funasr.utils.postprocess_utils import rich_transcription_postprocess
    except Exception:
        rich_transcription_postprocess = None  # type: ignore[assignment]

    wav_16k = _convert_to_16k_mono_wav(vocal_path, work_dir / "vocal_16k.wav")
    audio_data, sr = sf.read(str(wav_16k), dtype="float32")
    if getattr(audio_data, "ndim", 1) > 1:
        audio_data = audio_data.mean(axis=1)
    audio_data = np.asarray(audio_data, dtype=np.float32)

    device_str = "cuda:0" if device == "cuda" else "cpu"
    vad_model = AutoModel(
        model="fsmn-vad",
        vad_kwargs={"max_single_segment_time": 12000},
        device=device_str,
        disable_update=True,
    )
    _emit_progress("transcribing", 60, "正在使用 FSMN-VAD 切分歌声语句区间…")
    vad_res = vad_model.generate(input=str(wav_16k))
    raw_vad_list: list[Any] = []
    if isinstance(vad_res, list) and vad_res and isinstance(vad_res[0], dict):
        raw_vad_list = vad_res[0].get("value") or []

    vad_segments = merge_vad_segments(raw_vad_list)
    if not vad_segments and sr > 0:
        total_ms = int(len(audio_data) * 1000 / sr)
        vad_segments = [(s, min(s + 10000, total_ms)) for s in range(0, total_ms, 10000) if total_ms - s >= 300]

    _emit_progress("loading_model", 62, "正在加载 SenseVoiceSmall 识别模型…")
    sv_model = AutoModel(
        model="iic/SenseVoiceSmall",
        device=device_str,
        disable_update=True,
    )
    lang_map = {"zh": "zh", "ja": "ja", "en": "en", "ko": "ko", "yue": "yue"}
    sv_lang = lang_map.get(language.strip().lower(), "auto")

    total_segs = max(1, len(vad_segments))
    segments_out: list[dict[str, Any]] = []
    for idx, (start_ms, end_ms) in enumerate(vad_segments):
        s_idx = max(0, int(round(start_ms * sr / 1000.0)))
        e_idx = min(len(audio_data), int(round(end_ms * sr / 1000.0)))
        if e_idx - s_idx < int(sr * 0.2):
            continue
        chunk = audio_data[s_idx:e_idx]
        pct = 65 + int(30 * (idx + 1) / total_segs)
        _emit_progress("transcribing", pct, f"SenseVoice 正在识别第 {idx + 1}/{total_segs} 句…")
        res = sv_model.generate(
            input=chunk,
            cache={},
            language=sv_lang,
            use_itn=True,
        )
        raw_text = ""
        if isinstance(res, list) and res and isinstance(res[0], dict):
            raw_text = str(res[0].get("text") or "")
        if rich_transcription_postprocess is not None and raw_text:
            try:
                text = clean_sensevoice_text(rich_transcription_postprocess(raw_text))
            except Exception:
                text = clean_sensevoice_text(raw_text)
        else:
            text = clean_sensevoice_text(raw_text)

        if text:
            segments_out.append({"start": start_ms / 1000.0, "text": text})

    lrc_text = segments_to_lrc(segments_out)
    line_count = len([ln for ln in lrc_text.splitlines() if ln.strip()])
    return {
        "lrc_text": lrc_text,
        "aligned_lines": line_count,
        "has_translation": False,
        "detected_language": sv_lang if sv_lang != "auto" else "zh",
    }


def _resolve_device(requested: str) -> str:
    if requested != "cuda":
        return "cpu"
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def run_job_file(job_path: Path) -> int:
    os.environ["TQDM_DISABLE"] = "1"
    _enable_system_truststore()
    job = json.loads(job_path.read_text(encoding="utf-8"))
    output_json_path = Path(job["output_json_path"])
    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    try:
        mode = str(job.get("mode") or "align")
        audio_path = str(job["audio_path"])
        models_dir = Path(job["models_dir"])
        work_dir = Path(job["work_dir"])
        work_dir.mkdir(parents=True, exist_ok=True)

        requested_device = str(job.get("device") or "cpu")
        device = _resolve_device(requested_device)
        whisper_model = str(job.get("whisper_model") or "small")
        separator_model = str(job.get("separator_model") or "Kim_Vocal_2.onnx")
        transcribe_engine = str(job.get("transcribe_engine") or "whisper")
        align_engine = str(job.get("align_engine") or "auto")
        phonetic_module_dir = str(job.get("phonetic_module_dir") or "")
        skip_separation = bool(job.get("skip_separation", False))
        language = str(job.get("language") or "")
        include_translation = bool(job.get("include_translation", True))

        _emit_progress("init", 5, f"准备处理音频（计算后端: {device.upper()}）…")

        if skip_separation:
            vocal_path = audio_path
            _emit_progress("separating", 40, "已跳过人声分离，直接使用原音轨…")
        else:
            vocal_path = separate_vocals(
                audio_path=audio_path,
                work_dir=work_dir,
                models_dir=models_dir,
                separator_model=separator_model,
                device=device,
            )

        if mode == "separate_only":
            # 供云端打轴使用：导出压缩后的 16kHz 单声道 MP3 干声
            dest_mp3 = Path(job.get("vocal_export_path") or (work_dir / "vocal_cloud.mp3"))
            dest_mp3.parent.mkdir(parents=True, exist_ok=True)
            cmd = [
                "ffmpeg", "-y", "-i", str(vocal_path),
                "-vn", "-ac", "1", "-ar", "16000", "-b:a", "64k", str(dest_mp3),
            ]
            kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 120}
            if sys.platform == "win32":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                if flags:
                    kwargs["creationflags"] = flags
            proc = subprocess.run(cmd, **kwargs)
            if proc.returncode != 0 or not dest_mp3.is_file():
                raise RuntimeError(f"压缩干声失败：{proc.stderr.strip()}")
            elapsed_sec = round(time.monotonic() - started, 2)
            output_json_path.write_text(
                json.dumps(
                    {
                        "ok": True,
                        "mode": "separate_only",
                        "vocal_export_path": str(dest_mp3),
                        "elapsed_sec": elapsed_sec,
                        "device": device,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            _emit_progress("done", 100, f"干声分离完成（耗时 {elapsed_sec}s）")
            return 0

        if mode == "timestamps_only":
            data = run_timestamps_only(
                vocal_path=vocal_path,
                work_dir=work_dir,
                device=device,
            )
        elif mode == "transcribe":
            if transcribe_engine == "sensevoice":
                data = run_sensevoice_transcription(
                    vocal_path=vocal_path,
                    work_dir=work_dir,
                    device=device,
                    language=language,
                )
            else:
                data = run_transcription(
                    vocal_path=vocal_path,
                    whisper_model=whisper_model,
                    device=device,
                    models_dir=models_dir,
                    language=language,
                )
        else:
            pairs = list(job.get("pairs") or [])
            if not pairs:
                raise ValueError("待对齐歌词为空")
            orig_lines = [str(p.get("orig") or "").strip() for p in pairs if str(p.get("orig") or "").strip()]
            eff_lang = language.strip() or _guess_language_from_lines(orig_lines)
            eff_engine = align_engine
            if eff_engine == "auto":
                # 默认推荐：中/日/韩/粤优先 FunASR 读音序列对齐（国内直连稳定、容忍翻唱变调与同音错字），纯英文优先 Whisper 读音对齐
                import importlib.util as _iu

                has_funasr = _iu.find_spec("funasr") is not None
                eff_engine = (
                    "phonetic_funasr"
                    if (has_funasr and eff_lang in ("zh", "yue", "ja", "ko"))
                    else "phonetic_whisper"
                )

            if eff_engine == "phonetic_funasr":
                data = run_phonetic_funasr_alignment(
                    vocal_path=vocal_path,
                    work_dir=work_dir,
                    pairs=pairs,
                    device=device,
                    language=eff_lang,
                    include_translation=include_translation,
                    phonetic_module_dir=phonetic_module_dir,
                )
            elif eff_engine == "phonetic_whisper":
                data = run_phonetic_whisper_alignment(
                    vocal_path=vocal_path,
                    pairs=pairs,
                    whisper_model=whisper_model,
                    device=device,
                    models_dir=models_dir,
                    language=eff_lang,
                    include_translation=include_translation,
                    phonetic_module_dir=phonetic_module_dir,
                )
            else:
                data = run_forced_alignment(
                    vocal_path=vocal_path,
                    pairs=pairs,
                    whisper_model=whisper_model,
                    device=device,
                    models_dir=models_dir,
                    language=eff_lang,
                    include_translation=include_translation,
                )

        elapsed_sec = round(time.monotonic() - started, 2)
        payload = {
            "ok": True,
            "mode": mode,
            "lrc_text": data["lrc_text"],
            "aligned_lines": data["aligned_lines"],
            "has_translation": data["has_translation"],
            "detected_language": data["detected_language"],
            "engine_used": data.get("engine_used", ""),
            "line_meta": data.get("line_meta", []),
            "elapsed_sec": elapsed_sec,
            "device": device,
        }
        output_json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _emit_progress("done", 100, f"处理完成（耗时 {elapsed_sec}s）")
        return 0
    except Exception as exc:
        err_payload = {
            "ok": False,
            "error": str(exc),
            "elapsed_sec": round(time.monotonic() - started, 2),
        }
        output_json_path.write_text(
            json.dumps(err_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _emit_progress("error", 100, f"执行失败: {exc}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="BiliTune Aligner Worker")
    parser.add_argument("--job", required=True, help="JSON 任务描述文件路径")
    args = parser.parse_args()
    return run_job_file(Path(args.job))


if __name__ == "__main__":
    sys.exit(main())
