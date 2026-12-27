from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import Optional

import httpx
import segno
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import __version__
from app.config import (
    atomic_write_text,
    get_data_dir,
    get_project_root,
    get_temp_dir,
    load_settings,
    save_settings,
    sync_ingest_mode_flags,
)
from app.models import (
    AccountStatus,
    AiCorrectRequest,
    AlignerInstallRequest,
    AlignerStatus,
    AppSettings,
    BatchSubmitRequest,
    ConfirmTrackRequest,
    CoverMode,
    CreateGlobalRuleRequest,
    ExpandResult,
    FavFolder,
    FetchBiliSubtitleRequest,
    GlobalRule,
    IngestRecord,
    LyricsCandidate,
    LyricsExtractContextResult,
    LyricsProofreadRequest,
    LyricsProofreadResult,
    LyricsSearchRequest,
    QrLoginPoll,
    QrLoginStart,
    RegexRuleItem,
    SubmitUrlRequest,
    TagPayload,
    TaskAlignProgress,
    TaskLyricsAlignRequest,
    TaskLyricsAlignResult,
    TrackDraft,
    TrackType,
    UpRule,
    VideoContext,
    compose_final_artist,
    compose_final_comment,
    compose_final_title,
)
from app.services import (
    aligner_host,
    bili_account,
    bilibili,
    cover,
    downloader,
    ingest_registry,
    llm_identifier,
    lyrics,
    namer,
    rule_memory,
    tagger,
    ytdlp_updater,
)

app = FastAPI(title="BiliTune Backend", version=__version__)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-BiliTune-Token"],
)

_MEDIA_TOKEN_QUERY_PATH_RE = re.compile(r"^/api/tasks/[^/]+/(?:audio|cover-preview|video-stream)$")


@app.middleware("http")
async def _local_auth_middleware(request: Request, call_next):
    expected_token = os.environ.get("BILITUNE_AUTH_TOKEN", "").strip()
    path = request.url.path
    if (
        expected_token
        and path.startswith("/api/")
        and path != "/api/health"
        and request.method != "OPTIONS"
    ):
        provided = (request.headers.get("X-BiliTune-Token") or "").strip()
        if not provided and _MEDIA_TOKEN_QUERY_PATH_RE.match(path):
            provided = (request.query_params.get("token") or "").strip()
        if not provided or not hmac.compare_digest(provided, expected_token):
            return JSONResponse(
                status_code=401,
                content={"detail": "未授权访问本地 BiliTune 服务"},
            )
    return await call_next(request)


TASKS: dict[str, TrackDraft] = {}
TASK_ORDER: list[str] = []
MAX_COVER_CACHE_ITEMS = 60
COVER_CACHE: OrderedDict[tuple[str, str], bytes] = OrderedDict()
TASK_ALIGN_PROGRESS: dict[str, dict] = {}
VIDEO_STREAM_CACHE: dict[str, dict] = {}
VIDEO_STREAM_CACHE_TTL_SEC = 45 * 60
ALLOWED_VIDEO_STREAM_QNS = {32, 64, 80}


def _evict_task_video_cache(task_id: str) -> None:
    prefix = f"{task_id}:"
    for key in [k for k in VIDEO_STREAM_CACHE if k == task_id or k.startswith(prefix)]:
        VIDEO_STREAM_CACHE.pop(key, None)


def _cache_cover_put(key: tuple[str, str], data: bytes) -> None:
    COVER_CACHE[key] = data
    COVER_CACHE.move_to_end(key)
    while len(COVER_CACHE) > MAX_COVER_CACHE_ITEMS:
        COVER_CACHE.popitem(last=False)


def _evict_task_cover_cache(task_id: str) -> None:
    for key in list(COVER_CACHE.keys()):
        if key[0] == task_id:
            COVER_CACHE.pop(key, None)


def _set_align_progress(
    task_id: str,
    *,
    running: bool,
    mode: str = "",
    stage: str = "",
    percent: int = 0,
    message: str = "",
    started_mono: Optional[float] = None,
    error: str = "",
) -> None:
    prev = TASK_ALIGN_PROGRESS.get(task_id) or {}
    s_mono = started_mono if started_mono is not None else float(prev.get("started_mono") or time.monotonic())
    elapsed = round(max(0.0, time.monotonic() - s_mono), 1)
    TASK_ALIGN_PROGRESS[task_id] = {
        "running": running,
        "mode": mode or str(prev.get("mode") or ""),
        "stage": stage,
        "percent": max(0, min(100, int(percent))),
        "message": message,
        "started_mono": s_mono,
        "elapsed_sec": elapsed,
        "error": error,
    }


def _get_align_progress(task_id: str) -> TaskAlignProgress:
    raw = TASK_ALIGN_PROGRESS.get(task_id)
    if not raw:
        return TaskAlignProgress()
    running = bool(raw.get("running", False))
    elapsed = (
        round(max(0.0, time.monotonic() - float(raw.get("started_mono") or time.monotonic())), 1)
        if running
        else float(raw.get("elapsed_sec") or 0.0)
    )
    return TaskAlignProgress(
        running=running,
        mode=str(raw.get("mode") or ""),
        stage=str(raw.get("stage") or ""),
        percent=int(raw.get("percent") or 0),
        message=str(raw.get("message") or ""),
        elapsed_sec=elapsed,
        error=str(raw.get("error") or ""),
    )


class TaskQueueManager:
    """并发限流队列：最多 2 并发，相邻任务间隔启动防 B站 风控。"""

    max_concurrency: int = 2
    min_interval_sec: float = 1.5

    def __init__(self) -> None:
        self._paused: bool = False
        self._pending: deque[tuple[str, str]] = deque()
        self._active: dict[str, asyncio.Task[None]] = {}
        self._last_launch_mono: float = 0.0
        self._launch_lock: Optional[asyncio.Lock] = None

    def _get_lock(self) -> asyncio.Lock:
        if self._launch_lock is None:
            self._launch_lock = asyncio.Lock()
        return self._launch_lock

    def reset_for_tests(self) -> None:
        for t in list(self._active.values()):
            if not t.done():
                t.cancel()
        self._active.clear()
        self._pending.clear()
        self._paused = False
        self._last_launch_mono = 0.0
        self._launch_lock = None

    def status(self) -> dict:
        return {
            "paused": self._paused,
            "active": len(self._active),
            "queued": len(self._pending),
        }

    def pause(self) -> dict:
        self._paused = True
        return {"paused": True}

    def resume(self) -> dict:
        self._paused = False
        self._pump()
        return {"paused": False}

    def remove(self, task_id: str) -> None:
        self._pending = deque((tid, u) for (tid, u) in self._pending if tid != task_id)
        running = self._active.get(task_id)
        if running and not running.done():
            running.cancel()

    def enqueue(self, task_id: str, url_or_bv: str) -> None:
        if task_id in self._active or any(tid == task_id for tid, _ in self._pending):
            return
        self._pending.append((task_id, url_or_bv))
        self._pump()

    def _pump(self) -> None:
        if self._paused:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        while not self._paused and len(self._active) < self.max_concurrency and self._pending:
            tid, target = self._pending.popleft()
            worker = loop.create_task(self._run_worker(tid, target))
            self._active[tid] = worker

    async def _run_worker(self, task_id: str, url_or_bv: str) -> None:
        try:
            async with self._get_lock():
                if self.min_interval_sec > 0 and self._last_launch_mono > 0:
                    elapsed = time.monotonic() - self._last_launch_mono
                    wait_sec = self.min_interval_sec - elapsed
                    if wait_sec > 0:
                        await asyncio.sleep(wait_sec)
                self._last_launch_mono = time.monotonic()

            await _run_ingest_pipeline(task_id, url_or_bv)
        except asyncio.CancelledError:
            pass
        finally:
            self._active.pop(task_id, None)
            self._pump()


QUEUE = TaskQueueManager()


def _tasks_store_path() -> Path:
    return get_data_dir() / "tasks_state.json"


def _persist_tasks() -> None:
    try:
        ordered = [TASKS[tid].model_dump() for tid in TASK_ORDER if tid in TASKS]
        atomic_write_text(
            _tasks_store_path(),
            json.dumps(ordered, ensure_ascii=False, indent=2),
        )
    except Exception:
        pass


def _load_persisted_tasks() -> None:
    path = _tasks_store_path()
    if not path.exists():
        return
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        for raw in items:
            draft = TrackDraft.model_validate(raw)
            if draft.status in ("queued", "fetching_info", "downloading", "identifying", "saving"):
                draft.status = "failed"
                draft.error = "上次运行中途退出，请点击重试"
            TASKS[draft.task_id] = draft
            TASK_ORDER.append(draft.task_id)
    except Exception:
        pass


