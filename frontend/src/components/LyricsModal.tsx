import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  AudioLines,
  BookOpen,
  ChevronDown,
  ChevronRight,
  Clock,
  Cloud,
  Code2,
  Cpu,
  FileText,
  Headphones,
  Languages,
  Loader2,
  Mic,
  PictureInPicture2,
  RefreshCw,
  Search,
  Sparkles,
  Subtitles,
  Wand2,
  X,
} from 'lucide-react';
import { api } from '../api';
import type {
  AlignEngineOption,
  AlignJobMode,
  BiliSubtitleTrack,
  BilingualInputMode,
  LineAlignmentMeta,
  LyricsCandidate,
  SeparatorModelOption,
  TaskAlignProgress,
  TrackType,
  TranscribeEngine,
} from '../types';
import { LyricsSyncEditor } from './LyricsSyncEditor';

interface Props {
  open: boolean;
  taskId: string;
  trackType: TrackType;
  defaultTitle: string;
  defaultArtist: string;
  trackTitle: string;
  lyricsSource: string;
  lyricsText: string;
  originalLyricsCandidate: string;
  originalLyricsSource: string;
  biliSubtitles: BiliSubtitleTrack[];
  lyricsWithTranslation: boolean;
  exportLrc: boolean;
  alignerInstalled: boolean;
  cloudAsrEnabled?: boolean;
  hasRawAudio: boolean;
  isCompleted?: boolean;
  defaultSeparatorModel?: SeparatorModelOption;
  defaultTranscribeEngine?: TranscribeEngine;
  defaultAlignEngine?: AlignEngineOption;
  onOpenAlignerSettings: () => void;
  onOpenLyricsGuide?: () => void;
  onRelocateAudio?: () => Promise<boolean>;
  onSave: (nextLyrics: string, nextSource: string) => void | Promise<void>;
  onClose: () => void;
}

const LRC_TAG_RE = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g;
const LRC_TAG_TEST_RE = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/;

function shiftLrcText(raw: string, offsetMs: number): string {
  if (!raw || offsetMs === 0) return raw;
  return raw
    .split(/\r?\n/)
    .map((line) =>
      line.replace(LRC_TAG_RE, (_full, mStr: string, sStr: string, fStr?: string) => {
        const m = parseInt(mStr, 10);
        const s = parseInt(sStr, 10);
        let msPart = 0;
        if (fStr) {
          if (fStr.length === 1) msPart = parseInt(fStr, 10) * 100;
          else if (fStr.length === 2) msPart = parseInt(fStr, 10) * 10;
          else msPart = parseInt(fStr.slice(0, 3), 10);
        }
        const totalMs = Math.max(0, m * 60000 + s * 1000 + msPart + offsetMs);
        const totalCs = Math.max(0, Math.round(totalMs / 10));
        const mm = Math.floor(totalCs / 6000);
        const ss = Math.floor((totalCs % 6000) / 100);
        const cc = totalCs % 100;
        return `[${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}.${String(cc).padStart(2, '0')}]`;
      }),
    )
    .join('\n');
}

function previewSnippet(lrc: string): string {
  return lrc
    .split(/\r?\n/)
    .map((l) => l.replace(LRC_TAG_RE, '').trim())
    .filter(Boolean)
    .slice(0, 2)
    .join(' / ');
}

