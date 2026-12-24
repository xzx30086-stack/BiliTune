"""已入库曲目记录（按 BV号 + 分P 去重）。"""
from __future__ import annotations

import datetime
import json
import threading
from pathlib import Path

from app.config import get_data_dir
from app.models import IngestRecord

_LOCK = threading.Lock()


def _registry_file() -> Path:
    return get_data_dir() / "ingested.json"


def make_key(bvid: str, page: int = 1) -> str:
    return f"{bvid.strip()}:p{max(1, int(page or 1))}"


def _load_raw() -> dict[str, dict]:
    path = _registry_file()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_raw(data: dict[str, dict]) -> None:
    path = _registry_file()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def get_record(bvid: str, page: int = 1) -> IngestRecord | None:
    item = _load_raw().get(make_key(bvid, page))
    if not item:
        return None
    try:
        return IngestRecord.model_validate(item)
    except Exception:
        return None


def is_ingested(bvid: str, page: int = 1) -> bool:
    return get_record(bvid, page) is not None


def mark_ingested(bvid: str, page: int, *, title: str, artist: str, output_path: str) -> IngestRecord:
    record = IngestRecord(
        key=make_key(bvid, page),
        bvid=bvid.strip(),
        page=max(1, int(page or 1)),
        title=title,
        artist=artist,
        output_path=output_path,
        ingested_at=datetime.datetime.now().isoformat(timespec="seconds"),
    )
    with _LOCK:
        data = _load_raw()
        data[record.key] = record.model_dump()
        _save_raw(data)
    return record


def list_records() -> list[IngestRecord]:
    records: list[IngestRecord] = []
    for item in _load_raw().values():
        try:
            records.append(IngestRecord.model_validate(item))
        except Exception:
            continue
    records.sort(key=lambda r: r.ingested_at, reverse=True)
    return records


def delete_record(key: str) -> bool:
    with _LOCK:
        data = _load_raw()
        if key not in data:
            return False
        data.pop(key)
        _save_raw(data)
    return True