_load_persisted_tasks()


@app.get("/api/health")
async def get_health() -> dict:
    settings = load_settings()
    binaries = downloader.check_binaries_status()
    return {
        "app": "bilitune",
        "status": "ok",
        "version": __version__,
        "api_key_configured": bool(settings.llm_api_key.strip()),
        "binaries": binaries,
        "aligner_installed": aligner_host.is_installed(),
    }


@app.get("/api/settings", response_model=AppSettings)
async def get_settings_endpoint() -> AppSettings:
    return load_settings()


@app.put("/api/settings", response_model=AppSettings)
async def update_settings_endpoint(new_settings: AppSettings) -> AppSettings:
    # 校验自定义正则是否合法
    if new_settings.filename_regex_pattern.strip():
        try:
            namer.render_filename_stem(
                new_settings.filename_template,
                title="测试",
                artist="艺术家",
                regex_pattern=new_settings.filename_regex_pattern,
                regex_replacement=new_settings.filename_regex_replacement,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if new_settings.filename_regex_rules:
        try:
            namer.render_filename_stem(
                new_settings.filename_template,
                title="测试",
                artist="艺术家",
                regex_rules=[
                    (r.pattern, r.replacement)
                    for r in new_settings.filename_regex_rules
                    if r.pattern.strip()
                ],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    sync_ingest_mode_flags(new_settings)
    if (
        new_settings.ingest_dedupe_mode == "fav_move"
        and new_settings.fav_inbox_media_id > 0
        and new_settings.fav_inbox_media_id == new_settings.fav_outbox_media_id
    ):
        raise HTTPException(
            status_code=400,
            detail="待入库收藏夹与出库收藏夹不能相同，请分别选择不同收藏夹",
        )
    return save_settings(new_settings)


@app.get("/api/up-rules", response_model=list[UpRule])
async def get_up_rules_endpoint() -> list[UpRule]:
    return rule_memory.list_up_rules()


@app.delete("/api/up-rules/{mid}")
async def delete_up_rule_endpoint(mid: int) -> dict:
    deleted = rule_memory.delete_up_rule(mid)
    return {"deleted": deleted}


@app.get("/api/global-rules", response_model=list[GlobalRule])
async def list_global_rules_endpoint() -> list[GlobalRule]:
    return rule_memory.list_global_rules()


@app.post("/api/global-rules", response_model=GlobalRule)
async def create_global_rule_endpoint(req: CreateGlobalRuleRequest) -> GlobalRule:
    try:
        return rule_memory.add_global_rule(req.rule_note, field_hint=req.field_hint)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/global-rules/{rule_id}")
async def delete_global_rule_endpoint(rule_id: str) -> dict:
    return {"deleted": rule_memory.delete_global_rule(rule_id)}


@app.post("/api/tasks/{task_id}/ai-correct")
async def ai_correct_task_endpoint(task_id: str, req: AiCorrectRequest) -> dict:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    instruction = req.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="请输入让 AI 修正的指令")

    settings = load_settings()
    saved_memory = ""
    if req.scope == "global":
        rule_memory.add_global_rule(instruction, field_hint=req.field)
        saved_memory = "已记住为全局规则（后续所有视频生效）"
    elif req.scope == "up":
        if draft.video.uploader_mid:
            rule_memory.append_up_rule_note(
                draft.video.uploader_mid,
                draft.video.uploader_name,
                instruction,
                example_video_title=draft.video.video_title,
            )
            saved_memory = f"已记住为 UP 主「{draft.video.uploader_name}」专属规则"
        else:
            saved_memory = "当前任务缺少 UP 主 ID，仅本次修正生效"
    else:
        saved_memory = "仅本次修正生效（未写入规则记忆）"

    up_rule = (
        rule_memory.get_up_rule(draft.video.uploader_mid)
        if settings.rule_memory_enabled
        else None
    )
    global_rules = (
        rule_memory.list_global_rules()
        if settings.rule_memory_enabled
        else []
    )
    correction_ctx = {
        "target_field": req.field,
        "instruction": instruction,
        "scope": req.scope,
        "current_values": req.current_values,
    }
    try:
        llm_res = await llm_identifier.identify_track_metadata(
            draft.video,
            settings,
            up_rule=up_rule,
            global_rules=global_rules,
            correction_context=correction_ctx,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI 修正失败：{exc}") from exc

    detected_type: TrackType = (
        "original" if llm_res.track_type.value == "original" else "arrangement"
    )
    draft.track_type = detected_type
    draft.original_title = llm_res.original_title.value
    draft.version_label = llm_res.version_label.value
    draft.arrangers = [] if detected_type == "original" else llm_res.arrangers.value
    draft.original_artists = llm_res.original_artists.value
    draft.source_work = llm_res.source_work.value
    draft.confidences = {
        "track_type": llm_res.track_type.confidence,
        "original_title": llm_res.original_title.confidence,
        "version_label": llm_res.version_label.confidence,
        "arrangers": llm_res.arrangers.confidence,
        "original_artists": llm_res.original_artists.confidence,
        "source_work": llm_res.source_work.confidence,
    }
    draft.evidences = {
        "track_type": llm_res.track_type.evidence,
        "original_title": llm_res.original_title.evidence,
        "version_label": llm_res.version_label.evidence,
        "arrangers": llm_res.arrangers.evidence,
        "original_artists": llm_res.original_artists.evidence,
        "source_work": llm_res.source_work.evidence,
    }
    _persist_tasks()

    # 若任务已入库，AI 纠偏后自动尝试同步更新已入库音频文件标签与文件名
    file_sync_warning = ""
    if draft.status == "completed" and draft.saved_output_path:
        try:
            await _sync_metadata_to_saved_file(draft, settings, cover_changed=False)
            _persist_tasks()
        except Exception as sync_exc:
            file_sync_warning = str(sync_exc)

    return {
        "task": draft.model_dump(),
        "saved_memory": saved_memory,
        "file_sync_warning": file_sync_warning,
    }


class PreviewFilenameRequest(BaseModel):
    track_type: TrackType = "arrangement"
    original_title: str = ""
    version_label: str = ""
    arrangers: list[str] = []
    original_artists: list[str] = []
    bvid: str = ""
    uploader: str = ""
    ext: str = "m4a"
    template: Optional[str] = None
    regex_pattern: Optional[str] = None
    regex_replacement: Optional[str] = None
    regex_rules: Optional[list[RegexRuleItem]] = None


@app.post("/api/preview-filename")
async def preview_filename_endpoint(req: PreviewFilenameRequest) -> dict:
    settings = load_settings()
    effective_arrangers = [] if req.track_type == "original" else req.arrangers
    final_title = compose_final_title(req.original_title, req.version_label)
    final_artist = compose_final_artist(effective_arrangers, req.original_artists)
    template = req.template if req.template is not None else settings.filename_template
    regex_pattern = (
        req.regex_pattern if req.regex_pattern is not None else settings.filename_regex_pattern
    )
    regex_replacement = (
        req.regex_replacement
        if req.regex_replacement is not None
        else settings.filename_regex_replacement
    )
    active_rules = (
        req.regex_rules if req.regex_rules is not None else settings.filename_regex_rules
    )
    regex_rule_pairs = [
        (r.pattern, r.replacement) for r in active_rules if r.enabled and r.pattern.strip()
    ]

    try:
        stem = namer.render_filename_stem(
            template,
            title=final_title,
            artist=final_artist,
            original_title=req.original_title.strip(),
            version=req.version_label.strip(),
            arranger="; ".join(a.strip() for a in effective_arrangers if a.strip()),
            original_artist="; ".join(a.strip() for a in req.original_artists if a.strip()),
            bvid=req.bvid.strip(),
            uploader=req.uploader.strip(),
            regex_pattern=regex_pattern,
            regex_replacement=regex_replacement,
            regex_rules=regex_rule_pairs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clean_ext = req.ext.lstrip(".") or "m4a"
    return {
        "final_title": final_title,
        "final_artist": final_artist,
        "filename": f"{stem}.{clean_ext}",
    }


@app.get("/api/tasks", response_model=list[TrackDraft])
async def list_tasks_endpoint() -> list[TrackDraft]:
    return [TASKS[tid] for tid in TASK_ORDER if tid in TASKS]


async def _run_ingest_pipeline(task_id: str, url_or_bv: str) -> None:
    draft = TASKS.get(task_id)
    if not draft:
        return

    settings = load_settings()
    task_dir = get_temp_dir() / task_id
    task_dir.mkdir(parents=True, exist_ok=True)

    try:
        if not settings.llm_api_key.strip():
            raise RuntimeError("请先在右上角「设置」中填写大模型 API Key（如 DeepSeek Key）后再开始识别。")

        # 1. 采集 B站 视频元数据与热门评论
        draft.status = "fetching_info"
        draft.progress_message = "正在采集视频信息与热评…"
        draft.error = None
        _persist_tasks()

        video_ctx = await bilibili.fetch_video_context(url_or_bv)
        draft.video = video_ctx
        draft.publish_date = video_ctx.publish_date

        # 下载原始封面
        if video_ctx.cover_url:
            try:
                cover_raw = await bilibili.download_cover_bytes(video_ctx.cover_url)
                raw_cover_file = task_dir / "cover_raw.jpg"
                raw_cover_file.write_bytes(cover_raw)
                draft.raw_cover_path = str(raw_cover_file)
            except Exception:
                pass

        # 2. 调用 yt-dlp 下载原始最高音质流 + ffmpeg 零转码重封装
        draft.status = "downloading"
        draft.progress_message = "正在下载原始最高音质音频流…"
        _persist_tasks()

        raw_audio_path, fmt_id, quality_label = await asyncio.to_thread(
            downloader.download_bilibili_audio,
            video_ctx,
            task_dir,
            prefer_dolby=settings.prefer_dolby,
            proxy_url=settings.proxy_url,
        )
        draft.raw_audio_path = str(raw_audio_path)
        draft.raw_audio_ext = raw_audio_path.suffix.lower()
        draft.stream_format_id = fmt_id
        draft.stream_quality_label = quality_label

        # 3. 调用大模型主动识别结构化歌曲信息（不联网，仅用视频信息+评论+可选 UP 主历史规则）
        draft.status = "identifying"
        draft.progress_message = "AI 正在分析标题与评论区识别歌曲信息…"
        _persist_tasks()

        up_rule = (
            rule_memory.get_up_rule(video_ctx.uploader_mid)
            if settings.rule_memory_enabled
            else None
        )
        global_rules = (
            rule_memory.list_global_rules()
            if settings.rule_memory_enabled
            else []
        )
        llm_res = (
            await llm_identifier.identify_track_metadata(
                video_ctx,
                settings,
                up_rule=up_rule,
                global_rules=global_rules,
            )
            if global_rules
            else await llm_identifier.identify_track_metadata(
                video_ctx,
                settings,
                up_rule=up_rule,
            )
        )

        detected_type: TrackType = (
            "original" if llm_res.track_type.value == "original" else "arrangement"
        )
        draft.track_type = detected_type
        draft.original_title = llm_res.original_title.value
        draft.version_label = llm_res.version_label.value
        if detected_type == "original":
            draft.arrangers = []
        else:
            draft.arrangers = llm_res.arrangers.value or (
                [video_ctx.uploader_name] if video_ctx.uploader_name else []
            )
        draft.original_artists = llm_res.original_artists.value
        draft.source_work = llm_res.source_work.value
        draft.cover_mode = settings.cover_mode
        draft.audio_format = settings.audio_format
        if up_rule is not None:
            draft.up_rule_track_type = up_rule.default_track_type

        draft.confidences = {
            "track_type": llm_res.track_type.confidence,
            "original_title": llm_res.original_title.confidence,
            "version_label": llm_res.version_label.confidence,
            "arrangers": llm_res.arrangers.confidence,
            "original_artists": llm_res.original_artists.confidence,
            "source_work": llm_res.source_work.confidence,
        }
        draft.evidences = {
            "track_type": llm_res.track_type.evidence,
            "original_title": llm_res.original_title.evidence,
            "version_label": llm_res.version_label.evidence,
            "arrangers": llm_res.arrangers.evidence,
            "original_artists": llm_res.original_artists.evidence,
            "source_work": llm_res.source_work.evidence,
        }

        # 4. M3/M4 歌词获取：CC 字幕 → 原曲双语歌词候选（已装对齐组件且启用时自动强制对齐）→ 语音识别兜底
        draft.progress_message = "正在获取字幕与原曲歌词…"
        _persist_tasks()
        try:
            lyr_res = await lyrics.resolve_lyrics_for_track(
                video_ctx,
                track_type=detected_type,
                original_title=draft.original_title,
                original_artists=draft.original_artists,
                settings=settings,
                aligner_installed=False,
            )
            draft.lyrics_text = lyr_res["lyrics_text"]
            draft.lyrics_source = lyr_res["lyrics_source"]
            draft.lyrics_has_candidate = bool(lyr_res["lyrics_has_candidate"])
            draft.original_lyrics_candidate = lyr_res["original_lyrics_candidate"]
            draft.original_lyrics_source = lyr_res["original_lyrics_source"]
            draft.bili_subtitles = lyr_res["bili_subtitles"]
        except Exception:
            draft.lyrics_text = ""
            draft.lyrics_source = "获取歌词失败，可在预览中手动搜索或粘贴"

        aligner_ready = aligner_host.is_installed()
        if aligner_ready and not draft.lyrics_text and draft.raw_audio_path:
            def _on_align_progress(stage: str, percent: int, message: str) -> None:
                _set_align_progress(
                    task_id,
                    running=True,
                    stage=stage,
                    percent=percent,
                    message=message,
                )
                if message:
                    draft.progress_message = f"{message} ({percent}%)"

            if (
                detected_type == "arrangement"
                and draft.original_lyrics_candidate
                and settings.aligner_auto_run
            ):
                _set_align_progress(
                    task_id,
                    running=True,
                    mode="align",
                    stage="init",
                    percent=3,
                    message="正在启动本地模型进程…",
                    started_mono=time.monotonic(),
                )
                draft.progress_message = "正在分离人声并对原曲双语歌词强制对齐…"
                _persist_tasks()
                try:
                    align_res = await aligner_host.run_align_job(
                        mode="align",
                        audio_path=draft.raw_audio_path,
                        settings=settings,
                        reference_lrc=draft.original_lyrics_candidate,
                        reference_source=draft.original_lyrics_source,
                        on_progress=_on_align_progress,
                    )
                    _set_align_progress(
                        task_id,
                        running=False,
                        mode="align",
                        stage="done",
                        percent=100,
                        message="强制对齐完成",
                    )
                    if align_res.lrc_text.strip():
                        draft.lyrics_text = align_res.lrc_text
                        draft.lyrics_source = align_res.source_label
                except Exception as exc:
                    _set_align_progress(
                        task_id,
                        running=False,
                        mode="align",
                        stage="error",
                        percent=100,
                        message="强制对齐失败",
                        error=str(exc),
                    )
                    cand_src = draft.original_lyrics_source or "原曲库"
                    draft.lyrics_text = ""
                    draft.lyrics_source = (
                        f"已找到原曲歌词（{cand_src}），自动对齐失败（{exc}），可在预览中重试或手动选用"
                    )
            elif not draft.original_lyrics_candidate and settings.aligner_auto_transcribe:
                _set_align_progress(
                    task_id,
                    running=True,
                    mode="transcribe",
                    stage="init",
                    percent=3,
                    message="正在启动本地模型进程…",
                    started_mono=time.monotonic(),
                )
                draft.progress_message = "未找到现成歌词，正在本地干声分离并语音识别…"
                _persist_tasks()
                try:
                    trans_res = await aligner_host.run_align_job(
                        mode="transcribe",
                        audio_path=draft.raw_audio_path,
                        settings=settings,
                        on_progress=_on_align_progress,
                    )
                    _set_align_progress(
                        task_id,
                        running=False,
                        mode="transcribe",
                        stage="done",
                        percent=100,
                        message="语音识别完成",
                    )
                    if trans_res.lrc_text.strip():
                        draft.lyrics_text = trans_res.lrc_text
                        draft.lyrics_source = trans_res.source_label
                except Exception as exc:
                    _set_align_progress(
                        task_id,
                        running=False,
                        mode="transcribe",
                        stage="error",
                        percent=100,
                        message="语音识别失败",
                        error=str(exc),
                    )
                    draft.lyrics_source = f"自动语音识别失败（{exc}），可在预览中重试或手动搜索"

        draft.status = "ready_for_review"
        draft.progress_message = "待确认"
        _persist_tasks()

    except Exception as exc:
        draft.status = "failed"
        draft.progress_message = "处理失败"
        draft.error = str(exc)
        _persist_tasks()


@app.post("/api/tasks", response_model=TrackDraft)
async def submit_task_endpoint(req: SubmitUrlRequest) -> TrackDraft:
    raw = req.url_or_bv.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="请输入有效的 B站 链接或 BV 号")

    settings = load_settings()
    task_id = uuid.uuid4().hex[:12]
    placeholder_video = VideoContext(bvid=raw[:20], video_title=raw, webpage_url="")
    draft = TrackDraft(
        task_id=task_id,
        status="queued",
        progress_message="排队中…",
        video=placeholder_video,
        cover_mode=settings.cover_mode,
        audio_format=settings.audio_format,
    )
    TASKS[task_id] = draft
    TASK_ORDER.insert(0, task_id)
    _persist_tasks()

    QUEUE.enqueue(task_id, raw)
    return draft


@app.post("/api/tasks/{task_id}/retry", response_model=TrackDraft)
async def retry_task_endpoint(task_id: str) -> TrackDraft:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    target_input = draft.video.webpage_url or draft.video.bvid or draft.video.video_title
    draft.status = "queued"
    draft.progress_message = "正在重试…"
    draft.error = None
    _persist_tasks()
    QUEUE.enqueue(task_id, target_input)
    return draft


@app.delete("/api/tasks/{task_id}")
async def delete_task_endpoint(task_id: str) -> dict:
    QUEUE.remove(task_id)
    TASKS.pop(task_id, None)
    if task_id in TASK_ORDER:
        TASK_ORDER.remove(task_id)
    _evict_task_cover_cache(task_id)
    _evict_task_video_cache(task_id)
    temp_folder = get_temp_dir() / task_id
    shutil.rmtree(temp_folder, ignore_errors=True)
    _persist_tasks()
    return {"deleted": True}


@app.get("/api/tasks/{task_id}/cover-preview")
async def cover_preview_endpoint(
    task_id: str,
    mode: CoverMode = Query("crop_square"),
) -> Response:
    draft = TASKS.get(task_id)
    if not draft or not draft.raw_cover_path or not Path(draft.raw_cover_path).exists():
        raise HTTPException(status_code=404, detail="封面图片尚未就绪")

    cache_key = (task_id, mode)
    if cache_key not in COVER_CACHE:
        jpeg_bytes, _ = await asyncio.to_thread(
            cover.process_cover_file, draft.raw_cover_path, mode
        )
        _cache_cover_put(cache_key, jpeg_bytes)
    else:
        COVER_CACHE.move_to_end(cache_key)

    return Response(content=COVER_CACHE[cache_key], media_type="image/jpeg")


def _resolve_task_audio_path(draft: TrackDraft) -> Optional[Path]:
    """优先使用原始临时音频，若已入库或临时文件已清理则回退到已保存的音乐库音频文件。"""
    for raw_p in (draft.raw_audio_path, draft.saved_output_path):
        if raw_p:
            p = Path(raw_p)
            if p.is_file():
                return p
    return None


@app.get("/api/tasks/{task_id}/audio")
async def stream_task_audio_endpoint(task_id: str) -> FileResponse:
    """流式输出任务音频（原生支持 HTTP Range 拖动跳转），已入库任务也可继续试听校对。"""
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    audio_path = _resolve_task_audio_path(draft)
    if audio_path is None:
        raise HTTPException(status_code=404, detail="音频文件不存在")

    ext = audio_path.suffix.lower()
    mime_map = {
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".flac": "audio/flac",
        ".opus": "audio/ogg",
        ".ogg": "audio/ogg",
        ".wav": "audio/wav",
        ".webm": "audio/webm",
    }
    media_type = mime_map.get(ext, "application/octet-stream")
    return FileResponse(path=str(audio_path), media_type=media_type, filename=audio_path.name)


async def _get_cached_video_stream_info(
    task_id: str,
    draft: TrackDraft,
    *,
    target_qn: int = 64,
    proxy_url: str = "",
    force_refresh: bool = False,
) -> dict:
    cache_key = f"{task_id}:{target_qn}"
    now = time.monotonic()
    if not force_refresh:
        cached = VIDEO_STREAM_CACHE.get(cache_key)
        if cached and (now - float(cached.get("fetched_at") or 0.0)) < VIDEO_STREAM_CACHE_TTL_SEC:
            return cached

    if draft.video.cid <= 0 and draft.video.bvid:
        target_ref = draft.video.webpage_url or draft.video.bvid
        refreshed_ctx = await bilibili.fetch_video_context(target_ref)
        draft.video.aid = refreshed_ctx.aid or draft.video.aid
        draft.video.cid = refreshed_ctx.cid or draft.video.cid
        _persist_tasks()

    info = await bilibili.resolve_bilibili_video_stream_url(
        draft.video.bvid,
        draft.video.cid,
        aid=draft.video.aid,
        target_qn=target_qn,
        proxy_url=proxy_url,
    )
    entry = {
        "urls": list(info.get("urls") or []),
        "qn": int(info.get("qn") or 0),
        "mime": str(info.get("mime") or "video/mp4"),
        "fetched_at": now,
    }
    VIDEO_STREAM_CACHE[cache_key] = entry
    return entry


@app.get("/api/tasks/{task_id}/video-stream")
async def stream_task_video_endpoint(
    task_id: str,
    request: Request,
    qn: int = 64,
) -> StreamingResponse:
    """
    本地 HTTP Range 流式代理 B站 H.264/AVC 纯画面流（支持 480P/720P/1080P、零落盘、自动补 Referer/Cookie、403 自动重刷）。
    """
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    if not draft.video.bvid and not draft.video.aid:
        raise HTTPException(status_code=400, detail="当前任务缺少 B站 视频标识，无法加载同步画面")

    target_qn = qn if qn in ALLOWED_VIDEO_STREAM_QNS else 64
    cache_key = f"{task_id}:{target_qn}"

    settings = load_settings()
    proxy_url = (settings.proxy_url or "").strip()
    range_header = (request.headers.get("range") or "").strip()
    cookies = bilibili.load_saved_cookies()

    upstream_headers = {
        "User-Agent": bilibili.DEFAULT_USER_AGENT,
        "Referer": bilibili.BILIBILI_REFERER,
    }
    if range_header:
        upstream_headers["Range"] = range_header

    client_kwargs: dict = {
        "cookies": cookies,
        "timeout": httpx.Timeout(30.0, connect=10.0),
        "follow_redirects": True,
    }
    if proxy_url:
        client_kwargs["proxy"] = proxy_url

    last_error = "无法连接 B站 视频流"
    for attempt in range(2):
        force_refresh = attempt > 0
        try:
            stream_info = await _get_cached_video_stream_info(
                task_id,
                draft,
                target_qn=target_qn,
                proxy_url=proxy_url,
                force_refresh=force_refresh,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"解析 B站 同步视频流失败：{exc}") from exc

        urls = stream_info.get("urls") or []
        if not urls:
            raise HTTPException(status_code=502, detail="未找到可用的 B站 视频流地址")

        need_refresh = False
        for candidate_url in urls:
            client = httpx.AsyncClient(**client_kwargs)
            try:
                req = client.build_request("GET", candidate_url, headers=upstream_headers)
                resp = await client.send(req, stream=True)
            except Exception as exc:
                await client.aclose()
                last_error = str(exc)
                continue

            if resp.status_code in (200, 206):
                passthrough_headers: dict[str, str] = {
                    "Accept-Ranges": resp.headers.get("accept-ranges") or "bytes",
                    "Cache-Control": "private, max-age=300",
                    "X-BiliTune-Video-Qn": str(stream_info.get("qn") or target_qn),
                }
                for h_name in ("content-length", "content-range", "etag", "last-modified"):
                    val = resp.headers.get(h_name)
                    if val:
                        passthrough_headers[h_name.title()] = val

                media_type = resp.headers.get("content-type") or stream_info.get("mime") or "video/mp4"
                if media_type == "application/octet-stream":
                    media_type = "video/mp4"

                async def _iter_chunks():
                    try:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            yield chunk
                    finally:
                        await resp.aclose()
                        await client.aclose()

                return StreamingResponse(
                    _iter_chunks(),
                    status_code=resp.status_code,
                    media_type=media_type,
                    headers=passthrough_headers,
                )

            status_code = resp.status_code
            await resp.aclose()
            await client.aclose()
            last_error = f"HTTP {status_code}"
            if status_code in (403, 410):
                need_refresh = True

        if not need_refresh:
            break
        VIDEO_STREAM_CACHE.pop(cache_key, None)

    raise HTTPException(status_code=502, detail=f"拉取 B站 同步视频画面失败（{last_error}）")


class UpdateTaskLyricsRequest(BaseModel):
    lyrics_text: str = ""
    lyrics_source: str = ""


@app.put("/api/tasks/{task_id}/lyrics")
async def update_task_lyrics_endpoint(task_id: str, req: UpdateTaskLyricsRequest) -> dict:
    """更新任务歌词；若该任务已写入音乐库，同步原地无损更新已入库音频文件的内嵌歌词与同名 .lrc。"""
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")

    settings = load_settings()
    draft.lyrics_text = req.lyrics_text
    draft.lyrics_source = req.lyrics_source or (
        "手动编辑" if req.lyrics_text.strip() else "已清空（不写入）"
    )

    updated_file = False
    updated_lrc = False
    if draft.status == "completed" and draft.saved_output_path:
        saved_audio = Path(draft.saved_output_path)
        if not saved_audio.is_file():
            raise HTTPException(
                status_code=404,
                detail=f"已入库音频文件不存在或已被移动：{saved_audio}",
            )
        if settings.lyrics_embed:
            try:
                await asyncio.to_thread(
                    tagger.update_audio_lyrics,
                    saved_audio,
                    req.lyrics_text,
                )
                updated_file = True
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"更新已入库音频内嵌歌词失败：{exc}",
                ) from exc

        lrc_path = (
            Path(draft.saved_lrc_path)
            if draft.saved_lrc_path
            else saved_audio.with_suffix(".lrc")
        )
        if settings.lyrics_export_lrc or lrc_path.is_file():
            if req.lyrics_text.strip():
                lrc_path.write_text(req.lyrics_text.strip() + "\n", encoding="utf-8")
                draft.saved_lrc_path = str(lrc_path)
                updated_lrc = True
            elif lrc_path.is_file():
                try:
                    lrc_path.unlink()
                except OSError:
                    pass
                draft.saved_lrc_path = ""
                updated_lrc = True

    _persist_tasks()
    return {
        "task": draft.model_dump(),
        "updated_file": updated_file,
        "updated_lrc": updated_lrc,
    }


class RelocateOutputPathRequest(BaseModel):
    path: str


@app.put("/api/tasks/{task_id}/output-path")
async def relocate_task_output_path_endpoint(
    task_id: str,
    req: RelocateOutputPathRequest,
) -> dict:
    """重新指定已入库曲目的本地音频文件新位置，并同步更新去重记录。"""
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")

    raw_path = (req.path or "").strip().strip('"').strip("'")
    if not raw_path:
        raise HTTPException(status_code=400, detail="请提供新的音频文件路径")

    new_path = Path(raw_path).resolve()
    if not new_path.is_file():
        raise HTTPException(status_code=404, detail=f"找不到指定文件：{new_path}")

    allowed_exts = {".m4a", ".mp4", ".mp3", ".flac", ".opus", ".ogg"}
    if new_path.suffix.lower() not in allowed_exts:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的音频文件格式：{new_path.suffix or '无后缀'}",
        )

    draft.saved_output_path = str(new_path)
    sibling_lrc = new_path.with_suffix(".lrc")
    draft.saved_lrc_path = str(sibling_lrc) if sibling_lrc.is_file() else ""
    _persist_tasks()

    # 若去重记录中存在该曲目，同步更新其最新路径
    existing_rec = ingest_registry.get_record(draft.video.bvid, draft.video.page)
    if existing_rec is not None:
        ingest_registry.mark_ingested(
            draft.video.bvid,
            draft.video.page,
            title=existing_rec.title,
            artist=existing_rec.artist,
            output_path=str(new_path),
        )

    return {"task": draft.model_dump()}


