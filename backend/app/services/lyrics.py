"""M3 轻量歌词体系：B站 CC/AI 字幕、网易云/QQ音乐/LRCLIB 原曲双语歌词检索与时间戳归一化合并。"""
from __future__ import annotations

import base64
import html
import logging
import re
import urllib.parse
from typing import Any, Optional

import httpx

from app.models import (
    AppSettings,
    BiliSubtitleTrack,
    LyricsCandidate,
    TrackType,
    VideoContext,
)
from app.services import bilibili

logger = logging.getLogger(__name__)

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_LRC_META_RE = re.compile(r"^\[(ti|ar|al|by|offset|re|ve|length):", re.IGNORECASE)


def format_lrc_timestamp(ms: int) -> str:
    """将毫秒时间戳格式化为标准两位小数 LRC 标签 `[mm:ss.xx]`（钳位 >= 0）。"""
    total_cs = max(0, int(round(ms / 10.0)))
    minutes = total_cs // 6000
    seconds = (total_cs % 6000) // 100
    centis = total_cs % 100
    return f"[{minutes:02d}:{seconds:02d}.{centis:02d}]"


def _parse_time_tag_ms(minutes_str: str, seconds_str: str, frac_str: Optional[str]) -> int:
    minutes = int(minutes_str)
    seconds = int(seconds_str)
    ms_part = 0
    if frac_str:
        if len(frac_str) == 1:
            ms_part = int(frac_str) * 100
        elif len(frac_str) == 2:
            ms_part = int(frac_str) * 10
        else:
            ms_part = int(frac_str[:3])
    return max(0, minutes * 60000 + seconds * 1000 + ms_part)


def parse_lrc_lines(lrc_text: str) -> list[tuple[int, str]]:
    """
    解析 LRC 歌词文本为按毫秒升序排列的 `(timestamp_ms, text)` 列表。
    支持单行多时间戳展开 `[00:12.34][01:20.00]副歌`，自动跳过 `[ti:]` 等元信息行。
    """
    if not lrc_text:
        return []

    parsed: list[tuple[int, str]] = []
    for raw_line in lrc_text.splitlines():
        line = raw_line.strip()
        if not line or _LRC_META_RE.match(line):
            continue
        matches = list(_LRC_TIME_RE.finditer(line))
        if not matches:
            continue
        content = _LRC_TIME_RE.sub("", line).strip()
        if not content:
            continue
        for m in matches:
            ts_ms = _parse_time_tag_ms(m.group(1), m.group(2), m.group(3))
            parsed.append((ts_ms, content))

    parsed.sort(key=lambda pair: pair[0])
    return parsed


def _norm_compare_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def merge_bilingual_lrc(
    orig_lrc: str,
    trans_lrc: str = "",
    *,
    include_translation: bool = True,
    tolerance_ms: int = 50,
) -> tuple[str, bool]:
    """
    将原文 LRC 与翻译 LRC 按 `±tolerance_ms` 容差匹配并归一化时间戳。
    匹配成功时输出完全一致的 `[mm:ss.xx]` 紧邻双行（上行原文、下行中文翻译），原生适配 Salt Player。
    返回 `(merged_lrc, has_translation)`。
    """
    orig_lines = parse_lrc_lines(orig_lrc)
    if not orig_lines:
        return "", False

    trans_lines_raw = parse_lrc_lines(trans_lrc) if (include_translation and trans_lrc) else []
    trans_lines = [
        (ms, txt)
        for ms, txt in trans_lines_raw
        if txt.strip() and txt.strip() not in ("//", "／", "-")
    ]

    if not trans_lines:
        out = [f"{format_lrc_timestamp(ms)}{txt}" for ms, txt in orig_lines]
        return "\n".join(out), False

    used_trans: set[int] = set()
    out_lines: list[str] = []
    has_translation = False

    for o_ms, o_txt in orig_lines:
        ts_str = format_lrc_timestamp(o_ms)
        out_lines.append(f"{ts_str}{o_txt}")

        best_idx = -1
        best_diff = tolerance_ms + 1
        for idx, (t_ms, _) in enumerate(trans_lines):
            if idx in used_trans:
                continue
            diff = abs(t_ms - o_ms)
            if diff <= tolerance_ms and diff < best_diff:
                best_diff = diff
                best_idx = idx
            if t_ms - o_ms > tolerance_ms:
                break

        if best_idx != -1:
            used_trans.add(best_idx)
            t_txt = trans_lines[best_idx][1]
            if _norm_compare_text(t_txt) != _norm_compare_text(o_txt):
                out_lines.append(f"{ts_str}{t_txt}")
                has_translation = True

    return "\n".join(out_lines), has_translation


