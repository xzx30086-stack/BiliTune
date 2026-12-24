from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.config import get_bundled_bin_dir, get_user_bin_dir
from app.models import AudioFormatOption, VideoContext
from app.services.bilibili import (
    BILIBILI_REFERER,
    DEFAULT_USER_AGENT,
    export_netscape_cookie_file,
)

logger = logging.getLogger(__name__)

DEFAULT_FORMAT_SELECTOR = "30251/30280/30232/30216/bestaudio"
DOLBY_FORMAT_SELECTOR = "30250/30251/30280/30232/30216/bestaudio"


def _subprocess_CreationFlags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _candidate_filenames(name: str) -> list[str]:
    clean = name.strip()
    if sys.platform == "win32":
        if clean.lower().endswith(".exe"):
            return [clean, clean[:-4]]
        return [f"{clean}.exe", clean]
    if clean.lower().endswith(".exe"):
        return [clean[:-4], clean]
    return [clean]


def _locate_binary_with_source(name: str) -> tuple[Path, str]:
    """
    按优先级定位可执行文件：
    1. 用户更新槽 `get_user_bin_dir()`
    2. 安装包内置基线槽 `get_bundled_bin_dir()`
    3. 当前 Python 解释器同级目录（如虚拟环境 Scripts/ 或 bin/）
    4. 系统环境变量 `shutil.which(name)`
    返回 `(resolved_path, source_tag)`。
    """
    candidates = _candidate_filenames(name)

    user_dir = get_user_bin_dir()
    for fname in candidates:
        p = user_dir / fname
        if p.is_file():
            return p.resolve(), "user"

    bundled_dir = get_bundled_bin_dir()
    if bundled_dir.exists():
        for fname in candidates:
            p = bundled_dir / fname
            if p.is_file():
                return p.resolve(), "bundled"

    venv_bin_dir = Path(sys.executable).resolve().parent
    if venv_bin_dir.exists():
        for fname in candidates:
            p = venv_bin_dir / fname
            if p.is_file():
                return p.resolve(), "venv"

    base_name = name[:-4] if name.lower().endswith(".exe") else name
    which_hit = shutil.which(name) or shutil.which(base_name)
    if which_hit:
        return Path(which_hit).resolve(), "system"

    raise FileNotFoundError(
        f"未找到必需组件「{base_name}」。请将可执行文件放入用户组件目录（{user_dir}）"
        f"或内置目录（{bundled_dir}），或将其安装到系统环境变量 PATH 中。"
    )


def resolve_binary(name: str) -> Path:
    """定位 `yt-dlp` 或 `ffmpeg` 等二进制组件路径，缺失时抛出清晰中文异常。"""
    path, _ = _locate_binary_with_source(name)
    return path


def _resolve_yt_dlp_cmd() -> tuple[list[str], str, str]:
    """
    返回 `(cmd_prefix, display_path, source_tag)`。
    当 `venv` 中的 `yt-dlp.exe` 因目录移动导致 shebang 失效时，自动回退为 `[sys.executable, "-m", "yt_dlp"]`。
    """
    path = resolve_binary("yt-dlp")
    venv_bin_dir = Path(sys.executable).resolve().parent
    is_venv = path.parent.resolve() == venv_bin_dir
    if is_venv:
        try:
            probe = subprocess.run(
                [str(path), "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=_subprocess_CreationFlags(),
            )
            if probe.returncode == 0 and probe.stdout.strip():
                return [str(path)], str(path), "venv"
        except Exception:
            pass
        return [sys.executable, "-m", "yt_dlp"], f"{sys.executable} -m yt_dlp", "venv_module"
    try:
        _, source = _locate_binary_with_source("yt-dlp")
    except FileNotFoundError:
        source = "custom"
    return [str(path)], str(path), source


def _probe_binary_version(bin_cmd: list[str], name: str) -> str:
    flag = "-version" if "ffmpeg" in name.lower() else "--version"
    try:
        proc = subprocess.run(
            [*bin_cmd, flag],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=_subprocess_CreationFlags(),
        )
        output = (proc.stdout or proc.stderr or "").strip()
        if not output:
            return "未知版本"
        first_line = output.splitlines()[0].strip()
        if "ffmpeg" in name.lower() and first_line.lower().startswith("ffmpeg version "):
            parts = first_line.split()
            if len(parts) >= 3:
                return parts[2]
        return first_line
    except Exception as exc:
        logger.warning("探测 %s 版本号失败: %s", bin_cmd, exc)
        return "未知版本"


def check_binaries_status() -> dict[str, Any]:
    """返回 `yt_dlp` 与 `ffmpeg` 的可用性、路径、来源槽位与版本号供前端健康检查展示。"""
    status: dict[str, Any] = {}
    for key, bin_name in (("yt_dlp", "yt-dlp"), ("ffmpeg", "ffmpeg")):
        try:
            if key == "yt_dlp":
                cmd_prefix, display_path, source = _resolve_yt_dlp_cmd()
            else:
                path, source = _locate_binary_with_source(bin_name)
                cmd_prefix, display_path = [str(path)], str(path)
            version = _probe_binary_version(cmd_prefix, bin_name)
            status[key] = {
                "available": True,
                "path": display_path,
                "version": version,
                "source": source,
                "error": "",
            }
        except FileNotFoundError as exc:
            status[key] = {
                "available": False,
                "path": "",
                "version": "",
                "source": "missing",
                "error": str(exc),
            }
    return status


def _run_command_checked(cmd: list[str], error_prefix: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_subprocess_CreationFlags(),
    )
    if proc.returncode != 0:
        stderr_tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-12:])
        raise RuntimeError(f"{error_prefix}（退出码 {proc.returncode}）：\n{stderr_tail}")
    return proc