async def _sync_metadata_to_saved_file(
    draft: TrackDraft,
    settings: AppSettings,
    *,
    cover_changed: bool = False,
) -> None:
    """将 draft 的最新元数据原地无损写回已入库音频文件（含可选封面更新、同步重命名与同名 .lrc 更新）。"""
    if not draft.saved_output_path:
        raise FileNotFoundError("该任务尚未记录已入库文件路径")
    saved_audio = Path(draft.saved_output_path)
    if not saved_audio.is_file():
        raise FileNotFoundError(f"已入库音频文件不存在或已被移动：{saved_audio}")

    effective_arrangers = [] if draft.track_type == "original" else draft.arrangers
    final_title = compose_final_title(draft.original_title, draft.version_label)
    final_artist = compose_final_artist(effective_arrangers, draft.original_artists)
    final_comment = compose_final_comment(
        draft.source_work, draft.video.bvid, draft.video.webpage_url
    )
    date_to_write = draft.publish_date.strip() if settings.write_date_tag else ""
    lyrics_to_embed = draft.lyrics_text.strip() if settings.lyrics_embed else ""

    cover_bytes: Optional[bytes] = None
    cover_mime = "image/jpeg"
    if cover_changed and draft.raw_cover_path and Path(draft.raw_cover_path).exists():
        cover_bytes, cover_mime = await asyncio.to_thread(
            cover.process_cover_file, draft.raw_cover_path, draft.cover_mode
        )

    tag_payload = TagPayload(
        title=final_title,
        artist=final_artist,
        album=draft.album.strip(),
        date=date_to_write,
        comment=final_comment,
        lyrics=lyrics_to_embed,
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
    )
    await asyncio.to_thread(tagger.write_audio_tags, saved_audio, tag_payload)

    # 按当前命名模板与正则规则检查是否需要同步重命名
    regex_rule_pairs = [
        (r.pattern, r.replacement)
        for r in settings.filename_regex_rules
        if r.enabled and r.pattern.strip()
    ]
    stem = namer.render_filename_stem(
        settings.filename_template,
        title=final_title,
        artist=final_artist,
        original_title=draft.original_title.strip(),
        version=draft.version_label.strip(),
        arranger="; ".join(a.strip() for a in effective_arrangers if a.strip()),
        original_artist="; ".join(a.strip() for a in draft.original_artists if a.strip()),
        bvid=draft.video.bvid,
        uploader=draft.video.uploader_name,
        regex_pattern=settings.filename_regex_pattern,
        regex_replacement=settings.filename_regex_replacement,
        regex_rules=regex_rule_pairs,
    )

    old_lrc = (
        Path(draft.saved_lrc_path)
        if draft.saved_lrc_path
        else saved_audio.with_suffix(".lrc")
    )
    had_lrc = old_lrc.is_file()

    target_dir = saved_audio.parent
    ext = saved_audio.suffix
    desired_path = target_dir / f"{stem}{ext}"
    final_audio_path = saved_audio
    if desired_path.resolve() != saved_audio.resolve():
        if desired_path.exists():
            desired_path = namer.resolve_unique_path(target_dir, stem, ext, bvid=draft.video.bvid)
        saved_audio.replace(desired_path)
        final_audio_path = desired_path
        draft.saved_output_path = str(final_audio_path)

    # 同步处理同名 .lrc 文件
    new_lrc = final_audio_path.with_suffix(".lrc")
    if settings.lyrics_export_lrc or had_lrc:
        if had_lrc and old_lrc.resolve() != new_lrc.resolve():
            try:
                old_lrc.replace(new_lrc)
            except OSError:
                pass
        if draft.lyrics_text.strip():
            new_lrc.write_text(draft.lyrics_text.strip() + "\n", encoding="utf-8")
            draft.saved_lrc_path = str(new_lrc)
        elif new_lrc.is_file():
            try:
                new_lrc.unlink()
            except OSError:
                pass
            draft.saved_lrc_path = ""

    # 同步更新去重记录中的标题、艺术家与最新文件路径
    if draft.video.bvid:
        ingest_registry.mark_ingested(
            draft.video.bvid,
            draft.video.page,
            title=final_title,
            artist=final_artist,
            output_path=str(final_audio_path),
        )


