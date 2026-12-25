"""
M4 可选重型本地对齐组件宿主管理器。

核心职责：
1. 独立目录隔离：所有运行环境与模型均存放在 `<DataDir>/plugins/aligner/` 下，主程序保持轻量。
2. 硬件自动检测：调用 `nvidia-smi` 检测 NVIDIA 显卡与显存，自动推荐 CUDA 版或 CPU 版。
3. 按需异步安装：支持独立便携 Python 3.12 运行时（回退本机 Python 3.12 venv）+ pip 依赖安装 + 实时进度日志 + 取消安装。
4. 无锁一键卸载：主进程永不直接加载 torch / onnxruntime DLL，确认无活跃子进程后可直接 `rmtree` 彻底卸载。
5. 独立子进程调用：通过 `asyncio.create_subprocess_exec` 调度 `worker.py` 执行干声分离与对齐/识别，结束即释放显存。
"""
from __future__ import annotations

import asyncio
import datetime
import inspect
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote

import httpx

from app.config import get_aligner_dir, get_project_root, get_temp_dir
from app.models import (
    AlignerInstallRequest,
    AlignerInstallState,
    AlignerStatus,
    AlignerVariant,
    AppSettings,
    HardwareInfo,
    LineAlignmentMeta,
    TaskLyricsAlignResult,
    WhisperModelSize,
)
from app.services import cloud_asr, downloader, lyrics

logger = logging.getLogger(__name__)

ALIGNER_PLUGIN_VERSION = "1.0.0"
DEFAULT_SEPARATOR_MODEL = "Kim_Vocal_2.onnx"

# Astral python-build-standalone (CPython 3.12.8) 独立便携压缩包映射
_PYTHON_STANDALONE_TAG = "20241219"
_PYTHON_STANDALONE_ASSETS: dict[tuple[str, str], str] = {
    ("win32", "amd64"): f"cpython-3.12.8+{_PYTHON_STANDALONE_TAG}-x86_64-pc-windows-msvc-install_only.tar.gz",
    ("darwin", "arm64"): f"cpython-3.12.8+{_PYTHON_STANDALONE_TAG}-aarch64-apple-darwin-install_only.tar.gz",
    ("darwin", "x86_64"): f"cpython-3.12.8+{_PYTHON_STANDALONE_TAG}-x86_64-apple-darwin-install_only.tar.gz",
    ("linux", "x86_64"): f"cpython-3.12.8+{_PYTHON_STANDALONE_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz",
    ("linux", "aarch64"): f"cpython-3.12.8+{_PYTHON_STANDALONE_TAG}-aarch64-unknown-linux-gnu-install_only.tar.gz",
}

_INSTALL_STATE = AlignerInstallState()
_INSTALL_TASK: Optional[asyncio.Task[None]] = None
_INSTALL_PROC: Optional[asyncio.subprocess.Process] = None
_ACTIVE_JOBS: set[str] = set()
_CANCEL_REQUESTED = False


def reset_state_for_tests() -> None:
    global _INSTALL_STATE, _INSTALL_TASK, _INSTALL_PROC, _CANCEL_REQUESTED
    _INSTALL_STATE = AlignerInstallState()
    _INSTALL_TASK = None
    _INSTALL_PROC = None
    _ACTIVE_JOBS.clear()
    _CANCEL_REQUESTED = False


def _subprocess_creation_flags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def get_manifest_path() -> Path:
    return get_aligner_dir() / "manifest.json"


def get_runtime_dir() -> Path:
    return get_aligner_dir() / "runtime"


def get_models_dir() -> Path:
    return get_aligner_dir() / "models"


def get_template_worker_path() -> Path:
    dev_path = get_project_root() / "plugins" / "aligner_worker" / "worker.py"
    if dev_path.is_file():
        return dev_path
    # PyInstaller 打包模式：resources/backend/bilitune-backend.exe -> resources/plugins/aligner_worker/worker.py
    bundled_path = Path(sys.executable).resolve().parent.parent / "plugins" / "aligner_worker" / "worker.py"
    if bundled_path.is_file():
        return bundled_path
    return dev_path


def get_template_phonetic_aligner_path() -> Optional[Path]:
    """定位 `phonetic_aligner.py` 源文件（兼容源码态与 PyInstaller 打包态）供隔离 Worker 子进程直接导入。"""
    candidates: list[Path] = [
        Path(__file__).resolve().parent / "phonetic_aligner.py",
        get_project_root() / "backend" / "app" / "services" / "phonetic_aligner.py",
        Path(sys.executable).resolve().parent.parent / "plugins" / "aligner_worker" / "phonetic_aligner.py",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "app" / "services" / "phonetic_aligner.py")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def get_worker_script_path() -> Path:
    return get_aligner_dir() / "worker.py"