def _classify_stream_and_target(format_id: str, acodec: str, abr: Any = None) -> tuple[str, str]:
    """
    根据实际命中的 B站 DASH 音频流 `format_id` 与 `acodec`，决定零转码脱壳目标后缀与中文音质标签。
    返回 `(target_ext, stream_quality_label)`。
    """
    fid = (format_id or "").strip()
    codec = (acodec or "").strip().lower()

    # 1. Hi-Res 无损 FLAC (30251 封装在 fMP4 容器内，需 -c:a copy 脱壳为原生 .flac)
    if fid == "30251" or fid.startswith("30251") or codec == "flac" or "flac" in codec:
        return ".flac", "Hi-Res 无损 (FLAC)"

    # 2. 杜比全景声 E-AC-3 (30250)
    if fid == "30250" or fid.startswith("30250") or "ec-3" in codec or "eac3" in codec:
        return ".m4a", "杜比全景声 (E-AC-3)"

    # 3. 标准 DASH AAC 音轨
    if fid == "30280" or fid.startswith("30280"):
        return ".m4a", "高品质 192K (AAC)"
    if fid == "30232" or fid.startswith("30232"):
        return ".m4a", "标准 132K (AAC)"
    if fid == "30216" or fid.startswith("30216"):
        return ".m4a", "流畅 64K (AAC)"

    if "mp4a" in codec or "aac" in codec:
        try:
            if abr:
                return ".m4a", f"AAC 音频 ({int(float(abr))}K)"
        except (ValueError, TypeError):
            pass
        return ".m4a", "AAC 音频"

    if "opus" in codec:
        return ".opus", "Opus 音频"
    if "mp3" in codec or "mp4a.6b" in codec:
        return ".mp3", "MP3 音频"

    return ".m4a", f"原始音频流 ({fid or codec or 'unknown'})"


def _find_downloaded_media_file(task_dir: Path, info_data: dict[str, Any]) -> Path:
    req_downloads = info_data.get("requested_downloads")
    if isinstance(req_downloads, list) and req_downloads:
        first = req_downloads[0]
        if isinstance(first, dict) and first.get("filepath"):
            candidate = Path(str(first["filepath"]))
            if candidate.is_file():
                return candidate

    ignored_suffixes = {".json", ".part", ".ytdl", ".temp"}
    for p in sorted(task_dir.glob("ytdlp_raw.*")):
        if not p.is_file():
            continue
        if p.name.endswith(".info.json") or p.suffix.lower() in ignored_suffixes:
            continue
        return p

    raise FileNotFoundError(f"yt-dlp 执行完成，但在任务目录中未找到下载的音频文件：{task_dir}")