@app.put("/api/tasks/{task_id}/metadata", response_model=TrackDraft)
async def update_completed_task_metadata_endpoint(
    task_id: str,
    req: ConfirmTrackRequest,
) -> TrackDraft:
    """原地更新已入库曲目的所有歌曲信息（标题/版本/改编者/原作者/出处/日期/专辑/封面/歌词），同步更新音乐文件与文件名。"""
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    if draft.status != "completed" or not draft.saved_output_path:
        raise HTTPException(status_code=400, detail="该任务尚未入库，请直接使用确认写入音乐库")

    settings = load_settings()
    cover_changed = req.cover_mode != draft.cover_mode
    effective_arrangers = [] if req.track_type == "original" else req.arrangers

    draft.track_type = req.track_type
    draft.original_title = req.original_title.strip()
    draft.version_label = req.version_label.strip()
    draft.arrangers = effective_arrangers
    draft.original_artists = req.original_artists
    draft.source_work = req.source_work.strip()
    draft.album = req.album.strip()
    draft.publish_date = req.publish_date.strip()
    draft.cover_mode = req.cover_mode
    draft.lyrics_text = req.lyrics_text
    if req.lyrics_source:
        draft.lyrics_source = req.lyrics_source

    try:
        await _sync_metadata_to_saved_file(draft, settings, cover_changed=cover_changed)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"更新已入库音乐文件失败：{exc}") from exc

    if settings.rule_memory_enabled and req.remember_up_rule and draft.video.uploader_mid:
        final_title = compose_final_title(draft.original_title, draft.version_label)
        final_artist = compose_final_artist(effective_arrangers, draft.original_artists)
        rule_memory.upsert_up_rule(
            UpRule(
                uploader_mid=draft.video.uploader_mid,
                uploader_name=draft.video.uploader_name,
                default_track_type=req.up_rule_track_type,
                rule_note=req.up_rule_note.strip()
                or f"参考示例：{draft.video.video_title} → {final_title} - {final_artist}",
                example_video_title=draft.video.video_title,
                example_output_summary=f"{final_title} - {final_artist}",
            )
        )

    _persist_tasks()
    return draft