def _sync_worker_scripts() -> Path:
    """将最新 worker.py 与 phonetic_aligner.py 同步至插件目录，确保打包后隔离 Python 3.12 环境可直接导入。"""
    worker_py = get_worker_script_path()
    worker_py.parent.mkdir(parents=True, exist_ok=True)
    tpl = get_template_worker_path()
    if tpl.is_file():
        shutil.copy2(tpl, worker_py)
    phonetic_tpl = get_template_phonetic_aligner_path()
    if phonetic_tpl is not None and phonetic_tpl.is_file():
        shutil.copy2(phonetic_tpl, get_aligner_dir() / "phonetic_aligner.py")
    return worker_py


def _read_manifest() -> dict[str, Any]:
    path = get_manifest_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_runtime_python() -> Optional[Path]:
    """查找隔离插件环境中的 Python 可执行文件。"""
    manifest = _read_manifest()
    recorded = str(manifest.get("python_executable") or "").strip()
    if recorded:
        rec_path = Path(recorded)
        if rec_path.is_file():
            return rec_path

    rt = get_runtime_dir()
    candidates = [
        rt / "python" / "python.exe",
        rt / "python" / "bin" / "python3",
        rt / "python" / "bin" / "python",
        rt / "venv" / "Scripts" / "python.exe",
        rt / "venv" / "bin" / "python3",
        rt / "venv" / "bin" / "python",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def is_installed() -> bool:
    manifest = _read_manifest()
    if not manifest:
        return False
    py_exe = get_runtime_python()
    if py_exe is None:
        return False
    worker_exists = get_worker_script_path().is_file() or get_template_worker_path().is_file()
    return worker_exists


def _dir_size_bytes(target: Path) -> int:
    if not target.exists():
        return 0
    total = 0
    for root, _, files in os.walk(target):
        for fname in files:
            fpath = Path(root) / fname
            try:
                if not fpath.is_symlink():
                    total += fpath.stat().st_size
            except OSError:
                pass
    return total


def detect_hardware() -> HardwareInfo:
    """探测本机 NVIDIA GPU 与显存信息，推荐 CUDA 或 CPU 变体。"""
    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "text": True,
            "timeout": 5,
        }
        flags = _subprocess_creation_flags()
        if flags:
            kwargs["creationflags"] = flags
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            **kwargs,
        )
    except Exception:
        return HardwareInfo(
            has_nvidia_gpu=False,
            recommended_variant="cpu",
            recommend_reason="未检测到 NVIDIA 显卡或驱动，推荐使用 CPU 版（约 900 MB，无需独立显卡）。",
        )

    if proc.returncode != 0 or not proc.stdout.strip():
        return HardwareInfo(
            has_nvidia_gpu=False,
            recommended_variant="cpu",
            recommend_reason="未检测到可用的 NVIDIA GPU，推荐使用 CPU 版（兼容性最好）。",
        )

    first_line = proc.stdout.strip().splitlines()[0]
    parts = [p.strip() for p in first_line.split(",")]
    gpu_name = parts[0] if len(parts) > 0 else "NVIDIA GPU"
    try:
        vram_mb = int(float(parts[1])) if len(parts) > 1 else 0
    except (ValueError, TypeError):
        vram_mb = 0
    driver_ver = parts[2] if len(parts) > 2 else ""

    if vram_mb >= 3500:
        vram_gb = round(vram_mb / 1024.0, 1)
        return HardwareInfo(
            has_nvidia_gpu=True,
            gpu_name=gpu_name,
            vram_mb=vram_mb,
            driver_version=driver_ver,
            recommended_variant="cuda",
            recommend_reason=f"检测到 {gpu_name}（{vram_gb} GB 显存），推荐使用 CUDA 加速版（对齐速度提升 5~10 倍）。",
        )

    return HardwareInfo(
        has_nvidia_gpu=True,
        gpu_name=gpu_name,
        vram_mb=vram_mb,
        driver_version=driver_ver,
        recommended_variant="cpu",
        recommend_reason=f"检测到 {gpu_name}，但可用显存偏小（{vram_mb} MB < 3.5 GB），为避免显存溢出推荐使用 CPU 版。",
    )


def get_status() -> AlignerStatus:
    aligner_dir = get_aligner_dir()
    runtime_dir = get_runtime_dir()
    models_dir = get_models_dir()

    installed = is_installed()
    manifest = _read_manifest() if installed else {}
    variant_raw = str(manifest.get("variant") or "none")
    variant: AlignerVariant = (
        variant_raw if variant_raw in ("cpu", "cuda") else "none"  # type: ignore[assignment]
    )
    whisper_raw = str(manifest.get("whisper_model") or "small")
    whisper_model: WhisperModelSize = (
        whisper_raw
        if whisper_raw in ("tiny", "base", "small", "medium", "large-v3-turbo", "large-v3")
        else "small"  # type: ignore[assignment]
    )
    cuda_ready = (
        bool(manifest["cuda_ready"])
        if "cuda_ready" in manifest
        else (variant == "cuda")
    )

    rt_bytes = _dir_size_bytes(runtime_dir)
    models_bytes = _dir_size_bytes(models_dir)
    other_bytes = 0
    if aligner_dir.exists():
        for child in aligner_dir.iterdir():
            if child.is_file():
                try:
                    other_bytes += child.stat().st_size
                except OSError:
                    pass

    return AlignerStatus(
        installed=installed,
        variant=variant,
        cuda_ready=cuda_ready,
        version=str(manifest.get("version") or ""),
        plugin_dir=str(aligner_dir),
        runtime_size_bytes=rt_bytes,
        models_size_bytes=models_bytes,
        total_size_bytes=rt_bytes + models_bytes + other_bytes,
        whisper_model=whisper_model,
        hardware=detect_hardware(),
        install_state=_INSTALL_STATE.model_copy(deep=True),
        active_jobs=len(_ACTIVE_JOBS),
    )