def bili_subtitle_body_to_lrc(
    body: list[dict[str, Any]],
    trans_body: Optional[list[dict[str, Any]]] = None,
    *,
    include_translation: bool = True,
    tolerance_ms: int = 250,
) -> tuple[str, bool]:
    """将 B站 字幕 JSON 的 `body` 列表转为标准 LRC，支持双语人工字幕合并。"""
    orig_lines: list[tuple[int, str]] = []
    for item in body or []:
        if not isinstance(item, dict):
            continue
        content = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if not content:
            continue
        try:
            start_ms = max(0, int(round(float(item.get("from") or 0.0) * 1000.0)))
        except (ValueError, TypeError):
            start_ms = 0
        orig_lines.append((start_ms, content))

    if not orig_lines:
        return "", False

    orig_lines.sort(key=lambda pair: pair[0])
    orig_lrc = "\n".join(f"{format_lrc_timestamp(ms)}{txt}" for ms, txt in orig_lines)

    if not include_translation or not trans_body:
        return orig_lrc, False

    trans_lines: list[tuple[int, str]] = []
    for item in trans_body:
        if not isinstance(item, dict):
            continue
        content = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        if not content:
            continue
        try:
            start_ms = max(0, int(round(float(item.get("from") or 0.0) * 1000.0)))
        except (ValueError, TypeError):
            start_ms = 0
        trans_lines.append((start_ms, content))

    if not trans_lines:
        return orig_lrc, False

    trans_lines.sort(key=lambda pair: pair[0])
    trans_lrc = "\n".join(f"{format_lrc_timestamp(ms)}{txt}" for ms, txt in trans_lines)
    return merge_bilingual_lrc(
        orig_lrc,
        trans_lrc,
        include_translation=True,
        tolerance_ms=tolerance_ms,
    )


def shift_lrc_timestamps(lrc_text: str, offset_ms: int) -> str:
    """对 LRC 文本中的所有时间标签整体平移 `offset_ms` 毫秒（最小钳位 0）。"""
    if not lrc_text or offset_ms == 0:
        return lrc_text

    def _repl(match: re.Match[str]) -> str:
        cur_ms = _parse_time_tag_ms(match.group(1), match.group(2), match.group(3))
        return format_lrc_timestamp(max(0, cur_ms + offset_ms))

    return "\n".join(_LRC_TIME_RE.sub(_repl, line) for line in lrc_text.splitlines())


def _is_decorative_lyric_text(text: str) -> bool:
    stripped = (text or "").strip()
    return not stripped or stripped in ("//", "／", "-", "—", "——", "~")


_INLINE_BILINGUAL_SEP_RE = re.compile(r"\s*(?:｜|\s\|\s|\s/\s)\s*")


