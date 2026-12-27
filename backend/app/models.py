from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field

ConfidenceLevel = Literal["high", "medium", "low"]
CoverMode = Literal["crop_square", "original", "blur_square"]
AudioFormatOption = Literal["original", "mp3", "flac", "m4a", "opus"]
DirStructureOption = Literal["flat", "by_artist", "by_uploader"]
IngestDedupeMode = Literal["local_record", "fav_move"]
TrackType = Literal["arrangement", "original"]
UpRuleTrackType = Literal["auto", "arrangement", "original"]
LyricsProvider = Literal["bilibili_cc", "bilibili_ai", "netease", "qqmusic", "lrclib"]
AlignerVariant = Literal["none", "cpu", "cuda"]
AlignerInstallVariantChoice = Literal["auto", "cpu", "cuda"]
AlignerInstallStatus = Literal["idle", "installing", "cancelling", "completed", "failed"]
WhisperModelSize = Literal["tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"]
SeparatorModelOption = Literal["Kim_Vocal_2.onnx", "model_bs_roformer_ep_317_sdr_12.9755.ckpt"]
TranscribeEngine = Literal["whisper", "sensevoice"]
AlignJobMode = Literal["align", "transcribe", "timestamps_only"]
AlignEngineOption = Literal["auto", "phonetic_whisper", "phonetic_funasr", "stable_ts", "cloud_asr"]
BilingualInputMode = Literal["auto", "none", "alternating", "inline"]
TaskStatus = Literal[
    "queued",
    "fetching_info",
    "downloading",
    "identifying",
    "ready_for_review",
    "saving",
    "completed",
    "failed",
]


class RegexRuleItem(BaseModel):
    id: str
    label: str
    pattern: str
    replacement: str = ""
    enabled: bool = True


class AppSettings(BaseModel):
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"

    output_dir: str = ""
    dir_structure: DirStructureOption = "flat"
    filename_template: str = "{title} - {artist}"
    filename_regex_pattern: str = ""
    filename_regex_replacement: str = ""
    filename_regex_rules: list[RegexRuleItem] = Field(default_factory=list)

    audio_format: AudioFormatOption = "original"
    mp3_bitrate: str = "320k"
    prefer_dolby: bool = False

    cover_mode: CoverMode = "crop_square"

    lyrics_embed: bool = True
    lyrics_export_lrc: bool = False
    lyrics_with_translation: bool = True

    rule_memory_enabled: bool = True
    write_date_tag: bool = True
    proxy_url: str = ""

    # M2：去重与收藏夹流转（local_record=模式A本地去重，fav_move=模式B待入库→出库移动，互斥）、剪贴板监听
    ingest_dedupe_mode: IngestDedupeMode = "local_record"
    dedupe_skip_ingested: bool = True
    fav_move_enabled: bool = False
    fav_inbox_media_id: int = 0
    fav_inbox_title: str = ""
    fav_outbox_media_id: int = 0
    fav_outbox_title: str = ""
    clipboard_watch_enabled: bool = True

    # M4：可选本地对齐组件配置（默认不自动跑本地重型模型，等待用户在歌词工作台按需选择）
    aligner_auto_run: bool = False
    aligner_auto_transcribe: bool = False
    aligner_whisper_model: WhisperModelSize = "small"
    aligner_separator_model: SeparatorModelOption = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
    aligner_transcribe_engine: TranscribeEngine = "sensevoice"
    aligner_align_engine: AlignEngineOption = "auto"
    aligner_use_mirror: bool = True

    # 可选云端打轴引擎配置（默认关闭，用户主动开启并填写 API Key）
    cloud_asr_enabled: bool = False
    cloud_asr_base_url: str = "https://api.siliconflow.cn/v1"
    cloud_asr_api_key: str = ""
    cloud_asr_model: str = "FunAudioLLM/SenseVoiceSmall"

    # 引导模式状态（首次启动自动运行，之后可在设置中手动触发）
    onboarding_completed: bool = False


class AccountStatus(BaseModel):
    logged_in: bool = False
    mid: int = 0
    uname: str = ""
    face: str = ""
    vip_active: bool = False
    vip_label: str = ""


QrPollStatus = Literal["waiting_scan", "waiting_confirm", "expired", "success", "error"]


class QrLoginStart(BaseModel):
    qrcode_key: str
    url: str
    qr_image_data_url: str = ""


class QrLoginPoll(BaseModel):
    status: QrPollStatus
    message: str = ""


class FavFolder(BaseModel):
    media_id: int
    title: str
    media_count: int = 0


ExpandKind = Literal["video", "multi_page", "collection", "favorite"]


class ExpandItem(BaseModel):
    bvid: str
    aid: int = 0
    page: int = 1
    title: str = ""
    part_title: str = ""
    cover: str = ""
    uploader_name: str = ""
    duration_sec: int = 0
    ingested: bool = False
    ingested_path: str = ""


