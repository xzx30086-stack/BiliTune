from __future__ import annotations

import datetime
import hashlib
import http.cookiejar
import json
import logging
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import get_data_dir, load_settings
from app.models import VideoContext

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
BILIBILI_REFERER = "https://www.bilibili.com/"

# B站 WBI 签名标准 64 位重排映射表
MIXIN_KEY_ENC_TAB: list[int] = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

_URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_SHORT_DOMAIN_PATTERN = re.compile(
    r"(?:https?://)?((?:b23\.tv|bili2233\.cn)/[0-9A-Za-z]+(?:\?[^\s\"'<>]*)?)",
    re.IGNORECASE,
)
_BV_PATTERN = re.compile(r"(?<![0-9A-Za-z])(?:BV|bv)(1[0-9A-Za-z]{9})(?![0-9A-Za-z])")
_AV_PATTERN = re.compile(r"(?<![0-9A-Za-z])(?:av|AV)(\d+)(?![0-9A-Za-z])")

_CHINA_TZ = datetime.timezone(datetime.timedelta(hours=8))

# 内存缓存：按日期缓存 (img_key, sub_key)，以及进程级设备指纹缓存
_WBI_KEY_CACHE: dict[str, tuple[str, str]] = {}
_FINGER_CACHE: dict[str, str] = {}


def clear_bili_caches() -> None:
    """清理内存中的 WBI 密钥与设备指纹缓存（供测试或刷新登录态调用）。"""
    _WBI_KEY_CACHE.clear()
    _FINGER_CACHE.clear()


def get_mixin_key(orig: str) -> str:
    """根据拼接后的 img_key + sub_key 计算 32 位 mixin_key。"""
    if len(orig) < 64:
        raise ValueError("WBI 原始密钥长度不足 64 位，无法生成 mixin_key")
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def _extract_wbi_key_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    filename = parsed.path.rsplit("/", 1)[-1]
    return filename.split(".", 1)[0]


def enc_wbi(params: dict[str, Any], img_key: str, sub_key: str) -> dict[str, Any]:
    """
    对请求参数进行 B站 WBI 签名，返回附加了 `wts` 与 `w_rid` 的新参数字典。
    若调用方已在 `params` 中显式传入 `wts`（如单元测试固定时间戳），则保留该 `wts`。
    """
    mixin_key = get_mixin_key(img_key + sub_key)
    signed_params: dict[str, Any] = dict(params)
    if "wts" not in signed_params or signed_params["wts"] is None:
        signed_params["wts"] = round(time.time())
    else:
        signed_params["wts"] = int(signed_params["wts"])

    # 按 key 字典序升序排列
    sorted_items = sorted(signed_params.items(), key=lambda item: item[0])

    # 过滤 value 中的 "!'()*" 字符
    filtered: dict[str, str] = {}
    for k, v in sorted_items:
        cleaned_val = "".join(ch for ch in str(v) if ch not in "!'()*")
        filtered[str(k)] = cleaned_val

    query = urllib.parse.urlencode(filtered, quote_via=urllib.parse.quote)
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    filtered["w_rid"] = w_rid
    return filtered


def get_cookies_json_path() -> Path:
    return get_data_dir() / "bili_cookies.json"


def load_saved_cookies() -> dict[str, str]:
    """
    从 `get_data_dir() / "bili_cookies.json"` 读取本地保存的 B站 登录 Cookie。
    兼容三种结构：
    1. 扁平字典 `{"SESSDATA": "...", "bili_jct": "..."}`
    2. 包装字典 `{"cookies": {"SESSDATA": "..."}}` 或 `{"cookies": [{"name": ..., "value": ...}]}`
    3. Cookie 列表 `[{"name": "SESSDATA", "value": "..."}]`
    """
    path = get_cookies_json_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("读取 bili_cookies.json 失败，已忽略: %s", exc)
        return {}

    if isinstance(raw, dict) and "cookies" in raw and isinstance(raw["cookies"], (dict, list)):
        raw = raw["cookies"]

    result: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if v is not None and str(v).strip():
                result[str(k).strip()] = str(v).strip()
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                val = str(item.get("value") or "").strip()
                if name and val:
                    result[name] = val
    return result