@app.post("/api/tasks/{task_id}/confirm", response_model=TrackDraft)
async def confirm_task_endpoint(task_id: str, req: ConfirmTrackRequest) -> TrackDraft:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    if not draft.raw_audio_path or not Path(draft.raw_audio_path).exists():
        raise HTTPException(status_code=400, detail="原始音频文件不存在，请重试下载")

    settings = load_settings()
    draft.status = "saving"
    draft.progress_message = "正在处理封面、写入标签并输出文件…"
    _persist_tasks()

    try:
        task_dir = get_temp_dir() / task_id
        task_dir.mkdir(parents=True, exist_ok=True)

        source_audio = Path(draft.raw_audio_path)
        target_ext = (
            source_audio.suffix.lstrip(".")
            if req.audio_format == "original"
            else req.audio_format
        )
        working_audio = task_dir / f"working_tagged.{target_ext}"

        prepared_audio = await asyncio.to_thread(
            downloader.prepare_target_audio,
            source_audio,
            working_audio,
            req.audio_format,
            mp3_bitrate=settings.mp3_bitrate,
        )

        cover_bytes: Optional[bytes] = None
        cover_mime = "image/jpeg"
        if draft.raw_cover_path and Path(draft.raw_cover_path).exists():
            cover_bytes, cover_mime = await asyncio.to_thread(
                cover.process_cover_file, draft.raw_cover_path, req.cover_mode
            )

        effective_arrangers = [] if req.track_type == "original" else req.arrangers
        final_title = compose_final_title(req.original_title, req.version_label)
        final_artist = compose_final_artist(effective_arrangers, req.original_artists)
        final_comment = compose_final_comment(
            req.source_work, draft.video.bvid, draft.video.webpage_url
        )
        date_to_write = req.publish_date.strip() if settings.write_date_tag else ""
        lyrics_to_embed = req.lyrics_text.strip() if settings.lyrics_embed else ""

        tag_payload = TagPayload(
            title=final_title,
            artist=final_artist,
            album=req.album.strip(),
            date=date_to_write,
            comment=final_comment,
            lyrics=lyrics_to_embed,
            cover_bytes=cover_bytes,
            cover_mime=cover_mime,
        )

        await asyncio.to_thread(tagger.write_audio_tags, prepared_audio, tag_payload)

        regex_rule_pairs = [
            (r.pattern, r.replacement)
            for r in settings.filename_regex_rules
            if r.enabled and r.pattern.strip()
        ]
        stem = namer.render_filename_stem(
            settings.filename_template,
            title=final_title,
            artist=final_artist,
            original_title=req.original_title.strip(),
            version=req.version_label.strip(),
            arranger="; ".join(a.strip() for a in effective_arrangers if a.strip()),
            original_artist="; ".join(a.strip() for a in req.original_artists if a.strip()),
            bvid=draft.video.bvid,
            uploader=draft.video.uploader_name,
            regex_pattern=settings.filename_regex_pattern,
            regex_replacement=settings.filename_regex_replacement,
            regex_rules=regex_rule_pairs,
        )

        if req.track_type == "original":
            primary_artist = (
                req.original_artists[0].strip()
                if req.original_artists and req.original_artists[0].strip()
                else draft.video.uploader_name
            )
        else:
            primary_artist = (
                effective_arrangers[0].strip()
                if effective_arrangers and effective_arrangers[0].strip()
                else draft.video.uploader_name
            )
        final_output_path = namer.resolve_output_path(
            settings.output_dir,
            stem,
            prepared_audio.suffix,
            dir_structure=settings.dir_structure,
            primary_artist=primary_artist,
            uploader=draft.video.uploader_name,
            bvid=draft.video.bvid,
        )
        final_output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(prepared_audio), str(final_output_path))

        saved_lrc_path = ""
        if settings.lyrics_export_lrc and req.lyrics_text.strip():
            lrc_path = final_output_path.with_suffix(".lrc")
            lrc_path.write_text(req.lyrics_text.strip() + "\n", encoding="utf-8")
            saved_lrc_path = str(lrc_path)

        if (
            settings.rule_memory_enabled
            and req.remember_up_rule
            and draft.video.uploader_mid
            and (req.up_rule_note.strip() or req.up_rule_track_type != "auto")
        ):
            auto_note = req.up_rule_note.strip()
            if not auto_note:
                auto_note = (
                    "该 UP 主作品默认按原曲处理"
                    if req.up_rule_track_type == "original"
                    else "该 UP 主作品默认按改编/翻唱处理"
                )
            rule_memory.upsert_up_rule(
                UpRule(
                    uploader_mid=draft.video.uploader_mid,
                    uploader_name=draft.video.uploader_name,
                    default_track_type=req.up_rule_track_type,
                    rule_note=auto_note,
                    example_video_title=draft.video.video_title,
                    example_output_summary=f"类型={req.track_type} | 标题={final_title} | 艺术家={final_artist}",
                )
            )

        # 模式A：登记本地已入库记录；模式B：从待入库收藏夹移至出库收藏夹（两模式严格互斥）
        fav_move_status = ""
        if settings.ingest_dedupe_mode == "local_record":
            if draft.video.bvid:
                ingest_registry.mark_ingested(
                    draft.video.bvid,
                    draft.video.page,
                    title=final_title,
                    artist=final_artist,
                    output_path=str(final_output_path),
                )
        elif (
            settings.ingest_dedupe_mode == "fav_move"
            and draft.source_fav_media_id > 0
            and settings.fav_inbox_media_id > 0
            and draft.source_fav_media_id == settings.fav_inbox_media_id
            and settings.fav_outbox_media_id > 0
            and settings.fav_inbox_media_id != settings.fav_outbox_media_id
            and draft.video.aid > 0
        ):
            try:
                await bili_account.move_fav_resources(
                    settings.fav_inbox_media_id,
                    settings.fav_outbox_media_id,
                    [draft.video.aid],
                )
                fav_move_status = "moved"
            except Exception as move_exc:
                fav_move_status = f"failed: {move_exc}"

        # 回写用户确认后的字段状态
        draft.track_type = req.track_type
        draft.original_title = req.original_title.strip()
        draft.version_label = req.version_label.strip()
        draft.arrangers = effective_arrangers
        draft.original_artists = req.original_artists
        draft.source_work = req.source_work.strip()
        draft.album = req.album.strip()
        draft.publish_date = req.publish_date.strip()
        draft.cover_mode = req.cover_mode
        draft.audio_format = req.audio_format
        draft.lyrics_text = req.lyrics_text
        if req.lyrics_source.strip():
            draft.lyrics_source = req.lyrics_source.strip()
        draft.remember_up_rule = req.remember_up_rule
        draft.up_rule_track_type = req.up_rule_track_type
        draft.up_rule_note = req.up_rule_note
        draft.saved_output_path = str(final_output_path)
        draft.saved_lrc_path = saved_lrc_path
        draft.fav_move_status = fav_move_status
        draft.status = "completed"
        draft.progress_message = "已写入音乐库"
        draft.error = None

        # 清理临时原始音频与 yt-dlp 元数据文件以释放磁盘空间（保留封面原图供列表展示；播放与重打轴自动回退至 saved_output_path）
        try:
            temp_root = get_temp_dir().resolve()
            if source_audio.exists():
                try:
                    source_audio.resolve().relative_to(temp_root)
                    source_audio.unlink(missing_ok=True)
                except ValueError:
                    pass
            for stale in task_dir.glob("ytdlp_raw.*"):
                stale.unlink(missing_ok=True)
            for stale in task_dir.glob("working_tagged.*"):
                stale.unlink(missing_ok=True)
        except OSError:
            pass
        draft.raw_audio_path = ""
        _evict_task_cover_cache(task_id)
        _evict_task_video_cache(task_id)

        _persist_tasks()
        return draft

    except Exception as exc:
        draft.status = "ready_for_review"
        draft.progress_message = "待确认"
        _persist_tasks()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class RevealRequest(BaseModel):
    path: str


