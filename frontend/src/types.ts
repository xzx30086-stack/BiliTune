export type ConfidenceLevel = 'high' | 'medium' | 'low';
export type CoverMode = 'crop_square' | 'original' | 'blur_square';
export type AudioFormatOption = 'original' | 'mp3' | 'flac' | 'm4a' | 'opus';
export type DirStructureOption = 'flat' | 'by_artist' | 'by_uploader';
export type IngestDedupeMode = 'local_record' | 'fav_move';
export type TrackType = 'arrangement' | 'original';
export type UpRuleTrackType = 'auto' | 'arrangement' | 'original';
export type LyricsProvider = 'bilibili_cc' | 'bilibili_ai' | 'netease' | 'qqmusic' | 'lrclib';
export type AlignerVariant = 'none' | 'cpu' | 'cuda';
export type AlignerInstallVariantChoice = 'auto' | 'cpu' | 'cuda';
export type AlignerInstallStatus = 'idle' | 'installing' | 'cancelling' | 'completed' | 'failed';
export type WhisperModelSize = 'tiny' | 'base' | 'small' | 'medium' | 'large-v3-turbo' | 'large-v3';
export type SeparatorModelOption = 'Kim_Vocal_2.onnx' | 'model_bs_roformer_ep_317_sdr_12.9755.ckpt';
export type TranscribeEngine = 'whisper' | 'sensevoice';
export type AlignJobMode = 'align' | 'transcribe' | 'timestamps_only';
export type AlignEngineOption =
  | 'auto'
  | 'phonetic_whisper'
  | 'phonetic_funasr'
  | 'stable_ts'
  | 'cloud_asr';
export type BilingualInputMode = 'auto' | 'none' | 'alternating' | 'inline';

export interface LineAlignmentMeta {
  line_index: number;
  start_ms: number;
  end_ms: number;
  confidence: ConfidenceLevel;
  score: number;
  interpolated: boolean;
}

export interface HardwareInfo {
  has_nvidia_gpu: boolean;
  gpu_name: string;
  vram_mb: number;
  driver_version: string;
  recommended_variant: 'cpu' | 'cuda';
  recommend_reason: string;
  estimated_size_cpu_mb: number;
  estimated_size_cuda_mb: number;
}

export interface AlignerInstallState {
  status: AlignerInstallStatus;
  variant: string;
  stage: string;
  progress: number;
  message: string;
  logs: string[];
  error: string;
}

export interface AlignerStatus {
  installed: boolean;
  variant: AlignerVariant;
  cuda_ready?: boolean;
  version: string;
  plugin_dir: string;
  runtime_size_bytes: number;
  models_size_bytes: number;
  total_size_bytes: number;
  whisper_model: WhisperModelSize;
  hardware: HardwareInfo;
  install_state: AlignerInstallState;
  active_jobs: number;
}

export interface TaskLyricsAlignResult {
  lrc_text: string;
  source_label: string;
  mode: AlignJobMode;
  aligned_lines: number;
  has_translation: boolean;
  detected_language: string;
  elapsed_sec: number;
  engine_used?: string;
  line_meta?: LineAlignmentMeta[];
}

export interface BinaryStatusItem {
  available: boolean;
  path: string;
  version: string;
  source: string;
  error: string;
}

export interface ComponentsStatus {
  yt_dlp: BinaryStatusItem;
  ffmpeg: BinaryStatusItem;
  has_user_ytdlp_override: boolean;
  user_bin_dir: string;
}

export interface YtdlpCheckResult {
  current_version: string;
  latest_version: string;
  has_update: boolean;
  source: string;
  has_user_override: boolean;
  asset_name: string;
  local_name: string;
  asset_size: number;
  download_url: string;
  checksums_url: string;
  published_at: string;
  release_url: string;
}

export interface YtdlpUpdateResult {
  updated: boolean;
  version: string;
  sha256: string;
  path: string;
  components: ComponentsStatus;
}

export interface TaskAlignProgress {
  running: boolean;
  mode: string;
  stage: string;
  percent: number;
  message: string;
  elapsed_sec: number;
  error: string;
}

export interface LyricsProofreadResult {
  lrc_text: string;
  changed_lines: number;
  summary: string;
}

export interface LyricsExtractContextResult {
  found: boolean;
  lyrics_text: string;
  message: string;
}

export interface BiliSubtitleTrack {
  lan: string;
  lan_doc: string;
  is_ai: boolean;
  subtitle_url: string;
}

export interface LyricsCandidate {
  id: string;
  provider: LyricsProvider;
  title: string;
  artist: string;
  album: string;
  duration_sec: number;
  has_translation: boolean;
  lrc_text: string;
  source_label: string;
}

export interface RegexRuleItem {
  id: string;
  label: string;
  pattern: string;
  replacement: string;
  enabled: boolean;
}
export type TaskStatus =
  | 'queued'
  | 'fetching_info'
  | 'downloading'
  | 'identifying'
  | 'ready_for_review'
  | 'saving'
  | 'completed'
  | 'failed';