function formatDuration(sec: number): string {
  if (!sec || sec <= 0) return '';
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

const VIDEO_QUALITY_STORAGE_KEY = 'bilitune_video_quality';
type VideoQualityQn = 32 | 64 | 80;
const VIDEO_QUALITY_OPTIONS: { qn: VideoQualityQn; label: string }[] = [
  { qn: 32, label: '480P' },
  { qn: 64, label: '720P' },
  { qn: 80, label: '1080P' },
];

function loadSavedVideoQuality(): VideoQualityQn {
  try {
    const raw = Number(localStorage.getItem(VIDEO_QUALITY_STORAGE_KEY));
    if (raw === 32 || raw === 64 || raw === 80) return raw;
  } catch {
    // ignore storage errors
  }
  return 64;
}

export const LyricsModal: React.FC<Props> = ({
  open,
  taskId,
  trackType,
  defaultTitle,
  defaultArtist,
  trackTitle,
  lyricsSource,
  lyricsText,
  originalLyricsCandidate,
  originalLyricsSource,
  biliSubtitles,
  lyricsWithTranslation,
  exportLrc,
  alignerInstalled,
  cloudAsrEnabled = false,
  hasRawAudio,
  isCompleted = false,
  defaultSeparatorModel,
  defaultTranscribeEngine,
  defaultAlignEngine,
  onOpenAlignerSettings,
  onOpenLyricsGuide,
  onRelocateAudio,
  onSave,
  onClose,
}) => {
  const [text, setText] = useState(lyricsText);
  const [source, setSource] = useState(lyricsSource);
  const [viewMode, setViewMode] = useState<'sync' | 'raw'>('sync');
  const [lineMeta, setLineMeta] = useState<LineAlignmentMeta[]>([]);

  // 「只打声音时间」原曲参考询问弹窗状态
  const [askOrigRefOpen, setAskOrigRefOpen] = useState(false);

  const [searchTitle, setSearchTitle] = useState(defaultTitle);
  const [searchArtist, setSearchArtist] = useState(defaultArtist);
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState<LyricsCandidate[]>([]);
  const [searchedOnce, setSearchedOnce] = useState(false);

  const [fetchingSubUrl, setFetchingSubUrl] = useState<string | null>(null);
  const [aligningMode, setAligningMode] = useState<AlignJobMode | null>(null);
  const [alignLang, setAlignLang] = useState('');
  const [skipSeparation, setSkipSeparation] = useState(false);
  const [alignEngine, setAlignEngine] = useState<AlignEngineOption>(defaultAlignEngine || 'auto');
  const [bilingualMode, setBilingualMode] = useState<BilingualInputMode>('auto');
  const [transcribeEngine, setTranscribeEngine] = useState<TranscribeEngine>(
    defaultTranscribeEngine || 'sensevoice',
  );
  const [separatorModel, setSeparatorModel] = useState<SeparatorModelOption>(
    defaultSeparatorModel || 'model_bs_roformer_ep_317_sdr_12.9755.ckpt',
  );
  const [fallbackOpen, setFallbackOpen] = useState(false);

  const [proofreading, setProofreading] = useState(false);
  const [extractingContext, setExtractingContext] = useState(false);
  const [savingLyrics, setSavingLyrics] = useState(false);
  const [alignProgress, setAlignProgress] = useState<TaskAlignProgress | null>(null);
  const [aiNotice, setAiNotice] = useState<string | null>(null);
  const [toolError, setToolError] = useState<string | null>(null);

  const [showVideo, setShowVideo] = useState(false);
  const [videoQuality, setVideoQuality] = useState<VideoQualityQn>(loadSavedVideoQuality);
  const [videoLoading, setVideoLoading] = useState(false);
  const [videoError, setVideoError] = useState<string | null>(null);
  const [videoReloadKey, setVideoReloadKey] = useState(0);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const handleSelectVideoQuality = (qn: VideoQualityQn) => {
    if (qn === videoQuality) return;
    setVideoQuality(qn);
    setVideoError(null);
    setVideoLoading(true);
    try {
      localStorage.setItem(VIDEO_QUALITY_STORAGE_KEY, String(qn));
    } catch {
      // ignore storage errors
    }
  };

  useEffect(() => {
    if (open) {
      setText(lyricsText);
      setSource(lyricsSource);
      setViewMode(lyricsText.trim() && LRC_TAG_TEST_RE.test(lyricsText) ? 'sync' : 'raw');
      setLineMeta([]);
      setAskOrigRefOpen(false);
      setSearchTitle(defaultTitle);
      setSearchArtist(defaultArtist);
      setSearchResults([]);
      setSearchedOnce(false);
      setAligningMode(null);
      setAlignProgress(null);
      setAlignEngine(defaultAlignEngine || 'auto');
      setBilingualMode('auto');
      setTranscribeEngine(defaultTranscribeEngine || 'sensevoice');
      setSeparatorModel(defaultSeparatorModel || 'model_bs_roformer_ep_317_sdr_12.9755.ckpt');
      setFallbackOpen(false);
      setProofreading(false);
      setExtractingContext(false);
      setAiNotice(null);
      setToolError(null);
      setShowVideo(false);
      setVideoLoading(false);
      setVideoError(null);
      setVideoReloadKey(0);
    }
  }, [
    open,
    lyricsText,
    lyricsSource,
    defaultTitle,
    defaultArtist,
    defaultSeparatorModel,
    defaultTranscribeEngine,
    defaultAlignEngine,
  ]);

  useEffect(() => {
    if (!open || !aligningMode) return;
    let active = true;
    const poll = () => {
      api
        .getTaskAlignProgress(taskId)
        .then((p) => {
          if (active) setAlignProgress(p);
        })
        .catch(() => {});
    };
    poll();
    const timer = setInterval(poll, 500);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [open, aligningMode, taskId]);

  useEffect(() => {
    if ((!open || !showVideo) && document.pictureInPictureElement) {
      document.exitPictureInPicture().catch(() => {});
    }
  }, [open, showVideo]);

  if (!open) return null;

  const handleShift = (offsetMs: number) => {
    setText((prev) => shiftLrcText(prev, offsetMs));
  };

  const handleSearch = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const t = searchTitle.trim();
    if (!t) return;
    setSearching(true);
    setToolError(null);
    setSearchedOnce(true);
    try {
      const list = await api.searchLyrics({
        title: t,
        artist: searchArtist.trim(),
        include_translation: lyricsWithTranslation,
      });
      setSearchResults(list);
    } catch (err) {
      setToolError(err instanceof Error ? err.message : '搜索歌词失败');
    } finally {
      setSearching(false);
    }
  };

  const handleLoadBiliSub = async (sub: BiliSubtitleTrack) => {
    setFetchingSubUrl(sub.subtitle_url);
    setToolError(null);
    try {
      const res = await api.fetchBiliSubtitle(taskId, {
        subtitle_url: sub.subtitle_url,
        lan: sub.lan,
        lan_doc: sub.lan_doc || sub.lan,
        is_ai: sub.is_ai,
      });
      setText(res.lrc_text);
      setSource(res.source_label);
      setLineMeta([]);
      setViewMode('sync');
    } catch (err) {
      setToolError(err instanceof Error ? err.message : '拉取 B站 字幕失败');
    } finally {
      setFetchingSubUrl(null);
    }
  };

  const handleRunAligner = async (
    mode: AlignJobMode,
    overrideRefLrc?: string,
    overrideRefSource?: string,
  ) => {
    if (!hasRawAudio) {
      setToolError('原始音频尚未下载就绪，无法执行打轴或切分时间轴');
      return;
    }
    const isCloud = mode === 'align' && alignEngine === 'cloud_asr';
    if (isCloud && !cloudAsrEnabled) {
      setToolError('尚未启用云端打轴引擎，请先在「设置 → 本地对齐与云端打轴」中开启并填写 API Key');
      return;
    }
    if (!isCloud && !alignerInstalled) {
      setToolError('尚未安装本地对齐组件，请先在设置中安装（或切换至云端打轴引擎）');
      return;
    }

    const referenceText =
      overrideRefLrc !== undefined
        ? overrideRefLrc
        : text.trim()
        ? text
        : originalLyricsCandidate;

    if (mode === 'align' && !referenceText.trim()) {
      setToolError('请先在左侧粘贴歌词或通过右侧载入一首原曲歌词，再执行自动打轴');
      return;
    }

    setAligningMode(mode);
    setAlignProgress({
      running: true,
      mode,
      stage: 'init',
      percent: 3,
      message: mode === 'timestamps_only' ? '正在启动干声乐句切轴…' : '正在启动打轴任务…',
      elapsed_sec: 0,
      error: '',
    });
    setToolError(null);
    setAiNotice(null);
    try {
      const res = await api.alignTaskLyrics(taskId, {
        mode,
        reference_lrc: mode === 'align' ? referenceText : '',
        reference_source:
          mode === 'align'
            ? overrideRefSource || (text.trim() ? source || '当前歌词' : originalLyricsSource || '原曲歌词')
            : '',
        language: alignLang,
        skip_separation: skipSeparation,
        transcribe_engine: transcribeEngine,
        separator_model: separatorModel,
        align_engine: alignEngine,
        bilingual_mode: bilingualMode,
      });
      setText(res.lrc_text);
      setSource(res.source_label);
      setLineMeta(res.line_meta || []);
      setViewMode('sync');
      if (mode === 'timestamps_only') {
        setAiNotice(
          `已切分 ${res.aligned_lines} 句声音时间轴骨架（耗时 ${res.elapsed_sec}s）。点击左侧任意行即可试听并打字填词，回车自动跳下一句。`,
        );
      } else if (mode === 'align') {
        const lowCount = (res.line_meta || []).filter((m) => m.confidence === 'low').length;
        setAiNotice(
          `打轴完成（引擎: ${res.engine_used || alignEngine}，耗时 ${res.elapsed_sec}s）${
            lowCount > 0 ? `，其中 ${lowCount} 行已标琥珀色建议试听核查` : '，全部行读音命中良好'
          }。`,
        );
      }
    } catch (err) {
      setToolError(err instanceof Error ? err.message : '歌词打轴处理失败');
    } finally {
      setAligningMode(null);
    }
  };

  const handleConfirmUseOrigRef = async () => {
    setAskOrigRefOpen(false);
    if (originalLyricsCandidate.trim()) {
      setText(originalLyricsCandidate);
      setSource(originalLyricsSource || '原曲歌词');
      await handleRunAligner('align', originalLyricsCandidate, originalLyricsSource || '原曲歌词');
      return;
    }
    // 暂无预查原曲歌词，自动触发一次在线搜索
    if (searchTitle.trim()) {
      setAiNotice('正在为你搜索原曲歌词，请在右侧「在线检索」中点选一首后自动打轴。');
      await handleSearch();
    } else {
      setToolError('请先在右侧「在线检索」输入原曲歌名搜索，或切到 LRC 源码视图粘贴歌词。');
    }
  };

  const handleConfirmPureTimestamps = async () => {
    setAskOrigRefOpen(false);
    await handleRunAligner('timestamps_only');
  };

  const handleProofread = async () => {
    if (!text.trim()) return;
    setProofreading(true);
    setToolError(null);
    setAiNotice(null);
    try {
      const res = await api.proofreadTaskLyrics(taskId, text);
      setText(res.lrc_text);
      if (res.changed_lines > 0) {
        setSource((prev) =>
          prev && !prev.includes('AI校对') ? `${prev} · AI校对` : prev || 'AI校对错别字',
        );
      }
      setAiNotice(res.summary || `已修正 ${res.changed_lines} 行错别字`);
    } catch (err) {
      setToolError(err instanceof Error ? err.message : 'AI 校对失败');
    } finally {
      setProofreading(false);
    }
  };

  const handleExtractFromContext = async () => {
    setExtractingContext(true);
    setToolError(null);
    setAiNotice(null);
    try {
      const res = await api.extractContextLyrics(taskId);
      if (!res.found || !res.lyrics_text.trim()) {
        setAiNotice(res.message || '简介和热评中未发现可提取歌词');
      } else {
        setText(res.lyrics_text);
        setSource('视频简介/热评提取（待打轴）');
        setViewMode('raw');
        setAiNotice(res.message || '已提取纯文本歌词，请点击右侧「② 执行读音序列打轴」');
      }
    } catch (err) {
      setToolError(err instanceof Error ? err.message : '从简介/热评提取歌词失败');
    } finally {
      setExtractingContext(false);
    }
  };

  const renderProgressCard = () => {
    if (!aligningMode) return null;
    const pct = Math.max(3, Math.min(100, alignProgress?.percent ?? 5));
    const stage = alignProgress?.stage || 'init';
    const elapsed = alignProgress?.elapsed_sec ?? 0;
    const steps = [
      { key: 'prep', label: '准备', done: pct >= 15, active: stage === 'init' || stage === 'preparing' },
      { key: 'sep', label: '分离人声', done: pct >= 42, active: stage === 'separating' || stage === 'downloading_model' },
      { key: 'asr', label: aligningMode === 'timestamps_only' ? '切分乐句' : '提取时间', done: pct >= 85, active: stage === 'loading_model' || stage === 'aligning' || stage === 'transcribing' },
      { key: 'post', label: '读音对齐', done: pct >= 100, active: stage === 'postprocess' },
    ];
    return (
      <div className="p-3 rounded-xl bg-pink-50/75 border border-pink-200 space-y-2">
        <div className="flex items-center justify-between text-[11px]">
          <span className="font-medium text-pink-800 inline-flex items-center gap-1.5 min-w-0 truncate">
            <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            <span className="truncate">{alignProgress?.message || '正在处理中…'}</span>
          </span>
          <span className="font-mono text-pink-700 shrink-0 ml-2">
            {pct}% · {elapsed.toFixed(0)}s
          </span>
        </div>
        <div className="w-full h-2 rounded-full bg-pink-100 overflow-hidden">
          <div
            className="h-full bg-gradient-to-r from-pink-500 to-rose-500 transition-all duration-300"
            style={{ width: `${pct}%` }}
          />
        </div>
        <div className="grid grid-cols-4 gap-1 text-[10px]">
          {steps.map((st) => (
            <div
              key={st.key}
              className={`text-center py-0.5 rounded ${
                st.done
                  ? 'bg-emerald-100 text-emerald-700 font-medium'
                  : st.active
                  ? 'bg-pink-200/80 text-pink-800 font-medium'
                  : 'text-slate-400'
              }`}
            >
              {st.label}
            </div>
          ))}
        </div>
      </div>
    );
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-6xl h-[88vh] flex flex-col overflow-hidden">
        {/* 顶栏 */}
        <div className="flex items-center justify-between px-6 py-3.5 border-b border-slate-100 bg-slate-50/70 shrink-0">
          <div className="min-w-0 pr-4">
            <h3 className="text-base font-semibold text-slate-900 flex items-center gap-2 truncate">
              <FileText className="w-4 h-4 text-pink-600 shrink-0" />
              歌词打轴与校对工作台 · {trackTitle || '未命名曲目'}
            </h3>
            <p className="text-xs text-slate-500 mt-0.5 truncate">
              当前来源：<span className="font-medium text-slate-700">{source || '手动编辑 / 暂无'}</span>
            </p>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {onOpenLyricsGuide && (
              <button
                type="button"
                onClick={onOpenLyricsGuide}
                className="px-2.5 py-1 rounded-lg text-xs font-medium text-slate-500 hover:text-pink-700 hover:bg-pink-50 inline-flex items-center gap-1 transition"
                title="查看歌词工作台快捷键与功能引导"
              >
                <BookOpen className="w-3.5 h-3.5" /> 歌词引导
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* 主体双栏 */}
        <div className="flex-1 flex flex-col lg:flex-row min-h-0 overflow-hidden">
          {/* 左侧：③ 播放校对/填词视图 & LRC 源码视图 */}
          <div className="flex-1 flex flex-col p-4 gap-2.5 min-w-0 border-b lg:border-b-0 lg:border-r border-slate-100 overflow-hidden">
            {/* 视图切换 + 快捷工具栏 */}
            <div className="flex flex-wrap items-center justify-between gap-2 shrink-0">
              <div className="inline-flex rounded-xl bg-slate-100 p-0.5 border border-slate-200">
                <button
                  type="button"
                  onClick={() => setViewMode('sync')}
                  className={`px-3 py-1 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition ${
                    viewMode === 'sync'
                      ? 'bg-white text-pink-700 shadow-2xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <Headphones className="w-3.5 h-3.5" />
                  ③ 播放校对 / 逐行填词
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode('raw')}
                  className={`px-3 py-1 rounded-lg text-xs font-medium inline-flex items-center gap-1.5 transition ${
                    viewMode === 'raw'
                      ? 'bg-white text-pink-700 shadow-2xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  <Code2 className="w-3.5 h-3.5" />
                  LRC 源码 / 粘贴歌词
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  disabled={!text.trim() || proofreading || extractingContext}
                  onClick={handleProofread}
                  className="px-2.5 py-1 rounded-lg bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 text-indigo-700 text-[11px] font-medium inline-flex items-center gap-1 disabled:opacity-45 transition"
                  title="结合视频标题、简介和热评修正空耳错字与繁体字，绝对不改动时间轴"
                >
                  {proofreading ? <Loader2 className="w-3 h-3 animate-spin" /> : <Sparkles className="w-3 h-3" />}
                  AI 校对错字
                </button>
                <div className="flex items-center gap-0.5 text-[11px]">
                  <span className="text-slate-400 inline-flex items-center gap-0.5 mr-0.5">
                    <Clock className="w-3 h-3" /> 整体:
                  </span>
                  {[
                    { label: '-1s', ms: -1000 },
                    { label: '-.5s', ms: -500 },
                    { label: '+.5s', ms: 500 },
                    { label: '+1s', ms: 1000 },
                  ].map((btn) => (
                    <button
                      key={btn.label}
                      type="button"
                      disabled={!text.trim()}
                      onClick={() => handleShift(btn.ms)}
                      className="px-1.5 py-0.5 rounded border border-slate-200 bg-slate-50 hover:bg-pink-50 hover:border-pink-300 text-slate-700 disabled:opacity-40 font-mono transition"
                    >
                      {btn.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            {aiNotice && (
              <div className="px-3 py-1.5 rounded-lg bg-indigo-50 border border-indigo-200 text-indigo-800 text-[11px] flex items-center justify-between gap-2 shrink-0">
                <span>{aiNotice}</span>
                <button
                  type="button"
                  onClick={() => setAiNotice(null)}
                  className="text-indigo-500 hover:text-indigo-800 text-[10px] shrink-0"
                >
                  关闭
                </button>
              </div>
            )}

            {viewMode === 'sync' ? (
              <LyricsSyncEditor
                audioUrl={api.getTaskAudioUrl(taskId)}
                hasRawAudio={hasRawAudio}
                lrcText={text}
                lineMeta={lineMeta}
                showVideo={showVideo}
                onToggleShowVideo={() => {
                  setShowVideo((prev) => {
                    const next = !prev;
                    if (next) {
                      setVideoLoading(true);
                      setVideoError(null);
                    }
                    return next;
                  });
                }}
                videoRef={videoRef}
                onChangeLrc={setText}
              />
            ) : (
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder={
                  '在此直接粘贴纯文本歌词（或双语歌词），再点击右侧「② 执行读音序列打轴」自动生成时间轴。\n' +
                  '支持双语格式：\n' +
                  '  1. 交替双行（原文一行，译文紧跟下一行）\n' +
                  '  2. 同行分隔（原文 ｜ 译文）'
                }
                className="w-full flex-1 min-h-[240px] p-3.5 text-xs font-mono leading-relaxed rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500 resize-none"
              />
            )}

            <div className="text-[11px] text-slate-400 flex items-center justify-between shrink-0">
              <span>保存策略：内嵌歌词{exportLrc ? ' + 同名 .lrc' : ''}</span>
              <span>{text.trim() ? `${text.trim().split(/\r?\n/).length} 行` : '空（不写入）'}</span>
            </div>
          </div>

          {/* 右侧：三步工作流面板 */}
          <aside className="w-full lg:w-[410px] shrink-0 bg-slate-50/60 p-4 overflow-y-auto space-y-4">
            {toolError && (
              <div className="p-2.5 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs space-y-2">
                <div>{toolError}</div>
                {isCompleted && onRelocateAudio && /不存在|已被移动/.test(toolError) && (
                  <button
                    type="button"
                    onClick={async () => {
                      const ok = await onRelocateAudio();
                      if (ok) {
                        setToolError(null);
                        setAiNotice('已重新关联文件新位置，请再次点击右下角「保存并更新入库文件」。');
                      }
                    }}
                    className="px-2.5 py-1 rounded-lg bg-white hover:bg-red-100 border border-red-300 text-red-700 text-[11px] font-medium transition"
                  >
                    定位文件新位置…
                  </button>
                )}
              </div>
            )}

            {renderProgressCard()}

            {/* 可选同步视频画面（按需流式代理，支持 480P/720P/1080P 切换与画中画悬浮） */}
            {showVideo && (
              <div className="relative rounded-xl overflow-hidden bg-slate-950 border border-slate-200 shadow-2xs aspect-video">
                <video
                  key={videoReloadKey}
                  ref={videoRef}
                  src={api.getTaskVideoStreamUrl(taskId, videoQuality)}
                  muted
                  playsInline
                  preload="auto"
                  onLoadStart={() => {
                    setVideoLoading(true);
                    setVideoError(null);
                  }}
                  onCanPlay={() => {
                    setVideoLoading(false);
                    setVideoError(null);
                  }}
                  onError={() => {
                    setVideoLoading(false);
                    setVideoError('视频流加载失败，请检查网络或重试');
                  }}
                  className="w-full h-full object-contain"
                />

                {videoLoading && !videoError && (
                  <div className="absolute inset-0 flex items-center justify-center bg-slate-950/55 text-white text-xs gap-1.5 pointer-events-none">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    加载 {videoQuality === 80 ? '1080P' : videoQuality === 32 ? '480P' : '720P'} 画面…
                  </div>
                )}

                {videoError && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-slate-950/85 text-slate-200 text-xs px-4 text-center">
                    <span>{videoError}</span>
                    <button
                      type="button"
                      onClick={() => {
                        setVideoError(null);
                        setVideoLoading(true);
                        setVideoReloadKey((k) => k + 1);
                      }}
                      className="px-2.5 py-1 rounded-lg bg-white/15 hover:bg-white/25 text-white text-[11px] inline-flex items-center gap-1 transition"
                    >
                      <RefreshCw className="w-3 h-3" /> 重试
                    </button>
                  </div>
                )}

                <div className="absolute top-2 left-2 flex items-center rounded-lg bg-slate-900/70 p-0.5 backdrop-blur-xs">
                  {VIDEO_QUALITY_OPTIONS.map((opt) => (
                    <button
                      key={opt.qn}
                      type="button"
                      onClick={() => handleSelectVideoQuality(opt.qn)}
                      className={`px-1.5 py-0.5 rounded-md text-[10px] font-medium transition ${
                        videoQuality === opt.qn
                          ? 'bg-pink-600 text-white shadow-2xs'
                          : 'text-white/75 hover:text-white'
                      }`}
                      title={opt.qn === 80 ? '1080P（需已登录 B站账号，否则自动回退最高可用画质）' : opt.label}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>

                <div className="absolute top-2 right-2 flex items-center gap-1">
                  {typeof document !== 'undefined' && document.pictureInPictureEnabled && (
                    <button
                      type="button"
                      onClick={() => {
                        const v = videoRef.current;
                        if (!v) return;
                        if (document.pictureInPictureElement === v) {
                          document.exitPictureInPicture().catch(() => {});
                        } else if (v.readyState >= 1) {
                          v.requestPictureInPicture().catch(() => {});
                        }
                      }}
                      className="p-1.5 rounded-lg bg-slate-900/65 hover:bg-slate-900/90 text-white/90 transition"
                      title="画中画悬浮窗"
                    >
                      <PictureInPicture2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setShowVideo(false)}
                    className="p-1.5 rounded-lg bg-slate-900/65 hover:bg-slate-900/90 text-white/90 transition"
                    title="关闭同步视频"
                  >
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            )}

            {/* 步骤 ①：准备歌词 或 只打声音时间 */}
            <div className="p-3.5 rounded-xl bg-white border border-slate-200 space-y-2.5 shadow-2xs">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                  <span className="w-4 h-4 rounded-full bg-pink-600 text-white text-[10px] inline-flex items-center justify-center">
                    1
                  </span>
                  准备歌词文本 · 或只打声音时间
                </h4>
              </div>

              {/* 「只打声音时间」主按钮 */}
              <button
                type="button"
                disabled={Boolean(aligningMode) || !hasRawAudio}
                onClick={() => setAskOrigRefOpen((prev) => !prev)}
                className="w-full py-2 px-3 rounded-xl bg-gradient-to-r from-violet-600 to-indigo-600 hover:from-violet-700 hover:to-indigo-700 disabled:opacity-45 text-white text-xs font-medium inline-flex items-center justify-center gap-1.5 shadow-xs transition"
              >
                <AudioLines className="w-4 h-4" />
                只打声音时间（模型听时间轴 · 自己填/改歌词）
              </button>

              {/* 询问卡片：是否以原曲歌词为参考？ */}
              {askOrigRefOpen && (
                <div className="p-3 rounded-xl bg-indigo-50/90 border border-indigo-200 space-y-2">
                  <div className="text-xs font-semibold text-indigo-900">
                    是否以原曲歌词为参考？
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <button
                      type="button"
                      onClick={handleConfirmUseOrigRef}
                      className="w-full py-1.5 px-2.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-[11px] font-medium text-left transition"
                    >
                      ✓ 参考原曲歌词对齐
                      {originalLyricsCandidate ? `（${originalLyricsSource || '已预查'}）` : '（自动搜索）'}
                    </button>
                    <button
                      type="button"
                      onClick={handleConfirmPureTimestamps}
                      className="w-full py-1.5 px-2.5 rounded-lg bg-white hover:bg-slate-100 border border-indigo-200 text-indigo-800 text-[11px] font-medium text-left transition"
                    >
                      ✗ 仅生成纯声音时间轴
                    </button>
                  </div>
                </div>
              )}

              {/* 快捷文本来源按钮组 */}
              <div className="flex flex-wrap gap-1.5">
                {originalLyricsCandidate && (
                  <button
                    type="button"
                    onClick={() => {
                      setText(originalLyricsCandidate);
                      setSource(
                        trackType === 'arrangement'
                          ? `${originalLyricsSource}（待打轴）`
                          : originalLyricsSource,
                      );
                      setViewMode('raw');
                    }}
                    className="px-2.5 py-1 rounded-lg bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 text-indigo-700 text-[11px] font-medium inline-flex items-center gap-1 transition"
                  >
                    <Sparkles className="w-3 h-3" /> 载入预查原曲
                  </button>
                )}
                <button
                  type="button"
                  disabled={extractingContext}
                  onClick={handleExtractFromContext}
                  className="px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 border border-slate-200 text-slate-700 text-[11px] font-medium inline-flex items-center gap-1 disabled:opacity-45 transition"
                >
                  {extractingContext ? <Loader2 className="w-3 h-3 animate-spin" /> : <FileText className="w-3 h-3" />}
                  从简介/热评提取
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode('raw')}
                  className="px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 border border-slate-200 text-slate-700 text-[11px] font-medium transition"
                >
                  手动粘贴纯文本
                </button>
              </div>
            </div>

            {/* 步骤 ②：选择打轴引擎并执行读音序列对齐 */}
            <div className="p-3.5 rounded-xl bg-white border border-pink-200/80 space-y-2.5 shadow-2xs">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-xs font-bold text-slate-800 flex items-center gap-1.5">
                  <span className="w-4 h-4 rounded-full bg-pink-600 text-white text-[10px] inline-flex items-center justify-center">
                    2
                  </span>
                  选择引擎 · 自动给歌词打时间轴
                </h4>
                <button
                  type="button"
                  onClick={onOpenAlignerSettings}
                  className="text-[11px] text-pink-600 hover:text-pink-700 font-medium inline-flex items-center gap-0.5"
                >
                  <Cpu className="w-3 h-3" /> 组件设置
                </button>
              </div>

              <div className="space-y-2">
                <div>
                  <label className="block text-[10px] font-medium text-slate-500 mb-1">打轴引擎</label>
                  <select
                    value={alignEngine}
                    onChange={(e) => setAlignEngine(e.target.value as AlignEngineOption)}
                    disabled={Boolean(aligningMode)}
                    className="w-full px-2.5 py-1.5 text-[11px] rounded-lg border border-slate-300 bg-white"
                  >
                    <option value="auto">自动推荐（中文 FunASR / 日英 Whisper 读音对齐）</option>
                    <option value="phonetic_funasr">本地：FunASR 读音序列对齐（中文/方言/快嘴）</option>
                    <option value="phonetic_whisper">本地：Whisper 读音序列对齐（日英/多语种）</option>
                    <option value="stable_ts">本地：stable-ts 强制对齐（经典）</option>
                    <option value="cloud_asr">
                      云端：OpenAI 兼容时间戳 + 读音对齐{cloudAsrEnabled ? '' : '（需在设置中启用）'}
                    </option>
                  </select>
                </div>

                <div className="grid grid-cols-2 gap-1.5">
                  <div>
                    <label className="block text-[10px] font-medium text-slate-500 mb-1">双语输入格式</label>
                    <select
                      value={bilingualMode}
                      onChange={(e) => setBilingualMode(e.target.value as BilingualInputMode)}
                      disabled={Boolean(aligningMode)}
                      className="w-full px-2 py-1 text-[11px] rounded-lg border border-slate-300 bg-white"
                    >
                      <option value="auto">自动识别双语</option>
                      <option value="alternating">交替双行（原文/译文）</option>
                      <option value="inline">同行分隔（原文｜译文）</option>
                      <option value="none">纯单语（不合并译文）</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-[10px] font-medium text-slate-500 mb-1">语种</label>
                    <select
                      value={alignLang}
                      onChange={(e) => setAlignLang(e.target.value)}
                      disabled={Boolean(aligningMode)}
                      className="w-full px-2 py-1 text-[11px] rounded-lg border border-slate-300 bg-white"
                    >
                      <option value="">自动检测</option>
                      <option value="zh">中文 (zh)</option>
                      <option value="ja">日语 (ja)</option>
                      <option value="en">英语 (en)</option>
                      <option value="ko">韩语 (ko)</option>
                    </select>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <select
                    value={separatorModel}
                    onChange={(e) => setSeparatorModel(e.target.value as SeparatorModelOption)}
                    disabled={Boolean(aligningMode) || skipSeparation}
                    className="flex-1 px-2 py-1 text-[11px] rounded-lg border border-slate-300 bg-white"
                    title="人声分离模型"
                  >
                    <option value="model_bs_roformer_ep_317_sdr_12.9755.ckpt">分离：BS-Roformer 旗舰</option>
                    <option value="Kim_Vocal_2.onnx">分离：Kim_Vocal_2 轻量</option>
                  </select>
                  <label className="inline-flex items-center gap-1 text-[11px] text-slate-600 cursor-pointer shrink-0">
                    <input
                      type="checkbox"
                      checked={skipSeparation}
                      disabled={Boolean(aligningMode)}
                      onChange={(e) => setSkipSeparation(e.target.checked)}
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    跳过分离
                  </label>
                </div>

                {!alignerInstalled && alignEngine !== 'cloud_asr' ? (
                  <button
                    type="button"
                    onClick={onOpenAlignerSettings}
                    className="w-full py-2 px-3 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-medium transition"
                  >
                    尚未安装本地对齐组件 · 去设置一键安装
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled={Boolean(aligningMode) || !hasRawAudio || (!text.trim() && !originalLyricsCandidate.trim())}
                    onClick={() => handleRunAligner('align')}
                    className="w-full py-2 px-3 rounded-xl bg-pink-600 hover:bg-pink-700 disabled:opacity-45 text-white text-xs font-medium inline-flex items-center justify-center gap-1.5 shadow-xs transition"
                  >
                    {aligningMode === 'align' ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" /> 正在打轴中…
                      </>
                    ) : alignEngine === 'cloud_asr' ? (
                      <>
                        <Cloud className="w-3.5 h-3.5" /> 使用云端模型打时间轴
                      </>
                    ) : (
                      <>
                        <Wand2 className="w-3.5 h-3.5" /> 执行读音序列打轴（保留用户歌词文字）
                      </>
                    )}
                  </button>
                )}
              </div>
            </div>

            {/* B站 视频字幕轨 */}
            {biliSubtitles.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                  <Subtitles className="w-3.5 h-3.5 text-pink-500" />
                  B站 视频字幕 ({biliSubtitles.length})
                </h4>
                <div className="space-y-1.5">
                  {biliSubtitles.map((sub, idx) => (
                    <div
                      key={`${sub.lan}_${idx}`}
                      className="flex items-center justify-between gap-2 px-3 py-1.5 rounded-xl bg-white border border-slate-200 text-xs"
                    >
                      <div className="min-w-0 flex items-center gap-2">
                        <span
                          className={`text-[10px] font-medium px-1.5 py-0.5 rounded border shrink-0 ${
                            sub.is_ai
                              ? 'bg-amber-50 text-amber-700 border-amber-200'
                              : 'bg-emerald-50 text-emerald-700 border-emerald-200'
                          }`}
                        >
                          {sub.is_ai ? 'AI字幕' : '人工CC'}
                        </span>
                        <span className="text-slate-700 truncate">{sub.lan_doc || sub.lan}</span>
                      </div>
                      <button
                        type="button"
                        disabled={fetchingSubUrl === sub.subtitle_url}
                        onClick={() => handleLoadBiliSub(sub)}
                        className="px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-pink-50 hover:text-pink-700 text-slate-700 text-[11px] font-medium shrink-0 transition"
                      >
                        {fetchingSubUrl === sub.subtitle_url ? '拉取中…' : '载入'}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* 在线检索原曲双语歌词 */}
            <div className="space-y-2">
              <h4 className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                <Search className="w-3.5 h-3.5 text-pink-500" />
                在线检索原曲双语歌词（网易云 / QQ / LRCLIB）
              </h4>
              <form onSubmit={handleSearch} className="space-y-1.5">
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={searchTitle}
                    onChange={(e) => setSearchTitle(e.target.value)}
                    placeholder="原曲歌名"
                    className="flex-1 min-w-0 px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30"
                  />
                  <input
                    type="text"
                    value={searchArtist}
                    onChange={(e) => setSearchArtist(e.target.value)}
                    placeholder="原唱（可选）"
                    className="w-24 px-2 py-1.5 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30"
                  />
                  <button
                    type="submit"
                    disabled={searching || !searchTitle.trim()}
                    className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-900 disabled:opacity-40 text-white text-xs font-medium shrink-0 transition"
                  >
                    {searching ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : '搜索'}
                  </button>
                </div>
              </form>

              {searchedOnce && !searching && searchResults.length === 0 && (
                <p className="text-[11px] text-slate-400 bg-white border border-slate-200 rounded-xl p-2.5">
                  未找到匹配的原曲歌词，可尝试简化歌名或去掉原唱。
                </p>
              )}

              {searchResults.length > 0 && (
                <div className="space-y-1.5 max-h-48 overflow-y-auto pr-0.5">
                  {searchResults.map((cand) => (
                    <div
                      key={cand.id}
                      className="p-2.5 rounded-xl bg-white border border-slate-200 hover:border-pink-300 transition space-y-1"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-slate-800 truncate">
                            {cand.title}
                            {cand.artist ? <span className="font-normal text-slate-500"> · {cand.artist}</span> : null}
                          </div>
                          <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                            <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-100 text-slate-600">
                              {cand.source_label}
                            </span>
                            {cand.has_translation && (
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 inline-flex items-center gap-0.5">
                                <Languages className="w-2.5 h-2.5" /> 双语
                              </span>
                            )}
                            {cand.duration_sec > 0 && (
                              <span className="text-[10px] font-mono text-slate-400">
                                {formatDuration(cand.duration_sec)}
                              </span>
                            )}
                          </div>
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={() => {
                              setText(cand.lrc_text);
                              setSource(cand.source_label);
                              setLineMeta([]);
                              setViewMode('raw');
                            }}
                            className="px-2 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-[11px] font-medium"
                          >
                            载入
                          </button>
                          {(alignerInstalled || cloudAsrEnabled) && hasRawAudio && (
                            <button
                              type="button"
                              disabled={Boolean(aligningMode)}
                              onClick={() => {
                                setText(cand.lrc_text);
                                setSource(cand.source_label);
                                handleRunAligner('align', cand.lrc_text, cand.source_label);
                              }}
                              className="px-2 py-1 rounded-lg bg-pink-50 hover:bg-pink-100 text-pink-700 text-[11px] font-medium"
                            >
                              直接打轴
                            </button>
                          )}
                        </div>
                      </div>
                      <p className="text-[11px] text-slate-400 truncate">{previewSnippet(cand.lrc_text)}</p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 底部折叠区：保留现有本地盲听识别模型作为无歌词兜底 */}
            <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
              <button
                type="button"
                onClick={() => setFallbackOpen((v) => !v)}
                className="w-full px-3 py-2 flex items-center justify-between text-xs font-medium text-slate-600 hover:bg-slate-50 transition"
              >
                <span className="inline-flex items-center gap-1.5">
                  <Mic className="w-3.5 h-3.5 text-slate-400" />
                  无歌词兜底：本地盲听语音识别（SenseVoice / Whisper）
                </span>
                {fallbackOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              </button>
              {fallbackOpen && (
                <div className="px-3 pb-3 pt-2 border-t border-slate-100 space-y-2">
                  <select
                    value={transcribeEngine}
                    onChange={(e) => setTranscribeEngine(e.target.value as TranscribeEngine)}
                    disabled={Boolean(aligningMode)}
                    className="w-full px-2 py-1 text-[11px] rounded-lg border border-slate-300 bg-white"
                  >
                    <option value="sensevoice">SenseVoice 中文专项</option>
                    <option value="whisper">Whisper 多语种</option>
                  </select>
                  <button
                    type="button"
                    disabled={Boolean(aligningMode) || !hasRawAudio || !alignerInstalled}
                    onClick={() => handleRunAligner('transcribe')}
                    className="w-full py-1.5 px-3 rounded-lg bg-slate-100 hover:bg-slate-200 disabled:opacity-45 text-slate-700 text-xs font-medium inline-flex items-center justify-center gap-1.5 transition"
                  >
                    {aligningMode === 'transcribe' ? (
                      <>
                        <Loader2 className="w-3.5 h-3.5 animate-spin" /> 正在盲听识别…
                      </>
                    ) : (
                      <>
                        <Mic className="w-3.5 h-3.5" /> 开始本地盲听识别
                      </>
                    )}
                  </button>
                </div>
              )}
            </div>
          </aside>
        </div>

        {/* 底栏 */}
        <div className="flex items-center justify-between px-6 py-3 border-t border-slate-100 bg-slate-50/70 shrink-0">
          <div className="text-[11px] text-slate-500 flex items-center gap-1.5">
            <AlertTriangle className="w-3.5 h-3.5 text-amber-500 shrink-0" />
            <span>{isCompleted ? '保存将原地更新已入库文件歌词' : '确认写入音乐库时应用'}</span>
          </div>
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              disabled={savingLyrics}
              onClick={onClose}
              className="px-4 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 transition"
            >
              取消
            </button>
            <button
              type="button"
              disabled={savingLyrics}
              onClick={async () => {
                setSavingLyrics(true);
                setToolError(null);
                try {
                  await onSave(text, text.trim() ? source || '手动编辑' : '已清空（不写入）');
                  onClose();
                } catch (err) {
                  setToolError(err instanceof Error ? err.message : '保存歌词失败');
                } finally {
                  setSavingLyrics(false);
                }
              }}
              className="px-5 py-1.5 rounded-xl bg-pink-600 hover:bg-pink-700 disabled:opacity-50 text-white text-xs font-medium shadow-sm inline-flex items-center gap-1.5 transition"
            >
              {savingLyrics && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              {isCompleted ? '保存并更新入库文件' : '应用歌词修改'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