def _append_install_log(line: str) -> None:
    clean = line.strip()
    if not clean:
        return
    _INSTALL_STATE.logs.append(clean)
    if len(_INSTALL_STATE.logs) > 80:
        _INSTALL_STATE.logs = _INSTALL_STATE.logs[-80:]


def _update_install_state(
    *,
    status: Optional[str] = None,
    variant: Optional[str] = None,
    stage: Optional[str] = None,
    progress: Optional[int] = None,
    message: Optional[str] = None,
    error: Optional[str] = None,
    log_line: Optional[str] = None,
) -> None:
    if status is not None:
        _INSTALL_STATE.status = status  # type: ignore[assignment]
    if variant is not None:
        _INSTALL_STATE.variant = variant
    if stage is not None:
        _INSTALL_STATE.stage = stage
    if progress is not None:
        _INSTALL_STATE.progress = max(0, min(100, int(progress)))
    if message is not None:
        _INSTALL_STATE.message = message
    if error is not None:
        _INSTALL_STATE.error = error
    if log_line:
        _append_install_log(log_line)


def _resolve_standalone_asset_name() -> Optional[str]:
    mach = platform.machine().lower()
    if mach in ("x86_64", "amd64"):
        arch = "amd64" if sys.platform == "win32" else "x86_64"
    elif mach in ("arm64", "aarch64"):
        arch = "arm64" if sys.platform == "darwin" else "aarch64"
    else:
        arch = mach
    return _PYTHON_STANDALONE_ASSETS.get((sys.platform, arch))


def _build_standalone_python_urls(asset: str, *, use_mirror: bool) -> list[str]:
    """构造独立便携 Python 3.12 压缩包的候选下载列表，保证文件名中的 `+` 被编码为 `%2B`。"""
    quoted_asset = quote(asset, safe="")
    npmmirror_url = (
        f"https://registry.npmmirror.com/-/binary/python-build-standalone/"
        f"{_PYTHON_STANDALONE_TAG}/{quoted_asset}"
    )
    nju_url = (
        f"https://mirror.nju.edu.cn/github-release/indygreg/python-build-standalone/"
        f"{_PYTHON_STANDALONE_TAG}/{quoted_asset}"
    )
    official_url = (
        f"https://github.com/astral-sh/python-build-standalone/releases/download/"
        f"{_PYTHON_STANDALONE_TAG}/{quoted_asset}"
    )
    if use_mirror:
        return [npmmirror_url, nju_url, official_url]
    return [official_url, npmmirror_url]


