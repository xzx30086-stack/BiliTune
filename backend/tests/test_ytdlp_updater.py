from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services import ytdlp_updater


def test_select_ytdlp_asset_name_cross_platform() -> None:
    assert ytdlp_updater.select_ytdlp_asset_name(sys_platform="win32", machine="AMD64") == (
        "yt-dlp.exe",
        "yt-dlp.exe",
    )
    assert ytdlp_updater.select_ytdlp_asset_name(sys_platform="darwin", machine="arm64") == (
        "yt-dlp_macos",
        "yt-dlp",
    )
    assert ytdlp_updater.select_ytdlp_asset_name(sys_platform="linux", machine="x86_64") == (
        "yt-dlp_linux",
        "yt-dlp",
    )
    assert ytdlp_updater.select_ytdlp_asset_name(sys_platform="linux", machine="aarch64") == (
        "yt-dlp_linux_aarch64",
        "yt-dlp",
    )


def test_parse_sha256_sums_and_version_comparison() -> None:
    fake_sha = "a" * 64
    sums = f"{'b' * 64}  yt-dlp_linux\n{fake_sha} *yt-dlp.exe\n"
    assert ytdlp_updater.parse_sha256_sums(sums, "yt-dlp.exe") == fake_sha
    assert ytdlp_updater.parse_sha256_sums(sums, "nonexistent") == ""

    assert ytdlp_updater.is_newer_version("2026.12.20", "2026.12.12") is True
    assert ytdlp_updater.is_newer_version("2026.12.12", "2026.12.12") is False
    assert ytdlp_updater.is_newer_version("2026.12.01", "2026.12.12") is False


@pytest.mark.asyncio
async def test_update_ytdlp_verifies_sha256_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))

    fake_bin = b"MZ_FAKE_YTDLP_BINARY_BYTES"
    good_sha = hashlib.sha256(fake_bin).hexdigest()
    asset_name, local_name = ytdlp_updater.select_ytdlp_asset_name()

    fake_release_info = {
        "current_version": "2026.01.01",
        "latest_version": "2026.12.25",
        "has_update": True,
        "source": "bundled",
        "has_user_override": False,
        "asset_name": asset_name,
        "local_name": local_name,
        "download_url": f"https://example.com/{asset_name}",
        "checksums_url": "https://example.com/SHA2-256SUMS",
    }

    async def fake_download(url: str, **kwargs):  # type: ignore[no-untyped-def]
        if url.endswith("SHA2-256SUMS"):
            return f"{good_sha}  {asset_name}\n".encode("utf-8")
        return fake_bin

    with (
        patch("app.services.ytdlp_updater.check_ytdlp_update", new=AsyncMock(return_value=fake_release_info)),
        patch("app.services.ytdlp_updater._download_bytes_with_mirrors", new=AsyncMock(side_effect=fake_download)),
        patch(
            "app.services.ytdlp_updater.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="2026.12.25\n", stderr=""),
        ),
    ):
        res = await ytdlp_updater.update_ytdlp()

    assert res["updated"] is True
    assert res["version"] == "2026.12.25"
    assert res["sha256"] == good_sha
    assert ytdlp_updater.has_user_override() is True

    # 测试一键回退
    rb = ytdlp_updater.rollback_ytdlp()
    assert rb["rolled_back"] is True
    assert ytdlp_updater.has_user_override() is False


@pytest.mark.asyncio
async def test_update_ytdlp_rejects_bad_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BILITUNE_DATA_DIR", str(tmp_path / "data"))
    asset_name, local_name = ytdlp_updater.select_ytdlp_asset_name()

    fake_release_info = {
        "current_version": "2026.01.01",
        "latest_version": "2026.12.25",
        "has_update": True,
        "asset_name": asset_name,
        "local_name": local_name,
        "download_url": f"https://example.com/{asset_name}",
        "checksums_url": "https://example.com/SHA2-256SUMS",
    }

    async def fake_download(url: str, **kwargs):  # type: ignore[no-untyped-def]
        if url.endswith("SHA2-256SUMS"):
            return f"{'0' * 64}  {asset_name}\n".encode("utf-8")
        return b"TAMPERED_BYTES"

    with (
        patch("app.services.ytdlp_updater.check_ytdlp_update", new=AsyncMock(return_value=fake_release_info)),
        patch("app.services.ytdlp_updater._download_bytes_with_mirrors", new=AsyncMock(side_effect=fake_download)),
    ):
        with pytest.raises(RuntimeError, match="SHA-256"):
            await ytdlp_updater.update_ytdlp()

    assert ytdlp_updater.has_user_override() is False