class ExpandResult(BaseModel):
    kind: ExpandKind
    title: str = ""
    source_fav_media_id: int = 0
    items: list[ExpandItem] = Field(default_factory=list)
    page: int = 1
    page_size: int = 20
    has_more: bool = False
    total_count: int = 0


class BatchItemRequest(BaseModel):
    bvid: str
    page: int = 1


class BatchSubmitRequest(BaseModel):
    items: list[BatchItemRequest]
    source_fav_media_id: int = 0
    batch_label: str = ""
    force: bool = False


class IngestRecord(BaseModel):
    key: str
    bvid: str
    page: int = 1
    title: str = ""
    artist: str = ""
    output_path: str = ""
    ingested_at: str = ""


class FieldPredictionStr(BaseModel):
    value: str = ""
    confidence: ConfidenceLevel = "low"
    evidence: str = ""


class FieldPredictionList(BaseModel):
    value: list[str] = Field(default_factory=list)
    confidence: ConfidenceLevel = "low"
    evidence: str = ""


class LLMRecognitionResult(BaseModel):
    track_type: FieldPredictionStr = Field(
        default_factory=lambda: FieldPredictionStr(
            value="arrangement", confidence="medium", evidence=""
        )
    )
    original_title: FieldPredictionStr = Field(default_factory=FieldPredictionStr)
    version_label: FieldPredictionStr = Field(default_factory=FieldPredictionStr)
    arrangers: FieldPredictionList = Field(default_factory=FieldPredictionList)
    original_artists: FieldPredictionList = Field(default_factory=FieldPredictionList)
    source_work: FieldPredictionStr = Field(default_factory=FieldPredictionStr)


class VideoContext(BaseModel):
    bvid: str
    aid: int = 0
    cid: int = 0
    page: int = 1
    page_title: str = ""
    video_title: str = ""
    uploader_name: str = ""
    uploader_mid: int = 0
    collection_title: str = ""
    publish_date: str = ""
    duration_sec: int = 0
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    top_comments: list[str] = Field(default_factory=list)
    cover_url: str = ""
    webpage_url: str = ""


class UpRule(BaseModel):
    uploader_mid: int
    uploader_name: str
    default_track_type: UpRuleTrackType = "auto"
    rule_note: str
    example_video_title: str = ""
    example_output_summary: str = ""


class GlobalRule(BaseModel):
    id: str
    rule_note: str
    field_hint: str = ""
    created_at: str = ""


class CreateGlobalRuleRequest(BaseModel):
    rule_note: str
    field_hint: str = ""


AiCorrectScope = Literal["once", "up", "global"]


class AiCorrectRequest(BaseModel):
    field: str
    instruction: str
    scope: AiCorrectScope = "up"
    current_values: dict = Field(default_factory=dict)


def compose_final_title(original_title: str, version_label: str) -> str:
    title = original_title.strip()
    ver = version_label.strip()
    if ver:
        # 去除用户或模型可能重复带上的首尾括号
        ver = ver.strip("()（）【】[]")
    return f"{title}（{ver}）" if (title and ver) else title


def compose_final_artist(arrangers: list[str], original_artists: list[str]) -> str:
    cleaned: list[str] = []
    for name in list(arrangers) + list(original_artists):
        n = name.strip()
        if n and n not in cleaned:
            cleaned.append(n)
    return "; ".join(cleaned)


def compose_final_comment(source_work: str, bvid: str, webpage_url: str) -> str:
    lines: list[str] = []
    sw = source_work.strip()
    if sw:
        lines.append(f"原曲出处：{sw}")
    if bvid.strip():
        lines.append(f"BV号：{bvid.strip()}")
    if webpage_url.strip():
        lines.append(f"链接：{webpage_url.strip()}")
    return "\n".join(lines)


class TrackDraft(BaseModel):
    task_id: str
    status: TaskStatus = "queued"
    progress_message: str = "等待处理"
    error: Optional[str] = None

    video: VideoContext

    raw_audio_path: str = ""
    raw_audio_ext: str = ""
    stream_format_id: str = ""
    stream_quality_label: str = ""
    raw_cover_path: str = ""

    # AI 提议 / 用户可编辑字段
    track_type: TrackType = "arrangement"
    original_title: str = ""
    version_label: str = ""
    arrangers: list[str] = Field(default_factory=list)
    original_artists: list[str] = Field(default_factory=list)
    source_work: str = ""
    album: str = ""
    publish_date: str = ""

    cover_mode: CoverMode = "crop_square"
    audio_format: AudioFormatOption = "original"

    lyrics_text: str = ""
    lyrics_source: str = "暂无歌词"
    lyrics_has_candidate: bool = False
    original_lyrics_candidate: str = ""
    original_lyrics_source: str = ""
    bili_subtitles: list["BiliSubtitleTrack"] = Field(default_factory=list)

    confidences: dict[str, ConfidenceLevel] = Field(default_factory=dict)
    evidences: dict[str, str] = Field(default_factory=dict)

    remember_up_rule: bool = False
    up_rule_track_type: UpRuleTrackType = "auto"
    up_rule_note: str = ""

    saved_output_path: str = ""
    saved_lrc_path: str = ""

    # M2
    batch_id: str = ""
    batch_label: str = ""
    source_fav_media_id: int = 0
    fav_move_status: str = ""