async def _download_file_with_progress(
    urls: list[str],
    dest: Path,
    *,
    proxy_url: str = "",
    start_pct: int = 5,
    end_pct: int = 28,
) -> None:
    last_exc: Optional[Exception] = None
    for url in urls:
        if _CANCEL_REQUESTED:
            raise asyncio.CancelledError()
        _append_install_log(f"尝试下载独立运行时：{url}")
        try:
            kwargs: dict[str, Any] = {
                "follow_redirects": True,
                "headers": {"User-Agent": "BiliTune/1.0"},
                "timeout": httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=15.0),
            }
            if proxy_url.strip():
                kwargs["proxy"] = proxy_url.strip()
            async with httpx.AsyncClient(**kwargs) as client:
                async with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    content_type = str(resp.headers.get("Content-Type") or "")
                    total = int(resp.headers.get("Content-Length") or 0)
                    downloaded = 0
                    with dest.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                            if _CANCEL_REQUESTED:
                                raise asyncio.CancelledError()
                            fh.write(chunk)
                            downloaded += len(chunk)
                            if total > 0:
                                ratio = min(1.0, downloaded / total)
                                pct = int(start_pct + (end_pct - start_pct) * ratio)
                                mb_done = round(downloaded / (1024 * 1024), 1)
                                mb_all = round(total / (1024 * 1024), 1)
                                _update_install_state(
                                    progress=pct,
                                    message=f"正在下载独立 Python 3.12 运行时 ({mb_done} / {mb_all} MB)…",
                                )
            size = dest.stat().st_size if dest.exists() else 0
            if size > 1024 * 1024:
                return
            raise RuntimeError(
                f"下载结果文件异常过小 ({size} bytes, Content-Type={content_type or '未知'})"
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last_exc = exc
            _append_install_log(f"下载失败 ({exc})，尝试下一地址…")
            if dest.exists():
                dest.unlink(missing_ok=True)
    raise RuntimeError(f"无法下载独立 Python 3.12 运行时：{last_exc}")


async def _run_subproc_logged(
    cmd: list[str],
    *,
    env: Optional[dict[str, str]] = None,
    stage: str,
    start_pct: int,
    end_pct: int,
    summary_msg: str,
) -> None:
    global _INSTALL_PROC
    if _CANCEL_REQUESTED:
        raise asyncio.CancelledError()

    _update_install_state(stage=stage, progress=start_pct, message=summary_msg)
    _append_install_log(f"$ {' '.join(cmd)}")

    merged_env = os.environ.copy()
    merged_env["PYTHONIOENCODING"] = "utf-8"
    merged_env["PYTHONUTF8"] = "1"
    if env:
        merged_env.update(env)

    kwargs: dict[str, Any] = {
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
        "env": merged_env,
    }
    flags = _subprocess_creation_flags()
    if flags:
        kwargs["creationflags"] = flags

    proc = await asyncio.create_subprocess_exec(*cmd, **kwargs)
    _INSTALL_PROC = proc
    line_count = 0
    try:
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").strip()
            if text:
                _append_install_log(text)
                line_count += 1
                pct = min(end_pct, start_pct + min(end_pct - start_pct, line_count // 3))
                _update_install_state(progress=pct)
        rc = await proc.wait()
        if _CANCEL_REQUESTED:
            raise asyncio.CancelledError()
        if rc != 0:
            tail = " | ".join(_INSTALL_STATE.logs[-5:])
            raise RuntimeError(f"步骤「{summary_msg}」失败 (退出码 {rc})：{tail}")
    finally:
        _INSTALL_PROC = None


async def _prepare_python312_runtime(
    runtime_dir: Path,
    *,
    use_mirror: bool,
    proxy_url: str,
) -> Path:
    existing = get_runtime_python()
    if existing is not None:
        return existing

    runtime_dir.mkdir(parents=True, exist_ok=True)
    asset = _resolve_standalone_asset_name()
    if asset:
        urls = _build_standalone_python_urls(asset, use_mirror=use_mirror)
        archive_path = get_aligner_dir() / "tmp" / asset
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            _update_install_state(
                stage="downloading_python",
                progress=5,
                message="正在准备独立便携 Python 3.12 环境…",
            )
            await _download_file_with_progress(
                urls,
                archive_path,
                proxy_url=proxy_url,
                start_pct=5,
                end_pct=28,
            )
            _update_install_state(
                stage="extracting_python",
                progress=30,
                message="正在解压独立 Python 3.12 运行时…",
            )

            def _extract() -> None:
                with tarfile.open(archive_path, "r:gz") as tf:
                    tf.extractall(runtime_dir)

            await asyncio.to_thread(_extract)
            archive_path.unlink(missing_ok=True)

            py_exe = (
                runtime_dir / "python" / "python.exe"
                if sys.platform == "win32"
                else runtime_dir / "python" / "bin" / "python3"
            )
            if py_exe.is_file():
                return py_exe
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _append_install_log(f"独立 Python 包准备失败，尝试检测本机 Python 3.12：{exc}")

    # 回退方案：检测本机是否安装了 Python 3.12，若有则创建独立 venv
    probe_cmds: list[list[str]] = (
        [["py", "-3.12", "-c", "import sys; print(sys.executable)"]]
        if sys.platform == "win32"
        else [["python3.12", "-c", "import sys; print(sys.executable)"]]
    )
    for pcmd in probe_cmds:
        try:
            proc = subprocess.run(
                pcmd,
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=_subprocess_creation_flags() if sys.platform == "win32" else 0,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                host_py312 = proc.stdout.strip().splitlines()[0].strip()
                venv_dir = runtime_dir / "venv"
                await _run_subproc_logged(
                    [host_py312, "-m", "venv", str(venv_dir)],
                    stage="creating_venv",
                    start_pct=28,
                    end_pct=34,
                    summary_msg="基于本机 Python 3.12 创建隔离虚拟环境",
                )
                venv_py = (
                    venv_dir / "Scripts" / "python.exe"
                    if sys.platform == "win32"
                    else venv_dir / "bin" / "python"
                )
                if venv_py.is_file():
                    return venv_py
        except asyncio.CancelledError:
            raise
        except Exception:
            continue

    raise RuntimeError(
        "未能准备好独立 Python 3.12 运行时（下载便携包失败且本机未检测到 Python 3.12）。"
        "请检查网络连接或代理设置后重试。"
    )


async def _install_worker(
    req: AlignerInstallRequest,
    resolved_variant: str,
    proxy_url: str,
) -> None:
    aligner_dir = get_aligner_dir()
    runtime_dir = get_runtime_dir()
    models_dir = get_models_dir()

    try:
        aligner_dir.mkdir(parents=True, exist_ok=True)
        models_dir.mkdir(parents=True, exist_ok=True)

        pip_env: dict[str, str] = {}
        if proxy_url.strip():
            pip_env["HTTP_PROXY"] = proxy_url.strip()
            pip_env["HTTPS_PROXY"] = proxy_url.strip()

        py_exe = await _prepare_python312_runtime(
            runtime_dir,
            use_mirror=req.use_mirror,
            proxy_url=proxy_url,
        )

        pypi_mirror_args = (
            ["-i", "https://pypi.tuna.tsinghua.edu.cn/simple"] if req.use_mirror else []
        )
        pip_net_args = ["--retries", "3", "--timeout", "60"]

        # 升级 pip 与基础构建工具
        await _run_subproc_logged(
            [str(py_exe), "-m", "pip", "install", "--upgrade", "pip", *pip_net_args, *pypi_mirror_args],
            env=pip_env,
            stage="pip_upgrade",
            start_pct=35,
            end_pct=42,
            summary_msg="初始化隔离环境的 pip 包管理器",
        )

        # 安装 torch + torchaudio（CUDA 升级为 cu128 兼容 RTX 20/30/40/50 系，支持南大镜像与官方源回退）
        # 注：禁止混用 --extra-index-url 指向普通 PyPI，否则会优先匹配到 PyPI 上版本号更高的纯 CPU torch
        whl_tag = "cu128" if resolved_variant == "cuda" else "cpu"
        nju_torch_index = f"https://mirrors.nju.edu.cn/pytorch/whl/{whl_tag}"
        official_torch_index = f"https://download.pytorch.org/whl/{whl_tag}"
        torch_indexes = (
            [nju_torch_index, official_torch_index]
            if req.use_mirror
            else [official_torch_index, nju_torch_index]
        )
        torch_exc: Optional[Exception] = None
        for torch_index in torch_indexes:
            try:
                await _run_subproc_logged(
                    [
                        str(py_exe),
                        "-m",
                        "pip",
                        "install",
                        "--no-cache-dir",
                        *pip_net_args,
                        "torch",
                        "torchvision",
                        "torchaudio",
                        "--index-url",
                        torch_index,
                    ],
                    env=pip_env,
                    stage="install_torch",
                    start_pct=43,
                    end_pct=72,
                    summary_msg=f"正在安装 PyTorch ({resolved_variant.upper()} 版)",
                )
                torch_exc = None
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                torch_exc = exc
                _append_install_log(f"PyTorch 源 {torch_index} 安装失败，尝试切换下一源…")
        if torch_exc is not None:
            raise torch_exc

        # 安装 onnxruntime 与核心 AI 对齐库（含 funasr / modelscope 中文专项及 audioread / truststore）
        onnx_pkg = "onnxruntime-gpu" if resolved_variant == "cuda" else "onnxruntime"
        await _run_subproc_logged(
            [
                str(py_exe),
                "-m",
                "pip",
                "install",
                "--no-cache-dir",
                *pip_net_args,
                onnx_pkg,
                "audio-separator",
                "stable-ts",
                "funasr",
                "modelscope",
                "audioread",
                "truststore",
                "pypinyin",
                "pykakasi",
                *pypi_mirror_args,
            ],
            env=pip_env,
            stage="install_aligner_pkgs",
            start_pct=73,
            end_pct=94,
            summary_msg="正在安装 audio-separator、stable-ts、funasr 与系统证书支持",
        )

        # 环境自检：记录实际安装的 torch 版本与 CUDA 可用情况
        cuda_ready = False
        try:
            probe = subprocess.run(
                [
                    str(py_exe),
                    "-c",
                    "import torch; print(f'torch={torch.__version__}, cuda_available={torch.cuda.is_available()}')",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                creationflags=_subprocess_creation_flags() if sys.platform == "win32" else 0,
            )
            out_txt = probe.stdout.strip()
            if out_txt:
                _append_install_log(f"环境自检: {out_txt}")
                cuda_ready = "cuda_available=True" in out_txt
        except Exception:
            pass

        # 拷贝 worker.py 与 phonetic_aligner.py 模板并写入 manifest.json
        _update_install_state(stage="finalizing", progress=96, message="正在写入组件清单…")
        _sync_worker_scripts()

        manifest = {
            "version": ALIGNER_PLUGIN_VERSION,
            "variant": resolved_variant,
            "cuda_ready": cuda_ready,
            "whisper_model": req.whisper_model,
            "python_executable": str(py_exe),
            "installed_at": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        get_manifest_path().write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        _update_install_state(
            status="completed",
            variant=resolved_variant,
            stage="completed",
            progress=100,
            message=f"本地对齐组件 ({resolved_variant.upper()}) 安装完成，模型将在首次使用时按需自动下载。",
            error="",
        )
    except asyncio.CancelledError:
        _update_install_state(
            status="idle",
            stage="cancelled",
            progress=0,
            message="已取消安装",
            error="",
        )
        # 若未完整安装则清理残余文件，保证无锁无垃圾
        if not is_installed() and aligner_dir.exists():
            shutil.rmtree(aligner_dir, ignore_errors=True)
    except Exception as exc:
        logger.exception("对齐组件安装失败")
        _update_install_state(
            status="failed",
            stage="failed",
            progress=0,
            message="安装失败",
            error=str(exc),
        )


def start_install(req: AlignerInstallRequest, *, proxy_url: str = "") -> AlignerStatus:
    global _INSTALL_TASK, _CANCEL_REQUESTED
    if _INSTALL_STATE.status == "installing" and _INSTALL_TASK and not _INSTALL_TASK.done():
        raise RuntimeError("对齐组件正在安装中，请勿重复启动")

    hw = detect_hardware()
    resolved_variant = hw.recommended_variant if req.variant == "auto" else req.variant

    _CANCEL_REQUESTED = False
    _INSTALL_STATE.status = "installing"
    _INSTALL_STATE.variant = resolved_variant
    _INSTALL_STATE.stage = "preparing"
    _INSTALL_STATE.progress = 1
    _INSTALL_STATE.message = f"准备安装 {resolved_variant.upper()} 版对齐组件…"
    _INSTALL_STATE.logs = []
    _INSTALL_STATE.error = ""

    loop = asyncio.get_running_loop()
    _INSTALL_TASK = loop.create_task(_install_worker(req, resolved_variant, proxy_url))
    return get_status()


async def cancel_install() -> AlignerStatus:
    global _CANCEL_REQUESTED, _INSTALL_PROC
    if _INSTALL_STATE.status != "installing":
        return get_status()

    _CANCEL_REQUESTED = True
    _update_install_state(status="cancelling", message="正在取消安装并清理临时文件…")

    proc = _INSTALL_PROC
    if proc is not None and proc.returncode is None:
        try:
            proc.terminate()
        except Exception:
            pass

    if _INSTALL_TASK and not _INSTALL_TASK.done():
        _INSTALL_TASK.cancel()
        try:
            await _INSTALL_TASK
        except (asyncio.CancelledError, Exception):
            pass

    return get_status()


def uninstall(*, models_only: bool = False) -> AlignerStatus:
    """卸载插件或仅清理已下载模型缓存（要求无活跃安装或对齐任务）。"""
    if _INSTALL_STATE.status in ("installing", "cancelling"):
        raise RuntimeError("对齐组件正在安装中，请先取消或等待安装完成")
    if _ACTIVE_JOBS:
        raise RuntimeError("当前有正在执行的歌词对齐/识别任务，请等待完成后再卸载")

    aligner_dir = get_aligner_dir()
    models_dir = get_models_dir()

    if models_only:
        if models_dir.exists():
            shutil.rmtree(models_dir)
        models_dir.mkdir(parents=True, exist_ok=True)
        return get_status()

    if aligner_dir.exists():
        shutil.rmtree(aligner_dir)

    _INSTALL_STATE.status = "idle"
    _INSTALL_STATE.variant = ""
    _INSTALL_STATE.stage = ""
    _INSTALL_STATE.progress = 0
    _INSTALL_STATE.message = ""
    _INSTALL_STATE.logs = []
    _INSTALL_STATE.error = ""
    return get_status()


async def _invoke_progress_cb(
    cb: Optional[Callable[[str, int, str], Any]],
    stage: str,
    percent: int,
    message: str,
) -> None:
    if cb is None:
        return
    try:
        res = cb(stage, percent, message)
        if inspect.isawaitable(res):
            await res
    except Exception:
        pass


async def run_align_job(
    *,
    mode: str,
    audio_path: str,
    settings: AppSettings,
    reference_lrc: str = "",
    reference_source: str = "",
    language: str = "",
    skip_separation: bool = False,
    whisper_model: Optional[WhisperModelSize] = None,
    transcribe_engine: Optional[str] = None,
    separator_model: Optional[str] = None,
    align_engine: Optional[str] = None,
    bilingual_mode: str = "auto",
    on_progress: Optional[Callable[[str, int, str], Any]] = None,
) -> TaskLyricsAlignResult:
    """执行干声分离 + 读音序列对齐 / 纯声音切轴 / 云端打轴 / 本地语音识别。"""
    audio_file = Path(audio_path)
    if not audio_file.is_file():
        raise RuntimeError("原始音频文件不存在，无法执行歌词对齐。")

    chosen_align_engine = str(align_engine or settings.aligner_align_engine or "auto")

    pairs: list[dict[str, str]] = []
    if mode == "align":
        pairs = lyrics.extract_bilingual_pairs(reference_lrc, bilingual_mode=bilingual_mode)
        if not pairs:
            raise ValueError("请先提供或检索原曲歌词文本后再执行打轴。")

    # 云端打轴路径：若本机已装对齐组件且未跳过分离，先用本地分离干声压成轻量 MP3 再上传
    if mode == "align" and chosen_align_engine == "cloud_asr":
        job_id = uuid.uuid4().hex[:10]
        work_dir = get_temp_dir() / f"cloud_align_{job_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            cloud_input_path = audio_file
            already_compressed = False
            if is_installed() and not skip_separation:
                vocal_mp3 = work_dir / "vocal_cloud.mp3"
                await _run_local_separate_only(
                    audio_file=audio_file,
                    vocal_export_path=vocal_mp3,
                    settings=settings,
                    separator_model=separator_model,
                    on_progress=on_progress,
                )
                if vocal_mp3.is_file():
                    cloud_input_path = vocal_mp3
                    already_compressed = True
            return await cloud_asr.run_cloud_alignment(
                audio_path=cloud_input_path,
                settings=settings,
                pairs=pairs,
                reference_source=reference_source,
                language=language,
                work_dir=work_dir,
                vocal_already_compressed=already_compressed,
                on_progress=on_progress,
            )
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    if not is_installed():
        raise RuntimeError("尚未安装本地对齐组件，请先在「设置 → 本地对齐组件」中一键安装。")

    py_exe = get_runtime_python()
    if py_exe is None:
        raise RuntimeError("本地对齐组件的 Python 运行时缺失，请重新安装组件。")

    # 始终将最新 worker.py 与 phonetic_aligner.py 同步至插件目录以便兼容补丁与打包态运行
    worker_py = _sync_worker_scripts()
    if not worker_py.is_file():
        raise RuntimeError("缺少 aligner worker.py 执行脚本。")

    manifest = _read_manifest()
    device = "cuda" if manifest.get("variant") == "cuda" else "cpu"
    chosen_model = str(whisper_model or settings.aligner_whisper_model or manifest.get("whisper_model") or "small")
    chosen_separator = str(separator_model or settings.aligner_separator_model or DEFAULT_SEPARATOR_MODEL)
    chosen_engine = str(transcribe_engine or settings.aligner_transcribe_engine or "sensevoice")

    job_id = uuid.uuid4().hex[:10]
    work_dir = get_temp_dir() / f"align_{job_id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    job_json_path = work_dir / "job.json"
    output_json_path = work_dir / "output.json"

    models_dir = get_models_dir()
    models_dir.mkdir(parents=True, exist_ok=True)

    synced_phonetic = get_aligner_dir() / "phonetic_aligner.py"
    phonetic_dir = str(get_aligner_dir()) if synced_phonetic.is_file() else str(Path(__file__).resolve().parent)

    job_payload = {
        "mode": mode,
        "audio_path": str(audio_file),
        "output_json_path": str(output_json_path),
        "models_dir": str(models_dir),
        "work_dir": str(work_dir),
        "device": device,
        "whisper_model": chosen_model,
        "separator_model": chosen_separator,
        "transcribe_engine": chosen_engine,
        "align_engine": chosen_align_engine,
        "phonetic_module_dir": phonetic_dir,
        "skip_separation": bool(skip_separation),
        "language": language.strip(),
        "include_translation": bool(settings.lyrics_with_translation),
        "pairs": pairs,
    }
    job_json_path.write_text(
        json.dumps(job_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    sub_env = os.environ.copy()
    sub_env["PYTHONIOENCODING"] = "utf-8"
    sub_env["PYTHONUTF8"] = "1"
    sub_env["TQDM_DISABLE"] = "1"
    sub_env["HF_HOME"] = str(models_dir / "huggingface")
    sub_env["HUGGINGFACE_HUB_CACHE"] = str(models_dir / "huggingface" / "hub")
    sub_env["TORCH_HOME"] = str(models_dir / "torch")
    sub_env["XDG_CACHE_HOME"] = str(models_dir / "cache")
    sub_env["MODELSCOPE_CACHE"] = str(models_dir / "modelscope")

    if settings.aligner_use_mirror:
        sub_env["HF_ENDPOINT"] = "https://hf-mirror.com"
    if settings.proxy_url.strip():
        sub_env["HTTP_PROXY"] = settings.proxy_url.strip()
        sub_env["HTTPS_PROXY"] = settings.proxy_url.strip()

    # 将应用已定位的 ffmpeg 所在目录前置注入 PATH，避免 audio-separator / whisper 找不到 ffmpeg
    try:
        ffmpeg_bin = downloader.resolve_binary("ffmpeg")
        ffmpeg_dir = str(ffmpeg_bin.parent)
        sub_env["PATH"] = f"{ffmpeg_dir}{os.pathsep}{sub_env.get('PATH', '')}"
    except Exception:
        pass

    _ACTIVE_JOBS.add(job_id)
    last_error_line = ""
    try:
        kwargs: dict[str, Any] = {
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
            "env": sub_env,
            "limit": 4 * 1024 * 1024,
        }
        flags = _subprocess_creation_flags()
        if flags:
            kwargs["creationflags"] = flags

        proc = await asyncio.create_subprocess_exec(
            str(py_exe),
            str(worker_py),
            "--job",
            str(job_json_path),
            **kwargs,
        )
        assert proc.stdout is not None
        while True:
            try:
                raw = await proc.stdout.readline()
            except ValueError:
                # 防御极端超长无换行输出
                raw = await proc.stdout.read(65536)
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                if isinstance(evt, dict) and evt.get("type") == "progress":
                    await _invoke_progress_cb(
                        on_progress,
                        str(evt.get("stage") or ""),
                        int(evt.get("percent") or 0),
                        str(evt.get("message") or ""),
                    )
                    continue
            except Exception:
                pass
            last_error_line = line

        rc = await proc.wait()
        if not output_json_path.is_file():
            raise RuntimeError(
                f"对齐子进程异常退出 (code={rc})：{last_error_line or '未生成输出文件'}"
            )

        out_data = json.loads(output_json_path.read_text(encoding="utf-8"))
        if not out_data.get("ok"):
            raise RuntimeError(str(out_data.get("error") or "对齐子进程返回错误"))

        engine_used = str(out_data.get("engine_used") or "")
        ref_clean = reference_source.strip()
        if mode == "timestamps_only":
            source_label = "纯声音时间轴骨架（待手动填词）"
        elif mode == "transcribe":
            if chosen_engine == "sensevoice":
                source_label = "本地语音识别（SenseVoice 中文专项）"
            else:
                source_label = f"本地语音识别（Whisper {chosen_model}）"
        else:
            engine_tag = "读音序列打轴" if engine_used.startswith("phonetic_") else "本地强制对齐"
            source_label = f"{ref_clean} · {engine_tag}" if ref_clean else engine_tag

        raw_meta = out_data.get("line_meta") or []
        line_meta = [
            LineAlignmentMeta.model_validate(item)
            for item in raw_meta
            if isinstance(item, dict)
        ]

        res_mode = (
            "timestamps_only"
            if mode == "timestamps_only"
            else ("transcribe" if mode == "transcribe" else "align")
        )
        return TaskLyricsAlignResult(
            lrc_text=str(out_data.get("lrc_text") or ""),
            source_label=source_label,
            mode=res_mode,
            aligned_lines=int(out_data.get("aligned_lines") or 0),
            has_translation=bool(out_data.get("has_translation", False)),
            detected_language=str(out_data.get("detected_language") or ""),
            elapsed_sec=float(out_data.get("elapsed_sec") or 0.0),
            engine_used=engine_used,
            line_meta=line_meta,
        )
    finally:
        _ACTIVE_JOBS.discard(job_id)
        shutil.rmtree(work_dir, ignore_errors=True)


async def _run_local_separate_only(
    *,
    audio_file: Path,
    vocal_export_path: Path,
    settings: AppSettings,
    separator_model: Optional[str] = None,
    on_progress: Optional[Callable[[str, int, str], Any]] = None,
) -> None:
    """在本地隔离环境中仅执行干声分离并压成轻量 MP3（供云端打轴前置降噪）。"""
    py_exe = get_runtime_python()
    if py_exe is None:
        return
    worker_py = _sync_worker_scripts()
    if not worker_py.is_file():
        return

    manifest = _read_manifest()
    device = "cuda" if manifest.get("variant") == "cuda" else "cpu"
    chosen_separator = str(separator_model or settings.aligner_separator_model or DEFAULT_SEPARATOR_MODEL)

    work_dir = vocal_export_path.parent / "sep_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    job_json = work_dir / "job.json"
    out_json = work_dir / "output.json"
    models_dir = get_models_dir()
    models_dir.mkdir(parents=True, exist_ok=True)

    job_json.write_text(
        json.dumps(
            {
                "mode": "separate_only",
                "audio_path": str(audio_file),
                "vocal_export_path": str(vocal_export_path),
                "output_json_path": str(out_json),
                "models_dir": str(models_dir),
                "work_dir": str(work_dir),
                "device": device,
                "separator_model": chosen_separator,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    sub_env = os.environ.copy()
    sub_env["PYTHONIOENCODING"] = "utf-8"
    sub_env["PYTHONUTF8"] = "1"
    sub_env["TQDM_DISABLE"] = "1"
    sub_env["HF_HOME"] = str(models_dir / "huggingface")
    sub_env["HUGGINGFACE_HUB_CACHE"] = str(models_dir / "huggingface" / "hub")
    if settings.aligner_use_mirror:
        sub_env["HF_ENDPOINT"] = "https://hf-mirror.com"
    try:
        ffmpeg_bin = downloader.resolve_binary("ffmpeg")
        sub_env["PATH"] = f"{ffmpeg_bin.parent}{os.pathsep}{sub_env.get('PATH', '')}"
    except Exception:
        pass

    kwargs: dict[str, Any] = {
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
        "env": sub_env,
        "limit": 4 * 1024 * 1024,
    }
    flags = _subprocess_creation_flags()
    if flags:
        kwargs["creationflags"] = flags

    proc = await asyncio.create_subprocess_exec(
        str(py_exe), str(worker_py), "--job", str(job_json), **kwargs
    )
    assert proc.stdout is not None
    while True:
        try:
            raw = await proc.stdout.readline()
        except ValueError:
            raw = await proc.stdout.read(65536)
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").strip()
        try:
            evt = json.loads(line)
            if isinstance(evt, dict) and evt.get("type") == "progress":
                pct = min(45, int(evt.get("percent") or 0))
                await _invoke_progress_cb(
                    on_progress,
                    str(evt.get("stage") or "separating"),
                    pct,
                    str(evt.get("message") or ""),
                )
        except Exception:
            pass
    await proc.wait()
