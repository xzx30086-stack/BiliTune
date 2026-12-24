from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from app.config import get_data_dir
from app.models import UpRule


def _rules_file() -> Path:
    return get_data_dir() / "up_rules.json"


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
    rules = [r for r in list_up_rules() if r.uploader_mid != rule.uploader_mid]
    rules.append(rule)
    _rules_file().write_text(
        json.dumps([r.model_dump() for r in rules], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return rule


def delete_up_rule(uploader_mid: int) -> bool:
    before = list_up_rules()
    after = [r for r in before if r.uploader_mid != uploader_mid]
    if len(after) == len(before):
        return False
    _rules_file().write_text(
        json.dumps([r.model_dump() for r in after], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return True