@app.post("/api/system/reveal")
async def reveal_file_endpoint(req: RevealRequest) -> dict:
    target = Path(req.path)
    if not target.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer.exe", f"/select,{os.path.normpath(str(target))}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent)])
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ==================== M2 接口：账号登录、收藏夹、展开、批量队列与去重 ====================


def _annotate_expand_ingested(result: ExpandResult) -> ExpandResult:
    settings = load_settings()
    if settings.ingest_dedupe_mode != "local_record":
        return result
    for item in result.items:
        rec = ingest_registry.get_record(item.bvid, item.page)
        if rec is not None:
            item.ingested = True
            item.ingested_path = rec.output_path
    return result


@app.get("/api/account", response_model=AccountStatus)
async def get_account_endpoint() -> AccountStatus:
    return await bili_account.get_account_status()


@app.post("/api/account/qr", response_model=QrLoginStart)
async def start_qr_login_endpoint() -> QrLoginStart:
    try:
        qr = await bili_account.create_qr_login()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    qr.qr_image_data_url = segno.make(qr.url).svg_data_uri(scale=6, border=2)
    return qr


@app.get("/api/account/qr/{qrcode_key}", response_model=QrLoginPoll)
async def poll_qr_login_endpoint(qrcode_key: str) -> QrLoginPoll:
    return await bili_account.poll_qr_login(qrcode_key)


