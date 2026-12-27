import React, { useEffect, useState } from 'react';
import { FolderHeart, Loader2, X, AlertCircle } from 'lucide-react';
import { api } from '../api';
import type { AppSettings, ExpandItem, ExpandResult, FavFolder } from '../types';
import { ExpandItemSelector } from './ImportSelectModal';

interface Props {
  open: boolean;
  settings: AppSettings;
  onImportSelected: (
    result: ExpandResult,
    selectedItems: ExpandItem[],
    hasForceIngested: boolean,
  ) => Promise<void>;
  onClose: () => void;
}

export const FavoritesModal: React.FC<Props> = ({
  open,
  settings,
  onImportSelected,
  onClose,
}) => {
  const [folders, setFolders] = useState<FavFolder[]>([]);
  const [loadingFolders, setLoadingFolders] = useState(false);
  const [activeMediaId, setActiveMediaId] = useState<number>(0);
  const [folderResult, setFolderResult] = useState<ExpandResult | null>(null);
  const [loadingItems, setLoadingItems] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setLoadingFolders(true);
    api
      .listFavFolders()
      .then((list) => {
        setFolders(list);
        if (list.length > 0) {
          const preferred =
            list.find((f) => f.media_id === settings.fav_inbox_media_id) || list[0];
          setActiveMediaId(preferred.media_id);
        }
      })
      .catch((err: Error) => {
        setError(err.message || '加载收藏夹列表失败');
        setFolders([]);
      })
      .finally(() => setLoadingFolders(false));
  }, [open, settings.fav_inbox_media_id]);

  useEffect(() => {
    if (!open || !activeMediaId) return;
    let cancelled = false;
    setLoadingItems(true);
    setLoadingMore(false);
    setError(null);
    api
      .listFavItems(activeMediaId, 1, 20)
      .then((res) => {
        if (!cancelled) setFolderResult(res);
      })
      .catch((err: Error) => {
        if (!cancelled) {
          setError(err.message || '读取收藏夹内容失败');
          setFolderResult(null);
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingItems(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, activeMediaId]);

  const handleLoadMore = async () => {
    if (!activeMediaId || !folderResult?.has_more || loadingMore) return;
    const nextPage = (folderResult.page || 1) + 1;
    const reqMediaId = activeMediaId;
    setLoadingMore(true);
    setError(null);
    try {
      const nextRes = await api.listFavItems(reqMediaId, nextPage, folderResult.page_size || 20);
      setFolderResult((prev) => {
        if (!prev || prev.source_fav_media_id !== reqMediaId) return prev;
        const seen = new Set(prev.items.map((it) => `${it.bvid}:p${it.page || 1}`));
        const merged = [...prev.items];
        for (const it of nextRes.items) {
          const k = `${it.bvid}:p${it.page || 1}`;
          if (!seen.has(k)) {
            seen.add(k);
            merged.push(it);
          }
        }
        return {
          ...prev,
          items: merged,
          page: nextRes.page ?? nextPage,
          page_size: nextRes.page_size ?? prev.page_size,
          has_more: Boolean(nextRes.has_more),
          total_count: nextRes.total_count || prev.total_count,
        };
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载下一页失败');
    } finally {
      setLoadingMore(false);
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/55 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-5xl h-[82vh] flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-100 bg-slate-50/70">
          <div className="flex items-center gap-2">
            <FolderHeart className="w-5 h-5 text-pink-600" />
            <div>
              <h3 className="text-base font-semibold text-slate-900">从我的 B站 收藏夹导入</h3>
              <p className="text-xs text-slate-500">
                在手机或网页版 B站 收藏歌曲后，直接在此批量拉取入库
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-200/60 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="flex-1 flex min-h-0">
          {/* 左侧：收藏夹列表 */}
          <aside className="w-64 border-r border-slate-100 bg-slate-50/50 overflow-y-auto p-3 space-y-1 shrink-0">
            {loadingFolders ? (
              <div className="py-10 flex items-center justify-center text-slate-400">
                <Loader2 className="w-5 h-5 animate-spin" />
              </div>
            ) : folders.length === 0 ? (
              <div className="p-3 text-xs text-slate-400">未找到收藏夹</div>
            ) : (
              folders.map((folder) => {
                const isActive = folder.media_id === activeMediaId;
                const isInbox =
                  settings.ingest_dedupe_mode === 'fav_move' &&
                  folder.media_id === settings.fav_inbox_media_id;
                const isOutbox =
                  settings.ingest_dedupe_mode === 'fav_move' &&
                  folder.media_id === settings.fav_outbox_media_id;
                return (
                  <button
                    key={folder.media_id}
                    type="button"
                    onClick={() => setActiveMediaId(folder.media_id)}
                    className={`w-full text-left px-3 py-2.5 rounded-xl text-xs transition flex flex-col gap-1 ${
                      isActive
                        ? 'bg-pink-50 text-pink-800 border border-pink-200 font-medium'
                        : 'hover:bg-slate-100 text-slate-700 border border-transparent'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate">{folder.title}</span>
                      <span className="text-[11px] text-slate-400 shrink-0">
                        {folder.media_count}
                      </span>
                    </div>
                    {(isInbox || isOutbox) && (
                      <div className="flex items-center gap-1">
                        {isInbox && (
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-pink-100 text-pink-700">
                            待入库
                          </span>
                        )}
                        {isOutbox && (
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-emerald-100 text-emerald-700">
                            出库
                          </span>
                        )}
                      </div>
                    )}
                  </button>
                );
              })
            )}
          </aside>

          {/* 右侧：曲目选择列表 */}
          <div className="flex-1 flex flex-col min-w-0">
            {error && (
              <div className="m-4 p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs flex items-center gap-2">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}
            {loadingItems ? (
              <div className="flex-1 flex flex-col items-center justify-center gap-2 text-slate-400 text-xs">
                <Loader2 className="w-6 h-6 animate-spin text-pink-500" />
                正在加载收藏夹内容…
              </div>
            ) : folderResult ? (
              <ExpandItemSelector
                result={folderResult}
                dedupeSkipIngested={settings.ingest_dedupe_mode === 'local_record'}
                submitting={submitting}
                hasMore={Boolean(folderResult.has_more)}
                loadingMore={loadingMore}
                totalCount={
                  folderResult.total_count ||
                  folders.find((f) => f.media_id === activeMediaId)?.media_count ||
                  0
                }
                onLoadMore={handleLoadMore}
                onCancel={onClose}
                onSubmit={async (selectedItems, hasForce) => {
                  setSubmitting(true);
                  try {
                    await onImportSelected(folderResult, selectedItems, hasForce);
                    onClose();
                  } finally {
                    setSubmitting(false);
                  }
                }}
              />
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
};
