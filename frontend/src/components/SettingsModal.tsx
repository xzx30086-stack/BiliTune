import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  BookmarkCheck,
  BookOpen,
  CheckCircle2,
  Cpu,
  Disc3,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FolderHeart,
  FolderOutput,
  HardDrive,
  Loader2,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import type {
  AlignEngineOption,
  AlignerInstallVariantChoice,
  AlignerStatus,
  AppSettings,
  ComponentsStatus,
  FavFolder,
  GlobalRule,
  IngestRecord,
  SeparatorModelOption,
  TranscribeEngine,
  UpRule,
  UpRuleTrackType,
  WhisperModelSize,
  YtdlpCheckResult,
} from '../types';
import { api } from '../api';
import { FilenameBuilder } from './FilenameBuilder';

interface Props {
  open: boolean;
  settings: AppSettings;
  initialTab?: SettingsTab;
  onClose: () => void;
  onSaved: (next: AppSettings) => void;
  onAlignerChanged?: () => void;
  onOpenOnboarding?: () => void;
}

export type SettingsTab = 'llm' | 'output' | 'media' | 'workflow' | 'rules' | 'aligner' | 'components';

const NAV_ITEMS: { id: SettingsTab; label: string; desc: string; icon: React.ReactNode }[] = [
  { id: 'llm', label: 'AI 识别引擎', desc: '接口与 API Key', icon: <Sparkles className="w-4 h-4" /> },
  { id: 'output', label: '输出与命名', desc: '目录、模板与正则', icon: <FolderOutput className="w-4 h-4" /> },
  { id: 'media', label: '音频与封面', desc: '格式、裁剪与歌词', icon: <Disc3 className="w-4 h-4" /> },
  { id: 'workflow', label: '收藏夹与去重', desc: '去重策略与剪贴板', icon: <FolderHeart className="w-4 h-4" /> },
  { id: 'rules', label: 'UP 主规律记忆', desc: '识别规律沉淀管理', icon: <BookmarkCheck className="w-4 h-4" /> },
  { id: 'aligner', label: '本地与云端打轴', desc: '干声分离与时间轴', icon: <Cpu className="w-4 h-4" /> },
  { id: 'components', label: '组件与更新', desc: 'yt-dlp 热更新', icon: <Download className="w-4 h-4" /> },
];

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb.toFixed(1)} MB`;
  return `${(mb / 1024).toFixed(2)} GB`;
}

const LLM_PRESETS = [
  { label: 'DeepSeek 官方', baseUrl: 'https://api.deepseek.com', model: 'deepseek-chat' },
  { label: 'SiliconFlow (硅基流动)', baseUrl: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3' },
  { label: 'OpenAI 官方', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
];

export const SettingsModal: React.FC<Props> = ({
  open,
  settings,
  initialTab,
  onClose,
  onSaved,
  onAlignerChanged,
  onOpenOnboarding,
}) => {
  const [activeTab, setActiveTab] = useState<SettingsTab>(initialTab || 'llm');
  const [draft, setDraft] = useState<AppSettings>(settings);
  const [showKey, setShowKey] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [upRules, setUpRules] = useState<UpRule[]>([]);
  const [globalRules, setGlobalRules] = useState<GlobalRule[]>([]);
  const [newGlobalRuleText, setNewGlobalRuleText] = useState('');
  const [favFolders, setFavFolders] = useState<FavFolder[]>([]);
  const [accountLoggedIn, setAccountLoggedIn] = useState(false);
  const [ingestedList, setIngestedList] = useState<IngestRecord[]>([]);
  const [previewArrangement, setPreviewArrangement] = useState<string>('');
  const [previewOriginal, setPreviewOriginal] = useState<string>('');

  const [alignerStatus, setAlignerStatus] = useState<AlignerStatus | null>(null);
  const [alignerVariantChoice, setAlignerVariantChoice] = useState<AlignerInstallVariantChoice>('auto');
  const [alignerBusy, setAlignerBusy] = useState(false);
  const [confirmUninstall, setConfirmUninstall] = useState(false);

  const [componentsStatus, setComponentsStatus] = useState<ComponentsStatus | null>(null);
  const [ytdlpCheck, setYtdlpCheck] = useState<YtdlpCheckResult | null>(null);
  const [ytdlpBusy, setYtdlpBusy] = useState<'check' | 'update' | 'rollback' | null>(null);
  const [ytdlpNotice, setYtdlpNotice] = useState<string | null>(null);

  const refreshAlignerStatus = () => {
    api
      .getAlignerStatus()
      .then((st) => setAlignerStatus(st))
      .catch(() => {});
  };

  const refreshComponentsStatus = () => {
    api
      .getComponentsStatus()
      .then((st) => setComponentsStatus(st))
      .catch(() => {});
  };

  useEffect(() => {
    if (open) {
      if (initialTab) {
        setActiveTab(initialTab);
      }
      setDraft({
        ...settings,
        ingest_dedupe_mode: settings.ingest_dedupe_mode || 'local_record',
        filename_regex_rules: settings.filename_regex_rules || [],
        aligner_auto_run: settings.aligner_auto_run ?? false,
        aligner_auto_transcribe: settings.aligner_auto_transcribe ?? false,
        aligner_whisper_model: settings.aligner_whisper_model || 'small',
        aligner_separator_model:
          settings.aligner_separator_model || 'model_bs_roformer_ep_317_sdr_12.9755.ckpt',
        aligner_transcribe_engine: settings.aligner_transcribe_engine || 'sensevoice',
        aligner_use_mirror: settings.aligner_use_mirror ?? true,
      });
      setError(null);
      setConfirmUninstall(false);
      setYtdlpCheck(null);
      setYtdlpNotice(null);
      refreshAlignerStatus();
      refreshComponentsStatus();
      api.listUpRules().then(setUpRules).catch(() => setUpRules([]));
      api.listGlobalRules().then(setGlobalRules).catch(() => setGlobalRules([]));
      api.listIngested().then(setIngestedList).catch(() => setIngestedList([]));
      api
        .getAccount()
        .then((acc) => {
          setAccountLoggedIn(acc.logged_in);
          if (acc.logged_in) {
            api.listFavFolders().then(setFavFolders).catch(() => setFavFolders([]));
          } else {
            setFavFolders([]);
          }
        })
        .catch(() => {
          setAccountLoggedIn(false);
          setFavFolders([]);
        });
    }
  }, [open, settings, initialTab]);

  useEffect(() => {
    if (!open || alignerStatus?.install_state.status !== 'installing') return;
    const timer = setInterval(() => {
      api
        .getAlignerStatus()
        .then((st) => {
          setAlignerStatus(st);
          if (st.install_state.status !== 'installing') {
            onAlignerChanged?.();
          }
        })
        .catch(() => {});
    }, 1800);
    return () => clearInterval(timer);
  }, [open, alignerStatus?.install_state.status, onAlignerChanged]);

  useEffect(() => {
    if (!open || activeTab !== 'output') return;
    const timer = setTimeout(() => {
      const ext = draft.audio_format === 'original' ? 'm4a' : draft.audio_format;
      Promise.all([
        api.previewFilename({
          track_type: 'arrangement',
          original_title: '《晴天》',
          version_label: '温柔女声钢琴版',
          arrangers: ['折原露露'],
          original_artists: ['周杰伦'],
          bvid: 'BV1xx411c7mD',
          uploader: '折原露露',
          ext,
          template: draft.filename_template,
          regex_pattern: draft.filename_regex_pattern,
          regex_replacement: draft.filename_regex_replacement,
          regex_rules: draft.filename_regex_rules,
        }),
        api.previewFilename({
          track_type: 'original',
          original_title: '《晴天》',
          version_label: '',
          arrangers: [],
          original_artists: ['周杰伦'],
          bvid: 'BV1xx411c7mD',
          uploader: '官方音乐台',
          ext,
          template: draft.filename_template,
          regex_pattern: draft.filename_regex_pattern,
          regex_replacement: draft.filename_regex_replacement,
          regex_rules: draft.filename_regex_rules,
        }),
      ])
        .then(([arrRes, origRes]) => {
          setPreviewArrangement(arrRes.filename);
          setPreviewOriginal(origRes.filename);
        })
        .catch((err: Error) => {
          setPreviewArrangement(`⚠️ ${err.message}`);
          setPreviewOriginal(`⚠️ ${err.message}`);
        });
    }, 180);
    return () => clearTimeout(timer);
  }, [
    open,
    activeTab,
    draft.filename_template,
    draft.filename_regex_pattern,
    draft.filename_regex_replacement,
    draft.filename_regex_rules,
    draft.audio_format,
  ]);

  if (!open) return null;

  const isModeFavMove = draft.ingest_dedupe_mode === 'fav_move';
  const favSameConflict =
    isModeFavMove &&
    draft.fav_inbox_media_id > 0 &&
    draft.fav_inbox_media_id === draft.fav_outbox_media_id;

  const handleBrowseDir = async () => {
    if (window.bilituneDesktop?.selectDirectory) {
      const picked = await window.bilituneDesktop.selectDirectory(draft.output_dir);
      if (picked) {
        setDraft((prev) => ({ ...prev, output_dir: picked }));
      }
    }
  };

  const handleOpenExternal = (url: string) => {
    if (window.bilituneDesktop?.openExternal) {
      window.bilituneDesktop.openExternal(url);
    } else {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (favSameConflict) {
      setActiveTab('workflow');
      setError('待入库收藏夹与出库收藏夹不能相同，请选择两个不同的收藏夹');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const payload: AppSettings = {
        ...draft,
        dedupe_skip_ingested: draft.ingest_dedupe_mode === 'local_record',
        fav_move_enabled: draft.ingest_dedupe_mode === 'fav_move',
      };
      const updated = await api.updateSettings(payload);
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存设置失败');
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteRule = async (mid: number) => {
    await api.deleteUpRule(mid);
    setUpRules((prev) => prev.filter((r) => r.uploader_mid !== mid));
  };

  const handleDeleteIngested = async (key: string) => {
    await api.deleteIngested(key);
    setIngestedList((prev) => prev.filter((item) => item.key !== key));
  };

  const handleStartAlignerInstall = async () => {
    setError(null);
    setAlignerBusy(true);
    try {
      const next = await api.installAligner({
        variant: alignerVariantChoice,
        use_mirror: draft.aligner_use_mirror ?? true,
        whisper_model: draft.aligner_whisper_model || 'small',
      });
      setAlignerStatus(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : '启动安装失败');
    } finally {
      setAlignerBusy(false);
    }
  };

  const handleCancelAlignerInstall = async () => {
    setAlignerBusy(true);
    try {
      const next = await api.cancelAlignerInstall();
      setAlignerStatus(next);
    } finally {
      setAlignerBusy(false);
    }
  };

  const handleUninstallAligner = async (modelsOnly: boolean) => {
    setError(null);
    setAlignerBusy(true);
    try {
      const next = await api.uninstallAligner(modelsOnly);
      setAlignerStatus(next);
      setConfirmUninstall(false);
      onAlignerChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : '卸载或清理失败');
    } finally {
      setAlignerBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-4xl h-[82vh] flex flex-col overflow-hidden">
        {/* 顶部标题栏 */}
        <div className="flex items-center justify-between px-6 py-3.5 border-b border-slate-100 bg-slate-50/70 shrink-0">
          <h2 className="text-base font-semibold text-slate-900">应用设置</h2>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* 中间左右分栏 */}
        <form onSubmit={handleSave} className="flex-1 flex min-h-0">
          {/* 左侧边栏导航 */}
          <aside className="w-52 shrink-0 border-r border-slate-100 bg-slate-50/60 p-3 flex flex-col justify-between overflow-y-auto">
            <div className="space-y-1">
              {NAV_ITEMS.map((item) => {
                const active = activeTab === item.id;
                const hasWarning = item.id === 'workflow' && favSameConflict;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setActiveTab(item.id)}
                    className={`w-full text-left px-3 py-2.5 rounded-xl transition flex items-start gap-2.5 border ${
                      active
                        ? 'bg-pink-50 text-pink-800 border-pink-200 shadow-2xs'
                        : 'bg-transparent text-slate-700 border-transparent hover:bg-slate-100/80'
                    }`}
                  >
                    <span className={`mt-0.5 shrink-0 ${active ? 'text-pink-600' : 'text-slate-400'}`}>
                      {item.icon}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="text-xs font-semibold flex items-center justify-between gap-1">
                        <span className="truncate">{item.label}</span>
                        {hasWarning && (
                          <span className="w-2 h-2 rounded-full bg-red-500 shrink-0" title="存在冲突项" />
                        )}
                      </div>
                      <div className={`text-[11px] truncate mt-0.5 ${active ? 'text-pink-600/80' : 'text-slate-400'}`}>
                        {item.desc}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            {onOpenOnboarding && (
              <div className="pt-3 mt-3 border-t border-slate-200/80">
                <button
                  type="button"
                  onClick={onOpenOnboarding}
                  className="w-full px-3 py-2 rounded-xl text-left text-xs font-medium text-slate-600 hover:text-pink-700 hover:bg-pink-50/70 border border-transparent hover:border-pink-200 transition flex items-center gap-2"
                >
                  <BookOpen className="w-4 h-4 shrink-0" />
                  <span>重新查看使用引导</span>
                </button>
              </div>
            )}
          </aside>

          {/* 右侧详细设置页 */}
          <div className="flex-1 overflow-y-auto p-6 space-y-5 min-w-0">
            {error && (
              <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs">
                {error}
              </div>
            )}

            {/* Tab 1: AI 识别引擎 */}
            {activeTab === 'llm' && (
              <section className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-900">AI 识别引擎</h3>
                  <div className="flex items-center gap-1.5">
                    {LLM_PRESETS.map((p) => (
                      <button
                        key={p.label}
                        type="button"
                        onClick={() =>
                          setDraft((prev) => ({
                            ...prev,
                            llm_base_url: p.baseUrl,
                            llm_model: p.model,
                          }))
                        }
                        className="text-xs px-2.5 py-1 rounded-lg bg-slate-100 hover:bg-pink-50 hover:text-pink-600 text-slate-600 transition"
                      >
                        {p.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">接口地址 (Base URL)</label>
                    <input
                      type="text"
                      value={draft.llm_base_url}
                      onChange={(e) => setDraft({ ...draft, llm_base_url: e.target.value })}
                      placeholder="https://api.deepseek.com"
                      className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">模型名称 (Model)</label>
                    <input
                      type="text"
                      value={draft.llm_model}
                      onChange={(e) => setDraft({ ...draft, llm_model: e.target.value })}
                      placeholder="deepseek-chat"
                      className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                    />
                  </div>
                </div>

                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="block text-xs font-medium text-slate-600">API Key（仅保存在本地）</label>
                    <button
                      type="button"
                      onClick={() => handleOpenExternal('https://platform.deepseek.com/api_keys')}
                      className="text-xs text-pink-600 hover:underline inline-flex items-center gap-1"
                    >
                      DeepSeek Key 申请入口 <ExternalLink className="w-3 h-3" />
                    </button>
                  </div>
                  <div className="relative">
                    <input
                      type={showKey ? 'text' : 'password'}
                      value={draft.llm_api_key}
                      onChange={(e) => setDraft({ ...draft, llm_api_key: e.target.value })}
                      placeholder="sk-..."
                      className="w-full pl-3 pr-10 py-2 text-sm rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500 font-mono"
                    />
                    <button
                      type="button"
                      onClick={() => setShowKey(!showKey)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"
                    >
                      {showKey ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                </div>
              </section>
            )}

            {/* Tab 2: 输出与命名 */}
            {activeTab === 'output' && (
              <section className="space-y-4">
                <h3 className="text-sm font-semibold text-slate-900">输出目录与文件命名</h3>

                <div className="space-y-3">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">音乐库输出文件夹</label>
                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={draft.output_dir}
                        onChange={(e) => setDraft({ ...draft, output_dir: e.target.value })}
                        className="flex-1 px-3 py-2 text-sm rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                      />
                      {window.bilituneDesktop?.selectDirectory && (
                        <button
                          type="button"
                          onClick={handleBrowseDir}
                          className="px-3.5 py-2 rounded-lg border border-slate-300 bg-slate-50 hover:bg-slate-100 text-xs font-medium text-slate-700 inline-flex items-center gap-1.5 shrink-0"
                        >
                          浏览
                        </button>
                      )}
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">目录分层结构</label>
                    <select
                      value={draft.dir_structure}
                      onChange={(e) =>
                        setDraft({ ...draft, dir_structure: e.target.value as AppSettings['dir_structure'] })
                      }
                      className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                    >
                      <option value="flat">不分层（所有文件放同一目录，默认）</option>
                      <option value="by_artist">按改编者分文件夹</option>
                      <option value="by_uploader">按 UP 主分文件夹</option>
                    </select>
                  </div>

                  <FilenameBuilder
                    template={draft.filename_template}
                    regexRules={draft.filename_regex_rules}
                    onTemplateChange={(nextTemplate) =>
                      setDraft({ ...draft, filename_template: nextTemplate })
                    }
                    onRegexRulesChange={(nextRules) =>
                      setDraft({ ...draft, filename_regex_rules: nextRules })
                    }
                    previewArrangement={previewArrangement}
                    previewOriginal={previewOriginal}
                  />
                </div>
              </section>
            )}

            {/* Tab 3: 音频与封面 */}
            {activeTab === 'media' && (
              <section className="space-y-4">
                <h3 className="text-sm font-semibold text-slate-900">音频、封面与标签偏好</h3>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">默认音频格式</label>
                    <select
                      value={draft.audio_format}
                      onChange={(e) =>
                        setDraft({ ...draft, audio_format: e.target.value as AppSettings['audio_format'] })
                      }
                      className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                    >
                      <option value="original">保留原始最高音质流，不转码（推荐：m4a / 大会员 FLAC）</option>
                      <option value="mp3">转码为 MP3 (320kbps)</option>
                      <option value="flac">转码为 FLAC</option>
                      <option value="m4a">转码为 M4A (AAC)</option>
                      <option value="opus">转码为 Opus</option>
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-600 mb-1">默认封面处理方式</label>
                    <select
                      value={draft.cover_mode}
                      onChange={(e) =>
                        setDraft({ ...draft, cover_mode: e.target.value as AppSettings['cover_mode'] })
                      }
                      className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                    >
                      <option value="crop_square">居中裁成 1:1 正方形（默认）</option>
                      <option value="blur_square">完整保留画面，空白处高斯模糊填充正方形</option>
                      <option value="original">保持原始 16:9 比例不裁剪</option>
                    </select>
                  </div>
                </div>

                {draft.audio_format === 'mp3' && (
                  <div className="max-w-xs">
                    <label className="block text-xs font-medium text-slate-600 mb-1">MP3 编码比特率</label>
                    <select
                      value={draft.mp3_bitrate || '320k'}
                      onChange={(e) => setDraft({ ...draft, mp3_bitrate: e.target.value })}
                      className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                    >
                      <option value="320k">320 kbps（最高质量，推荐）</option>
                      <option value="256k">256 kbps（高质量）</option>
                      <option value="192k">192 kbps（标准）</option>
                      <option value="128k">128 kbps（省空间）</option>
                    </select>
                  </div>
                )}

                {draft.audio_format === 'flac' && (
                  <div className="p-2.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-xs flex items-center gap-2">
                    <AlertTriangle className="w-4 h-4 shrink-0 text-amber-600" />
                    有损 AAC 音轨强转 FLAC 不提升音质，建议选「保留原始流」。
                  </div>
                )}

                <div className="space-y-2.5 pt-1">
                  <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.prefer_dolby}
                      onChange={(e) => setDraft({ ...draft, prefer_dolby: e.target.checked })}
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    <span>
                      优先尝试杜比全景声 (E-AC-3)
                      <span className="text-slate-400 ml-1">（仅大会员可用；普通双声道播放器兼容性因设备而异）</span>
                    </span>
                  </label>
                  <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.write_date_tag}
                      onChange={(e) => setDraft({ ...draft, write_date_tag: e.target.checked })}
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    默认写入视频发布日期 (Date 标签)
                  </label>
                  <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.lyrics_embed}
                      onChange={(e) => setDraft({ ...draft, lyrics_embed: e.target.checked })}
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    将歌词内嵌写入音频文件标签（推荐开启，适配 Salt Player）
                  </label>
                  <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.lyrics_export_lrc}
                      onChange={(e) => setDraft({ ...draft, lyrics_export_lrc: e.target.checked })}
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    内嵌歌词的同时额外生成同名 .lrc 文件
                  </label>
                  <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.lyrics_with_translation}
                      onChange={(e) => setDraft({ ...draft, lyrics_with_translation: e.target.checked })}
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    外语歌曲默认附带中文翻译行
                  </label>
                </div>
              </section>
            )}

            {/* Tab 4: 收藏夹与去重（A / B 严格互斥二选一 + 剪贴板监听） */}
            {activeTab === 'workflow' && (
              <section className="space-y-5">
                <h3 className="text-sm font-semibold text-slate-900">收藏夹流转与去重策略</h3>

                <div className="space-y-3">
                  {/* 模式 A：本地记录去重 */}
                  <label
                    className={`block rounded-xl border p-4 cursor-pointer transition ${
                      draft.ingest_dedupe_mode === 'local_record'
                        ? 'border-pink-400 bg-pink-50/35 ring-2 ring-pink-500/15'
                        : 'border-slate-200 bg-white hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <input
                        type="radio"
                        name="ingest_dedupe_mode"
                        checked={draft.ingest_dedupe_mode === 'local_record'}
                        onChange={() =>
                          setDraft({
                            ...draft,
                            ingest_dedupe_mode: 'local_record',
                            dedupe_skip_ingested: true,
                            fav_move_enabled: false,
                          })
                        }
                        className="mt-0.5 text-pink-600 focus:ring-pink-500"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="text-xs font-semibold text-slate-900 flex items-center gap-2">
                          模式 A：本地记录去重
                          <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-pink-100 text-pink-700">
                            默认推荐
                          </span>
                        </div>
                        <p className="text-xs text-slate-500 mt-1">
                          本地记录已入库 BV 号与分 P 自动跳过，不修改 B站 收藏夹。
                        </p>
                      </div>
                    </div>
                  </label>

                  {/* 模式 B：待入库 -> 出库收藏夹流转 */}
                  <label
                    className={`block rounded-xl border p-4 cursor-pointer transition ${
                      draft.ingest_dedupe_mode === 'fav_move'
                        ? 'border-pink-400 bg-pink-50/35 ring-2 ring-pink-500/15'
                        : 'border-slate-200 bg-white hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <input
                        type="radio"
                        name="ingest_dedupe_mode"
                        checked={draft.ingest_dedupe_mode === 'fav_move'}
                        onChange={() =>
                          setDraft({
                            ...draft,
                            ingest_dedupe_mode: 'fav_move',
                            dedupe_skip_ingested: false,
                            fav_move_enabled: true,
                          })
                        }
                        className="mt-0.5 text-pink-600 focus:ring-pink-500"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="text-xs font-semibold text-slate-900">
                          模式 B：待入库 → 出库收藏夹流转
                        </div>
                        <p className="text-xs text-slate-500 mt-1">
                          入库成功后自动将曲目从「待入库收藏夹」移至「出库收藏夹」。
                        </p>
                      </div>
                    </div>
                  </label>
                </div>

                {/* 模式 A 的明细：已入库记录管理 */}
                {draft.ingest_dedupe_mode === 'local_record' && (
                  <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2.5">
                    <div className="text-xs font-semibold text-slate-800">
                      已入库去重记录 ({ingestedList.length})
                    </div>
                    {ingestedList.length === 0 ? (
                      <p className="text-xs text-slate-400">暂无入库记录。在主界面确认写入曲目后会自动登记到这里。</p>
                    ) : (
                      <div className="space-y-1.5 max-h-44 overflow-y-auto">
                        {ingestedList.map((rec) => (
                          <div
                            key={rec.key}
                            className="flex items-center justify-between px-3 py-2 rounded-lg bg-white border border-slate-200 text-xs"
                          >
                            <div className="min-w-0 pr-3">
                              <div className="flex items-center gap-2">
                                <span className="font-mono text-slate-500">{rec.key}</span>
                                <span className="font-semibold text-slate-800 truncate">
                                  {rec.title} - {rec.artist}
                                </span>
                              </div>
                              <p className="text-slate-400 truncate mt-0.5">{rec.output_path}</p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleDeleteIngested(rec.key)}
                              className="p-1.5 text-slate-400 hover:text-red-600 rounded-md hover:bg-red-50 transition shrink-0"
                              title="移除此条去重记录"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* 模式 B 的明细：指定待入库与出库收藏夹 */}
                {draft.ingest_dedupe_mode === 'fav_move' && (
                  <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3">
                    {!accountLoggedIn ? (
                      <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
                        请先在主界面右上角完成 B站 扫码登录，才能读取并指定待入库 / 出库收藏夹。
                      </p>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        <div>
                          <label className="block text-xs font-medium text-slate-600 mb-1">
                            待入库收藏夹
                          </label>
                          <select
                            value={draft.fav_inbox_media_id}
                            onChange={(e) => {
                              const id = Number(e.target.value);
                              const found = favFolders.find((f) => f.media_id === id);
                              setDraft({
                                ...draft,
                                fav_inbox_media_id: id,
                                fav_inbox_title: found?.title || '',
                              });
                            }}
                            className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                          >
                            <option value={0}>请选择待入库收藏夹…</option>
                            {favFolders.map((f) => (
                              <option key={f.media_id} value={f.media_id}>
                                {f.title} ({f.media_count})
                              </option>
                            ))}
                          </select>
                        </div>
                        <div>
                          <label className="block text-xs font-medium text-slate-600 mb-1">
                            出库收藏夹
                          </label>
                          <select
                            value={draft.fav_outbox_media_id}
                            onChange={(e) => {
                              const id = Number(e.target.value);
                              const found = favFolders.find((f) => f.media_id === id);
                              setDraft({
                                ...draft,
                                fav_outbox_media_id: id,
                                fav_outbox_title: found?.title || '',
                              });
                            }}
                            className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                          >
                            <option value={0}>请选择出库收藏夹…</option>
                            {favFolders.map((f) => (
                              <option key={f.media_id} value={f.media_id}>
                                {f.title} ({f.media_count})
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    )}

                    {favSameConflict && (
                      <p className="text-xs text-red-600">
                        ⚠️ 待入库收藏夹与出库收藏夹不能相同，请重新选择。
                      </p>
                    )}
                  </div>
                )}

                <hr className="border-slate-100" />

                <div>
                  <h4 className="text-xs font-semibold text-slate-800 mb-2">减少手动粘贴</h4>
                  <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.clipboard_watch_enabled}
                      onChange={(e) =>
                        setDraft({ ...draft, clipboard_watch_enabled: e.target.checked })
                      }
                      className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                    />
                    应用运行时监听剪贴板中的 B站 链接并弹窗提示添加
                  </label>
                </div>
              </section>
            )}

            {/* Tab 5: UP 主规律记忆 */}
            {activeTab === 'rules' && (
              <section className="space-y-4">
                <h3 className="text-sm font-semibold text-slate-900">按 UP 主记忆识别规律</h3>

                <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draft.rule_memory_enabled}
                    onChange={(e) => setDraft({ ...draft, rule_memory_enabled: e.target.checked })}
                    className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                  />
                  启用全局与单 UP 主识别规律记忆功能
                </label>

                {/* 全局规则记忆 */}
                <div className="p-4 rounded-xl bg-indigo-50/40 border border-indigo-200/80 space-y-2.5">
                  <div className="text-xs font-semibold text-indigo-900">
                    全局识别规则（所有视频生效 · {globalRules.length}）
                  </div>
                  <div className="flex gap-2">
                    <input
                      type="text"
                      value={newGlobalRuleText}
                      onChange={(e) => setNewGlobalRuleText(e.target.value)}
                      placeholder="新增全局规则，如：AI模型翻唱的歌手写UP主，虚拟歌手直接写虚拟歌手名"
                      className="flex-1 px-2.5 py-1.5 text-xs rounded-lg border border-indigo-200 bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
                    />
                    <button
                      type="button"
                      disabled={!newGlobalRuleText.trim()}
                      onClick={async () => {
                        const txt = newGlobalRuleText.trim();
                        if (!txt) return;
                        try {
                          const created = await api.createGlobalRule(txt);
                          setGlobalRules((prev) =>
                            prev.some((r) => r.id === created.id) ? prev : [created, ...prev],
                          );
                          setNewGlobalRuleText('');
                        } catch (err) {
                          setError(err instanceof Error ? err.message : '添加全局规则失败');
                        }
                      }}
                      className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 disabled:opacity-45 text-white text-xs font-medium shrink-0 transition"
                    >
                      添加
                    </button>
                  </div>
                  {globalRules.length === 0 ? (
                    <p className="text-xs text-slate-400">
                      暂无全局规则。可在主界面点击任意字段旁的「依据」输入纠偏并选择「全局」沉淀，或直接在此添加。
                    </p>
                  ) : (
                    <div className="space-y-1.5 max-h-44 overflow-y-auto">
                      {globalRules.map((rule) => (
                        <div
                          key={rule.id}
                          className="flex items-center justify-between px-3 py-2 rounded-lg bg-white border border-indigo-100 text-xs"
                        >
                          <span className="text-slate-700 pr-3 break-all">{rule.rule_note}</span>
                          <button
                            type="button"
                            onClick={async () => {
                              await api.deleteGlobalRule(rule.id);
                              setGlobalRules((prev) => prev.filter((r) => r.id !== rule.id));
                            }}
                            className="p-1 text-slate-400 hover:text-red-600 rounded hover:bg-red-50 shrink-0"
                            title="删除全局规则"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2.5">
                  <div className="text-xs font-semibold text-slate-800">
                    已保存的 UP 主规律 ({upRules.length})
                  </div>
                  {upRules.length === 0 ? (
                    <p className="text-xs text-slate-400">
                      暂无已保存的 UP 主规律。确认曲目信息时勾选底部「记住该 UP 主规律」即可沉淀。
                    </p>
                  ) : (
                    <div className="space-y-1.5 max-h-60 overflow-y-auto">
                      {upRules.map((rule) => {
                        const badgeMap: Record<UpRuleTrackType, { text: string; cls: string }> = {
                          original: {
                            text: '默认：原曲',
                            cls: 'bg-indigo-50 text-indigo-700 border-indigo-200',
                          },
                          arrangement: {
                            text: '默认：改编/翻唱',
                            cls: 'bg-pink-50 text-pink-700 border-pink-200',
                          },
                          auto: {
                            text: '类型：自动判断',
                            cls: 'bg-slate-100 text-slate-600 border-slate-200',
                          },
                        };
                        const badge = badgeMap[rule.default_track_type || 'auto'];
                        return (
                          <div
                            key={rule.uploader_mid}
                            className="flex items-center justify-between px-3 py-2 rounded-lg bg-white border border-slate-200 text-xs"
                          >
                            <div className="min-w-0 pr-3">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-semibold text-slate-800">{rule.uploader_name}</span>
                                <span className="text-slate-400">(UID: {rule.uploader_mid})</span>
                                <span className={`text-[10px] font-medium px-1.5 py-0.5 rounded border ${badge.cls}`}>
                                  {badge.text}
                                </span>
                              </div>
                              <p className="text-slate-600 truncate mt-0.5">{rule.rule_note}</p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleDeleteRule(rule.uploader_mid)}
                              className="p-1.5 text-slate-400 hover:text-red-600 rounded-md hover:bg-red-50 transition shrink-0"
                              title="删除此规则"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </section>
            )}

            {/* Tab 6: 本地对齐组件 (M4 可选重型插件) */}
            {activeTab === 'aligner' && (
              <section className="space-y-4">
                <h3 className="text-sm font-semibold text-slate-900">
                  本地对齐组件（干声分离 / 强制对齐 / 语音识别）
                </h3>

                {/* 1. 硬件检测信息卡 */}
                {alignerStatus && (
                  <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                        <Cpu className="w-4 h-4 text-pink-600" /> 本机硬件自动检测
                      </span>
                      <span
                        className={`text-[11px] font-medium px-2 py-0.5 rounded-full border ${
                          alignerStatus.hardware.recommended_variant === 'cuda'
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-blue-50 text-blue-700 border-blue-200'
                        }`}
                      >
                        推荐：{alignerStatus.hardware.recommended_variant === 'cuda' ? 'CUDA 加速版' : 'CPU 通用版'}
                      </span>
                    </div>
                    <p className="text-xs text-slate-600 leading-relaxed">
                      {alignerStatus.hardware.recommend_reason}
                    </p>
                    {alignerStatus.hardware.has_nvidia_gpu && (
                      <div className="text-[11px] text-slate-500 flex flex-wrap gap-3 pt-0.5">
                        <span>显卡：{alignerStatus.hardware.gpu_name}</span>
                        <span>显存：{alignerStatus.hardware.vram_mb} MB</span>
                        {alignerStatus.hardware.driver_version && (
                          <span>驱动：{alignerStatus.hardware.driver_version}</span>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {/* 2. 组件状态与磁盘占用统计 */}
                <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <HardDrive className="w-4 h-4 text-slate-500" />
                      <span className="text-xs font-semibold text-slate-800">组件安装状态</span>
                      {alignerStatus?.installed ? (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                            <CheckCircle2 className="w-3 h-3" /> 已安装 ({alignerStatus.variant.toUpperCase()} 版 · v{alignerStatus.version})
                          </span>
                          {alignerStatus.cuda_ready ? (
                            <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                              CUDA 加速已生效
                            </span>
                          ) : alignerStatus.variant === 'cuda' ? (
                            <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200">
                              当前 PyTorch 为 CPU 模式，建议卸载重装启用显卡加速
                            </span>
                          ) : null}
                        </div>
                      ) : (
                        <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 border border-slate-200">
                          未安装
                        </span>
                      )}
                    </div>
                    {alignerStatus && (
                      <span className="text-xs font-mono text-slate-600">
                        总占用：{formatBytes(alignerStatus.total_size_bytes)}
                      </span>
                    )}
                  </div>

                  {alignerStatus && (
                    <div className="grid grid-cols-2 gap-3 text-xs bg-slate-50 rounded-lg p-3 border border-slate-100">
                      <div>
                        <span className="text-slate-400">独立运行环境：</span>
                        <span className="font-mono text-slate-700">
                          {formatBytes(alignerStatus.runtime_size_bytes)}
                        </span>
                      </div>
                      <div>
                        <span className="text-slate-400">已缓存 AI 模型：</span>
                        <span className="font-mono text-slate-700">
                          {formatBytes(alignerStatus.models_size_bytes)}
                        </span>
                      </div>
                      <div className="col-span-2 text-[11px] text-slate-400 truncate" title={alignerStatus.plugin_dir}>
                        安装路径：{alignerStatus.plugin_dir}
                      </div>
                    </div>
                  )}

                  {/* 安装进度与错误反馈 */}
                  {alignerStatus?.install_state.status === 'installing' && (
                    <div className="p-3 rounded-xl bg-pink-50/60 border border-pink-200 space-y-2">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-pink-800 inline-flex items-center gap-1.5">
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          {alignerStatus.install_state.message || '正在安装…'}
                        </span>
                        <span className="font-mono text-pink-700">
                          {alignerStatus.install_state.progress}%
                        </span>
                      </div>
                      <div className="w-full h-2 rounded-full bg-pink-100 overflow-hidden">
                        <div
                          className="h-full bg-pink-600 transition-all duration-300"
                          style={{ width: `${alignerStatus.install_state.progress}%` }}
                        />
                      </div>
                      {alignerStatus.install_state.logs.length > 0 && (
                        <pre className="text-[11px] font-mono bg-slate-900 text-slate-200 rounded-lg p-2.5 max-h-28 overflow-y-auto whitespace-pre-wrap">
                          {alignerStatus.install_state.logs.slice(-15).join('\n')}
                        </pre>
                      )}
                      <div className="flex justify-end">
                        <button
                          type="button"
                          disabled={alignerBusy}
                          onClick={handleCancelAlignerInstall}
                          className="px-3 py-1 rounded-lg text-xs text-slate-700 bg-white border border-slate-300 hover:bg-slate-50"
                        >
                          取消安装
                        </button>
                      </div>
                    </div>
                  )}

                  {alignerStatus?.install_state.status === 'failed' && alignerStatus.install_state.error && (
                    <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs leading-relaxed space-y-2">
                      <div>安装出错：{alignerStatus.install_state.error}</div>
                      {alignerStatus.install_state.logs.length > 0 && (
                        <pre className="text-[11px] font-mono bg-slate-900 text-slate-200 rounded-lg p-2.5 max-h-36 overflow-y-auto whitespace-pre-wrap">
                          {alignerStatus.install_state.logs.slice(-20).join('\n')}
                        </pre>
                      )}
                    </div>
                  )}

                  {/* 安装与卸载按钮区 */}
                  {alignerStatus?.install_state.status !== 'installing' && (
                    <div className="space-y-3 pt-1">
                      {!alignerStatus?.installed ? (
                        <div className="flex flex-wrap items-end gap-3">
                          <div className="flex-1 min-w-[180px]">
                            <label className="block text-xs font-medium text-slate-600 mb-1">
                              选择安装版本
                            </label>
                            <select
                              value={alignerVariantChoice}
                              onChange={(e) =>
                                setAlignerVariantChoice(e.target.value as AlignerInstallVariantChoice)
                              }
                              className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white"
                            >
                              <option value="auto">
                                自动推荐（{alignerStatus?.hardware.recommended_variant === 'cuda' ? 'CUDA 加速版 ~3.2 GB' : 'CPU 版 ~900 MB'}）
                              </option>
                              <option value="cuda">CUDA 12.8 显卡加速版（支持 RTX 20/30/40/50 系，约 3.2 GB）</option>
                              <option value="cpu">CPU 通用版（约 900 MB，任意电脑可用）</option>
                            </select>
                          </div>
                          <button
                            type="button"
                            disabled={alignerBusy}
                            onClick={handleStartAlignerInstall}
                            className="px-4 py-2 rounded-lg text-xs font-semibold text-white bg-pink-600 hover:bg-pink-700 disabled:opacity-50 inline-flex items-center gap-1.5 transition"
                          >
                            <Download className="w-3.5 h-3.5" /> 一键安装本地对齐组件
                          </button>
                        </div>
                      ) : (
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-[11px] text-slate-500">
                            Whisper 与人声分离模型会在首次对齐时自动按需缓存至模型目录。
                          </span>
                          <div className="flex items-center gap-2">
                            <button
                              type="button"
                              disabled={alignerBusy || alignerStatus.models_size_bytes === 0}
                              onClick={() => handleUninstallAligner(true)}
                              className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-300 bg-slate-50 hover:bg-slate-100 text-slate-700 disabled:opacity-40"
                            >
                              仅清理模型缓存
                            </button>
                            {!confirmUninstall ? (
                              <button
                                type="button"
                                disabled={alignerBusy}
                                onClick={() => setConfirmUninstall(true)}
                                className="px-3 py-1.5 rounded-lg text-xs font-medium border border-red-200 bg-red-50 hover:bg-red-100 text-red-700"
                              >
                                一键彻底卸载
                              </button>
                            ) : (
                              <div className="inline-flex items-center gap-1.5 bg-red-50 border border-red-200 rounded-lg px-2.5 py-1">
                                <span className="text-[11px] text-red-700">确认删除全部运行环境与模型？</span>
                                <button
                                  type="button"
                                  disabled={alignerBusy}
                                  onClick={() => handleUninstallAligner(false)}
                                  className="px-2 py-0.5 rounded bg-red-600 text-white text-[11px] font-semibold hover:bg-red-700"
                                >
                                  确认卸载
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmUninstall(false)}
                                  className="px-2 py-0.5 rounded bg-white border border-slate-200 text-slate-600 text-[11px]"
                                >
                                  取消
                                </button>
                              </div>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {/* 3. 对齐组件工作偏好（随设置保存） */}
                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3">
                  <div className="text-xs font-semibold text-slate-800">自动化与模型设置（点击底部「保存设置」生效）</div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">
                        默认打轴引擎（已有歌词时）
                      </label>
                      <select
                        value={draft.aligner_align_engine || 'auto'}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            aligner_align_engine: e.target.value as AlignEngineOption,
                          })
                        }
                        className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white"
                      >
                        <option value="auto">自动推荐（中文 FunASR / 日英 Whisper 读音对齐）</option>
                        <option value="phonetic_funasr">本地：FunASR 读音序列对齐</option>
                        <option value="phonetic_whisper">本地：Whisper 读音序列对齐</option>
                        <option value="stable_ts">本地：stable-ts 强制对齐</option>
                        <option value="cloud_asr">云端：OpenAI 兼容时间戳 + 读音对齐</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">
                        默认盲听兜底引擎（无歌词兜底）
                      </label>
                      <select
                        value={draft.aligner_transcribe_engine || 'sensevoice'}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            aligner_transcribe_engine: e.target.value as TranscribeEngine,
                          })
                        }
                        className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white"
                      >
                        <option value="sensevoice">SenseVoice（阿里开源，中文/方言/唱歌专项，推荐）</option>
                        <option value="whisper">Whisper（多语种通用，日语/英语/外语推荐）</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">
                        人声分离模型
                      </label>
                      <select
                        value={
                          draft.aligner_separator_model ||
                          'model_bs_roformer_ep_317_sdr_12.9755.ckpt'
                        }
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            aligner_separator_model: e.target.value as SeparatorModelOption,
                          })
                        }
                        className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white"
                      >
                        <option value="model_bs_roformer_ep_317_sdr_12.9755.ckpt">
                          BS-Roformer（旗舰高精度，约 640 MB，推荐）
                        </option>
                        <option value="Kim_Vocal_2.onnx">
                          Kim_Vocal_2（轻量快速，约 67 MB）
                        </option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-600 mb-1">
                        Whisper 对齐 / 识别模型规格
                      </label>
                      <select
                        value={draft.aligner_whisper_model || 'small'}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            aligner_whisper_model: e.target.value as WhisperModelSize,
                          })
                        }
                        className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 bg-white"
                      >
                        <option value="tiny">tiny（极快，约 75 MB，准确率一般）</option>
                        <option value="base">base（较快，约 145 MB）</option>
                        <option value="small">small（轻量平衡，约 480 MB）</option>
                        <option value="medium">medium（较准，约 1.5 GB）</option>
                        <option value="large-v3-turbo">
                          large-v3-turbo（推荐：高精度+极速，约 1.6 GB）
                        </option>
                        <option value="large-v3">
                          large-v3（最高精度，约 3.0 GB，建议 GPU）
                        </option>
                      </select>
                    </div>
                    <div className="flex flex-col justify-end gap-2 pb-1">
                      <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={draft.aligner_use_mirror ?? true}
                          onChange={(e) =>
                            setDraft({ ...draft, aligner_use_mirror: e.target.checked })
                          }
                          className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                        />
                        安装与下载模型时启用国内镜像加速（清华源 / hf-mirror）
                      </label>
                    </div>
                  </div>

                  <div className="space-y-2 pt-1">
                    <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={draft.aligner_auto_run ?? false}
                        onChange={(e) =>
                          setDraft({ ...draft, aligner_auto_run: e.target.checked })
                        }
                        className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                      />
                      入库前自动在后台运行本地对齐（默认关闭，推荐在歌词工作台按需选择）
                    </label>
                    <label className="flex items-center gap-2.5 text-xs text-slate-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={draft.aligner_auto_transcribe ?? false}
                        onChange={(e) =>
                          setDraft({ ...draft, aligner_auto_transcribe: e.target.checked })
                        }
                        className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                      />
                      既无 CC 字幕也无原曲歌词时，自动执行本地干声分离 + 语音识别兜底
                    </label>
                  </div>
                </div>

                {/* 4. 可选云端打轴引擎配置 */}
                <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <div className="text-xs font-semibold text-slate-800">
                        可选云端打轴引擎（OpenAI 兼容时间戳接口 + 本地读音对齐）
                      </div>
                      <p className="text-[11px] text-slate-500 mt-0.5">
                        默认关闭。开启后将先在本地提取轻量单声道干声再上传获取时间戳，涉及按次计费。
                      </p>
                    </div>
                    <label className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700 cursor-pointer shrink-0">
                      <input
                        type="checkbox"
                        checked={draft.cloud_asr_enabled ?? false}
                        onChange={(e) =>
                          setDraft({ ...draft, cloud_asr_enabled: e.target.checked })
                        }
                        className="rounded border-slate-300 text-pink-600 focus:ring-pink-500"
                      />
                      启用云端打轴
                    </label>
                  </div>

                  {(draft.cloud_asr_enabled ?? false) && (
                    <div className="space-y-2.5 pt-2 border-t border-slate-100">
                      <div className="flex flex-wrap gap-1.5">
                        {[
                          {
                            label: 'Groq Whisper（极快）',
                            baseUrl: 'https://api.groq.com/openai/v1',
                            model: 'whisper-large-v3-turbo',
                          },
                          {
                            label: 'OpenAI Whisper',
                            baseUrl: 'https://api.openai.com/v1',
                            model: 'whisper-1',
                          },
                          {
                            label: '硅基流动 SiliconFlow',
                            baseUrl: 'https://api.siliconflow.cn/v1',
                            model: 'FunAudioLLM/SenseVoiceSmall',
                          },
                        ].map((preset) => (
                          <button
                            key={preset.label}
                            type="button"
                            onClick={() =>
                              setDraft({
                                ...draft,
                                cloud_asr_base_url: preset.baseUrl,
                                cloud_asr_model: preset.model,
                              })
                            }
                            className="px-2 py-0.5 rounded-lg bg-slate-100 hover:bg-pink-50 hover:text-pink-700 text-[11px] text-slate-600 border border-slate-200 transition"
                          >
                            {preset.label}
                          </button>
                        ))}
                      </div>

                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                        <div>
                          <label className="block text-[11px] font-medium text-slate-600 mb-1">
                            接口 Base URL
                          </label>
                          <input
                            type="text"
                            value={draft.cloud_asr_base_url || ''}
                            onChange={(e) =>
                              setDraft({ ...draft, cloud_asr_base_url: e.target.value })
                            }
                            placeholder="https://api.groq.com/openai/v1"
                            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 font-mono"
                          />
                        </div>
                        <div>
                          <label className="block text-[11px] font-medium text-slate-600 mb-1">
                            模型名称
                          </label>
                          <input
                            type="text"
                            value={draft.cloud_asr_model || ''}
                            onChange={(e) =>
                              setDraft({ ...draft, cloud_asr_model: e.target.value })
                            }
                            placeholder="whisper-large-v3-turbo"
                            className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 font-mono"
                          />
                        </div>
                      </div>

                      <div>
                        <label className="block text-[11px] font-medium text-slate-600 mb-1">
                          云端打轴 API Key
                        </label>
                        <input
                          type="password"
                          value={draft.cloud_asr_api_key || ''}
                          onChange={(e) =>
                            setDraft({ ...draft, cloud_asr_api_key: e.target.value })
                          }
                          placeholder="sk-... / gsk_..."
                          className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 font-mono"
                        />
                      </div>
                    </div>
                  )}
                </div>
              </section>
            )}

            {/* Tab 7: 组件与更新 (M5 yt-dlp 双槽热更新) */}
            {activeTab === 'components' && (
              <section className="space-y-4">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">核心下载组件与热更新</h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    B站 接口变动时可在此直接热更新独立 yt-dlp 到用户数据目录（强制 SHA-256 校验），不修改安装目录且支持随时一键回退。
                  </p>
                </div>

                {ytdlpNotice && (
                  <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs">
                    {ytdlpNotice}
                  </div>
                )}

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {/* yt-dlp 状态卡 */}
                  <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-900">yt-dlp</span>
                      <span
                        className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${
                          componentsStatus?.yt_dlp?.available
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-red-50 text-red-700 border-red-200'
                        }`}
                      >
                        {componentsStatus?.yt_dlp?.available ? '就绪' : '缺失'}
                      </span>
                    </div>
                    <div className="text-xs text-slate-600 space-y-1">
                      <div>
                        当前版本：<span className="font-mono font-medium text-slate-900">{componentsStatus?.yt_dlp?.version || '未知'}</span>
                      </div>
                      <div>
                        来源槽位：
                        <span className="font-medium text-pink-700">
                          {componentsStatus?.yt_dlp?.source === 'user'
                            ? '用户热更新槽'
                            : componentsStatus?.yt_dlp?.source === 'bundled'
                            ? '安装包内置基线'
                            : componentsStatus?.yt_dlp?.source || '未知'}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-400 break-all font-mono">
                        {componentsStatus?.yt_dlp?.path || '未定位'}
                      </div>
                    </div>
                  </div>

                  {/* ffmpeg 状态卡 */}
                  <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-900">FFmpeg</span>
                      <span
                        className={`text-[10px] font-medium px-2 py-0.5 rounded-full border ${
                          componentsStatus?.ffmpeg?.available
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-red-50 text-red-700 border-red-200'
                        }`}
                      >
                        {componentsStatus?.ffmpeg?.available ? '就绪' : '缺失'}
                      </span>
                    </div>
                    <div className="text-xs text-slate-600 space-y-1">
                      <div>
                        当前版本：<span className="font-mono font-medium text-slate-900">{componentsStatus?.ffmpeg?.version || '未知'}</span>
                      </div>
                      <div>
                        来源槽位：<span className="font-medium text-slate-700">{componentsStatus?.ffmpeg?.source || '未知'}</span>
                      </div>
                      <div className="text-[11px] text-slate-400 break-all font-mono">
                        {componentsStatus?.ffmpeg?.path || '未定位'}
                      </div>
                    </div>
                  </div>
                </div>

                {/* 热更新操作区 */}
                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={Boolean(ytdlpBusy)}
                      onClick={async () => {
                        setYtdlpBusy('check');
                        setError(null);
                        setYtdlpNotice(null);
                        try {
                          const res = await api.checkYtdlpUpdate();
                          setYtdlpCheck(res);
                          if (!res.has_update) {
                            setYtdlpNotice(`当前 yt-dlp (${res.current_version}) 已是最新版本（${res.latest_version}）。`);
                          }
                        } catch (err) {
                          setError(err instanceof Error ? err.message : '检查更新失败');
                        } finally {
                          setYtdlpBusy(null);
                        }
                      }}
                      className="px-3 py-1.5 rounded-lg bg-white hover:bg-slate-100 border border-slate-300 text-xs font-medium text-slate-700 inline-flex items-center gap-1.5 disabled:opacity-50 transition"
                    >
                      {ytdlpBusy === 'check' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                      检查 yt-dlp 更新
                    </button>

                    <button
                      type="button"
                      disabled={Boolean(ytdlpBusy)}
                      onClick={async () => {
                        setYtdlpBusy('update');
                        setError(null);
                        setYtdlpNotice(null);
                        try {
                          const res = await api.updateYtdlp();
                          setComponentsStatus(res.components);
                          setYtdlpCheck(null);
                          setYtdlpNotice(
                            `yt-dlp 已热更新至 ${res.version}（SHA-256 校验通过：${res.sha256.slice(0, 12)}…）。`,
                          );
                          onAlignerChanged?.();
                        } catch (err) {
                          setError(err instanceof Error ? err.message : '热更新 yt-dlp 失败');
                        } finally {
                          setYtdlpBusy(null);
                        }
                      }}
                      className="px-3.5 py-1.5 rounded-lg bg-pink-600 hover:bg-pink-700 text-white text-xs font-medium inline-flex items-center gap-1.5 disabled:opacity-50 transition"
                    >
                      {ytdlpBusy === 'update' ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
                      {ytdlpBusy === 'update' ? '正在校验下载…' : '一键热更新 yt-dlp'}
                    </button>

                    {componentsStatus?.has_user_ytdlp_override && (
                      <button
                        type="button"
                        disabled={Boolean(ytdlpBusy)}
                        onClick={async () => {
                          setYtdlpBusy('rollback');
                          setError(null);
                          setYtdlpNotice(null);
                          try {
                            const res = await api.rollbackYtdlp();
                            setComponentsStatus(res.components);
                            setYtdlpCheck(null);
                            setYtdlpNotice('已移除用户更新槽文件，成功回退至基线版本。');
                            onAlignerChanged?.();
                          } catch (err) {
                            setError(err instanceof Error ? err.message : '回退失败');
                          } finally {
                            setYtdlpBusy(null);
                          }
                        }}
                        className="px-3 py-1.5 rounded-lg bg-amber-50 hover:bg-amber-100 border border-amber-200 text-amber-800 text-xs font-medium disabled:opacity-50 transition"
                      >
                        {ytdlpBusy === 'rollback' ? '回退中…' : '回退至基线版'}
                      </button>
                    )}
                  </div>

                  {ytdlpCheck && ytdlpCheck.has_update && (
                    <div className="p-3 rounded-lg bg-pink-50 border border-pink-200 text-xs text-pink-900 space-y-1">
                      <div className="font-semibold">
                        发现新版本：{ytdlpCheck.latest_version}（当前：{ytdlpCheck.current_version || '未知'}）
                      </div>
                      <div className="text-[11px] text-pink-700">
                        将下载官方独立文件 <code className="bg-white/70 px-1 rounded">{ytdlpCheck.asset_name}</code> 并使用官方 SHA2-256SUMS 校验后写入用户槽位。
                      </div>
                    </div>
                  )}
                </div>

                {/* 网络与代理设置 */}
                <div className="p-4 rounded-xl bg-white border border-slate-200 space-y-2.5">
                  <div>
                    <div className="text-xs font-semibold text-slate-900">网络代理设置（可选）</div>
                    <p className="text-[11px] text-slate-500 mt-0.5">
                      留空则直连；填写后将统一用于 B站接口、yt-dlp 下载、大模型请求、歌词检索与组件更新（点击底部「保存设置」生效）。
                    </p>
                  </div>
                  <input
                    type="text"
                    value={draft.proxy_url}
                    onChange={(e) => setDraft({ ...draft, proxy_url: e.target.value })}
                    placeholder="例如：http://127.0.0.1:7890 或 socks5://127.0.0.1:7891"
                    className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 font-mono focus:outline-none focus:ring-2 focus:ring-pink-500/30 focus:border-pink-500"
                  />
                </div>
              </section>
            )}
          </div>
        </form>

        {/* 底部保存栏 */}
        <div className="flex items-center justify-end gap-2.5 px-6 py-3.5 border-t border-slate-100 bg-slate-50/70 shrink-0">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-200/60 transition"
          >
            取消
          </button>
          <button
            onClick={handleSave}
            disabled={saving || favSameConflict}
            className="px-5 py-2 rounded-lg text-sm font-medium text-white bg-pink-600 hover:bg-pink-700 disabled:opacity-50 shadow-xs transition"
          >
            {saving ? '保存中…' : '保存设置'}
          </button>
        </div>
      </div>
    </div>
  );
};