@app.post("/api/account/logout")
async def logout_endpoint() -> dict:
    bili_account.logout()
    return {"ok": True}


@app.get("/api/favorites", response_model=list[FavFolder])
async def list_favorites_endpoint() -> list[FavFolder]:
    try:
        return await bili_account.list_my_fav_folders()
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/favorites/{media_id}/items", response_model=ExpandResult)
async def list_favorite_items_endpoint(
    media_id: int,
    pn: Optional[int] = None,
    ps: int = 20,
) -> ExpandResult:
    try:
        if pn is not None:
            res = await bili_account.fetch_fav_folder_page(
                media_id,
                page=max(1, pn),
                page_size=max(1, min(ps, 20)),
            )
        else:
            res = await bili_account.fetch_fav_folder_detail(media_id)
        return _annotate_expand_ingested(res)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/expand", response_model=ExpandResult)
async def expand_input_endpoint(req: SubmitUrlRequest) -> ExpandResult:
    try:
        res = await bili_account.expand_input(req.url_or_bv)
        return _annotate_expand_ingested(res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/tasks/batch")
async def submit_batch_endpoint(req: BatchSubmitRequest) -> dict:
    settings = load_settings()
    batch_id = uuid.uuid4().hex[:8]
    created: list[TrackDraft] = []
    skipped: list[dict] = []

    insert_pos = 0
    for item in req.items:
        bvid = item.bvid.strip()
        if not bvid:
            continue
        page = max(1, int(item.page or 1))
        if (
            settings.ingest_dedupe_mode == "local_record"
            and not req.force
            and ingest_registry.is_ingested(bvid, page)
        ):
            skipped.append({"bvid": bvid, "page": page, "reason": "已入库"})
            continue

        task_id = uuid.uuid4().hex[:12]
        webpage_url = f"https://www.bilibili.com/video/{bvid}" + (
            f"?p={page}" if page > 1 else ""
        )
        draft = TrackDraft(
            task_id=task_id,
            status="queued",
            progress_message="排队中…",
            video=VideoContext(
                bvid=bvid,
                page=page,
                video_title=f"{bvid}" + (f" (P{page})" if page > 1 else ""),
                webpage_url=webpage_url,
            ),
            cover_mode=settings.cover_mode,
            audio_format=settings.audio_format,
            batch_id=batch_id,
            batch_label=req.batch_label.strip(),
            source_fav_media_id=req.source_fav_media_id,
        )
        TASKS[task_id] = draft
        TASK_ORDER.insert(insert_pos, task_id)
        insert_pos += 1
        created.append(draft)

    _persist_tasks()

    for draft in created:
        QUEUE.enqueue(draft.task_id, draft.video.webpage_url)

    return {
        "created": [d.model_dump() for d in created],
        "skipped": skipped,
    }


@app.get("/api/queue")
async def get_queue_status_endpoint() -> dict:
    return QUEUE.status()


@app.post("/api/queue/pause")
async def pause_queue_endpoint() -> dict:
    return QUEUE.pause()


@app.post("/api/queue/resume")
async def resume_queue_endpoint() -> dict:
    return QUEUE.resume()


@app.get("/api/ingested", response_model=list[IngestRecord])
async def list_ingested_endpoint() -> list[IngestRecord]:
    return ingest_registry.list_records()


@app.delete("/api/ingested/{key}")
async def delete_ingested_endpoint(key: str) -> dict:
    return {"deleted": ingest_registry.delete_record(key)}


class GenerateRegexRuleRequest(BaseModel):
    requirement: str
    sample_arrangement: str = "《晴天》（温柔女声钢琴版） - 折原露露; 周杰伦"
    sample_original: str = "《晴天》 - 周杰伦"


@app.post("/api/regex-rules/generate")
async def generate_regex_rule_endpoint(req: GenerateRegexRuleRequest) -> dict:
    settings = load_settings()
    try:
        generated = await llm_identifier.generate_filename_regex_rule(req.requirement, settings)
        compiled = re.compile(generated["pattern"])
        after_arr = compiled.sub(generated["replacement"], req.sample_arrangement)
        after_orig = compiled.sub(generated["replacement"], req.sample_original)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"生成规则失败：{exc}") from exc

    rule = RegexRuleItem(
        id=generated["id"],
        label=generated["label"],
        pattern=generated["pattern"],
        replacement=generated["replacement"],
        enabled=True,
    )
    return {
        "rule": rule.model_dump(),
        "example": generated.get("example", ""),
        "preview_arrangement_before": req.sample_arrangement,
        "preview_arrangement_after": after_arr,
        "preview_original_before": req.sample_original,
        "preview_original_after": after_orig,
    }


# ==================== M3 接口：原曲歌词检索与按需拉取 B站 字幕 ====================


@app.post("/api/lyrics/search", response_model=list[LyricsCandidate])
async def search_lyrics_endpoint(req: LyricsSearchRequest) -> list[LyricsCandidate]:
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="请填写要搜索的歌曲名称")
    settings = load_settings()
    include_trans = (
        req.include_translation
        if req.include_translation is not None
        else settings.lyrics_with_translation
    )
    return await lyrics.search_original_lyrics(
        title,
        req.artist.strip(),
        include_translation=include_trans,
    )


