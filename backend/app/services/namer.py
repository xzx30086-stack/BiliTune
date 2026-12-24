from __future__ import annotations

import re
from pathlib import Path

from app.models import DirStructureOption, compose_final_artist, compose_final_title

DEFAULT_FILENAME_TEMPLATE = "{title} - {artist}"

_CHAR_REPLACEMENTS: dict[str, str] = {
    "/": "／",
    ":": "：",
    "?": "？",
    '"': "'",
    "*": "_",
    "|": "_",
    "<": "_",
    ">": "_",
    "\\": "_",
}

_PLACEHOLDER_RE = re.compile(
    r"\{(title|artist|original_title|version|arranger|original_artist|bvid|uploader)\}"
)

_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename_component(text: str) -> str:
    """
    Sanitize a single path/filename component across Windows, macOS, and Linux:
      - Replace illegal filename characters (\\ / : * ? " < > |) with full-width or '_'
      - Strip ASCII control characters (0x00-0x1f, 0x7f)
      - Strip leading/trailing whitespace and trailing dots '.' (prevents Windows truncation bug)
    """
    if not text:
        return ""

    out_chars: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in ("\r", "\n", "\t"):
            out_chars.append(" ")
        elif code < 32 or code == 127:
            continue
        elif ch in _CHAR_REPLACEMENTS:
            out_chars.append(_CHAR_REPLACEMENTS[ch])
        else:
            out_chars.append(ch)

    cleaned = "".join(out_chars)
    cleaned = cleaned.strip().rstrip(". ").lstrip()

    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    return cleaned


def render_filename_stem(
    template: str,
    *,
    title: str,
    artist: str,
    original_title: str = "",
    version: str = "",
    arranger: str = "",
    original_artist: str = "",
    bvid: str = "",
    uploader: str = "",
    regex_pattern: str = "",
    regex_replacement: str = "",
    regex_rules: list[tuple[str, str]] | None = None,
) -> str:
    """
    Render the output filename stem (without extension) from a template and optional regex rules.
    Default template `{title} - {artist}` expands to `原曲名（版本） - 改编者; 原作者`
    (or `原曲名 - 改编者; 原作者` when version is empty; or `原曲名 - 艺术家` for original songs).
    """
    effective_template = template.strip() or DEFAULT_FILENAME_TEMPLATE

    effective_title = title.strip()
    if not effective_title and original_title.strip():
        effective_title = compose_final_title(original_title, version)

    effective_artist = artist.strip()
    if not effective_artist and (arranger.strip() or original_artist.strip()):
        effective_artist = compose_final_artist(
            [arranger] if arranger.strip() else [],
            [original_artist] if original_artist.strip() else [],
        )

    clean_ver = version.strip().strip("()（）【】[]") if version.strip() else ""

    mapping: dict[str, str] = {
        "title": effective_title,
        "artist": effective_artist,
        "original_title": original_title.strip() or effective_title,
        "version": clean_ver,
        "arranger": arranger.strip(),
        "original_artist": original_artist.strip(),
        "bvid": bvid.strip(),
        "uploader": uploader.strip(),
    }

    stem = _PLACEHOLDER_RE.sub(lambda m: mapping[m.group(1)], effective_template)

    if regex_rules:
        for pat, repl in regex_rules:
            if not pat or not pat.strip():
                continue
            try:
                compiled = re.compile(pat)
            except re.error as exc:
                raise ValueError(f"文件名正则规则语法错误: {exc}") from exc
            stem = compiled.sub(repl or "", stem)

    if regex_pattern.strip():
        try:
            compiled = re.compile(regex_pattern)
        except re.error as exc:
            raise ValueError(f"自定义文件名正则表达式语法错误: {exc}") from exc
        stem = compiled.sub(regex_replacement, stem)

    sanitized = sanitize_filename_component(stem)
    if not sanitized:
        sanitized = sanitize_filename_component(bvid) or "untitled"
    return sanitized


def resolve_output_path(
    base_output_dir: str | Path,
    stem: str,
    ext: str,
    *,
    dir_structure: DirStructureOption = "flat",
    primary_artist: str = "",
    uploader: str = "",
    bvid: str = "",
) -> Path:
    """
    Determine final non-colliding output file path according to directory structure option.
    Collision fallback order:
      1. `<stem>.<ext>`
      2. `<stem> [<bvid>].<ext>` (if bvid is provided)
      3. `<stem> [<bvid>] (2).<ext>`, `(3)` ... (or `<stem> (2).<ext>` if bvid is empty)
    Never silently overwrites an existing audio file.
    """
    base_dir = Path(base_output_dir)

    if dir_structure == "by_artist":
        sub_name = (
            sanitize_filename_component(primary_artist)
            or sanitize_filename_component(uploader)
            or "未知艺术家"
        )
        target_dir = base_dir / sub_name
    elif dir_structure == "by_uploader":
        sub_name = (
            sanitize_filename_component(uploader)
            or sanitize_filename_component(primary_artist)
            or "未知UP主"
        )
        target_dir = base_dir / sub_name
    elif dir_structure == "flat":
        target_dir = base_dir
    else:
        raise ValueError(f"不支持的目录结构选项: {dir_structure}")

    target_dir.mkdir(parents=True, exist_ok=True)

    safe_bvid = sanitize_filename_component(bvid.strip())
    safe_stem = sanitize_filename_component(stem) or safe_bvid or "untitled"
    clean_ext = ext.strip().lstrip(".")
    suffix = f".{clean_ext}" if clean_ext else ""

    candidate = target_dir / f"{safe_stem}{suffix}"
    if not candidate.exists():
        return candidate

    base_for_numbering = safe_stem
    if safe_bvid:
        bvid_tag = f"[{safe_bvid}]"
        if not safe_stem.endswith(bvid_tag):
            base_for_numbering = f"{safe_stem} {bvid_tag}"
            bvid_candidate = target_dir / f"{base_for_numbering}{suffix}"
            if not bvid_candidate.exists():
                return bvid_candidate

    counter = 2
    while True:
        numbered_candidate = target_dir / f"{base_for_numbering} ({counter}){suffix}"
        if not numbered_candidate.exists():
            return numbered_candidate
        counter += 1
