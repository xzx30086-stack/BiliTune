"""B站 Web 扫码登录、账号信息、收藏夹管理及批量链接展开服务。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.parse
from pathlib import Path
from typing import Any, Optional

import httpx

from app.models import (
    AccountStatus,
    ExpandItem,
    ExpandResult,
    FavFolder,
    QrLoginPoll,
    QrLoginStart,
)
from app.services import bilibili

logger = logging.getLogger(__name__)

_FAV_FID_URL_RE = re.compile(
    r"https?://(?:space\.bilibili\.com/\d+/favlist\?[^\s#]*?\bfid=(\d+)|(?:www\.)?bilibili\.com/(?:medialist/detail|list)/ml(\d+))",
    re.IGNORECASE,
)
_COLLECTION_URL_RE = re.compile(
    r"https?://space\.bilibili\.com/(\d+)/(?:channel/collectiondetail\?[^\s#]*?\bsid=(\d+)|lists/(\d+))",
    re.IGNORECASE,
)
_EXPLICIT_P_RE = re.compile(r"[?&]p=\d+", re.IGNORECASE)

_COOKIE_KEYS_TO_PERSIST = (
    "SESSDATA",
    "bili_jct",
    "DedeUserID",
    "DedeUserID__ckMd5",
    "sid",
    "buvid3",
    "buvid4",
    "b_nut",
)

# 收藏夹/合集翻页间隔与 412 风控退避参数（单测可 monkeypatch 为 0 以加速）
_PAGE_PACE_DELAY_SEC = 0.45
_RETRY_412_BASE_DELAY_SEC = 1.2
_SPACE_HEADERS = {
    "Referer": "https://space.bilibili.com/",
    "Origin": "https://space.bilibili.com",
}


async def _get_with_412_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    action: str = "请求 B站 接口",
    max_retries: int = 3,
) -> httpx.Response:
    """带 HTTP 412 风控退避与设备指纹自动刷新的 GET 请求封装。"""
    for attempt in range(max_retries + 1):
        resp = await client.get(url, params=params, headers=headers)
        if resp.status_code != 412:
            resp.raise_for_status()
            return resp
        if attempt >= max_retries:
            break
        wait_sec = _RETRY_412_BASE_DELAY_SEC * (attempt + 1)
        logger.warning(
            "%s触发 B站 412 风控 (第 %d/%d 次)，刷新设备指纹并在 %.1fs 后重试: %s",
            action,
            attempt + 1,
            max_retries,
            wait_sec,
            url,
        )
        await bilibili._ensure_finger_cookies(client, force_refresh=True)
        if wait_sec > 0:
            await asyncio.sleep(wait_sec)
    raise RuntimeError(
        f"{action}触发 B站 风控限流 (HTTP 412)，请稍等几秒后重试（建议确认已登录 B站 账号）"
    )


def _save_cookies_atomic(cookies: dict[str, str]) -> None:
    path = bilibili.get_cookies_json_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _raise_if_bili_error(payload: dict[str, Any], action: str) -> None:
    code = payload.get("code")
    if code != 0:
        msg = str(payload.get("message") or payload.get("msg") or "未知错误")
        raise RuntimeError(f"{action}失败 (code={code}): {msg}")


async def create_qr_login(
    client: Optional[httpx.AsyncClient] = None,
) -> QrLoginStart:
    """申请 B站 Web 端扫码登录二维码。"""
    owns_client = client is None
    active_client = client or bilibili._build_client()
    try:
        resp = await active_client.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
        )
        resp.raise_for_status()
        payload = resp.json()
        _raise_if_bili_error(payload, "生成 B站 登录二维码")
        data = payload.get("data") or {}
        qr_url = str(data.get("url") or "").strip()
        qrcode_key = str(data.get("qrcode_key") or "").strip()
        if not qr_url or not qrcode_key:
            raise RuntimeError("B站 返回的二维码数据不完整")
        return QrLoginStart(qrcode_key=qrcode_key, url=qr_url, qr_image_data_url="")
    finally:
        if owns_client:
            await active_client.aclose()


async def poll_qr_login(
    qrcode_key: str,
    client: Optional[httpx.AsyncClient] = None,
) -> QrLoginPoll:
    """轮询扫码状态；登录成功时从 Set-Cookie 提取凭据并补全 buvid 后落盘。"""
    key = (qrcode_key or "").strip()
    if not key:
        return QrLoginPoll(status="error", message="缺少 qrcode_key")

    owns_client = client is None
    active_client = client or bilibili._build_client()
    try:
        resp = await active_client.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
            params={"qrcode_key": key},
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") != 0:
            return QrLoginPoll(
                status="error",
                message=f"查询扫码状态失败 (code={payload.get('code')}): {payload.get('message') or '未知错误'}",
            )

        data = payload.get("data") or {}
        scan_code = int(data.get("code", -1))

        if scan_code == 86101:
            return QrLoginPoll(status="waiting_scan", message="请使用 B站 App 扫描二维码")
        if scan_code == 86090:
            return QrLoginPoll(status="waiting_confirm", message="已扫码，请在手机上确认登录")
        if scan_code == 86038:
            return QrLoginPoll(status="expired", message="二维码已过期，请刷新后重试")
        if scan_code != 0:
            msg = str(data.get("message") or f"未知状态码 {scan_code}")
            return QrLoginPoll(status="error", message=msg)

        # 严格从 HTTP Set-Cookie / CookieJar 提取，禁止切分 data.url
        extracted: dict[str, str] = {}
        for k in _COOKIE_KEYS_TO_PERSIST:
            val = resp.cookies.get(k) or active_client.cookies.get(k) or ""
            if str(val).strip():
                extracted[k] = str(val).strip()

        if not extracted.get("SESSDATA") or not extracted.get("bili_jct"):
            return QrLoginPoll(
                status="error",
                message="登录确认未返回有效 Cookie（缺少 SESSDATA 或 bili_jct），请重新扫码",
            )

        for k, v in extracted.items():
            active_client.cookies.set(k, v, domain=".bilibili.com")

        # 补齐 buvid3 / buvid4 设备指纹防风控
        await bilibili._ensure_finger_cookies(active_client)
        for fp_key in ("buvid3", "buvid4", "b_nut"):
            fp_val = active_client.cookies.get(fp_key)
            if fp_val and str(fp_val).strip():
                extracted[fp_key] = str(fp_val).strip()

        refresh_token = str(data.get("refresh_token") or "").strip()
        if refresh_token:
            extracted["refresh_token"] = refresh_token

        _save_cookies_atomic(extracted)
        bilibili.clear_bili_caches()
        return QrLoginPoll(status="success", message="登录成功")
    except Exception as exc:
        logger.warning("轮询扫码状态异常: %s", exc)
        return QrLoginPoll(status="error", message=f"轮询异常：{exc}")
    finally:
        if owns_client:
            await active_client.aclose()


async def get_account_status(
    client: Optional[httpx.AsyncClient] = None,
) -> AccountStatus:
    """获取当前登录账号信息及大会员状态。"""
    cookies = bilibili.load_saved_cookies()
    if not cookies.get("SESSDATA"):
        return AccountStatus(logged_in=False)

    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        resp = await active_client.get("https://api.bilibili.com/x/web-interface/nav")
        resp.raise_for_status()
        payload = resp.json()
        data = payload.get("data") or {}
        if payload.get("code") != 0 or not data.get("isLogin"):
            return AccountStatus(logged_in=False)

        vip_label_obj = data.get("vip_label") if isinstance(data.get("vip_label"), dict) else {}
        vip_status = int(data.get("vipStatus") or 0)
        vip_active = vip_status == 1
        vip_label = str(vip_label_obj.get("text") or ("大会员" if vip_active else "")).strip()

        return AccountStatus(
            logged_in=True,
            mid=int(data.get("mid") or 0),
            uname=str(data.get("uname") or "").strip(),
            face=bilibili._normalize_url(str(data.get("face") or "")),
            vip_active=vip_active,
            vip_label=vip_label,
        )
    except Exception as exc:
        logger.warning("检查 B站 登录状态失败: %s", exc)
        return AccountStatus(logged_in=False)
    finally:
        if owns_client:
            await active_client.aclose()


def logout() -> None:
    """清除本地保存的 B站 登录 Cookie 与 Netscape Cookie 文件。"""
    json_path = bilibili.get_cookies_json_path()
    txt_path = json_path.parent / "bili_cookies.txt"
    for p in (json_path, txt_path):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass
    bilibili.clear_bili_caches()


def _require_logged_in_cookies() -> dict[str, str]:
    cookies = bilibili.load_saved_cookies()
    if not cookies.get("SESSDATA") or not cookies.get("bili_jct"):
        raise PermissionError("请先扫码登录 B站 账号")
    return cookies


async def _resolve_mid_for_fav(
    client: httpx.AsyncClient,
    cookies: dict[str, str],
) -> int:
    mid_raw = cookies.get("DedeUserID") or ""
    if mid_raw.isdigit() and int(mid_raw) > 0:
        return int(mid_raw)
    status = await get_account_status(client=client)
    if not status.logged_in or not status.mid:
        raise PermissionError("B站 登录状态已失效，请重新扫码登录")
    return status.mid


async def list_my_fav_folders(
    client: Optional[httpx.AsyncClient] = None,
) -> list[FavFolder]:
    """获取当前登录账号创建的全部收藏夹列表。"""
    cookies = _require_logged_in_cookies()
    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        await bilibili._ensure_finger_cookies(active_client)
        mid = await _resolve_mid_for_fav(active_client, cookies)
        resp = await _get_with_412_retry(
            active_client,
            "https://api.bilibili.com/x/v3/fav/folder/created/list-all",
            params={"up_mid": mid},
            headers=_SPACE_HEADERS,
            action="获取收藏夹列表",
        )
        payload = resp.json()
        _raise_if_bili_error(payload, "获取收藏夹列表")
        data = payload.get("data") or {}
        raw_list = data.get("list") if isinstance(data.get("list"), list) else []
        folders: list[FavFolder] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            folders.append(
                FavFolder(
                    media_id=int(item.get("id") or 0),
                    title=str(item.get("title") or "默认收藏夹").strip(),
                    media_count=int(item.get("media_count") or 0),
                )
            )
        return folders
    finally:
        if owns_client:
            await active_client.aclose()


def _parse_fav_medias(medias: Any) -> list[ExpandItem]:
    items: list[ExpandItem] = []
    if not isinstance(medias, list):
        return items
    for m in medias:
        if not isinstance(m, dict):
            continue
        if int(m.get("type") or 0) != 2:
            continue
        title = str(m.get("title") or "").strip()
        attr = int(m.get("attr") or 0)
        if attr != 0 or title == "已失效视频":
            continue
        bvid = str(m.get("bvid") or m.get("bv_id") or "").strip()
        if not bvid:
            continue
        upper = m.get("upper") if isinstance(m.get("upper"), dict) else {}
        items.append(
            ExpandItem(
                bvid=bvid,
                aid=int(m.get("id") or 0),
                page=1,
                title=title,
                part_title="",
                cover=bilibili._normalize_url(str(m.get("cover") or "")),
                uploader_name=str(upper.get("name") or "").strip(),
                duration_sec=int(m.get("duration") or 0),
            )
        )
    return items


async def fetch_fav_folder_page(
    media_id: int,
    page: int = 1,
    page_size: int = 20,
    client: Optional[httpx.AsyncClient] = None,
) -> ExpandResult:
    """按页拉取指定收藏夹单页有效视频条目（默认每页 20 条，显著降低大收藏夹加载耗时与 412 风控概率）。"""
    pn = max(1, int(page or 1))
    ps = max(1, min(int(page_size or 20), 20))
    cookies = bilibili.load_saved_cookies()
    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        await bilibili._ensure_finger_cookies(active_client)
        resp = await _get_with_412_retry(
            active_client,
            "https://api.bilibili.com/x/v3/fav/resource/list",
            params={
                "media_id": media_id,
                "pn": pn,
                "ps": ps,
                "platform": "web",
            },
            headers=_SPACE_HEADERS,
            action="读取收藏夹内容",
        )
        payload = resp.json()
        _raise_if_bili_error(payload, "读取收藏夹内容")
        data = payload.get("data") or {}
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        folder_title = str(info.get("title") or "").strip() or f"收藏夹 {media_id}"
        total_count = int(info.get("media_count") or 0)
        medias = data.get("medias") if isinstance(data.get("medias"), list) else []
        items = _parse_fav_medias(medias)
        has_more = bool(data.get("has_more")) and bool(medias)

        return ExpandResult(
            kind="favorite",
            title=folder_title,
            source_fav_media_id=media_id,
            items=items,
            page=pn,
            page_size=ps,
            has_more=has_more,
            total_count=total_count,
        )
    finally:
        if owns_client:
            await active_client.aclose()


async def fetch_fav_folder_detail(
    media_id: int,
    max_items: int = 1000,
    client: Optional[httpx.AsyncClient] = None,
) -> ExpandResult:
    """拉取指定收藏夹标题与有效视频条目（自动过滤失效或非视频条目）。"""
    cookies = bilibili.load_saved_cookies()
    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        await bilibili._ensure_finger_cookies(active_client)
        items: list[ExpandItem] = []
        folder_title = f"收藏夹 {media_id}"
        max_pages = 50
        pn = 1

        while pn <= max_pages and len(items) < max_items:
            if pn > 1 and _PAGE_PACE_DELAY_SEC > 0:
                await asyncio.sleep(_PAGE_PACE_DELAY_SEC)
            resp = await _get_with_412_retry(
                active_client,
                "https://api.bilibili.com/x/v3/fav/resource/list",
                params={
                    "media_id": media_id,
                    "pn": pn,
                    "ps": 20,
                    "platform": "web",
                },
                headers=_SPACE_HEADERS,
                action="读取收藏夹内容",
            )
            payload = resp.json()
            _raise_if_bili_error(payload, "读取收藏夹内容")
            data = payload.get("data") or {}

            if pn == 1:
                info = data.get("info") if isinstance(data.get("info"), dict) else {}
                raw_title = str(info.get("title") or "").strip()
                if raw_title:
                    folder_title = raw_title

            medias = data.get("medias") if isinstance(data.get("medias"), list) else []
            for m in medias:
                if not isinstance(m, dict):
                    continue
                if int(m.get("type") or 0) != 2:
                    continue
                title = str(m.get("title") or "").strip()
                attr = int(m.get("attr") or 0)
                if attr != 0 or title == "已失效视频":
                    continue
                bvid = str(m.get("bvid") or m.get("bv_id") or "").strip()
                if not bvid:
                    continue
                upper = m.get("upper") if isinstance(m.get("upper"), dict) else {}
                items.append(
                    ExpandItem(
                        bvid=bvid,
                        aid=int(m.get("id") or 0),
                        page=1,
                        title=title,
                        part_title="",
                        cover=bilibili._normalize_url(str(m.get("cover") or "")),
                        uploader_name=str(upper.get("name") or "").strip(),
                        duration_sec=int(m.get("duration") or 0),
                    )
                )
                if len(items) >= max_items:
                    break

            if not data.get("has_more") or not medias:
                break
            pn += 1

        return ExpandResult(
            kind="favorite",
            title=folder_title,
            source_fav_media_id=media_id,
            items=items,
        )
    finally:
        if owns_client:
            await active_client.aclose()


async def list_fav_folder_items(
    media_id: int,
    max_items: int = 1000,
    client: Optional[httpx.AsyncClient] = None,
) -> list[ExpandItem]:
    """拉取指定收藏夹内全部有效视频条目。"""
    result = await fetch_fav_folder_detail(media_id, max_items=max_items, client=client)
    return result.items


async def move_fav_resources(
    src_media_id: int,
    tar_media_id: int,
    aids: list[int],
    client: Optional[httpx.AsyncClient] = None,
) -> None:
    """将指定视频从待入库收藏夹移动到出库收藏夹，必要时回退为复制+删除。"""
    clean_aids = [int(a) for a in aids if int(a) > 0]
    if not clean_aids:
        return
    if src_media_id == tar_media_id:
        raise RuntimeError("待入库收藏夹与出库收藏夹不能相同")

    cookies = _require_logged_in_cookies()
    bili_jct = cookies["bili_jct"]
    resources_str = ",".join(f"{aid}:2" for aid in clean_aids)

    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        await bilibili._ensure_finger_cookies(active_client)
        mid = await _resolve_mid_for_fav(active_client, cookies)
        form_data = {
            "resources": resources_str,
            "src_media_id": str(src_media_id),
            "tar_media_id": str(tar_media_id),
            "mid": str(mid),
            "platform": "web",
            "csrf": bili_jct,
        }
        resp = await active_client.post(
            "https://api.bilibili.com/x/v3/fav/resource/move",
            data=form_data,
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") == 0:
            return

        move_err = f"code={payload.get('code')}: {payload.get('message') or 'move 失败'}"
        logger.warning("收藏夹 move 接口返回异常 (%s)，尝试 copy + batch-del 回退", move_err)

        copy_resp = await active_client.post(
            "https://api.bilibili.com/x/v3/fav/resource/copy",
            data=form_data,
        )
        copy_resp.raise_for_status()
        copy_payload = copy_resp.json()
        _raise_if_bili_error(copy_payload, "复制到出库收藏夹")

        del_resp = await active_client.post(
            "https://api.bilibili.com/x/v3/fav/resource/batch-del",
            data={
                "resources": resources_str,
                "media_id": str(src_media_id),
                "platform": "web",
                "csrf": bili_jct,
            },
        )
        del_resp.raise_for_status()
        del_payload = del_resp.json()
        _raise_if_bili_error(del_payload, "从待入库收藏夹移出")
    finally:
        if owns_client:
            await active_client.aclose()


async def _fetch_collection_result(
    mid: int,
    season_id: int,
    client: httpx.AsyncClient,
) -> ExpandResult:
    items: list[ExpandItem] = []
    collection_title = f"合集 {season_id}"
    page_num = 1
    page_size = 30
    max_pages = 50

    while page_num <= max_pages:
        if page_num > 1 and _PAGE_PACE_DELAY_SEC > 0:
            await asyncio.sleep(_PAGE_PACE_DELAY_SEC)
        resp = await _get_with_412_retry(
            client,
            "https://api.bilibili.com/x/polymer/web-space/seasons_archives_list",
            params={
                "mid": mid,
                "season_id": season_id,
                "sort_reverse": "false",
                "page_num": page_num,
                "page_size": page_size,
            },
            headers=_SPACE_HEADERS,
            action="读取合集列表",
        )
        payload = resp.json()
        _raise_if_bili_error(payload, "读取合集列表")
        data = payload.get("data") or {}

        if page_num == 1:
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            raw_name = str(meta.get("name") or "").strip()
            if raw_name:
                collection_title = raw_name

        archives = data.get("archives") if isinstance(data.get("archives"), list) else []
        for arc in archives:
            if not isinstance(arc, dict):
                continue
            bvid = str(arc.get("bvid") or "").strip()
            if not bvid:
                continue
            items.append(
                ExpandItem(
                    bvid=bvid,
                    aid=int(arc.get("aid") or 0),
                    page=1,
                    title=str(arc.get("title") or "").strip(),
                    part_title="",
                    cover=bilibili._normalize_url(str(arc.get("pic") or "")),
                    uploader_name="",
                    duration_sec=int(arc.get("duration") or 0),
                )
            )

        page_info = data.get("page") if isinstance(data.get("page"), dict) else {}
        total = int(page_info.get("total") or 0)
        if not archives or len(items) >= total or len(archives) < page_size:
            break
        page_num += 1

    return ExpandResult(
        kind="collection",
        title=collection_title,
        source_fav_media_id=0,
        items=items,
    )


async def _resolve_video_with_explicit_p(
    text: str,
    client: httpx.AsyncClient,
) -> tuple[Optional[str], Optional[int], int, bool]:
    bvid, aid, initial_page, short_url = bilibili.parse_bilibili_input(text)
    if short_url is None:
        return bvid, aid, initial_page, bool(_EXPLICIT_P_RE.search(text))

    current_url = short_url
    for _ in range(6):
        resp = await client.get(current_url, follow_redirects=False)
        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location") or resp.headers.get("location")
            if not location:
                break
            next_url = urllib.parse.urljoin(current_url, location)
            try:
                r_bvid, r_aid, r_page, next_short = bilibili.parse_bilibili_input(next_url)
                if next_short is None:
                    explicit_p = bool(_EXPLICIT_P_RE.search(next_url) or _EXPLICIT_P_RE.search(text))
                    final_page = r_page if _EXPLICIT_P_RE.search(next_url) else initial_page
                    return r_bvid, r_aid, final_page, explicit_p
            except ValueError:
                pass
            current_url = next_url
        else:
            final_url = str(resp.url)
            r_bvid, r_aid, r_page, next_short = bilibili.parse_bilibili_input(final_url)
            if next_short is None:
                explicit_p = bool(_EXPLICIT_P_RE.search(final_url) or _EXPLICIT_P_RE.search(text))
                return r_bvid, r_aid, r_page, explicit_p
            break
    raise ValueError(f"短链重定向后仍未能提取到 B站 视频 BV/AV 号：{short_url}")


async def expand_input(
    text: str,
    client: Optional[httpx.AsyncClient] = None,
) -> ExpandResult:
    """将单视频/多P/合集/收藏夹输入统一展开为待勾选条目列表。"""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("请输入 B站 视频、合集或收藏夹链接")

    cookies = bilibili.load_saved_cookies()
    owns_client = client is None
    active_client = client or bilibili._build_client(cookies=cookies)
    try:
        await bilibili._ensure_finger_cookies(active_client)

        # 1. 收藏夹链接
        fav_match = _FAV_FID_URL_RE.search(cleaned)
        if fav_match:
            media_id = int(fav_match.group(1) or fav_match.group(2))
            return await fetch_fav_folder_detail(media_id, client=active_client)

        # 2. 合集链接
        col_match = _COLLECTION_URL_RE.search(cleaned)
        if col_match:
            mid = int(col_match.group(1))
            season_id = int(col_match.group(2) or col_match.group(3))
            return await _fetch_collection_result(mid, season_id, client=active_client)

        # 3. 单视频 / 多 P（含 b23 短链）
        bvid, aid, page, explicit_p = await _resolve_video_with_explicit_p(cleaned, active_client)
        img_key, sub_key = await bilibili._get_wbi_keys(active_client)
        view_params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": aid}
        signed = bilibili.enc_wbi(view_params, img_key, sub_key)
        resp = await active_client.get(
            "https://api.bilibili.com/x/web-interface/wbi/view",
            params=signed,
        )
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("code") in (-403, -352):
            img_key, sub_key = await bilibili._get_wbi_keys(active_client, force_refresh=True)
            signed = bilibili.enc_wbi(view_params, img_key, sub_key)
            resp = await active_client.get(
                "https://api.bilibili.com/x/web-interface/wbi/view",
                params=signed,
            )
            resp.raise_for_status()
            payload = resp.json()

        _raise_if_bili_error(payload, "获取视频详情")
        data = payload.get("data") or {}
        resolved_bvid = str(data.get("bvid") or bvid or "").strip()
        resolved_aid = int(data.get("aid") or aid or 0)
        video_title = str(data.get("title") or "").strip()
        cover_url = bilibili._normalize_url(str(data.get("pic") or ""))
        owner = data.get("owner") if isinstance(data.get("owner"), dict) else {}
        uploader_name = str(owner.get("name") or "").strip()
        pages = data.get("pages") if isinstance(data.get("pages"), list) else []

        if not explicit_p and len(pages) > 1:
            items: list[ExpandItem] = []
            for idx, p_item in enumerate(pages, start=1):
                if not isinstance(p_item, dict):
                    continue
                p_num = int(p_item.get("page") or idx)
                part_title = str(p_item.get("part") or f"P{p_num}").strip()
                items.append(
                    ExpandItem(
                        bvid=resolved_bvid,
                        aid=resolved_aid,
                        page=p_num,
                        title=video_title,
                        part_title=part_title,
                        cover=cover_url,
                        uploader_name=uploader_name,
                        duration_sec=int(p_item.get("duration") or 0),
                    )
                )
            return ExpandResult(
                kind="multi_page",
                title=video_title,
                source_fav_media_id=0,
                items=items,
            )

        # 单 P 或明确指定了 ?p=
        matched_part = ""
        duration_sec = int(data.get("duration") or 0)
        for p_item in pages:
            if isinstance(p_item, dict) and int(p_item.get("page") or 0) == page:
                raw_part = str(p_item.get("part") or "").strip()
                if len(pages) > 1 or (raw_part and raw_part != video_title):
                    matched_part = raw_part
                duration_sec = int(p_item.get("duration") or duration_sec)
                break

        return ExpandResult(
            kind="video",
            title=video_title,
            source_fav_media_id=0,
            items=[
                ExpandItem(
                    bvid=resolved_bvid,
                    aid=resolved_aid,
                    page=page,
                    title=video_title,
                    part_title=matched_part,
                    cover=cover_url,
                    uploader_name=uploader_name,
                    duration_sec=duration_sec,
                )
            ],
        )
    finally:
        if owns_client:
            await active_client.aclose()