class TagPayload(BaseModel):
    title: str
    artist: str
    album: str = ""
    date: str = ""
    comment: str = ""
    lyrics: str = ""
    cover_bytes: Optional[bytes] = Field(default=None, exclude=True)
    cover_mime: str = "image/jpeg"


class BiliSubtitleTrack(BaseModel):
    lan: str
    lan_doc: str = ""
    is_ai: bool = False
    subtitle_url: str = ""


class LyricsCandidate(BaseModel):
    id: str
    provider: LyricsProvider
    title: str
    artist: str = ""
    album: str = ""
    duration_sec: int = 0
    has_translation: bool = False
    lrc_text: str = ""
    source_label: str = ""


class LyricsSearchRequest(BaseModel):
    title: str
    artist: str = ""
    include_translation: Optional[bool] = None


class FetchBiliSubtitleRequest(BaseModel):
    subtitle_url: str
    lan: str = ""
    lan_doc: str = ""
    is_ai: bool = False


class SubmitUrlRequest(BaseModel):
    url_or_bv: str


class ConfirmTrackRequest(BaseModel):
    track_type: TrackType = "arrangement"
    original_title: str
    version_label: str = ""
    arrangers: list[str] = Field(default_factory=list)
    original_artists: list[str] = Field(default_factory=list)
    source_work: str = ""
    album: str = ""
    publish_date: str = ""
    cover_mode: CoverMode = "crop_square"
    audio_format: AudioFormatOption = "original"
    lyrics_text: str = ""
    lyrics_source: str = ""
    remember_up_rule: bool = False
    up_rule_track_type: UpRuleTrackType = "auto"
    up_rule_note: str = ""


class HardwareInfo(BaseModel):
    has_nvidia_gpu: bool = False
    gpu_name: str = ""
    vram_mb: int = 0
    driver_version: str = ""
    recommended_variant: Literal["cpu", "cuda"] = "cpu"
    recommend_reason: str = ""
    estimated_size_cpu_mb: int = 900
    estimated_size_cuda_mb: int = 3200


class AlignerInstallState(BaseModel):
    status: AlignerInstallStatus = "idle"
    variant: str = ""
    stage: str = ""
    progress: int = 0
    message: str = ""
    logs: list[str] = Field(default_factory=list)
    error: str = ""


class AlignerStatus(BaseModel):
    installed: bool = False
    variant: AlignerVariant = "none"
    cuda_ready: bool = False
    version: str = ""
    plugin_dir: str = ""
    runtime_size_bytes: int = 0
    models_size_bytes: int = 0
    total_size_bytes: int = 0
    whisper_model: WhisperModelSize = "small"
    hardware: HardwareInfo = Field(default_factory=HardwareInfo)
    install_state: AlignerInstallState = Field(default_factory=AlignerInstallState)
    active_jobs: int = 0


class AlignerInstallRequest(BaseModel):
    variant: AlignerInstallVariantChoice = "auto"
    use_mirror: bool = True
    whisper_model: WhisperModelSize = "small"


class LineAlignmentMeta(BaseModel):
    line_index: int
    start_ms: int
    end_ms: int = 0
    confidence: ConfidenceLevel = "medium"
    score: float = 0.0
    interpolated: bool = False


class TaskLyricsAlignRequest(BaseModel):
    mode: AlignJobMode = "align"
    reference_lrc: str = ""
    reference_source: str = ""
    language: str = ""
    skip_separation: bool = False
    whisper_model: Optional[WhisperModelSize] = None
    transcribe_engine: Optional[TranscribeEngine] = None
    separator_model: Optional[SeparatorModelOption] = None
    align_engine: Optional[AlignEngineOption] = None
    bilingual_mode: BilingualInputMode = "auto"


class TaskLyricsAlignResult(BaseModel):
    lrc_text: str
    source_label: str
    mode: AlignJobMode
    aligned_lines: int = 0
    has_translation: bool = False
    detected_language: str = ""
    elapsed_sec: float = 0.0
    engine_used: str = ""
    line_meta: list[LineAlignmentMeta] = Field(default_factory=list)


class LyricsProofreadRequest(BaseModel):
    lrc_text: str


class LyricsProofreadResult(BaseModel):
    lrc_text: str
    changed_lines: int = 0
    summary: str = ""


class LyricsExtractContextResult(BaseModel):
    found: bool = False
    lyrics_text: str = ""
    message: str = ""


class TaskAlignProgress(BaseModel):
    running: bool = False
    mode: str = ""
    stage: str = ""
    percent: int = 0
    message: str = ""
    elapsed_sec: float = 0.0
    error: str = ""
