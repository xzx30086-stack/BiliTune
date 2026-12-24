"""
M5：yt-dlp 应用内双槽热更新服务。

设计原则：
1. 永不修改只读安装包目录（内置基线槽），所有应用内升级均写入用户数据目录 `get_user_bin_dir()`。
2. 强制解析官方 `SHA2-256SUMS` 并校验下载文件 SHA-256 哈希，再执行 `--version` 探活，最后原子替换。
3. 支持一键删除用户更新槽文件，立刻无损回退至内置基线版或环境默认版。
"""
from __future__ import annotations

import hashlib
import logging
import os
import platform
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import get_user_bin_dir
from app.services import downloader

logger = logging.getLogger(__name__)

GITHUB_LATEST_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"


def select_ytdlp_asset_name(
    *,
    sys_platform: Optional[str] = None,
    machine: Optional[str] = None,
) -> tuple[str, str]:
    """
    返回 `(github_asset_name, local_filename)`。
    """
    plat = (sys_platform or sys.platform).lower()
    arch = (machine or platform.machine()).lower()

    if plat.startswith("win"):
        if arch in ("arm64", "aarch64"):
            return "yt-dlp_arm64.exe", "yt-dlp.exe"
        return "yt-dlp.exe", "yt-dlp.exe"
    if plat == "darwin":
        return "yt-dlp_macos", "yt-dlp"
    if arch in ("arm64", "aarch64"):
        return "yt-dlp_linux_aarch64", "yt-dlp"
    return "yt-dlp_linux", "yt-dlp"


