"""
可选云端打轴引擎适配层（OpenAI 兼容 `/audio/transcriptions` 接口 + 本地读音序列全局对齐）。

工作流：
1. 若本机已安装对齐组件且未跳过人声分离，先由本地分离干声并压缩为轻量 16kHz 单声道 MP3；
   否则直接用 ffmpeg 压缩原音轨为轻量 MP3（3 分钟约 1.4 MB）。
2. 调用用户配置的云端音频转写接口（兼容 SiliconFlow / Groq / OpenAI 等），优先请求 word/segment 时间戳。
3. 将云端返回的时间戳交给 `phonetic_aligner.align_lines_to_word_timestamps` 做读音全局对齐，
   输出精确逐行 LRC 与每行把握度 `line_meta`。
"""
from __future__ import annotations

import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from app.models import AppSettings, LineAlignmentMeta, TaskLyricsAlignResult
from app.services import downloader, lyrics, phonetic_aligner

logger = logging.getLogger(__name__)


def _compress_audio_for_upload(src_audio: Path, dest_mp3: Path) -> Path:
    ffmpeg_bin = downloader.resolve_binary("ffmpeg")
    dest_mp3.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(ffmpeg_bin),
        "-y",
        "-i",
        str(src_audio),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "64k",
        str(dest_mp3),
    ]
    kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 120}
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flags:
            kwargs["creationflags"] = flags
    proc = subprocess.run(cmd, **kwargs)
    if proc.returncode != 0 or not dest_mp3.is_file():
        raise RuntimeError(f"压缩待上传音频失败：{proc.stderr.strip()}")
    return dest_mp3


def extract_words_from_transcription_json(data: dict[str, Any]) -> list[dict[str, Any]]:
    """
    兼容不同 OpenAI 兼容语音转写接口的返回格式：
    1. 优先读取顶层 `words: [{"word": ..., "start": ..., "end": ...}]`
    2. 其次读取 `segments` 内的 `words` 或句级 `start/end/text`
    """
    words_out: list[dict[str, Any]] = []
    top_words = data.get("words")
    if isinstance(top_words, list) and top_words:
        for w in top_words:
            if isinstance(w, dict) and (w.get("word") or w.get("text")):
                words_out.append(
                    {
                        "word": str(w.get("word") or w.get("text") or ""),
                        "start": float(w.get("start") or 0.0),
                        "end": float(w.get("end") or w.get("start") or 0.0),
                    }
                )
        if words_out:
            return words_out

    segments = data.get("segments")
    if isinstance(segments, list) and segments:
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_words = seg.get("words")
            if isinstance(seg_words, list) and seg_words:
                for w in seg_words:
                    if isinstance(w, dict) and (w.get("word") or w.get("text")):
                        words_out.append(
                            {
                                "word": str(w.get("word") or w.get("text") or ""),
                                "start": float(w.get("start") or seg.get("start") or 0.0),
                                "end": float(w.get("end") or seg.get("end") or seg.get("start") or 0.0),
                            }
                        )
            else:
                txt = str(seg.get("text") or "").strip()
                if txt:
                    words_out.append(
                        {
                            "word": txt,
                            "start": float(seg.get("start") or 0.0),
                            "end": float(seg.get("end") or seg.get("start") or 0.0),
                        }
                    )
    return words_out


async def _call_openai_transcriptions(
    mp3_path: Path,
    *,
    base_url: str,
    api_key: str,
    model: str,
    language: str = "",
    proxy_url: str = "",
) -> dict[str, Any]:
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/audio/transcriptions"):
        endpoint = f"{endpoint}/audio/transcriptions"

    headers = {"Authorization": f"Bearer {api_key.strip()}"}
    audio_bytes = mp3_path.read_bytes()

    # 优先请求 verbose_json + word 时间戳；若某些兼容网关不支持该参数，自动降级为标准 verbose_json
    attempts: list[list[tuple[str, str]]] = [
        [
            ("model", model.strip()),
            ("response_format", "verbose_json"),
            ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment"),
        ],
        [
            ("model", model.strip()),
            ("response_format", "verbose_json"),
        ],
    ]
    if language.strip():
        for form_fields in attempts:
            form_fields.append(("language", language.strip()))

    client_kwargs: dict[str, Any] = {"timeout": 180.0}
    if proxy_url.strip():
        client_kwargs["proxy"] = proxy_url.strip()

    last_err = ""
    async with httpx.AsyncClient(**client_kwargs) as client:
        for form_fields in attempts:
            files = [("file", (mp3_path.name, audio_bytes, "audio/mpeg"))]
            resp = await client.post(
                endpoint,
                headers=headers,
                data=form_fields,
                files=files,
            )
            if resp.status_code == 200:
                try:
                    payload = resp.json()
                    if isinstance(payload, dict):
                        return payload
                except Exception:
                    pass
            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            # 认证失败或余额不足直接终止，不重试
            if resp.status_code in (401, 402, 403):
                break

    raise RuntimeError(f"云端语音时间戳接口调用失败（{last_err}）")