@app.post("/api/tasks/{task_id}/lyrics/bili-subtitle")
async def fetch_bili_subtitle_endpoint(
    task_id: str,
    req: FetchBiliSubtitleRequest,
) -> dict:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    if not req.subtitle_url.strip():
        raise HTTPException(status_code=400, detail="字幕链接为空")
    try:
        validated_subtitle_url = lyrics.validate_bili_subtitle_url(req.subtitle_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    lrc_text = ""
    try:
        lrc_text, _ = await lyrics.fetch_bili_subtitle_lrc(
            validated_subtitle_url,
            include_translation=False,
        )
    except Exception as first_exc:
        # 字幕 URL 的 auth_key 具有时效性，遇 403/过期时自动刷新视频字幕列表并重试
        if draft.video.aid > 0 and draft.video.cid > 0:
            try:
                fresh_tracks = await lyrics.list_bili_subtitles(
                    draft.video.aid,
                    draft.video.cid,
                    bvid=draft.video.bvid,
                )
            except Exception:
                fresh_tracks = []

            if fresh_tracks:
                draft.bili_subtitles = fresh_tracks
                _persist_tasks()

                req_lan = req.lan.strip()
                req_doc = req.lan_doc.strip()
                matched = None
                if req_lan:
                    matched = next(
                        (t for t in fresh_tracks if t.lan == req_lan and t.is_ai == req.is_ai),
                        None,
                    ) or next((t for t in fresh_tracks if t.lan == req_lan), None)
                if matched is None and req_doc:
                    matched = next(
                        (t for t in fresh_tracks if t.lan_doc == req_doc and t.is_ai == req.is_ai),
                        None,
                    ) or next((t for t in fresh_tracks if t.lan_doc == req_doc), None)
                if matched is None:
                    matched = next(
                        (t for t in fresh_tracks if t.is_ai == req.is_ai),
                        None,
                    ) or fresh_tracks[0]

                if matched and matched.subtitle_url:
                    try:
                        lrc_text, _ = await lyrics.fetch_bili_subtitle_lrc(
                            matched.subtitle_url,
                            include_translation=False,
                        )
                    except Exception as retry_exc:
                        raise HTTPException(
                            status_code=400,
                            detail=f"拉取 B站 字幕失败（已自动刷新签名重试仍失败）：{retry_exc}",
                        ) from retry_exc
                else:
                    raise HTTPException(
                        status_code=400,
                        detail=f"拉取 B站 字幕失败：{first_exc}",
                    ) from first_exc
            else:
                raise HTTPException(
                    status_code=400,
                    detail=f"拉取 B站 字幕失败：{first_exc}",
                ) from first_exc
        else:
            raise HTTPException(
                status_code=400,
                detail=f"拉取 B站 字幕失败：{first_exc}",
            ) from first_exc

    if not lrc_text:
        raise HTTPException(status_code=404, detail="该字幕轨内容为空")

    tag_prefix = "B站 AI 字幕（仅供参考）" if req.is_ai else "B站 UP主 CC 字幕"
    doc = req.lan_doc.strip()
    source_label = f"{tag_prefix} · {doc}" if doc else tag_prefix
    return {
        "lrc_text": lrc_text,
        "source_label": source_label,
    }


# ==================== M4 接口：可选本地对齐组件管理与任务按需对齐/识别 ====================


@app.get("/api/aligner/status", response_model=AlignerStatus)
async def get_aligner_status_endpoint() -> AlignerStatus:
    return await asyncio.to_thread(aligner_host.get_status)


@app.post("/api/aligner/install", response_model=AlignerStatus)
async def install_aligner_endpoint(req: AlignerInstallRequest) -> AlignerStatus:
    settings = load_settings()
    try:
        return aligner_host.start_install(req, proxy_url=settings.proxy_url)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/aligner/install/cancel", response_model=AlignerStatus)
async def cancel_aligner_install_endpoint() -> AlignerStatus:
    return await aligner_host.cancel_install()


@app.delete("/api/aligner", response_model=AlignerStatus)
async def uninstall_aligner_endpoint(models_only: bool = Query(False)) -> AlignerStatus:
    try:
        return await asyncio.to_thread(aligner_host.uninstall, models_only=models_only)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/tasks/{task_id}/lyrics/align", response_model=TaskLyricsAlignResult)
async def align_task_lyrics_endpoint(
    task_id: str,
    req: TaskLyricsAlignRequest,
) -> TaskLyricsAlignResult:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    resolved_audio = _resolve_task_audio_path(draft)
    if resolved_audio is None:
        raise HTTPException(status_code=400, detail="音频文件不存在，无法执行对齐或识别")

    settings = load_settings()
    chosen_engine = req.align_engine or settings.aligner_align_engine
    is_cloud_only = req.mode == "align" and chosen_engine == "cloud_asr"
    if not is_cloud_only and not aligner_host.is_installed():
        raise HTTPException(
            status_code=400,
            detail="尚未安装本地对齐组件，请先在「设置 → 本地对齐组件」中一键安装（或切换至云端打轴引擎）",
        )

    ref_lrc = req.reference_lrc.strip() or draft.original_lyrics_candidate
    ref_source = req.reference_source.strip() or draft.original_lyrics_source

    _set_align_progress(
        task_id,
        running=True,
        mode=req.mode,
        stage="init",
        percent=3,
        message="正在启动打轴任务…",
        started_mono=time.monotonic(),
    )

    def _on_progress(stage: str, percent: int, message: str) -> None:
        _set_align_progress(
            task_id,
            running=True,
            mode=req.mode,
            stage=stage,
            percent=percent,
            message=message,
        )

    try:
        res = await aligner_host.run_align_job(
            mode=req.mode,
            audio_path=str(resolved_audio),
            settings=settings,
            reference_lrc=ref_lrc,
            reference_source=ref_source,
            language=req.language,
            skip_separation=req.skip_separation,
            whisper_model=req.whisper_model,
            transcribe_engine=req.transcribe_engine,
            separator_model=req.separator_model,
            align_engine=req.align_engine,
            bilingual_mode=req.bilingual_mode,
            on_progress=_on_progress,
        )
    except ValueError as exc:
        _set_align_progress(
            task_id, running=False, mode=req.mode, stage="error", percent=100, message="执行失败", error=str(exc)
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        _set_align_progress(
            task_id, running=False, mode=req.mode, stage="error", percent=100, message="执行失败", error=str(exc)
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        _set_align_progress(
            task_id, running=False, mode=req.mode, stage="error", percent=100, message="执行失败", error=str(exc)
        )
        raise HTTPException(status_code=500, detail=f"本地对齐执行失败：{exc}") from exc

    _set_align_progress(
        task_id, running=False, mode=req.mode, stage="done", percent=100, message="处理完成"
    )
    draft.lyrics_text = res.lrc_text
    draft.lyrics_source = res.source_label
    _persist_tasks()
    return res


@app.get("/api/tasks/{task_id}/lyrics/align-progress", response_model=TaskAlignProgress)
async def get_task_align_progress_endpoint(task_id: str) -> TaskAlignProgress:
    return _get_align_progress(task_id)


@app.post("/api/tasks/{task_id}/lyrics/proofread", response_model=LyricsProofreadResult)
async def proofread_task_lyrics_endpoint(
    task_id: str,
    req: LyricsProofreadRequest,
) -> LyricsProofreadResult:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    settings = load_settings()
    try:
        res = await llm_identifier.proofread_lrc_with_llm(
            req.lrc_text,
            draft.video,
            settings,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI 校对歌词失败：{exc}") from exc

    return LyricsProofreadResult(**res)


@app.post("/api/tasks/{task_id}/lyrics/extract-context", response_model=LyricsExtractContextResult)
async def extract_task_context_lyrics_endpoint(task_id: str) -> LyricsExtractContextResult:
    draft = TASKS.get(task_id)
    if not draft:
        raise HTTPException(status_code=404, detail="找不到该任务")
    settings = load_settings()
    try:
        res = await llm_identifier.extract_lyrics_from_context(draft.video, settings)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"从简介/热评提取歌词失败：{exc}") from exc

    return LyricsExtractContextResult(**res)


# ==================== M5 接口：yt-dlp 双槽热更新与组件状态 ====================


@app.get("/api/components/status")
async def get_components_status_endpoint() -> dict:
    return await asyncio.to_thread(ytdlp_updater.get_components_status)


@app.get("/api/components/yt-dlp/check")
async def check_ytdlp_update_endpoint() -> dict:
    settings = load_settings()
    try:
        return await ytdlp_updater.check_ytdlp_update(proxy_url=settings.proxy_url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"检查 yt-dlp 更新失败：{exc}") from exc


@app.post("/api/components/yt-dlp/update")
async def update_ytdlp_endpoint() -> dict:
    settings = load_settings()
    try:
        return await ytdlp_updater.update_ytdlp(
            proxy_url=settings.proxy_url,
            use_mirror=settings.aligner_use_mirror,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"更新 yt-dlp 失败：{exc}") from exc


@app.post("/api/components/yt-dlp/rollback")
async def rollback_ytdlp_endpoint() -> dict:
    try:
        return await asyncio.to_thread(ytdlp_updater.rollback_ytdlp)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"回退 yt-dlp 失败：{exc}") from exc


_env_frontend_dist = os.environ.get("BILITUNE_FRONTEND_DIST", "").strip()
_frontend_dist = Path(_env_frontend_dist) if _env_frontend_dist else (get_project_root() / "frontend" / "dist")
if (_frontend_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=str(_frontend_dist), html=True), name="frontend")