def export_netscape_cookie_file() -> Optional[Path]:
    """
    将本地保存的登录 Cookie 导出为 Netscape 格式的 `cookies.txt` 供 `yt-dlp` 使用。
    若不存在已保存的登录凭据（无 `SESSDATA`），返回 `None`。
    """
    cookies = load_saved_cookies()
    if not cookies.get("SESSDATA"):
        return None

    out_path = get_data_dir() / "bili_cookies.txt"
    jar = http.cookiejar.MozillaCookieJar(str(out_path))
    expires = int(time.time()) + 86400 * 30

    for name, value in cookies.items():
        cookie = http.cookiejar.Cookie(
            version=0,
            name=name,
            value=value,
            port=None,
            port_specified=False,
            domain=".bilibili.com",
            domain_specified=True,
            domain_initial_dot=True,
            path="/",
            path_specified=True,
            secure=False,
            expires=expires,
            discard=False,
            comment=None,
            comment_url=None,
            rest={},
            rfc2109=False,
        )
        jar.set_cookie(cookie)

    jar.save(ignore_discard=True, ignore_expires=True)
    return out_path


def _extract_page_param(url: str) -> int:
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        p_values = qs.get("p") or []
        if p_values:
            p_int = int(str(p_values[0]).strip())
            if p_int >= 1:
                return p_int
    except (ValueError, TypeError):
        pass
    return 1


def parse_bilibili_input(url_or_bv: str) -> tuple[Optional[str], Optional[int], int, Optional[str]]:
    """
    同步解析用户输入的 B站 链接、分享口令或裸 BV/av 号。
    返回 `(bvid, aid, page, short_url_to_resolve)`：
    - 若能直接提取出 `bvid` 或 `aid`，`short_url_to_resolve` 为 `None`；
    - 若输入为 `b23.tv/xxx` 等短链，返回待跟踪重定向的完整 `https://...` 短链。
    """
    text = (url_or_bv or "").strip()
    if not text:
        raise ValueError("请输入有效的 B站 视频链接或 BV 号")

    # 1. 检测短链（如 b23.tv/xxxx，即使混在手机分享文本中也优先提取）
    short_match = _SHORT_DOMAIN_PATTERN.search(text)
    if short_match:
        raw_short = short_match.group(0)
        if not raw_short.lower().startswith(("http://", "https://")):
            raw_short = f"https://{raw_short}"
        # 如果短链路径本身就是 b23.tv/BV1xx...，可直接提取而不必发请求
        bv_in_short = _BV_PATTERN.search(raw_short)
        if bv_in_short:
            return f"BV{bv_in_short.group(1)}", None, _extract_page_param(raw_short), None
        av_in_short = _AV_PATTERN.search(raw_short)
        if av_in_short:
            return None, int(av_in_short.group(1)), _extract_page_param(raw_short), None
        return None, None, _extract_page_param(raw_short), raw_short

    # 2. 提取常规 URL（若存在）以获取 ?p= 分P参数
    url_match = _URL_PATTERN.search(text)
    page = _extract_page_param(url_match.group(0)) if url_match else 1

    # 3. 提取 BV 号或 av 号
    target_for_id = url_match.group(0) if url_match else text
    bv_match = _BV_PATTERN.search(target_for_id) or _BV_PATTERN.search(text)
    if bv_match:
        return f"BV{bv_match.group(1)}", None, page, None

    av_match = _AV_PATTERN.search(target_for_id) or _AV_PATTERN.search(text)
    if av_match:
        return None, int(av_match.group(1)), page, None

    raise ValueError(f"无法从输入中识别出有效的 B站 视频链接或 BV/AV 号：{text}")


