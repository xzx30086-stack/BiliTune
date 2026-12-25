from __future__ import annotations

import datetime
import json
import threading
import uuid
from pathlib import Path
from typing import Optional

from app.config import atomic_write_text, get_data_dir
from app.models import GlobalRule, UpRule, UpRuleTrackType

_LOCK = threading.Lock()


def _rules_file() -> Path:
    return get_data_dir() / "up_rules.json"


def _global_rules_file() -> Path:
    return get_data_dir() / "global_rules.json"


def list_up_rules() -> list[UpRule]:
    path = _rules_file()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [UpRule.model_validate(item) for item in raw]
    except Exception:
        return []


def get_up_rule(uploader_mid: int) -> Optional[UpRule]:
    if not uploader_mid:
        return None
    for rule in list_up_rules():
        if rule.uploader_mid == uploader_mid:
            return rule
    return None


def upsert_up_rule(rule: UpRule) -> UpRule:
    with _LOCK:
        rules = [r for r in list_up_rules() if r.uploader_mid != rule.uploader_mid]
        rules.append(rule)
        atomic_write_text(
            _rules_file(),
            json.dumps([r.model_dump() for r in rules], ensure_ascii=False, indent=2),
        )
    return rule


def append_up_rule_note(
    uploader_mid: int,
    uploader_name: str,
    note: str,
    *,
    default_track_type: UpRuleTrackType = "auto",
    example_video_title: str = "",
) -> UpRule:
    """为指定 UP 主追加一条纠偏记忆（已有规律时去重拼接，不覆盖历史记录）。"""
    clean_note = note.strip()
    existing = get_up_rule(uploader_mid)
    if existing is not None:
        existing_lines = [ln.strip() for ln in existing.rule_note.splitlines() if ln.strip()]
        if clean_note and clean_note not in existing_lines:
            existing_lines.append(clean_note)
        merged_note = "\n".join(existing_lines)
        updated = UpRule(
            uploader_mid=uploader_mid,
            uploader_name=uploader_name or existing.uploader_name,
            default_track_type=(
                default_track_type if default_track_type != "auto" else existing.default_track_type
            ),
            rule_note=merged_note,
            example_video_title=example_video_title or existing.example_video_title,
            example_output_summary=existing.example_output_summary,
        )
        return upsert_up_rule(updated)

    created = UpRule(
        uploader_mid=uploader_mid,
        uploader_name=uploader_name,
        default_track_type=default_track_type,
        rule_note=clean_note,
        example_video_title=example_video_title,
        example_output_summary="",
    )
    return upsert_up_rule(created)


def delete_up_rule(uploader_mid: int) -> bool:
    with _LOCK:
        before = list_up_rules()
        after = [r for r in before if r.uploader_mid != uploader_mid]
        if len(after) == len(before):
            return False
        atomic_write_text(
            _rules_file(),
            json.dumps([r.model_dump() for r in after], ensure_ascii=False, indent=2),
        )
    return True


# ==================== 全局识别规则记忆 ====================


def list_global_rules() -> list[GlobalRule]:
    path = _global_rules_file()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [GlobalRule.model_validate(item) for item in raw]
    except Exception:
        return []


def add_global_rule(rule_note: str, *, field_hint: str = "") -> GlobalRule:
    clean = rule_note.strip()
    if not clean:
        raise ValueError("全局规则内容不能为空")
    with _LOCK:
        rules = list_global_rules()
        # 避免重复写入完全相同的规则
        for r in rules:
            if r.rule_note.strip() == clean:
                return r
        new_rule = GlobalRule(
            id=uuid.uuid4().hex[:10],
            rule_note=clean,
            field_hint=field_hint.strip(),
            created_at=datetime.datetime.now().isoformat(timespec="seconds"),
        )
        rules.insert(0, new_rule)
        atomic_write_text(
            _global_rules_file(),
            json.dumps([r.model_dump() for r in rules], ensure_ascii=False, indent=2),
        )
    return new_rule


def delete_global_rule(rule_id: str) -> bool:
    with _LOCK:
        before = list_global_rules()
        after = [r for r in before if r.id != rule_id]
        if len(after) == len(before):
            return False
        atomic_write_text(
            _global_rules_file(),
            json.dumps([r.model_dump() for r in after], ensure_ascii=False, indent=2),
        )
    return True
