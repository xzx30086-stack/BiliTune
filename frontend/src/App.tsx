import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clipboard,
  Disc3,
  ExternalLink,
  FileText,
  FolderCheck,
  FolderHeart,
  Image as ImageIcon,
  Loader2,
  LogOut,
  Music2,
  Pause,
  Play,
  PlusCircle,
  QrCode,
  RefreshCw,
  Settings,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { api } from './api';
import type {
  AccountStatus,
  AiCorrectScope,
  AppSettings,
  AudioFormatOption,
  ConfidenceLevel,
  ConfirmTrackPayload,
  CoverMode,
  ExpandItem,
  ExpandResult,
  HealthStatus,
  QueueStatus,
  TrackDraft,
  TrackType,
  UpRuleTrackType,
} from './types';
import { SettingsModal, type SettingsTab } from './components/SettingsModal';
import { CoverModal } from './components/CoverModal';
import { LyricsModal } from './components/LyricsModal';
import { EvidencePopover } from './components/EvidencePopover';
import { QrLoginModal } from './components/QrLoginModal';
import { ImportSelectModal } from './components/ImportSelectModal';
import { FavoritesModal } from './components/FavoritesModal';
import { OnboardingModal, type OnboardingSection } from './components/OnboardingModal';

interface RowEditState {
  track_type: TrackType;
  original_title: string;
  version_label: string;
  arrangers_input: string;
  original_artists_input: string;
  source_work: string;
  album: string;
  publish_date: string;
  cover_mode: CoverMode;
  audio_format: AudioFormatOption;
  lyrics_text: string;
  lyrics_source: string;
  remember_up_rule: boolean;
  up_rule_track_type: UpRuleTrackType;
  up_rule_note: string;
  initialized_for_status?: string;
}