def _resolve_proxy(proxy_url: str = "") -> Optional[str]:
    p = (proxy_url or "").strip()
    if p:
        return p
    try:
        cfg_proxy = load_settings().proxy_url.strip()
        return cfg_proxy or None
    except Exception:
        return None


def _build_client(
    *,
    proxy_url: str = "",
    cookies: Optional[dict[str, str]] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> httpx.AsyncClient:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Referer": BILIBILI_REFERER,
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    kwargs: dict[str, Any] = {
        "headers": headers,
        "cookies": cookies or {},
        "timeout": httpx.Timeout(20.0, connect=10.0),
    }
    if transport is not None:
        kwargs["transport"] = transport
    else:
        resolved_proxy = _resolve_proxy(proxy_url)
        if resolved_proxy:
            kwargs["proxy"] = resolved_proxy
    return httpx.AsyncClient(**kwargs)


async def resolve_bilibili_target(
    url_or_bv: str,
    *,
    client: Optional[httpx.AsyncClient] = None,
    proxy_url: str = "",
) -> tuple[Optional[str], Optional[int], int]:
    """
    解析用户输入，若为 `b23.tv` 等短链则自动跟踪 301/302 重定向提取 `bvid`/`aid` 与分P `page`。
    """
    bvid, aid, initial_page, short_url = parse_bilibili_input(url_or_bv)
    if short_url is None:
        return bvid, aid, initial_page

    owns_client = client is None
    active_client = client or _build_client(proxy_url=proxy_url)
    try:
        current_url = short_url
        for _ in range(6):
            resp = await active_client.get(current_url, follow_redirects=False)
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location") or resp.headers.get("location")
                if not location:
                    break
                next_url = urllib.parse.urljoin(current_url, location)
                try:
                    r_bvid, r_aid, r_page, next_short = parse_bilibili_input(next_url)
                    if next_short is None:
                        final_page = r_page if "p=" in urllib.parse.urlparse(next_url).query else initial_page
                        return r_bvid, r_aid, final_page
                except ValueError:
                    pass
                current_url = next_url
            else:
                final_url = str(resp.url)
                r_bvid, r_aid, r_page, next_short = parse_bilibili_input(final_url)
                if next_short is None:
                    return r_bvid, r_aid, r_page
                break
        raise ValueError(f"短链重定向后仍未能提取到 B站 视频 BV/AV 号：{short_url}")
    finally:
        if owns_client:
            await active_client.aclose()


async def _ensure_finger_cookies(
    client: httpx.AsyncClient,
    *,
    force_refresh: bool = False,
) -> None:
    """请求 `/x/frontend/finger/spi` 补齐 `buvid3` 与 `buvid4` 设备指纹防风控。"""
    if not force_refresh and client.cookies.get("buvid3") and client.cookies.get("buvid4"):
        return

    if not force_refresh and _FINGER_CACHE.get("buvid3") and _FINGER_CACHE.get("buvid4"):
        client.cookies.set("buvid3", _FINGER_CACHE["buvid3"], domain=".bilibili.com")
        client.cookies.set("buvid4", _FINGER_CACHE["buvid4"], domain=".bilibili.com")
        return

    try:
        resp = await client.get("https://api.bilibili.com/x/frontend/finger/spi")
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data") or {}
        b3 = str(data.get("b_3") or "").strip()
        b4 = str(data.get("b_4") or "").strip()
        if b3:
            _FINGER_CACHE["buvid3"] = b3
            client.cookies.set("buvid3", b3, domain=".bilibili.com")
        if b4:
            _FINGER_CACHE["buvid4"] = b4
            client.cookies.set("buvid4", b4, domain=".bilibili.com")
    except Exception as exc:
        logger.warning("获取 B站 buvid3/buvid4 设备指纹失败，继续后续请求: %s", exc)


async def _get_wbi_keys(client: httpx.AsyncClient, *, force_refresh: bool = False) -> tuple[str, str]:
    """
    获取当日 WBI 签名所需的 `(img_key, sub_key)`（带内存日期缓存）。
    注意：未登录状态下 `/x/web-interface/nav` 会返回 `code == -101`，但 `data.wbi_img` 依然有效。
    """
    today_key = datetime.datetime.now(_CHINA_TZ).strftime("%Y-%m-%d")
    if not force_refresh and today_key in _WBI_KEY_CACHE:
        return _WBI_KEY_CACHE[today_key]

    resp = await client.get("https://api.bilibili.com/x/web-interface/nav")
    resp.raise_for_status()
    payload = resp.json()
    data = payload.get("data") or {}
    wbi_img = data.get("wbi_img") or {}
    img_url = str(wbi_img.get("img_url") or "").strip()
    sub_url = str(wbi_img.get("sub_url") or "").strip()
    if not img_url or not sub_url:
        raise RuntimeError(
            f"无法从 B站 nav 接口提取 WBI 密钥 (code={payload.get('code')}, message={payload.get('message')})"
        )

    img_key = _extract_wbi_key_from_url(img_url)
    sub_key = _extract_wbi_key_from_url(sub_url)
    if len(img_key + sub_key) < 64:
        raise RuntimeError("B站 返回的 WBI 密钥格式异常")

    _WBI_KEY_CACHE[today_key] = (img_key, sub_key)
    return img_key, sub_key


def _normalize_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith("//"):
        return f"https:{u}"
    if u.startswith("http://"):
        return "https://" + u[len("http://") :]
    return u


def _format_publish_date(timestamp_val: Any) -> str:
    try:
        ts = int(timestamp_val)
        if ts > 0:
            return datetime.datetime.fromtimestamp(ts, tz=_CHINA_TZ).strftime("%Y-%m-%d")
    except (ValueError, TypeError, OSError):
        pass
    return ""


async def _fetch_video_tags(client: httpx.AsyncClient, *, bvid: str, aid: int, cid: int) -> list[str]:
    """获取视频标签列表，失败时优雅降级为空列表不阻断主流程。"""
    endpoints: list[tuple[str, dict[str, Any]]] = []
    if aid:
        tag_params: dict[str, Any] = {"aid": aid}
        if cid:
            tag_params["cid"] = cid
        endpoints.append(("https://api.bilibili.com/x/web-interface/view/detail/tag", tag_params))
    if bvid:
        endpoints.append(("https://api.bilibili.com/x/tag/archive/tags", {"bvid": bvid}))

    for url, params in endpoints:
        try:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("code") == 0 and isinstance(payload.get("data"), list):
                tags: list[str] = []
                for item in payload["data"]:
                    if isinstance(item, dict):
                        name = str(item.get("tag_name") or "").strip()
                        if name and name not in tags:
                            tags.append(name)
                return tags
        except Exception as exc:
            logger.warning("获取视频标签接口 (%s) 异常，尝试降级: %s", url, exc)
    return []


def _extract_reply_text(reply: Any) -> tuple[Optional[int], str]:
    if not isinstance(reply, dict):
        return None, ""
    rpid_raw = reply.get("rpid")
    rpid = int(rpid_raw) if isinstance(rpid_raw, int) or (isinstance(rpid_raw, str) and rpid_raw.isdigit()) else None
    content = reply.get("content")
    if not isinstance(content, dict):
        return rpid, ""
    msg = str(content.get("message") or "").strip()
    return rpid, msg


async def _fetch_top_comments(
    client: httpx.AsyncClient,
    *,
    aid: int,
    img_key: str,
    sub_key: str,
) -> list[str]:
    """
    调用 `/x/v2/reply/wbi/main` (`type=1`, `oid=aid`, `mode=3` 按热度) 提取置顶评论及前 8 条热门评论。
    未登录受限或触发风控时优雅降级返回已采集内容并记录日志。
    """
    if not aid:
        return []

    try:
        signed_params = enc_wbi({"type": 1, "oid": aid, "mode": 3}, img_key, sub_key)
        resp = await client.get("https://api.bilibili.com/x/v2/reply/wbi/main", params=signed_params)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") != 0:
            logger.warning(
                "获取 B站 评论区受限或失败 (aid=%s, code=%s, message=%s)，已降级为空评论列表",
                aid,
                payload.get("code"),
                payload.get("message"),
            )
            return []

        data = payload.get("data") or {}
        comments: list[str] = []
        seen_rpids: set[int] = set()

        # 1. 提取置顶评论（兼容 data.top_replies、data.upper.top 与 data.top.upper）
        pinned_candidates: list[Any] = []
        top_replies = data.get("top_replies")
        if isinstance(top_replies, list):
            pinned_candidates.extend(top_replies)

        upper_obj = data.get("upper")
        if isinstance(upper_obj, dict) and isinstance(upper_obj.get("top"), dict):
            pinned_candidates.append(upper_obj["top"])

        top_obj = data.get("top")
        if isinstance(top_obj, dict) and isinstance(top_obj.get("upper"), dict):
            pinned_candidates.append(top_obj["upper"])

        for pin in pinned_candidates:
            rpid, msg = _extract_reply_text(pin)
            if not msg:
                continue
            if rpid is not None:
                if rpid in seen_rpids:
                    continue
                seen_rpids.add(rpid)
            formatted = f"[置顶] {msg}"
            if formatted not in comments:
                comments.append(formatted)

        # 2. 提取前 8 条热门评论
        replies = data.get("replies")
        if isinstance(replies, list):
            hot_idx = 1
            for rep in replies:
                if hot_idx > 8:
                    break
                rpid, msg = _extract_reply_text(rep)
                if not msg:
                    continue
                if rpid is not None:
                    if rpid in seen_rpids:
                        continue
                    seen_rpids.add(rpid)
                comments.append(f"[热评{hot_idx}] {msg}")
                hot_idx += 1

        return comments
    except Exception as exc:
        logger.warning("获取 B站 评论区发生异常 (aid=%s)，优雅降级: %s", aid, exc)
        return []


async def fetch_video_context(
    url_or_bv: str,
    *,
    proxy_url: str = "",
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> VideoContext:
    """
    采集单个 B站 视频（或指定分 P）的完整页面上下文、标签与热门/置顶评论。
    """
    saved_cookies = load_saved_cookies()
    async with _build_client(proxy_url=proxy_url, cookies=saved_cookies, transport=transport) as client:
        bvid, aid, page = await resolve_bilibili_target(url_or_bv, client=client)
        await _ensure_finger_cookies(client)
        img_key, sub_key = await _get_wbi_keys(client)

        view_params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": aid}
        signed_view_params = enc_wbi(view_params, img_key, sub_key)
        resp = await client.get(
            "https://api.bilibili.com/x/web-interface/wbi/view",
            params=signed_view_params,
        )
        resp.raise_for_status()
        payload = resp.json()

        # 若当日 WBI 密钥中途轮换导致 -403/-352，强制刷新一次重试
        if payload.get("code") in (-403, -352):
            img_key, sub_key = await _get_wbi_keys(client, force_refresh=True)
            signed_view_params = enc_wbi(view_params, img_key, sub_key)
            resp = await client.get(
                "https://api.bilibili.com/x/web-interface/wbi/view",
                params=signed_view_params,
            )
            resp.raise_for_status()
            payload = resp.json()

        if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
            raise RuntimeError(
                f"获取 B站 视频信息失败 (code={payload.get('code')}): {payload.get('message') or '未知错误'}"
            )

        data: dict[str, Any] = payload["data"]
        resolved_bvid = str(data.get("bvid") or bvid or "").strip()
        resolved_aid = int(data.get("aid") or aid or 0)
        video_title = str(data.get("title") or "").strip()

        owner = data.get("owner") if isinstance(data.get("owner"), dict) else {}
        uploader_name = str(owner.get("name") or "").strip()
        uploader_mid = int(owner.get("mid") or 0)

        raw_desc = str(data.get("desc") or "").strip()
        description = "" if raw_desc == "-" else raw_desc

        publish_date = _format_publish_date(data.get("pubdate") or data.get("ctime"))
        cover_url = _normalize_url(str(data.get("pic") or ""))

        ugc_season = data.get("ugc_season") if isinstance(data.get("ugc_season"), dict) else {}
        collection_title = str(ugc_season.get("title") or "").strip()

        # 定位目标分 P
        pages = data.get("pages") if isinstance(data.get("pages"), list) else []
        cid = int(data.get("cid") or 0)
        duration_sec = int(data.get("duration") or 0)
        page_title = ""

        if pages:
            matched_page: Optional[dict[str, Any]] = None
            for p_item in pages:
                if isinstance(p_item, dict) and int(p_item.get("page") or 0) == page:
                    matched_page = p_item
                    break
            if matched_page is None:
                if 1 <= page <= len(pages) and isinstance(pages[page - 1], dict):
                    matched_page = pages[page - 1]
                else:
                    raise ValueError(f"视频共有 {len(pages)} 个分P，请求的分P p={page} 超出范围")

            cid = int(matched_page.get("cid") or cid)
            duration_sec = int(matched_page.get("duration") or duration_sec)
            raw_part = str(matched_page.get("part") or "").strip()
            # 多 P 视频始终保留分 P 标题；单 P 视频仅当分 P 名有实际区分意义时保留
            if len(pages) > 1:
                page_title = raw_part
            elif raw_part and raw_part != video_title:
                page_title = raw_part

        webpage_url = (
            f"https://www.bilibili.com/video/{resolved_bvid}"
            if resolved_bvid
            else f"https://www.bilibili.com/video/av{resolved_aid}"
        )
        if page > 1:
            webpage_url = f"{webpage_url}?p={page}"

        tags = await _fetch_video_tags(client, bvid=resolved_bvid, aid=resolved_aid, cid=cid)
        top_comments = await _fetch_top_comments(
            client,
            aid=resolved_aid,
            img_key=img_key,
            sub_key=sub_key,
        )

        return VideoContext(
            bvid=resolved_bvid,
            aid=resolved_aid,
            cid=cid,
            page=page,
            page_title=page_title,
            video_title=video_title,
            uploader_name=uploader_name,
            uploader_mid=uploader_mid,
            collection_title=collection_title,
            publish_date=publish_date,
            duration_sec=duration_sec,
            description=description,
            tags=tags,
            top_comments=top_comments,
            cover_url=cover_url,
            webpage_url=webpage_url,
        )


async def download_cover_bytes(
    cover_url: str,
    *,
    proxy_url: str = "",
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> bytes:
    """携带 B站 Referer 下载原始视频封面图片字节。"""
    normalized = _normalize_url(cover_url)
    if not normalized:
        raise ValueError("封面图片链接为空")

    async with _build_client(proxy_url=proxy_url, transport=transport) as client:
        resp = await client.get(normalized, follow_redirects=True)
        resp.raise_for_status()
        return resp.content


def _collect_stream_urls(item: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for key in ("baseUrl", "base_url", "url"):
        val = str(item.get(key) or "").strip()
        if val and val not in urls:
            urls.append(val)
    for key in ("backupUrl", "backup_url"):
        raw_list = item.get(key)
        if isinstance(raw_list, list):
            for u in raw_list:
                s = str(u or "").strip()
                if s and s not in urls:
                    urls.append(s)
    return urls


def select_best_avc_dash_video(
    playurl_data: dict[str, Any],
    *,
    target_qn: int = 64,
) -> dict[str, Any]:
    """
    从 B站 `playurl` 返回的 `data` 中挑选最适合浏览器 `<video>` 原生硬解的纯画面流：
    1. 优先从 `dash.video` 中筛选 H.264 / AVC (`codecid == 7` 或 `codecs` 以 `avc1` 开头)；
    2. 优先取 `id <= target_qn` 中清晰度最高的一档（默认 720P `qn=64` → 480P `32` → 360P `16`）；
       若全部高于 `target_qn`，取最低的一档以节省带宽；
    3. 若无 `dash.video`，回退 `durl[0]` 渐进式 MP4。
    """
    dash = playurl_data.get("dash")
    dash_videos = dash.get("video") if isinstance(dash, dict) else None
    if isinstance(dash_videos, list) and dash_videos:
        valid_items = [
            v for v in dash_videos if isinstance(v, dict) and _collect_stream_urls(v)
        ]
        if valid_items:
            avc_items = [
                v
                for v in valid_items
                if int(v.get("codecid") or 0) == 7
                or str(v.get("codecs") or "").strip().lower().startswith("avc1")
            ]
            pool = avc_items if avc_items else valid_items
            under_or_eq = [v for v in pool if int(v.get("id") or 0) <= target_qn]
            if under_or_eq:
                chosen = max(
                    under_or_eq,
                    key=lambda v: (int(v.get("id") or 0), int(v.get("bandwidth") or 0)),
                )
            else:
                chosen = min(
                    pool,
                    key=lambda v: (int(v.get("id") or 0), int(v.get("bandwidth") or 0)),
                )
            urls = _collect_stream_urls(chosen)
            return {
                "urls": urls,
                "qn": int(chosen.get("id") or 0),
                "codecid": int(chosen.get("codecid") or 0),
                "mime": str(chosen.get("mimeType") or chosen.get("mime_type") or "video/mp4"),
            }

    durl = playurl_data.get("durl")
    if isinstance(durl, list) and durl and isinstance(durl[0], dict):
        urls = _collect_stream_urls(durl[0])
        if urls:
            return {
                "urls": urls,
                "qn": int(playurl_data.get("quality") or 0),
                "codecid": 7,
                "mime": "video/mp4",
            }

    raise RuntimeError("B站 playurl 接口未返回可用的视频画面流")


async def resolve_bilibili_video_stream_url(
    bvid: str,
    cid: int,
    *,
    aid: int = 0,
    target_qn: int = 64,
    proxy_url: str = "",
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> dict[str, Any]:
    """
    通过 B站 WBI `/x/player/wbi/playurl` 获取 720P H.264/AVC 纯画面流直链（供本地 Range 代理播放）。
    """
    if not bvid and not aid:
        raise ValueError("缺少视频 bvid / aid，无法获取视频画面流")
    if cid <= 0:
        raise ValueError("缺少有效的视频 cid，无法获取视频画面流")

    cookies = load_saved_cookies()
    async with _build_client(proxy_url=proxy_url, cookies=cookies, transport=transport) as client:
        await _ensure_device_fingerprint(client)
        img_key, sub_key = await get_wbi_keys(client)

        params: dict[str, Any] = {
            "cid": int(cid),
            "qn": int(target_qn),
            "fnval": 16,
            "fnver": 0,
            "fourk": 0,
        }
        if bvid:
            params["bvid"] = bvid.strip()
        else:
            params["avid"] = int(aid)

        signed = enc_wbi(params, img_key, sub_key)
        resp = await client.get(
            "https://api.bilibili.com/x/player/wbi/playurl",
            params=signed,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or payload.get("code") != 0:
            msg = payload.get("message") if isinstance(payload, dict) else "响应格式异常"
            raise RuntimeError(f"获取 B站 视频画面流失败：{msg}")

        data = payload.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("B站 playurl 响应缺少 data 字段")
        return select_best_avc_dash_video(data, target_qn=target_qn)