def download_bilibili_audio(
    video: VideoContext,
    task_dir: Path,
    *,
    prefer_dolby: bool = False,
    proxy_url: str = "",
) -> tuple[Path, str, str]:
    """
    下载指定 B站 视频分 P 的最高可用音质原始音频流，并通过 `ffmpeg -vn -c:a copy` 100% 零转码脱壳/重封装。
    返回 `(raw_audio_path, stream_format_id, stream_quality_label)`。
    """
    task_dir.mkdir(parents=True, exist_ok=True)
    yt_dlp_cmd, _, _ = _resolve_yt_dlp_cmd()
    ffmpeg_bin = resolve_binary("ffmpeg")

    # 清理可能残留的旧临时文件
    for stale in task_dir.glob("ytdlp_raw.*"):
        try:
            stale.unlink()
        except OSError:
            pass

    if video.bvid:
        target_url = f"https://www.bilibili.com/video/{video.bvid}?p={video.page}"
    elif video.aid:
        target_url = f"https://www.bilibili.com/video/av{video.aid}?p={video.page}"
    else:
        raise ValueError("VideoContext 缺少有效的 bvid 或 aid，无法执行音频下载")

    fmt_selector = DOLBY_FORMAT_SELECTOR if prefer_dolby else DEFAULT_FORMAT_SELECTOR
    output_template = str(task_dir / "ytdlp_raw.%(ext)s")

    cmd: list[str] = [
        *yt_dlp_cmd,
        "--no-playlist",
        "-f",
        fmt_selector,
        "--write-info-json",
        "--add-header",
        f"Referer:{BILIBILI_REFERER}",
        "--user-agent",
        DEFAULT_USER_AGENT,
        "-o",
        output_template,
    ]

    cookie_file = export_netscape_cookie_file()
    if cookie_file is not None and cookie_file.is_file():
        cmd.extend(["--cookies", str(cookie_file)])

    clean_proxy = (proxy_url or "").strip()
    if clean_proxy:
        cmd.extend(["--proxy", clean_proxy])

    cmd.append(target_url)

    _run_command_checked(cmd, "yt-dlp 下载 B站 音频流失败")

    info_json_path = task_dir / "ytdlp_raw.info.json"
    info_data: dict[str, Any] = {}
    if info_json_path.is_file():
        try:
            info_data = json.loads(info_json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("解析 yt-dlp info.json 失败: %s", exc)

    format_id = str(info_data.get("format_id") or "")
    acodec = str(info_data.get("acodec") or "")
    abr = info_data.get("abr")

    req_downloads = info_data.get("requested_downloads")
    if isinstance(req_downloads, list) and req_downloads and isinstance(req_downloads[0], dict):
        req0 = req_downloads[0]
        format_id = str(req0.get("format_id") or format_id)
        acodec = str(req0.get("acodec") or acodec)
        abr = req0.get("abr") if req0.get("abr") is not None else abr

    downloaded_path = _find_downloaded_media_file(task_dir, info_data)
    target_ext, quality_label = _classify_stream_and_target(format_id, acodec, abr)
    remuxed_path = task_dir / f"raw_audio{target_ext}"

    # 执行 100% 零转码脱壳 / 干净重封装（消除 fMP4 / DASH 分片头，确保 mutagen 与 Salt Player 完全兼容）
    ffmpeg_cmd = [
        str(ffmpeg_bin),
        "-y",
        "-i",
        str(downloaded_path),
        "-vn",
        "-c:a",
        "copy",
        str(remuxed_path),
    ]
    _run_command_checked(ffmpeg_cmd, "ffmpeg 音频零转码脱壳/重封装失败")

    if downloaded_path.exists() and downloaded_path.resolve() != remuxed_path.resolve():
        try:
            downloaded_path.unlink()
        except OSError:
            pass

    return remuxed_path, format_id, quality_label


def prepare_target_audio(
    source_audio: Path,
    dest_audio_temp: Path,
    target_format: AudioFormatOption,
    *,
    mp3_bitrate: str = "320k",
) -> Path:
    """
    在确认导出阶段准备待写入标签的音频临时文件：
    - 当 `target_format == "original"`（或目标格式后缀与原始脱壳音频一致）时直接复制原文件，100% 零转码；
    - 当用户显式指定不同目标格式（`mp3` / `flac` / `m4a` / `opus`）时调用 `ffmpeg` 转码。
    """
    if not source_audio.is_file():
        raise FileNotFoundError(f"原始音频文件不存在：{source_audio}")

    src_ext = source_audio.suffix.lower()
    if not src_ext:
        src_ext = ".m4a"

    if target_format == "original" or src_ext == f".{target_format.lower()}":
        final_dest = dest_audio_temp.with_suffix(src_ext)
        final_dest.parent.mkdir(parents=True, exist_ok=True)
        if source_audio.resolve() != final_dest.resolve():
            shutil.copy2(source_audio, final_dest)
        return final_dest

    target_ext = f".{target_format.lower()}"
    final_dest = dest_audio_temp.with_suffix(target_ext)
    final_dest.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = resolve_binary("ffmpeg")
    bitrate = (mp3_bitrate or "320k").strip() or "320k"

    if target_format == "mp3":
        codec_args = ["-c:a", "libmp3lame", "-b:a", bitrate]
    elif target_format == "flac":
        codec_args = ["-c:a", "flac"]
    elif target_format == "m4a":
        codec_args = ["-c:a", "aac", "-b:a", "256k"]
    elif target_format == "opus":
        codec_args = ["-c:a", "libopus", "-b:a", "160k"]
    else:
        raise ValueError(f"不支持的目标音频格式：{target_format}")

    cmd = [
        str(ffmpeg_bin),
        "-y",
        "-i",
        str(source_audio),
        "-vn",
        *codec_args,
        str(final_dest),
    ]
    _run_command_checked(cmd, f"ffmpeg 转码为 {target_format} 失败")
    return final_dest
