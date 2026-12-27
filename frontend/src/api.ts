import type {
  AccountStatus,
  AiCorrectScope,
  AlignEngineOption,
  AlignJobMode,
  AlignerInstallVariantChoice,
  AlignerStatus,
  AppSettings,
  BatchSubmitPayload,
  BatchSubmitResult,
  BilingualInputMode,
  ComponentsStatus,
  ConfirmTrackPayload,
  CoverMode,
  ExpandResult,
  FavFolder,
  GlobalRule,
  HealthStatus,
  IngestRecord,
  LyricsCandidate,
  LyricsExtractContextResult,
  LyricsProofreadResult,
  QrLoginPoll,
  QrLoginStart,
  QueueStatus,
  RegexRuleItem,
  SeparatorModelOption,
  TaskAlignProgress,
  TaskLyricsAlignResult,
  TrackDraft,
  TrackType,
  TranscribeEngine,
  UpRule,
  WhisperModelSize,
  YtdlpCheckResult,
  YtdlpUpdateResult,
} from './types';

export function getApiBase(): string {
  if (window.bilituneDesktop?.backendBaseUrl) {
    return window.bilituneDesktop.backendBaseUrl;
  }
  if (import.meta.env.VITE_API_BASE) {
    return import.meta.env.VITE_API_BASE;
  }
  if (typeof window !== 'undefined' && /^https?:/i.test(window.location.protocol)) {
    return '';
  }
  return 'http://127.0.0.1:18765';
}

export function getAuthToken(): string {
  return (window.bilituneDesktop?.authToken || '').trim();
}