function splitArtistInput(raw: string): string[] {
  return raw
    .split(/[;；,，/]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function composeFinalTitle(originalTitle: string, versionLabel: string): string {
  const t = originalTitle.trim();
  const v = versionLabel.trim().replace(/^[()（）【】[\]]+|[()（）【】[\]]+$/g, '');
  return t && v ? `${t}（${v}）` : t;
}

function composeFinalArtist(arrangersInput: string, originalArtistsInput: string): string {
  const list = [...splitArtistInput(arrangersInput), ...splitArtistInput(originalArtistsInput)];
  const unique: string[] = [];
  for (const item of list) {
    if (!unique.includes(item)) unique.push(item);
  }
  return unique.join('; ');
}

function confidenceClass(level?: ConfidenceLevel): string {
  if (level === 'low') {
    return 'border-amber-400 bg-amber-50/70 focus:border-amber-500 focus:ring-amber-500/25';
  }
  if (level === 'medium') {
    return 'border-yellow-300 bg-yellow-50/40 focus:border-pink-500 focus:ring-pink-500/25';
  }
  return 'border-slate-200 bg-white focus:border-pink-500 focus:ring-pink-500/25';
}

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [account, setAccount] = useState<AccountStatus | null>(null);
  const [queueStatus, setQueueStatus] = useState<QueueStatus>({ paused: false, active: 0, queued: 0 });
  const [tasks, setTasks] = useState<TrackDraft[]>([]);
  const [edits, setEdits] = useState<Record<string, RowEditState>>({});
  const [filenamePreviews, setFilenamePreviews] = useState<Record<string, string>>({});
  const [expandedContextIds, setExpandedContextIds] = useState<Record<string, boolean>>({});

  const [urlInput, setUrlInput] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerInfo, setBannerInfo] = useState<string | null>(null);
  const [confirmingIds, setConfirmingIds] = useState<Record<string, boolean>>({});

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsInitialTab, setSettingsInitialTab] = useState<SettingsTab>('llm');
  const [onboardingOpen, setOnboardingOpen] = useState(false);
  const [onboardingSection, setOnboardingSection] = useState<OnboardingSection>('basic');
  const checkedOnboardingRef = useRef(false);
  const [qrLoginOpen, setQrLoginOpen] = useState(false);
  const [openFavAfterLogin, setOpenFavAfterLogin] = useState(false);
  const [favoritesOpen, setFavoritesOpen] = useState(false);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [expandModalResult, setExpandModalResult] = useState<ExpandResult | null>(null);
  const [singleReingestConfirm, setSingleReingestConfirm] = useState<{
    result: ExpandResult;
    item: ExpandItem;
  } | null>(null);
  const [clipboardToast, setClipboardToast] = useState<string | null>(null);
  const seenClipboardRef = useRef<Set<string>>(new Set());
  const previewSigRef = useRef<Record<string, string>>({});

  const [coverModalTask, setCoverModalTask] = useState<string | null>(null);
  const [lyricsModalTask, setLyricsModalTask] = useState<string | null>(null);

  const refreshAccount = useCallback(async () => {
    try {
      const acc = await api.getAccount();
      setAccount(acc);
    } catch {
      setAccount({ logged_in: false, mid: 0, uname: '', face: '', vip_active: false, vip_label: '' });
    }
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const [h, s, list, acc, q] = await Promise.all([
        api.getHealth(),
        api.getSettings(),
        api.listTasks(),
        api.getAccount(),
        api.getQueue(),
      ]);
      setHealth(h);
      setSettings(s);
      setTasks(list);
      setAccount(acc);
      setQueueStatus(q);
      if (!checkedOnboardingRef.current) {
        checkedOnboardingRef.current = true;
        if (!s.onboarding_completed) {
          setOnboardingOpen(true);
        }
      }
    } catch (err) {
      setBannerError(
        err instanceof Error
          ? `连接本地后端服务失败：${err.message}`
          : '连接本地后端服务失败',
      );
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  // 同步初始化就绪任务的本地编辑框状态（不覆盖用户正在编辑的值）
  useEffect(() => {
    setEdits((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const t of tasks) {
        const existing = next[t.task_id];
        if (
          !existing ||
          (t.status === 'ready_for_review' && existing.initialized_for_status !== 'ready_for_review')
        ) {
          next[t.task_id] = {
            track_type: t.track_type || 'arrangement',
            original_title: t.original_title,
            version_label: t.version_label,
            arrangers_input: t.arrangers.join('; '),
            original_artists_input: t.original_artists.join('; '),
            source_work: t.source_work,
            album: t.album,
            publish_date: t.publish_date || t.video.publish_date,
            cover_mode: t.cover_mode,
            audio_format: t.audio_format,
            lyrics_text: t.lyrics_text,
            lyrics_source: t.lyrics_source || '',
            remember_up_rule: false,
            up_rule_track_type:
              t.up_rule_track_type && t.up_rule_track_type !== 'auto'
                ? t.up_rule_track_type
                : t.track_type || 'arrangement',
            up_rule_note: t.up_rule_note || '',
            initialized_for_status: t.status,
          };
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [tasks]);

  // 存在进行中的后台任务或队列活跃时自动轮询状态
  const hasActiveTasks = useMemo(
    () =>
      queueStatus.active > 0 ||
      queueStatus.queued > 0 ||
      tasks.some((t) =>
        ['queued', 'fetching_info', 'downloading', 'identifying', 'saving'].includes(t.status),
      ),
    [tasks, queueStatus],
  );

  useEffect(() => {
    if (!hasActiveTasks) return;
    const timer = setInterval(() => {
      Promise.all([api.listTasks(), api.getQueue()])
        .then(([list, q]) => {
          setTasks(list);
          setQueueStatus(q);
        })
        .catch(() => {});
    }, 1200);
    return () => clearInterval(timer);
  }, [hasActiveTasks]);

  // 实时向后端预览各待确认曲目的最终文件名（按单曲签名去重，避免批量场景下反复全量请求）
  useEffect(() => {
    if (!settings) return;
    const readyTasks = tasks.filter((t) => t.status === 'ready_for_review');
    if (!readyTasks.length) return;

    const settingsSig = JSON.stringify([
      settings.filename_template,
      settings.filename_regex_pattern,
      settings.filename_regex_replacement,
      settings.filename_regex_rules,
    ]);

    const timer = setTimeout(() => {
      const activeIds = new Set(readyTasks.map((t) => t.task_id));
      for (const cachedId of Object.keys(previewSigRef.current)) {
        if (!activeIds.has(cachedId)) {
          delete previewSigRef.current[cachedId];
        }
      }

      readyTasks.forEach((t) => {
        const ed = edits[t.task_id];
        if (!ed) return;
        const ext =
          ed.audio_format === 'original'
            ? t.raw_audio_ext.replace(/^\./, '') || 'm4a'
            : ed.audio_format;
        const rowSig = JSON.stringify([
          settingsSig,
          ed.track_type,
          ed.original_title,
          ed.version_label,
          ed.track_type === 'original' ? '' : ed.arrangers_input,
          ed.original_artists_input,
          t.video.bvid,
          t.video.uploader_name,
          ext,
        ]);
        if (previewSigRef.current[t.task_id] === rowSig) {
          return;
        }
        previewSigRef.current[t.task_id] = rowSig;

        api
          .previewFilename({
            track_type: ed.track_type,
            original_title: ed.original_title,
            version_label: ed.version_label,
            arrangers: ed.track_type === 'original' ? [] : splitArtistInput(ed.arrangers_input),
            original_artists: splitArtistInput(ed.original_artists_input),
            bvid: t.video.bvid,
            uploader: t.video.uploader_name,
            ext,
          })
          .then((res) => {
            setFilenamePreviews((prev) =>
              prev[t.task_id] === res.filename ? prev : { ...prev, [t.task_id]: res.filename },
            );
          })
          .catch((err: Error) => {
            delete previewSigRef.current[t.task_id];
            setFilenamePreviews((prev) => ({
              ...prev,
              [t.task_id]: `⚠️ 命名错误：${err.message}`,
            }));
          });
      });
    }, 220);

    return () => clearTimeout(timer);
  }, [tasks, edits, settings]);

  const updateEdit = (taskId: string, patch: Partial<RowEditState>) => {
    setEdits((prev) => ({
      ...prev,
      [taskId]: {
        ...prev[taskId],
        ...patch,
      },
    }));
  };

  const submitBatchItems = useCallback(
    async (
      items: ExpandItem[],
      options: { sourceFavMediaId: number; batchLabel: string; force: boolean },
    ) => {
      const res = await api.submitBatch({
        items: items.map((i) => ({ bvid: i.bvid, page: i.page || 1 })),
        source_fav_media_id: options.sourceFavMediaId,
        batch_label: options.batchLabel,
        force: options.force,
      });
      if (res.created.length > 0) {
        const createdIds = new Set(res.created.map((c) => c.task_id));
        setTasks((prev) => [...res.created, ...prev.filter((item) => !createdIds.has(item.task_id))]);
      }
      if (res.skipped.length > 0) {
        setBannerInfo(
          `已导入 ${res.created.length} 首，自动跳过 ${res.skipped.length} 首已入库曲目`,
        );
      } else if (res.created.length > 1) {
        setBannerInfo(`已加入批量队列 ${res.created.length} 首曲目`);
      }
      api.getQueue().then(setQueueStatus).catch(() => {});
    },
    [],
  );

  const processInputUrl = useCallback(
    async (rawText: string) => {
      const cleaned = rawText.trim();
      if (!cleaned) return false;
      setBannerError(null);
      setBannerInfo(null);
      setSubmitting(true);
      try {
        const expanded = await api.expandInput(cleaned);
        if (expanded.items.length === 0) {
          setBannerError('未找到可导入的有效视频条目');
          return false;
        }
        if (expanded.items.length === 1 && expanded.kind === 'video') {
          const single = expanded.items[0];
          if (single.ingested && (settings?.ingest_dedupe_mode ?? 'local_record') === 'local_record') {
            setSingleReingestConfirm({ result: expanded, item: single });
            return true;
          }
          await submitBatchItems([single], {
            sourceFavMediaId: expanded.source_fav_media_id,
            batchLabel: '',
            force: false,
          });
          return true;
        }
        setExpandModalResult(expanded);
        return true;
      } catch (err) {
        setBannerError(err instanceof Error ? err.message : '解析链接失败');
        return false;
      } finally {
        setSubmitting(false);
      }
    },
    [settings?.ingest_dedupe_mode, submitBatchItems],
  );

  // 订阅 Electron 剪贴板链接监听，并将开关状态同步给主进程真正启停轮询
  useEffect(() => {
    const watchEnabled = settings?.clipboard_watch_enabled ?? true;
    window.bilituneDesktop?.setClipboardWatchEnabled?.(watchEnabled).catch(() => {});

    const onClipboard = window.bilituneDesktop?.onClipboardLink;
    if (!onClipboard || !watchEnabled) {
      return;
    }
    const unsubscribe = onClipboard((text) => {
      const cleaned = text.trim();
      if (!cleaned || seenClipboardRef.current.has(cleaned)) return;
      seenClipboardRef.current.add(cleaned);
      setClipboardToast(cleaned);
    });
    return unsubscribe;
  }, [settings?.clipboard_watch_enabled]);

  const handleSubmitUrl = async (e: React.FormEvent) => {
    e.preventDefault();
    const ok = await processInputUrl(urlInput);
    if (ok) {
      setUrlInput('');
    }
  };

  const handleToggleQueuePause = async () => {
    try {
      if (queueStatus.paused) {
        await api.resumeQueue();
      } else {
        await api.pauseQueue();
      }
      const q = await api.getQueue();
      setQueueStatus(q);
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : '切换队列状态失败');
    }
  };

  const handleOpenFavorites = () => {
    if (!account?.logged_in) {
      setOpenFavAfterLogin(true);
      setQrLoginOpen(true);
      return;
    }
    setFavoritesOpen(true);
  };

  const handleLogout = async () => {
    setAccountMenuOpen(false);
    await api.logout().catch(() => {});
    await refreshAccount();
  };

  const handleConfirmSingle = async (task: TrackDraft) => {
    const ed = edits[task.task_id];
    if (!ed) return;
    if (!ed.original_title.trim()) {
      setBannerError('原曲名不能为空，请填写后再确认写入');
      return;
    }

    setConfirmingIds((prev) => ({ ...prev, [task.task_id]: true }));
    setBannerError(null);

    const effectiveArrangers =
      ed.track_type === 'original' ? [] : splitArtistInput(ed.arrangers_input);
    const defaultNote =
      ed.remember_up_rule && !ed.up_rule_note.trim()
        ? ed.up_rule_track_type === 'original'
          ? `对于 UP 主「${task.video.uploader_name}」的视频，作品类型为原曲（例如《${task.video.video_title}》），曲名为「${ed.original_title.trim()}」，艺术家为「${ed.original_artists_input.trim()}」。`
          : `对于 UP 主「${task.video.uploader_name}」的视频（例如《${task.video.video_title}》），原曲名为「${ed.original_title.trim()}」，版本为「${ed.version_label.trim() || '空'}」，改编者为「${ed.arrangers_input.trim()}」，原作者为「${ed.original_artists_input.trim()}」。`
        : ed.up_rule_note.trim();

    const payload: ConfirmTrackPayload = {
      track_type: ed.track_type,
      original_title: ed.original_title.trim(),
      version_label: ed.version_label.trim(),
      arrangers: effectiveArrangers,
      original_artists: splitArtistInput(ed.original_artists_input),
      source_work: ed.source_work.trim(),
      album: ed.album.trim(),
      publish_date: ed.publish_date.trim(),
      cover_mode: ed.cover_mode,
      audio_format: ed.audio_format,
      lyrics_text: ed.lyrics_text,
      lyrics_source: ed.lyrics_source,
      remember_up_rule: ed.remember_up_rule,
      up_rule_track_type: ed.up_rule_track_type,
      up_rule_note: defaultNote,
    };

    try {
      const updated = await api.confirmTask(task.task_id, payload);
      setTasks((prev) => prev.map((t) => (t.task_id === updated.task_id ? updated : t)));
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : '写入标签与导出文件失败');
    } finally {
      setConfirmingIds((prev) => ({ ...prev, [task.task_id]: false }));
    }
  };

  const readyToConfirmTasks = useMemo(
    () => tasks.filter((t) => t.status === 'ready_for_review'),
    [tasks],
  );

  const handleConfirmAll = async () => {
    for (const t of readyToConfirmTasks) {
      await handleConfirmSingle(t);
    }
  };

  const handleRetry = async (taskId: string) => {
    setBannerError(null);
    try {
      const updated = await api.retryTask(taskId);
      setTasks((prev) => prev.map((t) => (t.task_id === taskId ? updated : t)));
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : '重试失败');
    }
  };

  const handleDelete = async (taskId: string) => {
    try {
      await api.deleteTask(taskId);
      setTasks((prev) => prev.filter((t) => t.task_id !== taskId));
    } catch {
      // ignore
    }
  };

  const handleRevealFile = async (task: TrackDraft) => {
    const filePath = task.saved_output_path;
    if (!filePath) return;
    if (window.bilituneDesktop?.showItemInFolder) {
      const ok = await window.bilituneDesktop.showItemInFolder(filePath);
      if (ok) return;
      // 文件已被移动或不存在，自动弹出定位新文件位置
      await handleRelocateSavedFile(task);
      return;
    }
    try {
      await api.revealFileOnServer(filePath);
    } catch {
      await handleRelocateSavedFile(task);
    }
  };

  const handleRelocateSavedFile = async (task: TrackDraft): Promise<boolean> => {
    let picked: string | null = null;
    if (window.bilituneDesktop?.selectAudioFile) {
      picked = await window.bilituneDesktop.selectAudioFile(
        task.saved_output_path || settings?.output_dir,
      );
    } else {
      const manual = window.prompt(
        '请输入该曲目移动后的音频文件完整路径：',
        task.saved_output_path || '',
      );
      picked = manual ? manual.trim() : null;
    }
    if (!picked) return false;
    try {
      const res = await api.relocateTaskOutputPath(task.task_id, picked);
      setTasks((prev) => prev.map((t) => (t.task_id === res.task.task_id ? res.task : t)));
      return true;
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : '定位新文件失败');
      return false;
    }
  };

  const handleOpenExternal = (url: string) => {
    if (!url) return;
    if (window.bilituneDesktop?.openExternal) {
      window.bilituneDesktop.openExternal(url);
    } else {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  };

  const handleCompleteOnboarding = useCallback(async () => {
    setOnboardingOpen(false);
    if (!settings || settings.onboarding_completed) return;
    try {
      const updated = await api.updateSettings({
        ...settings,
        onboarding_completed: true,
      });
      setSettings(updated);
    } catch {
      setSettings((prev) => (prev ? { ...prev, onboarding_completed: true } : prev));
    }
  }, [settings]);

  const handleUpdateCompletedTask = async (task: TrackDraft) => {
    const ed = edits[task.task_id];
    if (!ed) return;
    if (!ed.original_title.trim()) {
      setBannerError(
        ed.track_type === 'original'
          ? '请先填写「曲名」后再更新音乐文件'
          : '请先填写「原曲名」后再更新音乐文件',
      );
      return;
    }
    setConfirmingIds((prev) => ({ ...prev, [task.task_id]: true }));
    setBannerError(null);
    const payload: ConfirmTrackPayload = {
      track_type: ed.track_type,
      original_title: ed.original_title.trim(),
      version_label: ed.version_label.trim(),
      arrangers: ed.track_type === 'original' ? [] : splitArtistInput(ed.arrangers_input),
      original_artists: splitArtistInput(ed.original_artists_input),
      source_work: ed.source_work.trim(),
      album: ed.album.trim(),
      publish_date: ed.publish_date.trim(),
      cover_mode: ed.cover_mode,
      audio_format: ed.audio_format,
      lyrics_text: ed.lyrics_text,
      lyrics_source: ed.lyrics_source,
      remember_up_rule: ed.remember_up_rule,
      up_rule_track_type: ed.up_rule_track_type,
      up_rule_note: ed.up_rule_note.trim(),
    };
    try {
      const updated = await api.updateTaskMetadata(task.task_id, payload);
      setTasks((prev) => prev.map((t) => (t.task_id === updated.task_id ? updated : t)));
    } catch (err) {
      const msg = err instanceof Error ? err.message : '更新已入库音乐文件失败';
      if (/不存在|已被移动/.test(msg)) {
        const relocated = await handleRelocateSavedFile(task);
        if (relocated) {
          try {
            const retried = await api.updateTaskMetadata(task.task_id, payload);
            setTasks((prev) => prev.map((t) => (t.task_id === retried.task_id ? retried : t)));
            return;
          } catch (retryErr) {
            setBannerError(retryErr instanceof Error ? retryErr.message : '更新已入库音乐文件失败');
            return;
          }
        }
      }
      setBannerError(msg);
    } finally {
      setConfirmingIds((prev) => ({ ...prev, [task.task_id]: false }));
    }
  };

  const handleAiCorrectField = async (
    task: TrackDraft,
    ed: RowEditState,
    fieldKey: string,
    instruction: string,
    scope: AiCorrectScope,
  ): Promise<string> => {
    const res = await api.aiCorrectTask(task.task_id, {
      field: fieldKey,
      instruction,
      scope,
      current_values: {
        track_type: ed.track_type,
        original_title: ed.original_title,
        version_label: ed.version_label,
        arrangers: splitArtistInput(ed.arrangers_input),
        original_artists: splitArtistInput(ed.original_artists_input),
        source_work: ed.source_work,
      },
    });
    const updated = res.task;
    setTasks((prev) => prev.map((t) => (t.task_id === updated.task_id ? updated : t)));
    updateEdit(updated.task_id, {
      track_type: updated.track_type || 'arrangement',
      original_title: updated.original_title,
      version_label: updated.version_label,
      arrangers_input: updated.arrangers.join('; '),
      original_artists_input: updated.original_artists.join('; '),
      source_work: updated.source_work,
    });
    if (res.file_sync_warning) {
      setBannerError(`AI 已修正信息，但未能同步到原音乐文件（${res.file_sync_warning}），请点击「更新入库文件」定位新文件`);
    }
    return res.file_sync_warning
      ? `${res.saved_memory}（待重新定位音乐文件）`
      : task.status === 'completed'
      ? `${res.saved_memory}，已同步更新音乐文件`
      : res.saved_memory;
  };

  const activeCoverTask = tasks.find((t) => t.task_id === coverModalTask) || null;
  const activeLyricsTask = tasks.find((t) => t.task_id === lyricsModalTask) || null;

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      {/* 顶部栏 */}
      <header className="sticky top-0 z-30 bg-white/90 backdrop-blur-md border-b border-slate-200/80 px-6 py-3.5">
        <div className="max-w-7xl mx-auto flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-pink-500 to-rose-600 text-white flex items-center justify-center shadow-sm">
              <Disc3 className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold tracking-tight text-slate-900">
                  BiliTune · 哔哩拾音
                </h1>
                <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-pink-50 text-pink-700 border border-pink-200/60">
                  v{health?.version || '1.0.1'}
                </span>
              </div>
              <p className="text-xs text-slate-500">B站音乐智能标签与本地入库工具</p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            {health && (
              <div className="hidden md:flex items-center gap-2 text-xs">
                <span
                  className={`px-2.5 py-1 rounded-full border ${
                    health.binaries.yt_dlp?.available
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      : 'bg-red-50 text-red-700 border-red-200'
                  }`}
                  title={health.binaries.yt_dlp?.path || health.binaries.yt_dlp?.error}
                >
                  yt-dlp: {health.binaries.yt_dlp?.available ? '就绪' : '未就绪'}
                </span>
                <span
                  className={`px-2.5 py-1 rounded-full border ${
                    health.binaries.ffmpeg?.available
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      : 'bg-red-50 text-red-700 border-red-200'
                  }`}
                  title={health.binaries.ffmpeg?.path || health.binaries.ffmpeg?.error}
                >
                  ffmpeg: {health.binaries.ffmpeg?.available ? '就绪' : '未就绪'}
                </span>
              </div>
            )}

            {/* B站账号区 */}
            {account?.logged_in ? (
              <div className="relative">
                <button
                  type="button"
                  onClick={() => setAccountMenuOpen((prev) => !prev)}
                  className="inline-flex items-center gap-2 px-2.5 py-1.5 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-medium text-slate-700 transition"
                >
                  {account.face ? (
                    <img
                      src={account.face}
                      alt={account.uname}
                      referrerPolicy="no-referrer"
                      className="w-5 h-5 rounded-full object-cover"
                    />
                  ) : null}
                  <span className="max-w-[96px] truncate">{account.uname}</span>
                  {account.vip_active && (
                    <span className="px-1.5 py-0.5 rounded bg-pink-100 text-pink-700 text-[10px] font-semibold">
                      {account.vip_label || '大会员'}
                    </span>
                  )}
                  <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
                </button>
                {accountMenuOpen && (
                  <div className="absolute right-0 mt-1.5 w-36 bg-white rounded-xl border border-slate-200 shadow-lg py-1 z-40">
                    <button
                      type="button"
                      onClick={handleLogout}
                      className="w-full px-3 py-2 text-left text-xs text-red-600 hover:bg-red-50 flex items-center gap-1.5"
                    >
                      <LogOut className="w-3.5 h-3.5" /> 退出登录
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setOpenFavAfterLogin(false);
                  setQrLoginOpen(true);
                }}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-pink-200 bg-pink-50 hover:bg-pink-100 text-xs font-semibold text-pink-700 transition"
              >
                <QrCode className="w-4 h-4" />
                扫码登录
              </button>
            )}

            <button
              onClick={() => {
                setSettingsInitialTab('llm');
                setSettingsOpen(true);
              }}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-sm font-medium text-slate-700 shadow-2xs transition"
            >
              <Settings className="w-4 h-4 text-slate-500" />
              设置
            </button>
          </div>
        </div>
      </header>

      {/* 主内容区 */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-6 py-6 space-y-5">
        {/* 未配置 API Key 提醒 */}
        {settings && !settings.llm_api_key.trim() && (
          <div className="px-4 py-2.5 rounded-xl bg-amber-50 border border-amber-200/90 flex items-center justify-between gap-4">
            <div className="flex items-center gap-2 text-xs text-amber-900">
              <AlertCircle className="w-4 h-4 text-amber-600 shrink-0" />
              <span>尚未配置大模型 API Key</span>
            </div>
            <button
              onClick={() => {
                setSettingsInitialTab('llm');
                setSettingsOpen(true);
              }}
              className="px-3 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white text-xs font-medium shrink-0 transition"
            >
              前往配置
            </button>
          </div>
        )}

        {/* 提示横幅 */}
        {bannerInfo && (
          <div className="p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
              <span>{bannerInfo}</span>
            </div>
            <button
              onClick={() => setBannerInfo(null)}
              className="text-xs text-emerald-700 hover:underline shrink-0"
            >
              关闭
            </button>
          </div>
        )}

        {/* 错误横幅 */}
        {bannerError && (
          <div className="p-3.5 rounded-xl bg-red-50 border border-red-200 text-red-800 text-sm flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />
              <span>{bannerError}</span>
            </div>
            <button
              onClick={() => setBannerError(null)}
              className="text-xs text-red-600 hover:underline shrink-0"
            >
              关闭
            </button>
          </div>
        )}

        {/* 链接提交栏 */}
        <form
          onSubmit={handleSubmitUrl}
          className="bg-white p-4 rounded-2xl shadow-xs border border-slate-200/80 flex flex-col sm:flex-row gap-3"
        >
          <div className="relative flex-1">
            <Music2 className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
              placeholder="粘贴 B站 单视频 / 多P / 合集 / 收藏夹链接或 BV 号..."
              className="w-full pl-10 pr-4 py-2.5 text-sm rounded-xl border border-slate-200 bg-slate-50/50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/25 focus:border-pink-500 transition"
            />
          </div>
          <button
            type="button"
            onClick={handleOpenFavorites}
            className="inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl border border-slate-200 bg-slate-50 hover:bg-pink-50 hover:border-pink-200 text-slate-700 hover:text-pink-700 text-sm font-medium transition shrink-0"
          >
            <FolderHeart className="w-4 h-4 text-pink-500" />
            从收藏夹导入
          </button>
          <button
            type="submit"
            disabled={submitting || !urlInput.trim()}
            className="inline-flex items-center justify-center gap-2 px-6 py-2.5 rounded-xl bg-pink-600 hover:bg-pink-700 disabled:opacity-50 text-white text-sm font-semibold shadow-xs transition shrink-0"
          >
            {submitting ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" /> 解析中…
              </>
            ) : (
              <>
                <PlusCircle className="w-4 h-4" /> 解析并导入
              </>
            )}
          </button>
        </form>

        {/* 确认工作台头部工具条 */}
        {tasks.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="text-xs text-slate-500 flex flex-wrap items-center gap-3">
              <span>共 {tasks.length} 条任务</span>
              {(queueStatus.active > 0 || queueStatus.queued > 0 || queueStatus.paused) && (
                <span className="px-2 py-0.5 rounded-md bg-slate-100 text-slate-700 border border-slate-200">
                  进行中 {queueStatus.active} · 排队 {queueStatus.queued}
                  {queueStatus.paused ? '（已暂停）' : ''}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              {(queueStatus.active > 0 || queueStatus.queued > 0 || queueStatus.paused) && (
                <button
                  type="button"
                  onClick={handleToggleQueuePause}
                  className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-semibold border transition ${
                    queueStatus.paused
                      ? 'bg-pink-50 text-pink-700 border-pink-200 hover:bg-pink-100'
                      : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
                  }`}
                >
                  {queueStatus.paused ? (
                    <>
                      <Play className="w-3.5 h-3.5" /> 继续队列
                    </>
                  ) : (
                    <>
                      <Pause className="w-3.5 h-3.5" /> 暂停队列
                    </>
                  )}
                </button>
              )}
              {readyToConfirmTasks.length > 1 && (
                <button
                  onClick={handleConfirmAll}
                  className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold shadow-2xs transition"
                >
                  <CheckCircle2 className="w-4 h-4" />
                  全部确认写入 ({readyToConfirmTasks.length})
                </button>
              )}
            </div>
          </div>
        )}

        {/* 任务空状态 */}
        {tasks.length === 0 && (
          <div className="bg-white rounded-2xl border border-dashed border-slate-300 py-14 px-6 text-center space-y-3">
            <div className="w-11 h-11 rounded-2xl bg-pink-50 text-pink-600 flex items-center justify-center mx-auto">
              <Sparkles className="w-5 h-5" />
            </div>
            <h2 className="text-base font-semibold text-slate-800">
              粘贴 B站 链接或从收藏夹导入曲目
            </h2>
            <div>
              <button
                type="button"
                onClick={() => setOnboardingOpen(true)}
                className="text-xs text-pink-600 hover:underline font-medium"
              >
                查看使用引导
              </button>
            </div>
          </div>
        )}

        {/* 曲目确认卡片/表格列表 */}
        <div className="space-y-4">
          {tasks.map((task) => {
            const ed = edits[task.task_id];
            const isProcessing = [
              'queued',
              'fetching_info',
              'downloading',
              'identifying',
              'saving',
            ].includes(task.status);
            const isReady = task.status === 'ready_for_review';
            const isDone = task.status === 'completed';
            const isFailed = task.status === 'failed';
            const isConfirming = Boolean(confirmingIds[task.task_id]);
            const isCompletedDirty = Boolean(
              isDone &&
                ed &&
                (ed.track_type !== (task.track_type || 'arrangement') ||
                  ed.original_title.trim() !== (task.original_title || '').trim() ||
                  ed.version_label.trim() !== (task.version_label || '').trim() ||
                  (ed.track_type === 'original' ? '' : splitArtistInput(ed.arrangers_input).join('; ')) !==
                    (task.track_type === 'original' ? '' : (task.arrangers || []).join('; ')) ||
                  splitArtistInput(ed.original_artists_input).join('; ') !==
                    (task.original_artists || []).join('; ') ||
                  ed.source_work.trim() !== (task.source_work || '').trim() ||
                  ed.album.trim() !== (task.album || '').trim() ||
                  ed.publish_date.trim() !== (task.publish_date || task.video.publish_date || '').trim() ||
                  ed.cover_mode !== task.cover_mode),
            );

            const finalTitle = ed
              ? composeFinalTitle(ed.original_title, ed.version_label)
              : '';
            const finalArtist = ed
              ? composeFinalArtist(
                  ed.track_type === 'original' ? '' : ed.arrangers_input,
                  ed.original_artists_input,
                )
              : '';
            const contextExpanded = Boolean(expandedContextIds[task.task_id]);

            return (
              <div
                key={task.task_id}
                className={`bg-white rounded-2xl border shadow-2xs transition overflow-hidden ${
                  isDone
                    ? 'border-emerald-200'
                    : isFailed
                    ? 'border-red-200'
                    : 'border-slate-200/90'
                }`}
              >
                {/* 卡片顶栏：原始视频元数据与进度 */}
                <div className="px-5 py-3 bg-slate-50/80 border-b border-slate-100 flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="text-xs font-mono px-2 py-0.5 rounded bg-slate-200/80 text-slate-700 shrink-0">
                      {task.video.bvid}
                      {task.video.page > 1 ? ` · P${task.video.page}` : ''}
                    </span>
                    <button
                      type="button"
                      onClick={() => handleOpenExternal(task.video.webpage_url)}
                      className="text-sm font-semibold text-slate-800 hover:text-pink-600 truncate inline-flex items-center gap-1"
                      title={task.video.video_title}
                    >
                      <span className="truncate">
                        {task.video.video_title || '正在获取视频标题…'}
                      </span>
                      {task.video.webpage_url && <ExternalLink className="w-3.5 h-3.5 shrink-0" />}
                    </button>
                    {task.video.uploader_name && (
                      <span className="text-xs text-slate-500 shrink-0">
                        UP主：{task.video.uploader_name}
                      </span>
                    )}
                    {task.stream_quality_label && (
                      <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200/70 shrink-0">
                        {task.stream_quality_label}
                      </span>
                    )}
                    {task.batch_label && (
                      <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 border border-slate-200 max-w-[160px] truncate shrink-0">
                        {task.batch_label}
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {isProcessing && (
                      <span className="inline-flex items-center gap-1.5 text-xs font-medium text-pink-600 bg-pink-50 px-2.5 py-1 rounded-full">
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        {task.progress_message}
                      </span>
                    )}
                    {isDone && (
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700 bg-emerald-50 px-2.5 py-1 rounded-full border border-emerald-200">
                        <CheckCircle2 className="w-3.5 h-3.5" /> 已写入音乐库
                      </span>
                    )}
                    {isDone && task.fav_move_status === 'moved' && (
                      <span className="text-[11px] font-medium text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded-full border border-emerald-200">
                        已移至出库收藏夹
                      </span>
                    )}
                    {isDone && task.fav_move_status.startsWith('failed') && (
                      <span
                        className="text-[11px] font-medium text-amber-700 bg-amber-50 px-2 py-0.5 rounded-full border border-amber-200 max-w-[200px] truncate"
                        title={task.fav_move_status}
                      >
                        移出收藏夹失败：{task.fav_move_status.replace(/^failed:\s*/, '')}
                      </span>
                    )}
                    {isFailed && (
                      <button
                        type="button"
                        onClick={() => handleRetry(task.task_id)}
                        className="inline-flex items-center gap-1 text-xs font-medium text-red-700 bg-red-50 hover:bg-red-100 px-2.5 py-1 rounded-lg border border-red-200 transition"
                      >
                        <RefreshCw className="w-3.5 h-3.5" /> 重试
                      </button>
                    )}

                    {(task.video.description || task.video.top_comments.length > 0) && (
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedContextIds((prev) => ({
                            ...prev,
                            [task.task_id]: !prev[task.task_id],
                          }))
                        }
                        className="text-xs text-slate-500 hover:text-slate-800 inline-flex items-center gap-0.5 px-2 py-1 rounded-md hover:bg-slate-200/50 transition"
                      >
                        简介与热评
                        {contextExpanded ? (
                          <ChevronUp className="w-3.5 h-3.5" />
                        ) : (
                          <ChevronDown className="w-3.5 h-3.5" />
                        )}
                      </button>
                    )}

                    <button
                      type="button"
                      onClick={() => handleDelete(task.task_id)}
                      className="p-1 text-slate-400 hover:text-red-600 rounded-md hover:bg-red-50 transition"
                      title="移除此项"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>

                {/* 可展开的视频简介与热门评论参考区 */}
                {contextExpanded && (
                  <div className="px-5 py-3 bg-slate-50 border-b border-slate-100 grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                    <div>
                      <div className="font-semibold text-slate-700 mb-1">视频简介 & 标签</div>
                      {task.video.tags.length > 0 && (
                        <div className="flex flex-wrap gap-1 mb-1.5">
                          {task.video.tags.map((tag) => (
                            <span
                              key={tag}
                              className="px-1.5 py-0.5 rounded bg-slate-200/70 text-slate-600 text-[11px]"
                            >
                              #{tag}
                            </span>
                          ))}
                        </div>
                      )}
                      <pre className="whitespace-pre-wrap font-sans text-slate-600 max-h-28 overflow-y-auto leading-relaxed">
                        {task.video.description || '（无简介）'}
                      </pre>
                    </div>
                    <div>
                      <div className="font-semibold text-slate-700 mb-1">置顶与热门评论</div>
                      {task.video.top_comments.length > 0 ? (
                        <ul className="space-y-1 max-h-32 overflow-y-auto text-slate-600">
                          {task.video.top_comments.map((c, idx) => (
                            <li key={idx} className="leading-snug border-l-2 border-pink-200 pl-2">
                              {c}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-slate-400">（未采集到评论或评论区为空）</p>
                      )}
                    </div>
                  </div>
                )}

                {/* 失败详情 */}
                {isFailed && task.error && (
                  <div className="px-5 py-3 bg-red-50/70 text-red-700 text-xs flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 shrink-0" />
                    <span>{task.error}</span>
                  </div>
                )}

                {/* 核心确认与编辑表单区（ready_for_review 或 completed） */}
                {ed && (isReady || isDone || task.status === 'saving') && (
                  <div className="p-5 flex flex-col lg:flex-row gap-5">
                    {/* 左侧：实时封面预览与切换 */}
                    <div className="flex lg:flex-col items-center lg:items-start gap-3 shrink-0">
                      <button
                        type="button"
                        disabled={!task.raw_cover_path}
                        onClick={() => setCoverModalTask(task.task_id)}
                        className="group relative w-28 h-28 rounded-xl border border-slate-200 bg-slate-100 overflow-hidden flex items-center justify-center shadow-2xs"
                        title="点击对比和切换 3 种封面裁剪模式"
                      >
                        {task.raw_cover_path ? (
                          <img
                            src={api.getCoverPreviewUrl(task.task_id, ed.cover_mode)}
                            alt="封面预览"
                            className="max-w-full max-h-full object-contain"
                          />
                        ) : (
                          <ImageIcon className="w-8 h-8 text-slate-300" />
                        )}
                        {task.raw_cover_path && (
                          <span className="absolute inset-x-0 bottom-0 bg-slate-900/70 text-white text-[11px] py-1 text-center opacity-90 group-hover:bg-pink-600 transition">
                            切换封面模式
                          </span>
                        )}
                      </button>

                      <button
                        type="button"
                        onClick={() => setLyricsModalTask(task.task_id)}
                        title={
                          isDone
                            ? `${ed.lyrics_source || task.lyrics_source}（点击可重新打轴并原地更新已入库文件）`
                            : ed.lyrics_source || task.lyrics_source
                        }
                        className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium transition w-28 justify-center ${
                          ed.lyrics_text.trim()
                            ? 'border-emerald-300 bg-emerald-50/70 text-emerald-800 hover:bg-emerald-100/70'
                            : task.lyrics_has_candidate
                            ? 'border-indigo-300 bg-indigo-50/70 text-indigo-800 hover:bg-indigo-100/70'
                            : 'border-slate-200 hover:border-pink-300 bg-slate-50 hover:bg-pink-50/40 text-slate-700'
                        }`}
                      >
                        <FileText className="w-3.5 h-3.5 shrink-0" />
                        {isDone
                          ? '编辑歌词'
                          : ed.lyrics_text.trim()
                          ? '已有歌词'
                          : task.lyrics_has_candidate
                          ? '有候选歌词'
                          : '歌词预览'}
                      </button>
                    </div>

                    {/* 中间：结构化字段行内编辑矩阵 */}
                    <div className="flex-1 space-y-3 min-w-0">
                      {/* 作品类型切换：改编/翻唱 vs 原曲 */}
                      <div className="flex flex-wrap items-center justify-between gap-2 pb-1">
                        <div className="inline-flex items-center gap-2">
                          <span className="text-xs font-medium text-slate-600">作品类型：</span>
                          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5 text-xs">
                            <button
                              type="button"
                              disabled={task.status === 'saving'}
                              onClick={() =>
                                updateEdit(task.task_id, {
                                  track_type: 'arrangement',
                                  arrangers_input:
                                    ed.arrangers_input.trim() || task.video.uploader_name || '',
                                  up_rule_track_type: ed.remember_up_rule
                                    ? ed.up_rule_track_type
                                    : 'arrangement',
                                })
                              }
                              className={`px-2.5 py-1 rounded-md font-medium transition ${
                                ed.track_type === 'arrangement'
                                  ? 'bg-white text-pink-700 shadow-2xs'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              改编 / 翻唱
                            </button>
                            <button
                              type="button"
                              disabled={task.status === 'saving'}
                              onClick={() =>
                                updateEdit(task.task_id, {
                                  track_type: 'original',
                                  up_rule_track_type: ed.remember_up_rule
                                    ? ed.up_rule_track_type
                                    : 'original',
                                })
                              }
                              className={`px-2.5 py-1 rounded-md font-medium transition ${
                                ed.track_type === 'original'
                                  ? 'bg-white text-indigo-700 shadow-2xs'
                                  : 'text-slate-600 hover:text-slate-900'
                              }`}
                            >
                              原曲
                            </button>
                          </div>
                          <EvidencePopover
                            fieldKey="track_type"
                            fieldLabel="作品类型"
                            evidence={task.evidences.track_type}
                            confidence={task.confidences.track_type}
                            uploaderName={task.video.uploader_name}
                            disabled={task.status === 'saving'}
                            onSubmitCorrection={(inst, sc) =>
                              handleAiCorrectField(task, ed, 'track_type', inst, sc)
                            }
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
                        {/* 原曲名 */}
                        <div>
                          <div className="flex items-center justify-between mb-1">
                            <label className="text-xs font-medium text-slate-600">
                              {ed.track_type === 'original' ? '曲名' : '原曲名'}{' '}
                              <span className="text-red-500">*</span>
                            </label>
                            <EvidencePopover
                              fieldKey="original_title"
                              fieldLabel={ed.track_type === 'original' ? '曲名' : '原曲名'}
                              evidence={task.evidences.original_title}
                              confidence={task.confidences.original_title}
                              uploaderName={task.video.uploader_name}
                              disabled={task.status === 'saving'}
                              onSubmitCorrection={(inst, sc) =>
                                handleAiCorrectField(task, ed, 'original_title', inst, sc)
                              }
                            />
                          </div>
                          <input
                            type="text"
                            disabled={task.status === 'saving'}
                            value={ed.original_title}
                            onChange={(e) =>
                              updateEdit(task.task_id, { original_title: e.target.value })
                            }
                            className={`w-full px-2.5 py-1.5 text-sm rounded-lg border focus:outline-none focus:ring-2 ${confidenceClass(
                              task.confidences.original_title,
                            )}`}
                          />
                        </div>

                        {/* 版本 */}
                        <div>
                          <div className="flex items-center justify-between mb-1">
                            <label className="text-xs font-medium text-slate-600">
                              版本（无则留空）
                            </label>
                            <EvidencePopover
                              fieldKey="version_label"
                              fieldLabel="版本"
                              evidence={task.evidences.version_label}
                              confidence={task.confidences.version_label}
                              uploaderName={task.video.uploader_name}
                              disabled={task.status === 'saving'}
                              onSubmitCorrection={(inst, sc) =>
                                handleAiCorrectField(task, ed, 'version_label', inst, sc)
                              }
                            />
                          </div>
                          <input
                            type="text"
                            disabled={task.status === 'saving'}
                            value={ed.version_label}
                            onChange={(e) =>
                              updateEdit(task.task_id, { version_label: e.target.value })
                            }
                            placeholder="如：钢琴版（留空则省略括号）"
                            className={`w-full px-2.5 py-1.5 text-sm rounded-lg border focus:outline-none focus:ring-2 ${confidenceClass(
                              task.confidences.version_label,
                            )}`}
                          />
                        </div>

                        {/* 改编者 */}
                        <div>
                          <div className="flex items-center justify-between mb-1">
                            <label
                              className={`text-xs font-medium ${
                                ed.track_type === 'original' ? 'text-slate-400' : 'text-slate-600'
                              }`}
                            >
                              改编者（多人用 ; 分隔）
                            </label>
                            <EvidencePopover
                              fieldKey="arrangers"
                              fieldLabel="改编者"
                              evidence={task.evidences.arrangers}
                              confidence={task.confidences.arrangers}
                              uploaderName={task.video.uploader_name}
                              disabled={task.status === 'saving'}
                              onSubmitCorrection={(inst, sc) =>
                                handleAiCorrectField(task, ed, 'arrangers', inst, sc)
                              }
                            />
                          </div>
                          <input
                            type="text"
                            disabled={task.status === 'saving' || ed.track_type === 'original'}
                            value={ed.track_type === 'original' ? '' : ed.arrangers_input}
                            placeholder={ed.track_type === 'original' ? '原曲模式不填改编者' : ''}
                            onChange={(e) =>
                              updateEdit(task.task_id, { arrangers_input: e.target.value })
                            }
                            className={`w-full px-2.5 py-1.5 text-sm rounded-lg border focus:outline-none focus:ring-2 ${
                              ed.track_type === 'original'
                                ? 'border-slate-200 bg-slate-100 text-slate-400 cursor-not-allowed'
                                : confidenceClass(task.confidences.arrangers)
                            }`}
                          />
                        </div>

                        {/* 原作者 */}
                        <div>
                          <div className="flex items-center justify-between mb-1">
                            <label className="text-xs font-medium text-slate-600">
                              {ed.track_type === 'original'
                                ? '艺术家（原唱 / 作曲者）'
                                : '原作者（原唱 / 游戏曲作曲）'}
                            </label>
                            <EvidencePopover
                              fieldKey="original_artists"
                              fieldLabel={ed.track_type === 'original' ? '艺术家' : '原作者'}
                              evidence={task.evidences.original_artists}
                              confidence={task.confidences.original_artists}
                              uploaderName={task.video.uploader_name}
                              disabled={task.status === 'saving'}
                              onSubmitCorrection={(inst, sc) =>
                                handleAiCorrectField(task, ed, 'original_artists', inst, sc)
                              }
                            />
                          </div>
                          <input
                            type="text"
                            disabled={task.status === 'saving'}
                            value={ed.original_artists_input}
                            onChange={(e) =>
                              updateEdit(task.task_id, { original_artists_input: e.target.value })
                            }
                            className={`w-full px-2.5 py-1.5 text-sm rounded-lg border focus:outline-none focus:ring-2 ${confidenceClass(
                              task.confidences.original_artists,
                            )}`}
                          />
                        </div>
                      </div>

                      {/* 第二行：出处、发布日期、专辑（默认留空）、输出格式 */}
                      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
                        <div>
                          <div className="flex items-center justify-between mb-1">
                            <label className="text-xs font-medium text-slate-600">
                              原曲出处（写入注释）
                            </label>
                            <EvidencePopover
                              fieldKey="source_work"
                              fieldLabel="原曲出处"
                              evidence={task.evidences.source_work}
                              confidence={task.confidences.source_work}
                              uploaderName={task.video.uploader_name}
                              disabled={task.status === 'saving'}
                              onSubmitCorrection={(inst, sc) =>
                                handleAiCorrectField(task, ed, 'source_work', inst, sc)
                              }
                            />
                          </div>
                          <input
                            type="text"
                            disabled={task.status === 'saving'}
                            value={ed.source_work}
                            onChange={(e) =>
                              updateEdit(task.task_id, { source_work: e.target.value })
                            }
                            placeholder="流行歌留空；游戏/动画填作品名"
                            className={`w-full px-2.5 py-1.5 text-xs rounded-lg border focus:outline-none focus:ring-2 ${confidenceClass(
                              task.confidences.source_work,
                            )}`}
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-slate-600 mb-1">
                            发布日期 (Date 标签)
                          </label>
                          <input
                            type="text"
                            disabled={task.status === 'saving'}
                            value={ed.publish_date}
                            onChange={(e) =>
                              updateEdit(task.task_id, { publish_date: e.target.value })
                            }
                            placeholder="YYYY-MM-DD"
                            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-200 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/25 focus:border-pink-500"
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-slate-600 mb-1">
                            专辑（默认留空）
                          </label>
                          <input
                            type="text"
                            disabled={task.status === 'saving'}
                            value={ed.album}
                            onChange={(e) => updateEdit(task.task_id, { album: e.target.value })}
                            placeholder="默认留空"
                            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-200 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/25 focus:border-pink-500"
                          />
                        </div>

                        <div>
                          <label className="block text-xs font-medium text-slate-600 mb-1">
                            输出格式
                          </label>
                          <select
                            disabled={isDone}
                            value={ed.audio_format}
                            onChange={(e) =>
                              updateEdit(task.task_id, {
                                audio_format: e.target.value as AudioFormatOption,
                              })
                            }
                            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-200 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/25 focus:border-pink-500"
                          >
                            <option value="original">
                              原始流不转码 ({task.raw_audio_ext || '.m4a'})
                            </option>
                            <option value="mp3">转码 MP3 (320k)</option>
                            <option value="flac">转码 FLAC</option>
                            <option value="m4a">转码 M4A</option>
                            <option value="opus">转码 Opus</option>
                          </select>
                        </div>
                      </div>

                      {/* 实时合成标签与文件名预览条 */}
                      <div className="px-3.5 py-2.5 rounded-xl bg-slate-50 border border-slate-200/80 flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="space-x-4 min-w-0">
                          <span className="text-slate-500">
                            标题标签：<strong className="text-slate-800">{finalTitle || '—'}</strong>
                          </span>
                          <span className="text-slate-500">
                            艺术家标签：<strong className="text-slate-800">{finalArtist || '—'}</strong>
                          </span>
                        </div>
                        <div className="text-slate-500 font-mono truncate">
                          文件名：
                          <span className="text-pink-700 font-semibold">
                            {isDone && task.saved_output_path && !isCompletedDirty
                              ? task.saved_output_path.split(/[\\/]/).pop()
                              : filenamePreviews[task.task_id] || '计算中…'}
                          </span>
                        </div>
                      </div>

                      {/* 按 UP 主记忆规律勾选项 + 操作按钮 */}
                      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                        {settings?.rule_memory_enabled && !isDone ? (
                          <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[240px]">
                            <label className="inline-flex items-center gap-1.5 text-xs text-slate-600 cursor-pointer shrink-0">
                              <input
                                type="checkbox"
                                checked={ed.remember_up_rule}
                                onChange={(e) =>
                                  updateEdit(task.task_id, {
                                    remember_up_rule: e.target.checked,
                                    up_rule_track_type: e.target.checked
                                      ? ed.track_type
                                      : ed.up_rule_track_type,
                                  })
                                }
                                className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                              />
                              记住该 UP 主 ({task.video.uploader_name}) 的规律
                            </label>
                            {ed.remember_up_rule && (
                              <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[260px]">
                                <select
                                  value={ed.up_rule_track_type}
                                  onChange={(e) =>
                                    updateEdit(task.task_id, {
                                      up_rule_track_type: e.target.value as UpRuleTrackType,
                                    })
                                  }
                                  className="px-2 py-1 text-xs rounded-lg border border-pink-200 bg-pink-50/50 text-slate-700 focus:outline-none focus:border-pink-500"
                                  title="沉淀该 UP 主默认的作品类型"
                                >
                                  <option value="arrangement">默认类型：改编 / 翻唱</option>
                                  <option value="original">默认类型：原曲</option>
                                  <option value="auto">默认类型：自动判断</option>
                                </select>
                                <input
                                  type="text"
                                  value={ed.up_rule_note}
                                  onChange={(e) =>
                                    updateEdit(task.task_id, { up_rule_note: e.target.value })
                                  }
                                  placeholder="可选：补充该 UP 主标题/作者规律（留空则自动生成）"
                                  className="flex-1 min-w-[160px] px-2.5 py-1 text-xs rounded-lg border border-pink-200 bg-pink-50/30 focus:outline-none focus:border-pink-500"
                                />
                              </div>
                            )}
                          </div>
                        ) : (
                          <div />
                        )}

                        <div className="flex items-center gap-2 ml-auto">
                          {isDone && task.saved_output_path ? (
                            <>
                              {isCompletedDirty && (
                                <button
                                  type="button"
                                  disabled={isConfirming}
                                  onClick={() => handleUpdateCompletedTask(task)}
                                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-pink-600 hover:bg-pink-700 disabled:opacity-50 text-white text-xs font-semibold shadow-xs transition"
                                >
                                  {isConfirming ? (
                                    <>
                                      <Loader2 className="w-4 h-4 animate-spin" /> 更新文件中…
                                    </>
                                  ) : (
                                    <>
                                      <CheckCircle2 className="w-4 h-4" /> 更新入库文件
                                    </>
                                  )}
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => handleRevealFile(task)}
                                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-50 hover:bg-emerald-100 text-emerald-800 border border-emerald-200 text-xs font-semibold transition"
                              >
                                <FolderCheck className="w-4 h-4" /> 打开所在位置
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              disabled={isConfirming || task.status === 'saving'}
                              onClick={() => handleConfirmSingle(task)}
                              className="inline-flex items-center gap-1.5 px-5 py-2 rounded-xl bg-pink-600 hover:bg-pink-700 disabled:opacity-50 text-white text-xs font-semibold shadow-xs transition"
                            >
                              {isConfirming || task.status === 'saving' ? (
                                <>
                                  <Loader2 className="w-4 h-4 animate-spin" /> 写入标签中…
                                </>
                              ) : (
                                <>
                                  <CheckCircle2 className="w-4 h-4" /> 确认写入音乐库
                                </>
                              )}
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </main>

      {/* 设置弹窗 */}
      {settings && (
        <SettingsModal
          open={settingsOpen}
          settings={settings}
          initialTab={settingsInitialTab}
          onClose={() => setSettingsOpen(false)}
          onSaved={(next) => {
            setSettings(next);
            api.getHealth().then(setHealth).catch(() => {});
          }}
          onAlignerChanged={() => {
            api.getHealth().then(setHealth).catch(() => {});
          }}
          onOpenOnboarding={() => {
            setSettingsOpen(false);
            setOnboardingSection('basic');
            setOnboardingOpen(true);
          }}
        />
      )}

      {/* 使用引导模式弹窗（分基础功能引导与歌词功能引导） */}
      <OnboardingModal
        open={onboardingOpen}
        initialSection={onboardingSection}
        apiKeyConfigured={Boolean(settings?.llm_api_key?.trim())}
        alignerInstalled={Boolean(health?.aligner_installed)}
        onComplete={handleCompleteOnboarding}
        onJumpToSettings={(tab) => {
          void handleCompleteOnboarding();
          setSettingsInitialTab(tab);
          setSettingsOpen(true);
        }}
      />

      {/* 封面 3 模式对比弹窗 */}
      {activeCoverTask && edits[activeCoverTask.task_id] && (
        <CoverModal
          open={Boolean(activeCoverTask)}
          taskId={activeCoverTask.task_id}
          currentMode={edits[activeCoverTask.task_id].cover_mode}
          onSelect={(mode) => updateEdit(activeCoverTask.task_id, { cover_mode: mode })}
          onClose={() => setCoverModalTask(null)}
        />
      )}

      {/* 歌词预览与检索编辑弹窗 */}
      {activeLyricsTask && edits[activeLyricsTask.task_id] && (
        <LyricsModal
          open={Boolean(activeLyricsTask)}
          taskId={activeLyricsTask.task_id}
          trackType={edits[activeLyricsTask.task_id].track_type}
          defaultTitle={edits[activeLyricsTask.task_id].original_title}
          defaultArtist={
            splitArtistInput(edits[activeLyricsTask.task_id].original_artists_input)[0] || ''
          }
          trackTitle={composeFinalTitle(
            edits[activeLyricsTask.task_id].original_title,
            edits[activeLyricsTask.task_id].version_label,
          )}
          lyricsSource={
            edits[activeLyricsTask.task_id].lyrics_source || activeLyricsTask.lyrics_source
          }
          lyricsText={edits[activeLyricsTask.task_id].lyrics_text}
          originalLyricsCandidate={activeLyricsTask.original_lyrics_candidate || ''}
          originalLyricsSource={activeLyricsTask.original_lyrics_source || ''}
          biliSubtitles={activeLyricsTask.bili_subtitles || []}
          lyricsWithTranslation={settings?.lyrics_with_translation ?? true}
          exportLrc={settings?.lyrics_export_lrc ?? false}
          alignerInstalled={Boolean(health?.aligner_installed)}
          cloudAsrEnabled={Boolean(settings?.cloud_asr_enabled && settings?.cloud_asr_api_key?.trim())}
          hasRawAudio={Boolean(activeLyricsTask.raw_audio_path || activeLyricsTask.saved_output_path)}
          isCompleted={activeLyricsTask.status === 'completed'}
          defaultSeparatorModel={settings?.aligner_separator_model}
          defaultTranscribeEngine={settings?.aligner_transcribe_engine}
          defaultAlignEngine={settings?.aligner_align_engine}
          onOpenAlignerSettings={() => {
            setLyricsModalTask(null);
            setSettingsInitialTab('aligner');
            setSettingsOpen(true);
          }}
          onOpenLyricsGuide={() => {
            setOnboardingSection('lyrics');
            setOnboardingOpen(true);
          }}
          onRelocateAudio={() => handleRelocateSavedFile(activeLyricsTask)}
          onSave={async (nextLyrics, nextSource) => {
            if (activeLyricsTask.status === 'completed') {
              const res = await api.updateTaskLyrics(activeLyricsTask.task_id, {
                lyrics_text: nextLyrics,
                lyrics_source: nextSource,
              });
              setTasks((prev) =>
                prev.map((t) => (t.task_id === res.task.task_id ? res.task : t)),
              );
            }
            updateEdit(activeLyricsTask.task_id, {
              lyrics_text: nextLyrics,
              lyrics_source: nextSource,
            });
          }}
          onClose={() => setLyricsModalTask(null)}
        />
      )}

      {/* B站扫码登录弹窗 */}
      <QrLoginModal
        open={qrLoginOpen}
        onClose={() => {
          setQrLoginOpen(false);
          setOpenFavAfterLogin(false);
        }}
        onSuccess={async () => {
          await refreshAccount();
          if (openFavAfterLogin) {
            setOpenFavAfterLogin(false);
            setFavoritesOpen(true);
          }
        }}
      />

      {/* 多P / 合集 / 收藏夹链接展开选择弹窗 */}
      <ImportSelectModal
        open={Boolean(expandModalResult)}
        result={expandModalResult}
        dedupeSkipIngested={(settings?.ingest_dedupe_mode ?? 'local_record') === 'local_record'}
        submitting={batchSubmitting}
        onClose={() => setExpandModalResult(null)}
        onSubmit={async (selectedItems, hasForce) => {
          if (!expandModalResult) return;
          setBatchSubmitting(true);
          try {
            await submitBatchItems(selectedItems, {
              sourceFavMediaId: expandModalResult.source_fav_media_id,
              batchLabel: expandModalResult.title,
              force: hasForce,
            });
            setExpandModalResult(null);
          } catch (err) {
            setBannerError(err instanceof Error ? err.message : '批量提交失败');
          } finally {
            setBatchSubmitting(false);
          }
        }}
      />

      {/* 从我的 B站 收藏夹导入弹窗 */}
      {settings && (
        <FavoritesModal
          open={favoritesOpen}
          settings={settings}
          onClose={() => setFavoritesOpen(false)}
          onImportSelected={async (result, selectedItems, hasForce) => {
            try {
              await submitBatchItems(selectedItems, {
                sourceFavMediaId: result.source_fav_media_id,
                batchLabel: result.title,
                force: hasForce,
              });
            } catch (err) {
              setBannerError(err instanceof Error ? err.message : '收藏夹导入失败');
            }
          }}
        />
      )}

      {/* 单首已入库确认弹窗 */}
      {singleReingestConfirm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
          <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 max-w-md w-full p-6 space-y-4">
            <h3 className="text-base font-semibold text-slate-900">该曲目此前已入库</h3>
            <p className="text-xs text-slate-600 leading-relaxed">
              「<strong>{singleReingestConfirm.item.title || singleReingestConfirm.item.bvid}</strong>」已在入库记录中
              {singleReingestConfirm.item.ingested_path ? (
                <>
                  （路径：<code className="bg-slate-100 px-1 py-0.5 rounded break-all">{singleReingestConfirm.item.ingested_path}</code>）
                </>
              ) : null}
              ，是否重新下载并识别？
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setSingleReingestConfirm(null)}
                className="px-4 py-2 rounded-xl text-xs font-medium text-slate-600 hover:bg-slate-100 transition"
              >
                跳过
              </button>
              <button
                type="button"
                onClick={async () => {
                  const target = singleReingestConfirm;
                  setSingleReingestConfirm(null);
                  await submitBatchItems([target.item], {
                    sourceFavMediaId: target.result.source_fav_media_id,
                    batchLabel: '',
                    force: true,
                  });
                }}
                className="px-4 py-2 rounded-xl text-xs font-semibold text-white bg-pink-600 hover:bg-pink-700 transition"
              >
                重新处理
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 右下角剪贴板检测提示 Toast */}
      {clipboardToast && (
        <div className="fixed bottom-5 right-5 z-40 max-w-sm bg-white rounded-2xl shadow-xl border border-pink-200 p-4 space-y-2.5">
          <div className="flex items-start gap-2.5">
            <Clipboard className="w-4 h-4 text-pink-600 mt-0.5 shrink-0" />
            <div className="min-w-0 flex-1">
              <div className="text-xs font-semibold text-slate-800">检测到剪贴板中的 B站 链接</div>
              <div className="text-xs text-slate-500 truncate mt-0.5" title={clipboardToast}>
                {clipboardToast}
              </div>
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setClipboardToast(null)}
              className="px-3 py-1 rounded-lg text-xs text-slate-500 hover:bg-slate-100 transition"
            >
              忽略
            </button>
            <button
              type="button"
              onClick={async () => {
                const target = clipboardToast;
                setClipboardToast(null);
                await processInputUrl(target);
              }}
              className="px-3 py-1 rounded-lg text-xs font-semibold text-white bg-pink-600 hover:bg-pink-700 transition"
            >
              添加
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
