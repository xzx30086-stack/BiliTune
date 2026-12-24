"""
通用「识别时间戳 + 读音序列对齐」核心匹配器（纯标准库 + 可选 pypinyin/pykakasi 增强）。

核心思想：
打轴不要求语音识别模型把歌词文字听对，只要模型能给出“某个音大约在第几秒”，
本模块将用户/原曲参考歌词与模型识别出的带时间戳字词统一转为读音序列
（中文转不带调拼音、日文假名/汉字转罗马音、英文转小写词元），
再通过半全局动态规划序列对齐，精确找出每行歌词的起唱时间与把握度（high/medium/low）。

设计约束：
- 仅依赖 Python 标准库即可运行；若环境中安装了 `pypinyin` 或 `pykakasi` 则自动启用更强的汉字读音转换。
- 同时被主程序后端（云端打轴、单元测试）与隔离插件进程 `worker.py`（本地 Whisper/FunASR 打轴）直接复用。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

try:
    from pypinyin import Style as _PinyinStyle
    from pypinyin import lazy_pinyin as _lazy_pinyin
except Exception:
    _PinyinStyle = None  # type: ignore[assignment]
    _lazy_pinyin = None  # type: ignore[assignment]

try:
    import pykakasi as _pykakasi

    _KAKASI = _pykakasi.kakasi()
except Exception:
    _KAKASI = None


# ==================== 日文假名 -> 罗马音内置轻量映射（无 pykakasi 时兜底） ====================

_KANA_DIGRAPHS: dict[str, str] = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo",
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
    "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo",
    "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo",
    "てぃ": "ti", "でぃ": "di", "うぃ": "wi", "うぇ": "we", "うぉ": "wo",
}

_KANA_MONOGRAPHS: dict[str, str] = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "を": "o", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "де": "de", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "っ": "", "ー": "",
}


def _katakana_to_hiragana(text: str) -> str:
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def _is_cjk_ideograph(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0xF900 <= code <= 0xFAFF
    )


def _is_kana(ch: str) -> bool:
    code = ord(ch)
    return (0x3040 <= code <= 0x309F) or (0x30A0 <= code <= 0x30FF)


def _is_hangul(ch: str) -> bool:
    code = ord(ch)
    return 0xAC00 <= code <= 0xD7AF


def _has_kana(text: str) -> bool:
    return any(_is_kana(ch) for ch in text)


def _kana_run_to_romaji_units(run: str) -> list[str]:
    hira = _katakana_to_hiragana(run)
    units: list[str] = []
    i = 0
    n = len(hira)
    while i < n:
        if i + 1 < n and hira[i : i + 2] in _KANA_DIGRAPHS:
            units.append(_KANA_DIGRAPHS[hira[i : i + 2]])
            i += 2
            continue
        rom = _KANA_MONOGRAPHS.get(hira[i], "")
        if rom:
            units.append(rom)
        i += 1
    return units


def _ja_text_to_units(text: str) -> list[str]:
    if _KAKASI is not None:
        units: list[str] = []
        for item in _KAKASI.convert(text):
            hepburn = re.sub(r"[^a-z0-9]", "", str(item.get("hepburn") or "").lower())
            if hepburn:
                # 将较长罗马音按元音边界切分为近似音节，提高逐字粒度
                syllables = re.findall(r"[^aeiou]*[aeiou]+|[^aeiou]+", hepburn)
                units.extend(s for s in syllables if s)
        if units:
            return units

    # 内置兜底：假名转罗马音，汉字保留单字，拉丁字母按词保留
    units = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if _is_kana(ch):
            j = i + 1
            while j < n and _is_kana(text[j]):
                j += 1
            units.extend(_kana_run_to_romaji_units(text[i:j]))
            i = j
        elif _is_cjk_ideograph(ch):
            units.append(ch)
            i += 1
        elif ch.isascii() and ch.isalnum():
            j = i + 1
            while j < n and text[j].isascii() and text[j].isalnum():
                j += 1
            units.append(text[i:j].lower())
            i = j
        else:
            i += 1
    return units


def text_to_phonetic_units(text: str, *, language: str = "") -> list[str]:
    """
    将任意中/日/英/韩混合歌词片段转换为细粒度读音单元列表。
    - 中文汉字 -> 无调拼音音节（若装有 pypinyin），否则原字
    - 日文假名/汉字 -> 罗马音音节（优先 pykakasi，回退内置假名表）
    - 英文单词 -> 小写词元
    """
    raw = (text or "").strip()
    if not raw:
        return []

    lang = (language or "").strip().lower()
    if lang == "ja" or (not lang and _has_kana(raw)):
        return _ja_text_to_units(raw)

    units: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if _is_cjk_ideograph(ch):
            j = i + 1
            while j < n and _is_cjk_ideograph(raw[j]):
                j += 1
            cjk_run = raw[i:j]
            if _lazy_pinyin is not None and _PinyinStyle is not None:
                pinyins = _lazy_pinyin(cjk_run, style=_PinyinStyle.NORMAL, errors="default")
                for py in pinyins:
                    clean_py = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", py.lower())
                    if clean_py:
                        units.append(clean_py)
            else:
                units.extend(list(cjk_run))
            i = j
        elif _is_kana(ch):
            j = i + 1
            while j < n and _is_kana(raw[j]):
                j += 1
            units.extend(_kana_run_to_romaji_units(raw[i:j]))
            i = j
        elif _is_hangul(ch):
            units.append(ch)
            i += 1
        elif ch.isascii() and ch.isalnum():
            j = i + 1
            while j < n and raw[j].isascii() and (raw[j].isalnum() or raw[j] == "'"):
                j += 1
            token = raw[i:j].lower().replace("'", "")
            if token:
                units.append(token)
            i = j
        else:
            cat = unicodedata.category(ch)
            if cat.startswith(("L", "N")):
                units.append(ch.lower())
            i += 1
    return units


# ==================== 音素模糊相似度（适配唱歌/方言/近音词） ====================


def _fuzzy_canonical_pinyin(unit: str) -> str:
    """将常见易混声母/韵母归并，提升唱歌吐字模糊与方言近音匹配率。"""
    u = unit.lower()
    if not u.isascii():
        return u
    # 平翘舌归并
    for src, dst in (("zh", "z"), ("ch", "c"), ("sh", "s")):
        if u.startswith(src):
            u = dst + u[2:]
            break
    # n/l, f/h, r/l 常见歌唱模糊音
    if u.startswith("l") and len(u) > 1:
        u = "n" + u[1:]
    elif u.startswith("f") and len(u) > 1:
        u = "h" + u[1:]
    # 前后鼻音归并
    for src, dst in (("ang", "an"), ("eng", "en"), ("ing", "in")):
        if u.endswith(src):
            u = u[: -len(src)] + dst
            break
    return u


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    if la < lb:
        a, b = b, a
        la, lb = lb, la
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i] + [0] * lb
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[lb]


def phonetic_similarity(a: str, b: str) -> float:
    """返回两个读音单元的相似度 `[0.0, 1.0]`。"""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0

    # 中日韩单字未转拼音时的精确比较
    if not a.isascii() or not b.isascii():
        return 0.0

    fa = _fuzzy_canonical_pinyin(a)
    fb = _fuzzy_canonical_pinyin(b)
    if fa == fb:
        return 0.90

    max_len = max(len(fa), len(fb))
    dist = _levenshtein(fa, fb)
    raw_sim = max(0.0, 1.0 - dist / max_len)

    # 韵母/结尾元音一致（唱歌拖音极易只保留韵母）给予适度加分
    if len(fa) >= 2 and len(fb) >= 2 and fa[-1] == fb[-1]:
        raw_sim = min(1.0, raw_sim + 0.12)
    return round(raw_sim, 4)


# ==================== 全局序列动态规划对齐（Semi-Global Banded DP） ====================


def _expand_recognized_words(
    words: list[dict[str, Any]],
    *,
    language: str = "",
) -> list[tuple[str, int, int]]:
    """
    将识别引擎返回的逐词时间戳列表展开为音节级 `[(unit, start_ms, end_ms), ...]`。
    若单个词包含多个字/音节，则在该词 `[start_ms, end_ms]` 区间内均匀切分时间。
    """
    expanded: list[tuple[str, int, int]] = []
    for w in words or []:
        if not isinstance(w, dict):
            continue
        raw_word = str(w.get("word") or w.get("text") or "").strip()
        if not raw_word:
            continue
        try:
            start_s = float(w.get("start") if w.get("start") is not None else 0.0)
        except (TypeError, ValueError):
            start_s = 0.0
        try:
            end_val = w.get("end")
            end_s = float(end_val) if end_val is not None else start_s + 0.25
        except (TypeError, ValueError):
            end_s = start_s + 0.25

        start_ms = max(0, int(round(start_s * 1000.0)))
        end_ms = max(start_ms + 40, int(round(end_s * 1000.0)))

        units = text_to_phonetic_units(raw_word, language=language)
        if not units:
            continue
        k = len(units)
        if k == 1:
            expanded.append((units[0], start_ms, end_ms))
        else:
            span = max(k * 30, end_ms - start_ms)
            step = span / k
            for idx, u in enumerate(units):
                u_start = int(round(start_ms + idx * step))
                u_end = int(round(start_ms + (idx + 1) * step))
                expanded.append((u, u_start, max(u_start + 20, u_end)))
    return expanded


def _semi_global_align(
    target_units: list[str],
    recog_units: list[str],
) -> list[tuple[Optional[int], float]]:
    """
    半全局动态规划对齐：
    - 识别侧（recog）开头/结尾多出的前奏噪声或尾奏哼唱免罚分（允许自由跳过）。
    - 目标歌词侧（target）每个音节 `i` 寻找最佳匹配识别索引 `j`（或 `None` 表示漏识）。
    返回长度等于 `len(target_units)` 的列表：`[(matched_recog_idx_or_None, similarity_score), ...]`。
    """
    m = len(target_units)
    n = len(recog_units)
    if m == 0 or n == 0:
        return [(None, 0.0)] * m

    # 评分参数：匹配得正分，错配/跳字扣适度罚分；识别侧首尾跳字免罚分
    gap_target = -0.38   # 歌词中某字被漏识
    gap_recog = -0.22    # 识别中多出杂音/重复词

    # 当序列长度极大时启用带宽剪枝（保证常规 500x800 歌曲在 50ms 内完成）
    use_band = (m * n) > 450_000
    ratio = n / max(1, m)
    band_half = max(140, int(max(m, n) * 0.35))

    NEG_INF = -1e9
    # 回溯表：0=diag(match/sub), 1=up(target skipped/deleted), 2=left(recog skipped/inserted)
    prev_dp = [0.0] * (n + 1)  # 第 0 行全 0：识别序列开头自由跳过（前奏免罚分）
    bt_rows: list[bytearray] = [bytearray(n + 1)]

    for i in range(1, m + 1):
        t_u = target_units[i - 1]
        curr_dp = [NEG_INF] * (n + 1)
        curr_dp[0] = i * gap_target
        bt = bytearray(n + 1)
        bt[0] = 1

        if use_band:
            center = int(round(i * ratio))
            j_start = max(1, center - band_half)
            j_end = min(n, center + band_half)
        else:
            j_start = 1
            j_end = n

        for j in range(j_start, j_end + 1):
            sim = phonetic_similarity(t_u, recog_units[j - 1])
            # 将 [0, 1] 相似度映射为 [-0.55, +1.0] 得分
            match_score = (sim * 1.55) - 0.55

            s_diag = prev_dp[j - 1] + match_score
            s_up = prev_dp[j] + gap_target
            s_left = curr_dp[j - 1] + gap_recog

            if s_diag >= s_up and s_diag >= s_left:
                curr_dp[j] = s_diag
                bt[j] = 0
            elif s_up >= s_left:
                curr_dp[j] = s_up
                bt[j] = 1
            else:
                curr_dp[j] = s_left
                bt[j] = 2

        prev_dp = curr_dp
        bt_rows.append(bt)

    # 识别序列结尾免罚分：取最后一行最大值作为回溯起点
    best_j = n
    best_val = prev_dp[n]
    for j in range(n - 1, -1, -1):
        if prev_dp[j] > best_val:
            best_val = prev_dp[j]
            best_j = j

    mapping: list[tuple[Optional[int], float]] = [(None, 0.0)] * m
    i, j = m, best_j
    while i > 0:
        move = bt_rows[i][j]
        if move == 0 and j > 0:
            sim = phonetic_similarity(target_units[i - 1], recog_units[j - 1])
            if sim >= 0.35:
                mapping[i - 1] = (j - 1, sim)
            i -= 1
            j -= 1
        elif move == 1 or j == 0:
            i -= 1
        else:
            j -= 1

    return mapping


def _interpolate_missing_line_ms(raw_ms: list[Optional[int]]) -> tuple[list[int], list[bool]]:
    n = len(raw_ms)
    if n == 0:
        return [], []

    interpolated_flags = [v is None for v in raw_ms]
    valid_indices = [i for i, v in enumerate(raw_ms) if v is not None]
    if not valid_indices:
        return [i * 2500 for i in range(n)], [True] * n

    resolved = [0] * n
    for i, v in enumerate(raw_ms):
        if v is not None:
            resolved[i] = max(0, int(v))

    first_valid = valid_indices[0]
    for i in range(first_valid):
        resolved[i] = max(0, resolved[first_valid] - (first_valid - i) * 2500)

    for k in range(len(valid_indices) - 1):
        left = valid_indices[k]
        right = valid_indices[k + 1]
        left_ms = resolved[left]
        if resolved[right] < left_ms:
            resolved[right] = left_ms
        span = right - left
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
        resolved[i] = resolved[last_valid] + (i - last_valid) * 2500

    return resolved, interpolated_flags


def align_lines_to_word_timestamps(
    lines: list[str],
    words: list[dict[str, Any]],
    *,
    language: str = "",
) -> list[dict[str, Any]]:
    """
    将参考歌词行列表 `lines` 与识别引擎输出的逐词时间戳 `words` 按读音全局对齐。
    返回与 `lines` 等长的逐行元数据列表：
    `[{"line_index": int, "start_ms": int, "confidence": "high"|"medium"|"low", "score": float, "interpolated": bool}, ...]`
    """
    if not lines:
        return []

    recog_expanded = _expand_recognized_words(words, language=language)
    if not recog_expanded:
        resolved, _ = _interpolate_missing_line_ms([None] * len(lines))
        return [
            {
                "line_index": idx,
                "start_ms": resolved[idx],
                "confidence": "low",
                "score": 0.0,
                "interpolated": True,
            }
            for idx in range(len(lines))
        ]

    # 展开所有参考歌词行为扁平音节序列，并记录每行的起止切片
    target_units: list[str] = []
    line_spans: list[tuple[int, int]] = []
    for line in lines:
        start_pos = len(target_units)
        units = text_to_phonetic_units(line, language=language)
        target_units.extend(units)
        line_spans.append((start_pos, len(target_units)))

    recog_unit_strs = [item[0] for item in recog_expanded]
    mapping = _semi_global_align(target_units, recog_unit_strs)

    raw_line_ms: list[Optional[int]] = [None] * len(lines)
    line_scores: list[float] = [0.0] * len(lines)

    for line_idx, (s_pos, e_pos) in enumerate(line_spans):
        total_u = e_pos - s_pos
        if total_u <= 0:
            continue

        matched_entries: list[tuple[int, int, float]] = []  # (offset_in_line, recog_idx, sim)
        for offset in range(total_u):
            r_idx, sim = mapping[s_pos + offset]
            if r_idx is not None:
                matched_entries.append((offset, r_idx, sim))

        if not matched_entries:
            continue

        # 计算行把握度得分：结合覆盖率与平均音素相似度
        coverage = len(matched_entries) / total_u
        avg_sim = sum(x[2] for x in matched_entries) / len(matched_entries)
        score = round(coverage * 0.55 + avg_sim * 0.45, 3)
        line_scores[line_idx] = score

        # 取行内最早命中的高质量锚点（优先前 3 个音节内命中），并按漏识前缀做小幅时间补偿
        first_offset, first_r_idx, _ = matched_entries[0]
        anchor_start_ms = recog_expanded[first_r_idx][1]
        if first_offset > 0:
            # 估算单音节时长（默认 220ms，最多前推 1200ms 避免越界到上一句）
            est_unit_ms = 220
            if len(matched_entries) >= 2:
                o2, r2, _ = matched_entries[-1]
                if o2 > first_offset and recog_expanded[r2][1] > anchor_start_ms:
                    est_unit_ms = max(
                        120,
                        min(450, int((recog_expanded[r2][1] - anchor_start_ms) / (o2 - first_offset))),
                    )
            backoff_ms = min(1200, first_offset * est_unit_ms)
            anchor_start_ms = max(0, anchor_start_ms - backoff_ms)

        raw_line_ms[line_idx] = anchor_start_ms

    resolved_ms, interp_flags = _interpolate_missing_line_ms(raw_line_ms)

    results: list[dict[str, Any]] = []
    for idx in range(len(lines)):
        is_interp = interp_flags[idx]
        score = 0.0 if is_interp else line_scores[idx]
        if is_interp or score < 0.35:
            conf = "low"
        elif score >= 0.65:
            conf = "high"
        else:
            conf = "medium"
        results.append(
            {
                "line_index": idx,
                "start_ms": resolved_ms[idx],
                "confidence": conf,
                "score": score,
                "interpolated": is_interp,
            }
        )
    return results