def _split_inline_bilingual(line: str) -> Optional[tuple[str, str]]:
    """尝试将 `原文 ｜ 译文` 或 `原文 | 译文` 拆分为 `(orig, trans)`。"""
    parts = _INLINE_BILINGUAL_SEP_RE.split(line.strip(), maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip(), parts[1].strip()
    return None


def _looks_like_foreign_line(text: str) -> bool:
    """判断该行是否以非中文（日文假名/韩文/拉丁字母）为主，用于自动探测交替双语粘贴。"""
    has_kana_or_hangul = bool(re.search(r"[\u3040-\u30ff\uac00-\ud7af]", text))
    if has_kana_or_hangul:
        return True
    latin_cnt = len(re.findall(r"[A-Za-z]", text))
    cjk_cnt = len(re.findall(r"[\u4e00-\u9fff]", text))
    return latin_cnt >= 3 and latin_cnt > cjk_cnt * 2


def _looks_like_chinese_line(text: str) -> bool:
    cjk_cnt = len(re.findall(r"[\u4e00-\u9fff]", text))
    has_kana = bool(re.search(r"[\u3040-\u30ff]", text))
    return cjk_cnt >= 2 and not has_kana


def extract_bilingual_pairs(
    lrc_text: str,
    *,
    tolerance_ms: int = 50,
    bilingual_mode: str = "auto",
) -> list[dict[str, str]]:
    """
    从双语/单语 LRC 或无时间戳纯文本中提取 `{"orig": ..., "trans": ...}` 行对。
    支持 `bilingual_mode`：
    - `auto`: 自动识别（LRC 按同时间戳紧邻双行；纯文本优先检测 `原文 ｜ 译文`，再检测外语/中文交替双行）
    - `inline`: 按同行分隔符（`｜` / ` | ` / ` / `）拆分为原文与译文
    - `alternating`: 强制按「原文一行、译文紧跟下一行」交替合并
    - `none`: 单语模式，每行均作为独立原文行
    """
    raw = (lrc_text or "").strip()
    if not raw:
        return []

    mode = (bilingual_mode or "auto").strip().lower()
    parsed = parse_lrc_lines(raw)
    if parsed:
        filtered = [(ms, txt) for ms, txt in parsed if not _is_decorative_lyric_text(txt)]
        if mode == "none":
            return [{"orig": txt.strip(), "trans": ""} for _, txt in filtered]
        if mode == "inline":
            out_inline: list[dict[str, str]] = []
            for _, txt in filtered:
                sp = _split_inline_bilingual(txt)
                if sp:
                    out_inline.append({"orig": sp[0], "trans": sp[1]})
                else:
                    out_inline.append({"orig": txt.strip(), "trans": ""})
            return out_inline

        pairs: list[dict[str, str]] = []
        idx = 0
        total = len(filtered)
        while idx < total:
            cur_ms, cur_txt = filtered[idx]
            trans_txt = ""
            if idx + 1 < total:
                next_ms, next_txt = filtered[idx + 1]
                if (
                    abs(next_ms - cur_ms) <= tolerance_ms
                    and _norm_compare_text(next_txt) != _norm_compare_text(cur_txt)
                ):
                    trans_txt = next_txt
                    idx += 2
                else:
                    idx += 1
            else:
                idx += 1
            if not trans_txt and mode == "auto":
                sp = _split_inline_bilingual(cur_txt)
                if sp:
                    cur_txt, trans_txt = sp
            pairs.append({"orig": cur_txt.strip(), "trans": trans_txt.strip()})
        return pairs

    # 纯文本解析
    plain_lines: list[str] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or _LRC_META_RE.match(line):
            continue
        cleaned = _LRC_TIME_RE.sub("", line).strip()
        if _is_decorative_lyric_text(cleaned):
            continue
        plain_lines.append(cleaned)

    if not plain_lines:
        return []

    if mode == "none":
        return [{"orig": ln, "trans": ""} for ln in plain_lines]

    # 判断是否使用同行分隔模式
    inline_hits = sum(1 for ln in plain_lines if _split_inline_bilingual(ln) is not None)
    if mode == "inline" or (mode == "auto" and inline_hits >= max(1, int(len(plain_lines) * 0.4))):
        res_inline: list[dict[str, str]] = []
        for ln in plain_lines:
            sp = _split_inline_bilingual(ln)
            if sp:
                res_inline.append({"orig": sp[0], "trans": sp[1]})
            else:
                res_inline.append({"orig": ln, "trans": ""})
        return res_inline

    # 判断是否使用交替双行模式
    use_alternating = mode == "alternating"
    if mode == "auto" and len(plain_lines) >= 4 and len(plain_lines) % 2 == 0:
        alt_pairs_matched = 0
        total_pairs = len(plain_lines) // 2
        for i in range(0, len(plain_lines), 2):
            if _looks_like_foreign_line(plain_lines[i]) and _looks_like_chinese_line(plain_lines[i + 1]):
                alt_pairs_matched += 1
        if alt_pairs_matched >= max(2, int(total_pairs * 0.5)):
            use_alternating = True

    if use_alternating:
        alt_res: list[dict[str, str]] = []
        for i in range(0, len(plain_lines), 2):
            orig_ln = plain_lines[i]
            trans_ln = plain_lines[i + 1] if i + 1 < len(plain_lines) else ""
            alt_res.append({"orig": orig_ln, "trans": trans_ln})
        return alt_res

    return [{"orig": ln, "trans": ""} for ln in plain_lines]


def _interpolate_missing_timestamps(timestamps_ms: list[Optional[int]]) -> list[int]:
    """对缺失的时间戳 (`None`) 进行前后线性插值，并钳位保障结果严格非递减。"""
    n = len(timestamps_ms)
    if n == 0:
        return []

    valid_indices = [i for i, v in enumerate(timestamps_ms) if v is not None]
    if not valid_indices:
        return [i * 2000 for i in range(n)]

    resolved: list[int] = [0] * n
    for i, v in enumerate(timestamps_ms):
        if v is not None:
            resolved[i] = max(0, int(v))

    first_valid = valid_indices[0]
    for i in range(first_valid):
        # 首段缺失按每行提前 2000ms 回推并钳位 >= 0
        resolved[i] = max(0, resolved[first_valid] - (first_valid - i) * 2000)

    for k in range(len(valid_indices) - 1):
        left = valid_indices[k]
        right = valid_indices[k + 1]
        span = right - left
        left_ms = resolved[left]
        if resolved[right] < left_ms:
            resolved[right] = left_ms
        if span <= 1:
            continue
        step = (resolved[right] - left_ms) / span
        for j in range(left + 1, right):
            resolved[j] = max(0, int(round(left_ms + step * (j - left))))

    last_valid = valid_indices[-1]
    for i in range(1, last_valid + 1):
        if resolved[i] < resolved[i - 1]:
            resolved[i] = resolved[i - 1]
    for i in range(last_valid + 1, n):
        resolved[i] = resolved[last_valid] + (i - last_valid) * 2000
    return resolved


def rebuild_bilingual_lrc(
    pairs: list[dict[str, str]],
    timestamps_ms: list[Optional[int]],
    *,
    include_translation: bool = True,
) -> tuple[str, bool]:
    """
    将对齐后的行起始时间戳重建为 Salt Player 原生紧邻双行 LRC。
    先对齐缺失行插值，再确保每对译文与原文使用完全相同的 `[mm:ss.xx]`。
    """
    if not pairs:
        return "", False

    padded_ts: list[Optional[int]] = list(timestamps_ms[: len(pairs)])
    if len(padded_ts) < len(pairs):
        padded_ts.extend([None] * (len(pairs) - len(padded_ts)))

    resolved_ms = _interpolate_missing_timestamps(padded_ts)
    out_lines: list[str] = []
    has_translation = False

    for pair, ms in zip(pairs, resolved_ms):
        orig = (pair.get("orig") or "").strip()
        trans = (pair.get("trans") or "").strip()
        if not orig:
            continue
        ts_str = format_lrc_timestamp(ms)
        out_lines.append(f"{ts_str}{orig}")
        if (
            include_translation
            and trans
            and not _is_decorative_lyric_text(trans)
            and _norm_compare_text(trans) != _norm_compare_text(orig)
        ):
            out_lines.append(f"{ts_str}{trans}")
            has_translation = True

    return "\n".join(out_lines), has_translation


# ==============================================================================
# B站 字幕（CC 字幕与 AI 字幕）获取
# ==============================================================================


def _is_zh_lan(lan: str) -> bool:
    low = (lan or "").lower()
    return low.startswith("zh") or low in ("cn", "hans", "hant")


def _is_foreign_lan(lan: str) -> bool:
    low = (lan or "").lower()
    return bool(low) and not _is_zh_lan(low)


async def list_bili_subtitles(
    aid: int,
    cid: int,
    *,
    bvid: str = "",
    client: Optional[httpx.AsyncClient] = None,
) -> list[BiliSubtitleTrack]:
    """
    获取 B站 视频指定分P的字幕列表，严格区分人工 CC 字幕与 AI 自动生成字幕。
    未登录或遇风控时优雅降级返回空列表 `[]`。
    """
    if not aid or not cid:
        return []

    cookies = bilibili.load_saved_cookies()
    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        await bilibili._ensure_finger_cookies(active_client)
        img_key, sub_key = await bilibili._get_wbi_keys(active_client)
        params: dict[str, Any] = {"aid": aid, "cid": cid}
        if bvid:
            params["bvid"] = bvid
        signed = bilibili.enc_wbi(params, img_key, sub_key)
        resp = await active_client.get(
            "https://api.bilibili.com/x/player/wbi/v2",
            params=signed,
        )
        resp.raise_for_status()
        payload = resp.json()

        if payload.get("code") in (-403, -352):
            img_key, sub_key = await bilibili._get_wbi_keys(active_client, force_refresh=True)
            signed = bilibili.enc_wbi(params, img_key, sub_key)
            resp = await active_client.get(
                "https://api.bilibili.com/x/player/wbi/v2",
                params=signed,
            )
            resp.raise_for_status()
            payload = resp.json()

        if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
            return []

        sub_obj = (payload["data"].get("subtitle") or {})
        raw_list = sub_obj.get("subtitles") if isinstance(sub_obj.get("subtitles"), list) else []
        tracks: list[BiliSubtitleTrack] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            sub_url = bilibili._normalize_url(str(item.get("subtitle_url") or ""))
            if not sub_url:
                continue
            lan = str(item.get("lan") or "").strip()
            lan_doc = str(item.get("lan_doc") or lan).strip()
            ai_type = int(item.get("ai_type") or 0)
            is_ai = (
                ai_type != 0
                or lan.lower().startswith("ai-")
                or "/ai_subtitle/" in sub_url.lower()
            )
            tracks.append(
                BiliSubtitleTrack(
                    lan=lan,
                    lan_doc=lan_doc,
                    is_ai=is_ai,
                    subtitle_url=sub_url,
                )
            )
        return tracks
    except Exception as exc:
        logger.warning("获取 B站 字幕列表异常 (aid=%s, cid=%s): %s", aid, cid, exc)
        return []
    finally:
        if owns_client:
            await active_client.aclose()


_ALLOWED_BILI_SUBTITLE_DOMAINS = (
    "hdslb.com",
    "bilibili.com",
)


def validate_bili_subtitle_url(subtitle_url: str) -> str:
    """校验 B站 字幕链接协议与域名白名单，防止 SSRF 越权请求。"""
    norm = bilibili._normalize_url(subtitle_url)
    if not norm:
        raise ValueError("字幕链接为空")
    parsed = urllib.parse.urlparse(norm)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("字幕链接仅支持 http/https 协议")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or not any(
        host == domain or host.endswith(f".{domain}")
        for domain in _ALLOWED_BILI_SUBTITLE_DOMAINS
    ):
        raise ValueError(f"不支持的非 B站 字幕域名：{host or '未知'}")
    return norm


async def _download_bili_subtitle_body(
    subtitle_url: str,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    norm = validate_bili_subtitle_url(subtitle_url)
    resp = await client.get(norm, follow_redirects=True)
    resp.raise_for_status()
    data = resp.json()
    body = data.get("body") if isinstance(data, dict) else None
    return body if isinstance(body, list) else []


async def fetch_bili_subtitle_lrc(
    subtitle_url: str,
    *,
    trans_subtitle_url: str = "",
    include_translation: bool = True,
    client: Optional[httpx.AsyncClient] = None,
) -> tuple[str, bool]:
    """拉取 B站 字幕 JSON 并转换为 LRC 文本。"""
    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=bilibili.load_saved_cookies())
    try:
        orig_body = await _download_bili_subtitle_body(subtitle_url, active_client)
        trans_body: Optional[list[dict[str, Any]]] = None
        if include_translation and trans_subtitle_url:
            try:
                trans_body = await _download_bili_subtitle_body(trans_subtitle_url, active_client)
            except Exception:
                trans_body = None
        return bili_subtitle_body_to_lrc(
            orig_body,
            trans_body,
            include_translation=include_translation,
        )
    finally:
        if owns_client:
            await active_client.aclose()


async def fetch_manual_cc_lyrics(
    subtitles: list[BiliSubtitleTrack],
    *,
    include_translation: bool = True,
    client: Optional[httpx.AsyncClient] = None,
) -> tuple[str, str]:
    """
    仅从 UP 主/社区人工上传的 CC 字幕（`is_ai == False`）提取 LRC。
    若同时有外语人工轨与中文人工轨且开启翻译，则自动合并为双语 LRC。
    返回 `(lrc_text, source_label)`，未命中则返回 `("", "")`。
    """
    manual = [t for t in subtitles if not t.is_ai and t.subtitle_url]
    if not manual:
        return "", ""

    zh_track = next((t for t in manual if _is_zh_lan(t.lan)), None)
    foreign_track = next(
        (t for t in manual if _is_foreign_lan(t.lan)),
        None,
    )

    if include_translation and foreign_track and zh_track:
        lrc_text, has_trans = await fetch_bili_subtitle_lrc(
            foreign_track.subtitle_url,
            trans_subtitle_url=zh_track.subtitle_url,
            include_translation=True,
            client=client,
        )
        if lrc_text:
            label = (
                f"B站 UP主 CC 字幕（{foreign_track.lan_doc} + {zh_track.lan_doc}）"
                if has_trans
                else f"B站 UP主 CC 字幕（{foreign_track.lan_doc}）"
            )
            return lrc_text, label

    chosen = zh_track or foreign_track or manual[0]
    lrc_text, _ = await fetch_bili_subtitle_lrc(
        chosen.subtitle_url,
        include_translation=False,
        client=client,
    )
    if not lrc_text:
        return "", ""
    return lrc_text, f"B站 UP主 CC 字幕（{chosen.lan_doc or chosen.lan}）"


# ==============================================================================
# 多源原曲双语歌词检索（网易云音乐 → QQ 音乐 → LRCLIB）
# ==============================================================================


def _build_lyrics_http_client(
    headers: Optional[dict[str, str]] = None,
) -> httpx.AsyncClient:
    merged_headers = {
        "User-Agent": bilibili.DEFAULT_USER_AGENT,
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        merged_headers.update(headers)
    kwargs: dict[str, Any] = {
        "headers": merged_headers,
        "timeout": httpx.Timeout(12.0, connect=6.0),
    }
    resolved_proxy = bilibili._resolve_proxy()
    if resolved_proxy:
        kwargs["proxy"] = resolved_proxy
    return httpx.AsyncClient(**kwargs)


async def search_netease_lyrics(
    keyword: str,
    *,
    include_translation: bool = True,
    limit: int = 3,
    client: Optional[httpx.AsyncClient] = None,
) -> list[LyricsCandidate]:
    q = (keyword or "").strip()
    if not q:
        return []

    owns_client = client is None
    active_client = client or _build_lyrics_http_client({"Referer": "https://music.163.com/"})
    candidates: list[LyricsCandidate] = []
    try:
        search_resp = await active_client.get(
            "https://music.163.com/api/search/get/web",
            params={"s": q, "type": 1, "offset": 0, "total": "true", "limit": limit},
            headers={"Referer": "https://music.163.com/"},
        )
        search_resp.raise_for_status()
        s_data = search_resp.json()
        songs = ((s_data.get("result") or {}).get("songs")) or []

        for song in songs[:limit]:
            if not isinstance(song, dict):
                continue
            song_id = song.get("id")
            if not song_id:
                continue
            title = str(song.get("name") or "").strip()
            artists_raw = song.get("artists") or song.get("ar") or []
            artist_names = [
                str(a.get("name") or "").strip()
                for a in artists_raw
                if isinstance(a, dict) and str(a.get("name") or "").strip()
            ]
            album_obj = song.get("album") or song.get("al") or {}
            album_name = str(album_obj.get("name") or "").strip() if isinstance(album_obj, dict) else ""
            duration_sec = int((song.get("duration") or song.get("dt") or 0) // 1000)

            try:
                lyr_resp = await active_client.get(
                    "https://music.163.com/api/song/lyric",
                    params={"id": song_id, "lv": 1, "tv": 1},
                    headers={"Referer": "https://music.163.com/"},
                )
                lyr_resp.raise_for_status()
                lyr_json = lyr_resp.json()
            except Exception:
                continue

            orig_lrc = str(((lyr_json.get("lrc") or {}).get("lyric")) or "")
            trans_lrc = str(((lyr_json.get("tlyric") or {}).get("lyric")) or "")
            merged, has_trans = merge_bilingual_lrc(
                orig_lrc,
                trans_lrc,
                include_translation=include_translation,
            )
            if not merged:
                continue

            candidates.append(
                LyricsCandidate(
                    id=f"netease:{song_id}",
                    provider="netease",
                    title=title or q,
                    artist="; ".join(artist_names),
                    album=album_name,
                    duration_sec=duration_sec,
                    has_translation=has_trans,
                    lrc_text=merged,
                    source_label="网易云音乐（双语）" if has_trans else "网易云音乐",
                )
            )
        return candidates
    except Exception as exc:
        logger.warning("网易云音乐歌词检索异常 (%s): %s", q, exc)
        return candidates
    finally:
        if owns_client:
            await active_client.aclose()


def _decode_qq_lyric_field(raw_val: str) -> str:
    text = (raw_val or "").strip()
    if not text:
        return ""
    if "[" in text and "]" in text and _LRC_TIME_RE.search(text):
        return html.unescape(text)
    try:
        decoded = base64.b64decode(text).decode("utf-8", errors="replace")
        return html.unescape(decoded)
    except Exception:
        return html.unescape(text)


async def search_qqmusic_lyrics(
    keyword: str,
    *,
    include_translation: bool = True,
    limit: int = 3,
    client: Optional[httpx.AsyncClient] = None,
) -> list[LyricsCandidate]:
    q = (keyword or "").strip()
    if not q:
        return []

    owns_client = client is None
    active_client = client or _build_lyrics_http_client({"Referer": "https://y.qq.com/"})
    candidates: list[LyricsCandidate] = []
    try:
        search_resp = await active_client.get(
            "https://c.y.qq.com/soso/fcgi-bin/client_search_cp",
            params={"w": q, "p": 1, "n": limit, "format": "json"},
            headers={"Referer": "https://y.qq.com/"},
        )
        search_resp.raise_for_status()
        s_data = search_resp.json()
        song_list = (((s_data.get("data") or {}).get("song")) or {}).get("list") or []

        for song in song_list[:limit]:
            if not isinstance(song, dict):
                continue
            songmid = str(song.get("songmid") or "").strip()
            if not songmid:
                continue
            title = str(song.get("songname") or "").strip()
            singers = song.get("singer") or []
            artist_names = [
                str(s.get("name") or "").strip()
                for s in singers
                if isinstance(s, dict) and str(s.get("name") or "").strip()
            ]
            album_name = str(song.get("albumname") or "").strip()
            duration_sec = int(song.get("interval") or 0)

            try:
                lyr_resp = await active_client.get(
                    "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg",
                    params={"songmid": songmid, "format": "json", "nobase64": 0},
                    headers={"Referer": "https://y.qq.com/"},
                )
                lyr_resp.raise_for_status()
                lyr_json = lyr_resp.json()
            except Exception:
                continue

            orig_lrc = _decode_qq_lyric_field(str(lyr_json.get("lyric") or ""))
            trans_lrc = _decode_qq_lyric_field(str(lyr_json.get("trans") or ""))
            merged, has_trans = merge_bilingual_lrc(
                orig_lrc,
                trans_lrc,
                include_translation=include_translation,
            )
            if not merged:
                continue

            candidates.append(
                LyricsCandidate(
                    id=f"qqmusic:{songmid}",
                    provider="qqmusic",
                    title=title or q,
                    artist="; ".join(artist_names),
                    album=album_name,
                    duration_sec=duration_sec,
                    has_translation=has_trans,
                    lrc_text=merged,
                    source_label="QQ 音乐（双语）" if has_trans else "QQ 音乐",
                )
            )
        return candidates
    except Exception as exc:
        logger.warning("QQ 音乐歌词检索异常 (%s): %s", q, exc)
        return candidates
    finally:
        if owns_client:
            await active_client.aclose()


async def search_lrclib_lyrics(
    title: str,
    artist: str = "",
    *,
    limit: int = 3,
    client: Optional[httpx.AsyncClient] = None,
) -> list[LyricsCandidate]:
    clean_title = (title or "").strip()
    clean_artist = (artist or "").strip()
    if not clean_title:
        return []

    owns_client = client is None
    active_client = client or _build_lyrics_http_client()
    candidates: list[LyricsCandidate] = []
    try:
        params: dict[str, Any] = {"track_name": clean_title}
        if clean_artist:
            params["artist_name"] = clean_artist
        resp = await active_client.get(
            "https://lrclib.net/api/search",
            params=params,
        )
        resp.raise_for_status()
        rows = resp.json()
        if not isinstance(rows, list):
            return []

        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            synced = str(row.get("syncedLyrics") or "").strip()
            if not synced:
                continue
            merged, _ = merge_bilingual_lrc(synced, "", include_translation=False)
            if not merged:
                continue
            rid = row.get("id") or len(candidates)
            candidates.append(
                LyricsCandidate(
                    id=f"lrclib:{rid}",
                    provider="lrclib",
                    title=str(row.get("trackName") or clean_title).strip(),
                    artist=str(row.get("artistName") or clean_artist).strip(),
                    album=str(row.get("albumName") or "").strip(),
                    duration_sec=int(round(float(row.get("duration") or 0))),
                    has_translation=False,
                    lrc_text=merged,
                    source_label="LRCLIB",
                )
            )
        return candidates
    except Exception as exc:
        logger.warning("LRCLIB 歌词检索异常 (%s): %s", clean_title, exc)
        return candidates
    finally:
        if owns_client:
            await active_client.aclose()


async def search_original_lyrics(
    title: str,
    artist: str = "",
    *,
    include_translation: bool = True,
    limit_per_source: int = 3,
    client: Optional[httpx.AsyncClient] = None,
) -> list[LyricsCandidate]:
    """
    按 网易云音乐 → QQ 音乐 → LRCLIB 多源检索原曲时间轴歌词。
    """
    clean_title = (title or "").strip().strip("《》【】")
    clean_artist = (artist or "").strip()
    if not clean_title:
        return []

    keyword = f"{clean_title} {clean_artist}".strip()

    ne_list = await search_netease_lyrics(
        keyword,
        include_translation=include_translation,
        limit=limit_per_source,
        client=client,
    )
    qq_list = await search_qqmusic_lyrics(
        keyword,
        include_translation=include_translation,
        limit=limit_per_source,
        client=client,
    )
    lrc_list = await search_lrclib_lyrics(
        clean_title,
        clean_artist,
        limit=limit_per_source,
        client=client,
    )

    all_items = [*ne_list, *qq_list, *lrc_list]
    if not all_items and clean_artist:
        # 放宽歌手限定再试一次纯歌名
        ne_list = await search_netease_lyrics(
            clean_title,
            include_translation=include_translation,
            limit=limit_per_source,
            client=client,
        )
        qq_list = await search_qqmusic_lyrics(
            clean_title,
            include_translation=include_translation,
            limit=limit_per_source,
            client=client,
        )
        all_items = [*ne_list, *qq_list]

    provider_rank = {"netease": 0, "qqmusic": 1, "lrclib": 2}
    low_title = clean_title.lower()
    low_artist = clean_artist.lower()

    def _sort_key(c: LyricsCandidate) -> tuple[int, int, int, int]:
        title_hit = 0 if low_title in c.title.lower() else 1
        artist_hit = 0 if (not low_artist or low_artist in c.artist.lower()) else 1
        trans_hit = 0 if (include_translation and c.has_translation) else 1
        return (title_hit, trans_hit if include_translation else 0, artist_hit, provider_rank.get(c.provider, 9))

    all_items.sort(key=_sort_key)
    return all_items


async def resolve_lyrics_for_track(
    video: VideoContext,
    *,
    track_type: TrackType,
    original_title: str,
    original_artists: list[str],
    settings: AppSettings,
    aligner_installed: bool = False,
    client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """
    M3 统一歌词解析策略（按优先级尝试，找到就停）：
      1. UP 主人工上传的 B站 CC 字幕 → 直接转为 LRC 写入。
      2. 搜索原曲双语歌词（网易云 → QQ音乐 → LRCLIB）并暂存候选：
         - 若为改编曲且未安装对齐组件：严禁自动写入 `lyrics_text`（避免时间轴错位），保留候选供用户手动预览选用；
         - 若为原曲（或已安装对齐组件）：自动写入 `lyrics_text` 供确认。
      3. B站 AI 字幕绝不自动写入，仅附在 `bili_subtitles` 列表供预览抽屉手动参考。
    """
    include_trans = settings.lyrics_with_translation
    subtitles = await list_bili_subtitles(
        video.aid,
        video.cid,
        bvid=video.bvid,
        client=client,
    )

    # 第 1 档：UP 主人工上传的 CC 字幕
    cc_lrc, cc_source = await fetch_manual_cc_lyrics(
        subtitles,
        include_translation=include_trans,
        client=client,
    )
    if cc_lrc:
        return {
            "lyrics_text": cc_lrc,
            "lyrics_source": cc_source,
            "lyrics_has_candidate": True,
            "original_lyrics_candidate": "",
            "original_lyrics_source": "",
            "bili_subtitles": subtitles,
        }

    # 第 2 档：搜索原曲歌词
    primary_artist = original_artists[0].strip() if original_artists else ""
    candidates = await search_original_lyrics(
        original_title,
        primary_artist,
        include_translation=include_trans,
        limit_per_source=2,
        client=client,
    )

    if candidates:
        best = candidates[0]
        if track_type == "arrangement" and not aligner_installed:
            return {
                "lyrics_text": "",
                "lyrics_source": f"已找到原曲歌词（{best.source_label}），改编曲未装对齐组件默认不写入（可在预览中手动选用）",
                "lyrics_has_candidate": True,
                "original_lyrics_candidate": best.lrc_text,
                "original_lyrics_source": best.source_label,
                "bili_subtitles": subtitles,
            }
        return {
            "lyrics_text": best.lrc_text,
            "lyrics_source": best.source_label,
            "lyrics_has_candidate": True,
            "original_lyrics_candidate": best.lrc_text,
            "original_lyrics_source": best.source_label,
            "bili_subtitles": subtitles,
        }

    has_ai_sub = any(t.is_ai for t in subtitles)
    empty_hint = (
        "未找到人工字幕与原曲歌词（可在预览中手动参考 B站 AI 字幕）"
        if has_ai_sub
        else "未找到人工字幕与原曲歌词（可手动搜索或粘贴 LRC）"
    )
    return {
        "lyrics_text": "",
        "lyrics_source": empty_hint,
        "lyrics_has_candidate": has_ai_sub,
        "original_lyrics_candidate": "",
        "original_lyrics_source": "",
        "bili_subtitles": subtitles,
    }