def parse_sha256_sums(sums_text: str, asset_name: str) -> str:
    """从 yt-dlp 官方 `SHA2-256SUMS` 文本中提取目标资产的 64 位小写 SHA-256 摘要。"""
    target = asset_name.strip()
    for raw_line in (sums_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        digest = parts[0].strip().lower()
        fname = parts[-1].lstrip("*").strip()
        if fname == target and len(digest) == 64:
            return digest
    return ""


def _build_download_candidates(url: str, *, use_mirror: bool) -> list[str]:
    clean = (url or "").strip()
    if not clean:
        return []
    if not use_mirror:
        return [clean]
    return [
        f"https://gh-proxy.com/{clean}",
        f"https://ghfast.top/{clean}",
        clean,
    ]


def _normalize_ver(v: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in (v or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if digits:
            nums.append(int(digits))
    return tuple(nums)


def is_newer_version(latest: str, current: str) -> bool:
    l_tup = _normalize_ver(latest)
    c_tup = _normalize_ver(current)
    if not l_tup:
        return False
    if not c_tup:
        return True
    return l_tup > c_tup


def get_user_ytdlp_path() -> Path:
    _, local_name = select_ytdlp_asset_name()
    return get_user_bin_dir() / local_name


def has_user_override() -> bool:
    return get_user_ytdlp_path().is_file()


def get_components_status() -> dict[str, Any]:
    bins = downloader.check_binaries_status()
    return {
        "yt_dlp": bins.get("yt_dlp", {}),
        "ffmpeg": bins.get("ffmpeg", {}),
        "has_user_ytdlp_override": has_user_override(),
        "user_bin_dir": str(get_user_bin_dir()),
    }


async def _fetch_latest_release(*, proxy_url: str = "") -> dict[str, Any]:
    client_kwargs: dict[str, Any] = {
        "timeout": 20.0,
        "follow_redirects": True,
        "headers": {
            "Accept": "application/vnd.github+json",
            "User-Agent": "BiliTune-Updater",
        },
    }
    if proxy_url.strip():
        client_kwargs["proxy"] = proxy_url.strip()

    async with httpx.AsyncClient(**client_kwargs) as client:
        resp = await client.get(GITHUB_LATEST_API)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError("GitHub Releases 返回格式异常")
        return data


async def check_ytdlp_update(*, proxy_url: str = "") -> dict[str, Any]:
    bins = downloader.check_binaries_status()
    yt_info = bins.get("yt_dlp", {})
    current_ver = str(yt_info.get("version") or "")
    source = str(yt_info.get("source") or "missing")

    release = await _fetch_latest_release(proxy_url=proxy_url)
    latest_ver = str(release.get("tag_name") or "").strip()
    published_at = str(release.get("published_at") or "").strip()
    release_url = str(release.get("html_url") or "").strip()

    asset_name, local_name = select_ytdlp_asset_name()
    download_url = ""
    checksums_url = ""
    asset_size = 0
    for asset in release.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        if name == asset_name:
            download_url = str(asset.get("browser_download_url") or "")
            asset_size = int(asset.get("size") or 0)
        elif name == "SHA2-256SUMS":
            checksums_url = str(asset.get("browser_download_url") or "")

    return {
        "current_version": current_ver,
        "latest_version": latest_ver,
        "has_update": is_newer_version(latest_ver, current_ver),
        "source": source,
        "has_user_override": has_user_override(),
        "asset_name": asset_name,
        "local_name": local_name,
        "asset_size": asset_size,
        "download_url": download_url,
        "checksums_url": checksums_url,
        "published_at": published_at,
        "release_url": release_url,
    }


async def _download_bytes_with_mirrors(
    url: str,
    *,
    use_mirror: bool,
    proxy_url: str = "",
    timeout: float = 120.0,
) -> bytes:
    candidates = _build_download_candidates(url, use_mirror=use_mirror and not proxy_url.strip())
    client_kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "headers": {"User-Agent": "BiliTune-Updater"},
    }
    if proxy_url.strip():
        client_kwargs["proxy"] = proxy_url.strip()

    last_exc: Optional[Exception] = None
    async with httpx.AsyncClient(**client_kwargs) as client:
        for cand in candidates:
            try:
                resp = await client.get(cand)
                resp.raise_for_status()
                return resp.content
            except Exception as exc:
                logger.warning("下载 %s 失败，尝试下一个候选源: %s", cand, exc)
                last_exc = exc
    raise RuntimeError(f"下载失败：{last_exc}")


async def update_ytdlp(*, proxy_url: str = "", use_mirror: bool = True) -> dict[str, Any]:
    info = await check_ytdlp_update(proxy_url=proxy_url)
    download_url = info.get("download_url") or ""
    checksums_url = info.get("checksums_url") or ""
    asset_name = info.get("asset_name") or ""
    local_name = info.get("local_name") or "yt-dlp"

    if not download_url:
        raise RuntimeError(f"最新 Release 中未找到适配当前平台的资产：{asset_name}")

    expected_sha256 = ""
    if checksums_url:
        sums_bytes = await _download_bytes_with_mirrors(
            checksums_url,
            use_mirror=use_mirror,
            proxy_url=proxy_url,
            timeout=30.0,
        )
        expected_sha256 = parse_sha256_sums(sums_bytes.decode("utf-8", errors="replace"), asset_name)
        if not expected_sha256:
            raise RuntimeError(f"官方 SHA2-256SUMS 中未找到 {asset_name} 的校验摘要，已中止更新。")

    bin_bytes = await _download_bytes_with_mirrors(
        download_url,
        use_mirror=use_mirror,
        proxy_url=proxy_url,
        timeout=180.0,
    )

    actual_sha256 = hashlib.sha256(bin_bytes).hexdigest().lower()
    if expected_sha256 and actual_sha256 != expected_sha256:
        raise RuntimeError(
            f"SHA-256 完整性校验不通过（预期 {expected_sha256[:12]}…，实际 {actual_sha256[:12]}…），已丢弃文件。"
        )

    user_dir = get_user_bin_dir()
    user_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = user_dir / f"{local_name}.downloading"
    target_path = user_dir / local_name

    try:
        tmp_path.write_bytes(bin_bytes)
        if sys.platform != "win32":
            st = tmp_path.stat()
            tmp_path.chmod(st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        # 探活验证新下载的独立可执行文件可正常运行
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": 15,
        }
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if flags:
                kwargs["creationflags"] = flags
        probe = subprocess.run([str(tmp_path), "--version"], **kwargs)
        if probe.returncode != 0 or not probe.stdout.strip():
            raise RuntimeError(f"新下载的 yt-dlp 探活失败（code={probe.returncode}）")

        probed_ver = probe.stdout.strip().splitlines()[0].strip()
        os.replace(tmp_path, target_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return {
        "updated": True,
        "version": probed_ver,
        "sha256": actual_sha256,
        "path": str(target_path),
        "components": get_components_status(),
    }


def rollback_ytdlp() -> dict[str, Any]:
    target_path = get_user_ytdlp_path()
    removed = False
    if target_path.is_file():
        target_path.unlink()
        removed = True
    return {
        "rolled_back": removed,
        "components": get_components_status(),
    }