export interface AppSettings {
  llm_base_url: string;
  llm_api_key: string;
  llm_model: string;
  output_dir: string;
  dir_structure: DirStructureOption;
  filename_template: string;
  filename_regex_pattern: string;
  filename_regex_replacement: string;
  filename_regex_rules: RegexRuleItem[];
  audio_format: AudioFormatOption;
  mp3_bitrate: string;
  prefer_dolby: boolean;
  cover_mode: CoverMode;
  lyrics_embed: boolean;
  lyrics_export_lrc: boolean;
  lyrics_with_translation: boolean;
  rule_memory_enabled: boolean;
  write_date_tag: boolean;
  proxy_url: string;
  ingest_dedupe_mode: IngestDedupeMode;
  dedupe_skip_ingested: boolean;
  fav_move_enabled: boolean;
  fav_inbox_media_id: number;
  fav_inbox_title: string;
  fav_outbox_media_id: number;
  fav_outbox_title: string;
  clipboard_watch_enabled: boolean;
  aligner_auto_run?: boolean;
  aligner_auto_transcribe?: boolean;
  aligner_whisper_model?: WhisperModelSize;
  aligner_separator_model?: SeparatorModelOption;
  aligner_transcribe_engine?: TranscribeEngine;
  aligner_align_engine?: AlignEngineOption;
  aligner_use_mirror?: boolean;
  cloud_asr_enabled?: boolean;
  cloud_asr_base_url?: string;
  cloud_asr_api_key?: string;
  cloud_asr_model?: string;
  onboarding_completed?: boolean;
}

export interface AccountStatus {
  logged_in: boolean;
  mid: number;
  uname: string;
  face: string;
  vip_active: boolean;
  vip_label: string;
}

export type QrPollStatus = 'waiting_scan' | 'waiting_confirm' | 'expired' | 'success' | 'error';

export interface QrLoginStart {
  qrcode_key: string;
  url: string;
  qr_image_data_url: string;
}

export interface QrLoginPoll {
  status: QrPollStatus;
  message: string;
}

export interface FavFolder {
  media_id: number;
  title: string;
  media_count: number;
}

export type ExpandKind = 'video' | 'multi_page' | 'collection' | 'favorite';

export interface ExpandItem {
  bvid: string;
  aid: number;
  page: number;
  title: string;
  part_title: string;
  cover: string;
  uploader_name: string;
  duration_sec: number;
  ingested: boolean;
  ingested_path: string;
}

export interface ExpandResult {
  kind: ExpandKind;
  title: string;
  source_fav_media_id: number;
  items: ExpandItem[];
  page?: number;
  page_size?: number;
  has_more?: boolean;
  total_count?: number;
}

export interface BatchSubmitPayload {
  items: { bvid: string; page: number }[];
  source_fav_media_id: number;
  batch_label: string;
  force: boolean;
}

export interface BatchSubmitResult {
  created: TrackDraft[];
  skipped: { bvid: string; page: number; reason: string }[];
}

export interface QueueStatus {
  paused: boolean;
  active: number;
  queued: number;
}

export interface IngestRecord {
  key: string;
  bvid: string;
  page: number;
  title: string;
  artist: string;
  output_path: string;
  ingested_at: string;
}

export interface VideoContext {
  bvid: string;
  aid: number;
  cid: number;
  page: number;
  page_title: string;
  video_title: string;
  uploader_name: string;
  uploader_mid: number;
  collection_title: string;
  publish_date: string;
  duration_sec: number;
  description: string;
  tags: string[];
  top_comments: string[];
  cover_url: string;
  webpage_url: string;
}

export interface TrackDraft {
  task_id: string;
  status: TaskStatus;
  progress_message: string;
  error: string | null;
  video: VideoContext;
  raw_audio_path: string;
  raw_audio_ext: string;
  stream_format_id: string;
  stream_quality_label: string;
  raw_cover_path: string;

  track_type: TrackType;
  original_title: string;
  version_label: string;
  arrangers: string[];
  original_artists: string[];
  source_work: string;
  album: string;
  publish_date: string;

  cover_mode: CoverMode;
  audio_format: AudioFormatOption;
  lyrics_text: string;
  lyrics_source: string;
  lyrics_has_candidate: boolean;
  original_lyrics_candidate: string;
  original_lyrics_source: string;
  bili_subtitles: BiliSubtitleTrack[];

  confidences: Record<string, ConfidenceLevel>;
  evidences: Record<string, string>;

  remember_up_rule: boolean;
  up_rule_track_type: UpRuleTrackType;
  up_rule_note: string;

  saved_output_path: string;
  saved_lrc_path: string;

  batch_id: string;
  batch_label: string;
  source_fav_media_id: number;
  fav_move_status: string;
}

export interface UpRule {
  uploader_mid: number;
  uploader_name: string;
  default_track_type: UpRuleTrackType;
  rule_note: string;
  example_video_title: string;
  example_output_summary: string;
}

export interface GlobalRule {
  id: string;
  rule_note: string;
  field_hint: string;
  created_at: string;
}

export type AiCorrectScope = 'once' | 'up' | 'global';

export interface HealthStatus {
  status: string;
  version: string;
  api_key_configured: boolean;
  aligner_installed?: boolean;
  binaries: {
    yt_dlp?: { available: boolean; path?: string; version?: string; error?: string };
    ffmpeg?: { available: boolean; path?: string; version?: string; error?: string };
  };
}

export interface ConfirmTrackPayload {
  track_type: TrackType;
  original_title: string;
  version_label: string;
  arrangers: string[];
  original_artists: string[];
  source_work: string;
  album: string;
  publish_date: string;
  cover_mode: CoverMode;
  audio_format: AudioFormatOption;
  lyrics_text: string;
  lyrics_source?: string;
  remember_up_rule: boolean;
  up_rule_track_type: UpRuleTrackType;
  up_rule_note: string;
}

declare global {
  interface Window {
    bilituneDesktop?: {
      backendBaseUrl: string;
      authToken?: string;
      selectDirectory: (defaultPath?: string) => Promise<string | null>;
      selectAudioFile?: (defaultPath?: string) => Promise<string | null>;
      showItemInFolder: (targetPath: string) => Promise<boolean>;
      openExternal: (url: string) => Promise<boolean>;
      setClipboardWatchEnabled?: (enabled: boolean) => Promise<boolean>;
      onClipboardLink?: (callback: (text: string) => void) => () => void;
    };
  }
}
