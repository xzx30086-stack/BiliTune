from __future__ import annotations

import json
import os
from pathlib import Path
from app.models import AppSettings


def get_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def get_data_dir() -> Path:
    env_dir = os.environ.get("BILITUNE_DATA_DIR")
    if env_dir:
        p = Path(env_dir)
    else:
        p = get_project_root() / ".bilitune_data"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_temp_dir() -> Path:
    p = get_data_dir() / "temp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_plugins_dir() -> Path:
    p = get_data_dir() / "plugins"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_aligner_dir() -> Path:
    # 不强制创建，便于通过目录是否存在判断尚未安装或已彻底卸载
    return get_plugins_dir() / "aligner"


def get_user_bin_dir() -> Path:
    p = get_data_dir() / "bin"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_bundled_bin_dir() -> Path:
    env_bin = os.environ.get("BILITUNE_BUNDLED_BIN_DIR")
    if env_bin:
        return Path(env_bin)
    return get_project_root() / "resources" / "bin"


def get_default_output_dir() -> Path:
    p = get_project_root() / "output"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_settings_path() -> Path:
    return get_data_dir() / "settings.json"


def sync_ingest_mode_flags(settings: AppSettings) -> AppSettings:
    if settings.ingest_dedupe_mode == "fav_move":
        settings.dedupe_skip_ingested = False
        settings.fav_move_enabled = True
    else:
        settings.ingest_dedupe_mode = "local_record"
        settings.dedupe_skip_ingested = True
        settings.fav_move_enabled = False
    return settings


def load_settings() -> AppSettings:
    path = get_settings_path()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            settings = AppSettings.model_validate(raw)
            if isinstance(raw, dict) and "ingest_dedupe_mode" not in raw and raw.get("fav_move_enabled"):
                settings.ingest_dedupe_mode = "fav_move"
        except Exception:
            settings = AppSettings()
    else:
        settings = AppSettings()

    sync_ingest_mode_flags(settings)
    if not settings.output_dir.strip():
        settings.output_dir = str(get_default_output_dir())
    return settings


def save_settings(settings: AppSettings) -> AppSettings:
    sync_ingest_mode_flags(settings)
    if not settings.output_dir.strip():
        settings.output_dir = str(get_default_output_dir())
    path = get_settings_path()
    path.write_text(
        json.dumps(settings.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return settings