function appendAuthQuery(url: string): string {
  const token = getAuthToken();
  if (!token) return url;
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAuthToken();
  const res = await fetch(`${getApiBase()}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { 'X-BiliTune-Token': token } : {}),
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) {
        detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getHealth: () => requestJson<HealthStatus>('/api/health'),
  getSettings: () => requestJson<AppSettings>('/api/settings'),
  updateSettings: (settings: AppSettings) =>
    requestJson<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(settings),
    }),
  listTasks: () => requestJson<TrackDraft[]>('/api/tasks'),
  submitUrl: (url_or_bv: string) =>
    requestJson<TrackDraft>('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({ url_or_bv }),
    }),
  retryTask: (taskId: string) =>
    requestJson<TrackDraft>(`/api/tasks/${encodeURIComponent(taskId)}/retry`, {
      method: 'POST',
    }),
  deleteTask: (taskId: string) =>
    requestJson<{ deleted: boolean }>(`/api/tasks/${encodeURIComponent(taskId)}`, {
      method: 'DELETE',
    }),
  confirmTask: (taskId: string, payload: ConfirmTrackPayload) =>
    requestJson<TrackDraft>(`/api/tasks/${encodeURIComponent(taskId)}/confirm`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateTaskMetadata: (taskId: string, payload: ConfirmTrackPayload) =>
    requestJson<TrackDraft>(`/api/tasks/${encodeURIComponent(taskId)}/metadata`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  getCoverPreviewUrl: (taskId: string, mode: CoverMode, cacheBuster = '') =>
    appendAuthQuery(
      `${getApiBase()}/api/tasks/${encodeURIComponent(taskId)}/cover-preview?mode=${mode}${
        cacheBuster ? `&t=${encodeURIComponent(cacheBuster)}` : ''
      }`,
    ),
  getTaskAudioUrl: (taskId: string) =>
    appendAuthQuery(`${getApiBase()}/api/tasks/${encodeURIComponent(taskId)}/audio`),
  getTaskVideoStreamUrl: (taskId: string, qn: 32 | 64 | 80 = 64) =>
    appendAuthQuery(`${getApiBase()}/api/tasks/${encodeURIComponent(taskId)}/video-stream?qn=${qn}`),
  updateTaskLyrics: (taskId: string, payload: { lyrics_text: string; lyrics_source: string }) =>
    requestJson<{ task: TrackDraft; updated_file: boolean; updated_lrc: boolean }>(
      `/api/tasks/${encodeURIComponent(taskId)}/lyrics`,
      {
        method: 'PUT',
        body: JSON.stringify(payload),
      },
    ),
  relocateTaskOutputPath: (taskId: string, path: string) =>
    requestJson<{ task: TrackDraft }>(`/api/tasks/${encodeURIComponent(taskId)}/output-path`, {
      method: 'PUT',
      body: JSON.stringify({ path }),
    }),
  previewFilename: (params: {
    track_type?: TrackType;
    original_title: string;
    version_label: string;
    arrangers: string[];
    original_artists: string[];
    bvid: string;
    uploader: string;
    ext: string;
    template?: string;
    regex_pattern?: string;
    regex_replacement?: string;
    regex_rules?: RegexRuleItem[];
  }) =>
    requestJson<{ final_title: string; final_artist: string; filename: string }>(
      '/api/preview-filename',
      {
        method: 'POST',
        body: JSON.stringify(params),
      },
    ),
  listUpRules: () => requestJson<UpRule[]>('/api/up-rules'),
  deleteUpRule: (mid: number) =>
    requestJson<{ deleted: boolean }>(`/api/up-rules/${mid}`, {
      method: 'DELETE',
    }),
  listGlobalRules: () => requestJson<GlobalRule[]>('/api/global-rules'),
  createGlobalRule: (rule_note: string, field_hint = '') =>
    requestJson<GlobalRule>('/api/global-rules', {
      method: 'POST',
      body: JSON.stringify({ rule_note, field_hint }),
    }),
  deleteGlobalRule: (ruleId: string) =>
    requestJson<{ deleted: boolean }>(`/api/global-rules/${encodeURIComponent(ruleId)}`, {
      method: 'DELETE',
    }),
  aiCorrectTask: (
    taskId: string,
    payload: {
      field: string;
      instruction: string;
      scope: AiCorrectScope;
      current_values: Record<string, unknown>;
    },
  ) =>
    requestJson<{ task: TrackDraft; saved_memory: string; file_sync_warning?: string }>(
      `/api/tasks/${encodeURIComponent(taskId)}/ai-correct`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),
  revealFileOnServer: (path: string) =>
    requestJson<{ ok: boolean }>('/api/system/reveal', {
      method: 'POST',
      body: JSON.stringify({ path }),
    }),

  // ---- M2 ----
  getAccount: () => requestJson<AccountStatus>('/api/account'),
  startQrLogin: () => requestJson<QrLoginStart>('/api/account/qr', { method: 'POST' }),
  pollQrLogin: (qrcodeKey: string) =>
    requestJson<QrLoginPoll>(`/api/account/qr/${encodeURIComponent(qrcodeKey)}`),
  logout: () => requestJson<{ ok: boolean }>('/api/account/logout', { method: 'POST' }),
  listFavFolders: () => requestJson<FavFolder[]>('/api/favorites'),
  listFavItems: (mediaId: number, pn = 1, ps = 20) =>
    requestJson<ExpandResult>(`/api/favorites/${mediaId}/items?pn=${pn}&ps=${ps}`),
  expandInput: (url_or_bv: string) =>
    requestJson<ExpandResult>('/api/expand', {
      method: 'POST',
      body: JSON.stringify({ url_or_bv }),
    }),
  submitBatch: (payload: BatchSubmitPayload) =>
    requestJson<BatchSubmitResult>('/api/tasks/batch', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getQueue: () => requestJson<QueueStatus>('/api/queue'),
  pauseQueue: () => requestJson<{ paused: boolean }>('/api/queue/pause', { method: 'POST' }),
  resumeQueue: () => requestJson<{ paused: boolean }>('/api/queue/resume', { method: 'POST' }),
  listIngested: () => requestJson<IngestRecord[]>('/api/ingested'),
  deleteIngested: (key: string) =>
    requestJson<{ deleted: boolean }>(`/api/ingested/${encodeURIComponent(key)}`, {
      method: 'DELETE',
    }),
  generateRegexRule: (requirement: string) =>
    requestJson<{
      rule: RegexRuleItem;
      example: string;
      preview_arrangement_before: string;
      preview_arrangement_after: string;
      preview_original_before: string;
      preview_original_after: string;
    }>('/api/regex-rules/generate', {
      method: 'POST',
      body: JSON.stringify({ requirement }),
    }),
  searchLyrics: (params: { title: string; artist?: string; include_translation?: boolean }) =>
    requestJson<LyricsCandidate[]>('/api/lyrics/search', {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  fetchBiliSubtitle: (
    taskId: string,
    params: { subtitle_url: string; lan?: string; lan_doc: string; is_ai: boolean },
  ) =>
    requestJson<{ lrc_text: string; source_label: string }>(
      `/api/tasks/${encodeURIComponent(taskId)}/lyrics/bili-subtitle`,
      {
        method: 'POST',
        body: JSON.stringify(params),
      },
    ),

  // ---- M4: 本地对齐组件管理与按需对齐/语音识别 ----
  getAlignerStatus: () => requestJson<AlignerStatus>('/api/aligner/status'),
  installAligner: (params: {
    variant: AlignerInstallVariantChoice;
    use_mirror: boolean;
    whisper_model: WhisperModelSize;
  }) =>
    requestJson<AlignerStatus>('/api/aligner/install', {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  cancelAlignerInstall: () =>
    requestJson<AlignerStatus>('/api/aligner/install/cancel', {
      method: 'POST',
    }),
  uninstallAligner: (modelsOnly = false) =>
    requestJson<AlignerStatus>(`/api/aligner?models_only=${modelsOnly ? 'true' : 'false'}`, {
      method: 'DELETE',
    }),
  alignTaskLyrics: (
    taskId: string,
    params: {
      mode: AlignJobMode;
      reference_lrc?: string;
      reference_source?: string;
      language?: string;
      skip_separation?: boolean;
      whisper_model?: WhisperModelSize;
      transcribe_engine?: TranscribeEngine;
      separator_model?: SeparatorModelOption;
      align_engine?: AlignEngineOption;
      bilingual_mode?: BilingualInputMode;
    },
  ) =>
    requestJson<TaskLyricsAlignResult>(`/api/tasks/${encodeURIComponent(taskId)}/lyrics/align`, {
      method: 'POST',
      body: JSON.stringify(params),
    }),
  getTaskAlignProgress: (taskId: string) =>
    requestJson<TaskAlignProgress>(`/api/tasks/${encodeURIComponent(taskId)}/lyrics/align-progress`),
  proofreadTaskLyrics: (taskId: string, lrcText: string) =>
    requestJson<LyricsProofreadResult>(`/api/tasks/${encodeURIComponent(taskId)}/lyrics/proofread`, {
      method: 'POST',
      body: JSON.stringify({ lrc_text: lrcText }),
    }),
  extractContextLyrics: (taskId: string) =>
    requestJson<LyricsExtractContextResult>(
      `/api/tasks/${encodeURIComponent(taskId)}/lyrics/extract-context`,
      { method: 'POST' },
    ),

  // ---- M5: 组件状态与 yt-dlp 双槽热更新 ----
  getComponentsStatus: () => requestJson<ComponentsStatus>('/api/components/status'),
  checkYtdlpUpdate: () => requestJson<YtdlpCheckResult>('/api/components/yt-dlp/check'),
  updateYtdlp: () =>
    requestJson<YtdlpUpdateResult>('/api/components/yt-dlp/update', { method: 'POST' }),
  rollbackYtdlp: () =>
    requestJson<{ rolled_back: boolean; components: ComponentsStatus }>(
      '/api/components/yt-dlp/rollback',
      { method: 'POST' },
    ),
};