async def run_cloud_alignment(
    *,
    audio_path: Path,
    settings: AppSettings,
    pairs: list[dict[str, str]],
    reference_source: str = "",
    language: str = "",
    work_dir: Path,
    vocal_already_compressed: bool = False,
    on_progress: Optional[Callable[[str, int, str], Any]] = None,
) -> TaskLyricsAlignResult:
    if not settings.cloud_asr_enabled:
        raise ValueError("尚未启用云端打轴引擎，请先在「设置 → 本地对齐与云端打轴」中开启并配置 API Key。")
    if not settings.cloud_asr_api_key.strip():
        raise ValueError("尚未填写云端打轴 API Key，请先在设置中配置。")
    if not settings.cloud_asr_base_url.strip() or not settings.cloud_asr_model.strip():
        raise ValueError("云端打轴接口地址或模型名称为空，请检查设置。")
    if not pairs:
        raise ValueError("待对齐歌词为空，请先输入或检索参考歌词。")

    started = time.monotonic()

    async def _notify(stage: str, pct: int, msg: str) -> None:
        if on_progress is None:
            return
        res = on_progress(stage, pct, msg)
        if hasattr(res, "__await__"):
            await res

    if vocal_already_compressed and audio_path.suffix.lower() == ".mp3":
        upload_mp3 = audio_path
    else:
        await _notify("preparing", 48, "正在将音频压缩为轻量单声道 MP3 以便快速上传…")
        upload_mp3 = _compress_audio_for_upload(audio_path, work_dir / "cloud_upload.mp3")

    await _notify("aligning", 64, f"正在调用云端模型 ({settings.cloud_asr_model}) 获取声音时间戳…")
    raw_json = await _call_openai_transcriptions(
        upload_mp3,
        base_url=settings.cloud_asr_base_url,
        api_key=settings.cloud_asr_api_key,
        model=settings.cloud_asr_model,
        language=language,
        proxy_url=settings.proxy_url,
    )

    words = extract_words_from_transcription_json(raw_json)
    if not words:
        raise RuntimeError(
            "云端接口未返回可用的字/句级时间戳（请确认所选模型支持 verbose_json 时间戳输出，如 Whisper-large-v3）。"
        )

    await _notify("postprocess", 88, "正在对云端时间戳执行全局读音序列对齐…")
    filtered_pairs = [p for p in pairs if str(p.get("orig") or "").strip()]
    orig_lines = [str(p.get("orig") or "").strip() for p in filtered_pairs]
    detected_lang = str(raw_json.get("language") or language or "")

    raw_meta = phonetic_aligner.align_lines_to_word_timestamps(
        orig_lines,
        words,
        language=detected_lang,
    )
    timestamps_ms = [item["start_ms"] for item in raw_meta]

    # 重建双语 LRC
    out_lines: list[str] = []
    has_translation = False
    for pair, ms in zip(filtered_pairs, timestamps_ms):
        orig = str(pair.get("orig") or "").strip()
        trans = str(pair.get("trans") or "").strip()
        ts_str = lyrics.format_lrc_timestamp(ms)
        out_lines.append(f"{ts_str}{orig}")
        if (
            settings.lyrics_with_translation
            and trans
            and trans not in ("//", "／", "-")
            and trans.replace(" ", "").lower() != orig.replace(" ", "").lower()
        ):
            out_lines.append(f"{ts_str}{trans}")
            has_translation = True

    line_meta = [LineAlignmentMeta(**m) for m in raw_meta]
    matched_count = sum(1 for m in line_meta if not m.interpolated)
    elapsed_sec = round(time.monotonic() - started, 2)

    ref_clean = reference_source.strip()
    source_label = (
        f"{ref_clean} · 云端读音打轴 ({settings.cloud_asr_model})"
        if ref_clean
        else f"云端读音打轴 ({settings.cloud_asr_model})"
    )

    return TaskLyricsAlignResult(
        lrc_text="\n".join(out_lines),
        source_label=source_label,
        mode="align",
        aligned_lines=matched_count,
        has_translation=has_translation,
        detected_language=detected_lang,
        elapsed_sec=elapsed_sec,
        engine_used=f"cloud_asr ({settings.cloud_asr_model})",
        line_meta=line_meta,
    )
